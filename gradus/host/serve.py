"""Web 后端入口：把 `coding.Session` 的事件流接到 WebSocket 上。

负责：鉴权、会话生命周期、命令分发、确认桥、静态文件。
不负责：装配细节（`coding/session.py`）、工具实现、权限判断。

依赖方向：`host -> coding -> agent -> ai`。本模块只调用 `Session` 的公开方法，
不改动下面三层。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import secrets
import string
import sys
from collections.abc import AsyncIterator, Coroutine
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import uvicorn
from starlette.applications import Starlette
from starlette.responses import HTMLResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..agent.types import AgentEvent, UserMessageInjected
from ..ai.envfile import load_env_file
from ..ai.services import SERVICES
from ..coding.config import (
    ConfigError,
    default_config_path,
    load,
    save_active,
    save_keep_preset,
    save_models,
    with_active,
    with_choice,
)
from ..coding.context import preset_catalog
from ..coding.mcp import McpConfigError
from mneme import (
    GenerationConflict,
    InvalidRecordError,
    MemoryConflictStatus,
    MemoryRecord,
    MemoryPriority,
    MemorySource,
    MemoryState,
    RecordNotFound,
    RevisionConflict,
    SearchDomain,
    SearchRequest,
    representation_for_path,
)
from ..coding.memory_context import MemoryServices, build_memory_services
from ..coding.multiagent import AgentTeam
from ..coding.schedule import ScheduledJob
from ..coding.session import Session, SessionError, SessionQueueError
from .wire import (
    CAPABILITIES as BASE_CAPABILITIES,
    PICK_CAPABILITY,
    MEMORY_CAPABILITY,
    encode_event,
    model_summary,
    snapshot_payload,
    usage_totals_payload,
)

DIST = Path(__file__).resolve().parents[2] / "web" / "dist"

NO_BUILD_PAGE = """<!doctype html>
<meta charset="utf-8">
<title>Gradus</title>
<body style="font:14px system-ui;background:#151517;color:#d7dbe3;padding:40px">
<h1 style="font-size:16px">前端还没有构建</h1>
<p>在 <code>Gradus/web</code> 下执行 <code>npm install &amp;&amp; npm run build</code>，然后刷新本页。</p>
<p>开发时可以改用 <code>npm run dev</code>，它会代理 <code>/ws</code> 到 127.0.0.1:8765。</p>
</body>
"""


def native_picker_available() -> bool:
    """宿主能否弹系统「选择文件夹」对话框；启动时判定一次。

    和 dsh 的 `directory-picker-auto` 同构：服务不了就明确拒绝，不做近似。
    没有显示会话时（纯 SSH、无 X/Wayland）即使弹了也没人看得见。
    """
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        return False
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return False
    return True


def pick_directory(initial: str = "") -> str | None:
    """弹系统对话框选一个文件夹，返回绝对路径；用户取消返回 `None`。

    tkinter 要求「创建与使用在同一个线程」，所以整段跑在 `asyncio.to_thread`
    的工作线程里：既不阻塞事件循环，也不跨线程碰 Tk 对象。
    """
    from tkinter import Tk, filedialog

    root = Tk()
    root.withdraw()  # 只要对话框，不要那个空的根窗口
    root.attributes("-topmost", True)  # 否则容易开在浏览器后面
    try:
        options: dict[str, Any] = {"parent": root, "title": "选择工作区"}
        if initial:
            options["initialdir"] = initial
        chosen = filedialog.askdirectory(**options)
    finally:
        root.destroy()
    return str(Path(chosen)) if chosen else None


#: 原生目录选择是可选能力：探测不过时不报给前端，前端继续用应用内目录树。
NATIVE_PICKER = native_picker_available()

#: 快照里报出的能力表；`workspace/pick` 缺席时前端不显示「浏览…」。
CAPABILITIES = BASE_CAPABILITIES + ((PICK_CAPABILITY,) if NATIVE_PICKER else ())


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="gradus-serve", description="Gradus web host")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", help="默认当前目录")
    parser.add_argument("--config", help="配置文件，默认 ~/.gradus/config.json")
    parser.add_argument("--session-dir", help="会话文件目录，默认 <workspace>/.gradus/sessions")
    parser.add_argument("--mcp", help="mcp.json 路径")
    parser.add_argument("--token", help="访问令牌，默认随机生成")
    parser.add_argument("--confirm-timeout", type=float, default=120.0, help="确认超时秒数")
    return parser.parse_args(argv)


class ConfirmBridge:
    """把 `confirm` 回调转成一次请求 / 响应。

    超时或连接断开一律返回 False：不能在 UI 缺席时默认放行。
    """

    def __init__(self, connection: "Connection", timeout: float) -> None:
        self.connection = connection
        self.timeout = timeout
        self.pending: dict[str, asyncio.Future[bool]] = {}

    async def ask(self, question: str) -> bool:
        confirm_id = f"c-{self.connection.next_id()}"
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self.pending[confirm_id] = future
        try:
            await self.connection.send(
                "interaction/confirm", {"id": confirm_id, "question": question}
            )
            return await asyncio.wait_for(future, timeout=self.timeout)
        except asyncio.TimeoutError:
            return False
        finally:
            self.pending.pop(confirm_id, None)

    def resolve(self, confirm_id: str, ok: bool) -> None:
        future = self.pending.get(confirm_id)
        if future is not None and not future.done():
            future.set_result(ok)

    def reject_all(self) -> None:
        """运行结束或连接断开时，把所有等待中的确认按拒绝收尾。

        否则中止的那一轮会在前端留下永远等不到回答的审批面板。
        """
        for future in self.pending.values():
            if not future.done():
                future.set_result(False)
        self.pending.clear()


class Connection:
    """一条 WebSocket 对应一个活动会话，可以新建和切换。"""

    #: 目录树里跳过的名字：体积大或与对话无关。
    SKIP_DIRS = frozenset(
        {".git", "node_modules", ".venv", "__pycache__", ".gradus", "dist", "build"}
    )
    #: 预览文件的读取上限，超出截断。
    MAX_FILE_BYTES = 256 * 1024

    def __init__(self, websocket: WebSocket, settings: Any, args: argparse.Namespace) -> None:
        self.ws = websocket
        self.settings = settings
        self.args = args
        self.seq = 0
        self.ids = 0
        self.send_lock = asyncio.Lock()
        self.session: Session | None = None
        self.run_task: asyncio.Task[None] | None = None
        self.switch_task: asyncio.Task[None] | None = None
        self.pending_user_messages: dict[str, dict[str, Any]] = {}
        self.memory_task: asyncio.Task[None] | None = None
        self.clock_task: asyncio.Task[None] | None = None
        self.team: AgentTeam | None = None
        self.workspace = Path(args.workspace).expanduser() if args.workspace else Path.cwd()
        self.confirm = ConfirmBridge(self, args.confirm_timeout)
        self.capabilities = CAPABILITIES + (
            (MEMORY_CAPABILITY,) if settings.memory_enabled else ()
        )

    def next_id(self) -> int:
        self.ids += 1
        return self.ids

    def reload_settings(self) -> None:
        """按配置文件重读一次，拿到别的连接（或设置页）刚存下的候选表。

        上次在界面上选中的候选（`active`）在这里生效，重启后仍停在同一个模型上。
        读不了就沿用启动时那份：配置坏了不该把已有连接挡在外面。
        """
        try:
            self.settings = with_active(load(overrides={}, config=self.args.config))
        except (ConfigError, OSError):
            pass

    async def send(self, frame_type: str, payload: Any) -> None:
        async with self.send_lock:
            self.seq += 1
            await self.ws.send_json({"seq": self.seq, "type": frame_type, "payload": payload})

    async def send_queue_state(
        self,
        queue_id: str,
        delivery: str,
        status: str,
        *,
        text: str = "",
        reason: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "id": queue_id,
            "delivery": delivery,
            "status": status,
        }
        if text:
            payload["text"] = text
        if reason:
            payload["reason"] = reason
        await self.send("session/queue_state", payload)

    async def queue_user_message(
        self,
        delivery: Literal["steer", "follow_up"],
        text: str,
    ) -> None:
        rejected_id = f"q-{self.next_id()}"
        value = text.strip()
        if not value:
            await self.send_queue_state(
                rejected_id,
                delivery,
                "rejected",
                reason="invalid_text",
            )
            return
        if self.switch_task is not None and not self.switch_task.done():
            await self.send_queue_state(
                rejected_id,
                delivery,
                "rejected",
                reason="session_switching",
            )
            return
        session = self.session
        if session is None:
            await self.send_queue_state(
                rejected_id,
                delivery,
                "rejected",
                reason="session_closed",
            )
            return
        if self.run_task is None or self.run_task.done():
            await self.send_queue_state(
                rejected_id,
                delivery,
                "rejected",
                reason="not_running",
            )
            return
        try:
            queue_id = (
                session.steer(value)
                if delivery == "steer"
                else session.follow_up(value)
            )
        except SessionQueueError as exc:
            await self.send_queue_state(
                rejected_id,
                delivery,
                "rejected",
                reason=exc.kind,
            )
            return

        self.pending_user_messages[queue_id] = {
            "delivery": delivery,
            "text": value,
        }
        await self.send_queue_state(
            queue_id,
            delivery,
            "queued",
            text=value,
        )

    async def drop_pending_messages(self, reason: str) -> None:
        pending = list(self.pending_user_messages.items())
        self.pending_user_messages.clear()
        for queue_id, item in pending:
            await self.send_queue_state(
                queue_id,
                item["delivery"],
                "dropped",
                text=item["text"],
                reason=reason,
            )

    async def run(self) -> None:
        self.reload_settings()
        try:
            await self.connect_session()
        except (SessionError, McpConfigError, ConfigError, OSError) as exc:
            await self.send(
                "session/status",
                {"status": "error", "error": {"kind": "config", "message": str(exc)}},
            )
            await self.ws.close(code=1011)
            return

        try:
            await self.send(
                "session/snapshot",
                snapshot_payload(self.session, self.capabilities),
            )
            await self.send_sessions()
            await self.send_model_state()
            await self.send_usage_state()
            await self.send_memory_state()
            while True:
                command = await self.ws.receive_json()
                await self.handle(command)
        except WebSocketDisconnect:
            pass
        finally:
            await self.shutdown()

    def session_dir(self) -> Path:
        if self.args.session_dir:
            return Path(self.args.session_dir).expanduser()
        return self.workspace / ".gradus" / "sessions"

    @staticmethod
    def discard_empty(session: Session) -> None:
        """空会话不留文件：每次连接都会建一个，否则列表全是噪声。"""
        path = session.session_path
        if path is None or session.messages:
            return
        try:
            path.unlink()
        except OSError:
            pass

    async def connect_session(
        self, workspace: Path | None = None, resume: Path | None = None
    ) -> None:
        """关掉旧会话，连一个新的；`resume` 给出时从会话文件恢复。"""
        if self.session is not None:
            await self.shutdown()
            self.session = None
        if workspace is not None:
            self.workspace = workspace
        # 恢复会话时把工作区交给文件头决定，否则打开别的目录的会话会跑在当前目录。
        self.session = await Session.connect(
            self.settings,
            workspace=None if resume is not None else self.workspace,
            confirm=self.confirm.ask,
            session_dir=self.session_dir(),
            mcp_config=self.args.mcp,
            resume=resume,
        )
        self.workspace = self.session.workspace
        self.start_clock()
        self.team = (
            AgentTeam(
                self.session.tasks,
                self.session.spawn,
                lead_notify=self.session.notify,
                require_plan=True,
            )
            if self.session.tasks is not None
            else None
        )
        # 多 agent 工具在建会话时就注册了，那时团队还不存在，靠这个引用回填。
        self.session.attach_team(self.team)

    def start_clock(self) -> None:
        """给当前会话配一个时钟；切会话时先停旧的再起新的。"""
        if self.clock_task is not None and not self.clock_task.done():
            return
        self.clock_task = asyncio.create_task(self.clock())

    async def stop_clock(self) -> None:
        task = self.clock_task
        self.clock_task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def stop_team(self) -> None:
        """关闭全部子 agent；会话销毁前必须调用，否则它们会留在内存里。"""
        team = self.team
        self.team = None
        if self.session is not None:
            self.session.attach_team(None)
        if team is not None:
            await team.aclose()

    async def clock(self) -> None:
        """每秒看一次任务表，空闲时点火一轮。

        看表与跑必须分开：这里只做标记与 `create_task`，绝不 `await` 整个运行，
        否则一个长任务会让时钟停摆，后面到点的任务连「到点了」都记不下来。
        """
        while True:
            try:
                self.tick()
            except Exception:  # 任务表坏了不该让时钟退出
                pass
            await asyncio.sleep(1)

    def tick(self) -> None:
        """一次 tick：标记到点任务，最多点火一条。

        派活不在这里——子 agent 由模型显式 `spawn_agent` 启动。
        """
        job = self._next_job()
        if job is not None:
            self.run_task = asyncio.create_task(self.run_scheduled(job))

    def _next_job(self) -> ScheduledJob | None:
        """这一秒该跑哪条：先标记，再要求会话空闲且没有在跑的一轮。"""
        session = self.session
        if session is None:
            return None

        session.take_due()
        if self.run_task is not None and not self.run_task.done():
            return None
        if session.state != "idle":
            return None

        pending = session.pending_jobs()
        return pending[0] if pending else None

    async def run_scheduled(self, job: ScheduledJob) -> None:
        """闹钟替用户按下回车：把定时任务的提示词跑成一轮。"""
        session = self.session
        if session is None:
            return

        await self.send(
            "session/message",
            {
                "id": f"u-{self.next_id()}",
                "role": "user",
                "text": f"[Scheduled] {job.prompt}",
            },
        )
        await self.send("session/status", {"status": "running"})

        try:
            events = session.prompt_scheduled(job)
        except Exception as exc:
            await self._finish_turn({"kind": "internal", "message": str(exc)})
            return

        await self._finish_turn(await self._pump(events))

    async def _pump(self, events: AsyncIterator[AgentEvent]) -> dict[str, Any] | None:
        """把一轮事件流转给前端，返回需要上报的错误（没有则 `None`）。"""
        error: dict[str, Any] | None = None
        try:
            async for event in events:
                if isinstance(event, UserMessageInjected):
                    pending = self.pending_user_messages.pop(event.id, None)
                    text = (
                        pending["text"]
                        if pending is not None
                        else event.message.content
                    )
                    await self.send_queue_state(
                        event.id,
                        event.delivery,
                        "consumed",
                        text=text,
                    )
                    await self.send(
                        "session/message",
                        {
                            "id": event.id,
                            "role": "user",
                            "text": text,
                        },
                    )
                    continue
                payload = encode_event(event)
                if payload is None:
                    continue
                if payload["type"] == "agent/error" and payload["kind"] != "aborted":
                    error = {"kind": payload["kind"], "message": payload["message"]}
                await self.send("agent/event", payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 未预期的异常也要让前端看到，而不是静默断开
            error = {"kind": "internal", "message": str(exc)}
        finally:
            # 中止时可能还有工具在等确认；不清理会让前端一直显示审批面板。
            self.confirm.reject_all()
        return error

    async def _finish_turn(self, error: dict[str, Any] | None) -> None:
        reason = (
            "cancelled"
            if error is not None and error.get("kind") == "aborted"
            else "run_failed"
            if error is not None
            else "run_finished"
        )
        await self.drop_pending_messages(reason)
        if error is None:
            await self.send("session/status", {"status": "idle"})
        else:
            await self.send("session/status", {"status": "error", "error": error})
        # 标题取首条提问，跑完刷新一次，侧栏才能看到新标题。
        await self.send_sessions()
        # 用量账本每轮追加一条，跑完把累计推给状态栏。
        await self.send_usage_state()

    def list_sessions(self) -> list[dict[str, Any]]:
        """扫会话目录，只读头部和第一条用户消息，按修改时间倒序。"""
        directory = self.session_dir()
        if not directory.is_dir():
            return []

        paths = sorted(
            directory.glob("*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True
        )
        active = self.session.session_path if self.session is not None else None
        sessions: list[dict[str, Any]] = []
        for path in paths[:50]:
            meta = self._session_meta(path)
            if meta is None or meta[2] == 0:
                # 一条消息都没有：不展示，顺手清掉（正在用的那个除外，
                # 删了之后追加写入会重建文件而丢掉头部）。
                if path != active:
                    self._discard_file(path)
                continue
            title, workspace, _messages = meta
            if not title:
                # 只有助手消息、没有用户提问：早期落盘 bug 的产物，不展示，但保留文件。
                continue
            sessions.append(
                {
                    "id": path.stem,
                    "title": title,
                    "updated": int(path.stat().st_mtime * 1000),
                    "workspace": workspace or str(self.workspace),
                }
            )
        return sessions

    @staticmethod
    def _discard_file(path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass

    @staticmethod
    def _session_meta(path: Path) -> tuple[str, str, int] | None:
        """返回 `(标题, 工作区, 消息数)`；读不了时返回 None。

        标题优先取头里的 `title`（用户改过名），否则取第一条用户提问。
        """
        title = ""
        workspace = ""
        messages = 0
        try:
            with path.open(encoding="utf-8") as handle:
                for index, line in enumerate(handle):
                    if index > 400 or (title and workspace and messages):
                        break
                    try:
                        payload = json.loads(line)
                    except json.JSONDecodeError:
                        break
                    kind = payload.get("type")
                    if kind == "session":
                        workspace = str(payload.get("workspace") or "")
                        title = str(payload.get("title") or "").strip()[:60]
                        continue
                    if kind != "message":
                        continue
                    messages += 1
                    message = payload.get("message")
                    if title or not isinstance(message, dict) or message.get("role") != "user":
                        continue
                    content = message.get("content")
                    if isinstance(content, str) and content.strip():
                        title = content.strip().splitlines()[0][:60]
        except OSError:
            return None
        return title, workspace, messages

    def rename_session(self, session_id: str, title: str) -> None:
        """改会话头里的 `title`；空标题表示恢复成「取首条提问」。"""
        path = self.session_dir() / f"{session_id}.jsonl"
        if not path.is_file():
            raise SessionError(f"会话不存在：{session_id}")

        lines = path.read_text(encoding="utf-8").splitlines()
        header = json.loads(lines[0]) if lines else None
        if not isinstance(header, dict) or header.get("type") != "session":
            raise SessionError(f"会话文件缺少头部：{session_id}")

        cleaned = title.strip()
        if cleaned:
            header["title"] = cleaned[:60]
        else:
            header.pop("title", None)
        lines[0] = json.dumps(header, ensure_ascii=False)

        # 先写临时文件再替换：中途失败不会留下半个头部。
        temp = path.with_name(path.name + ".tmp")
        temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(temp, path)

    async def delete_session(self, session_id: str) -> None:
        """删会话文件；删的是当前会话时先换到一个新会话再删。"""
        path = self.session_dir() / f"{session_id}.jsonl"
        if not path.is_file():
            raise SessionError(f"会话不存在：{session_id}")
        if self.session is not None and self.session.session_path == path.resolve():
            await self.switch(None, None)
        try:
            path.unlink()
        except FileNotFoundError:
            # 切走时旧会话已经被当空会话清掉了，等于删成功。
            pass
        except OSError as exc:
            raise SessionError(f"删除失败：{exc}") from exc

    @staticmethod
    def browse_roots() -> list[dict[str, str]]:
        """可选工作区的起点：Windows 是各盘符，其它系统是主目录与 `/`。"""
        if os.name == "nt":
            return [
                {"name": f"{letter}:\\", "path": f"{letter}:\\"}
                for letter in string.ascii_uppercase
                if Path(f"{letter}:\\").exists()
            ]
        return [
            {"name": "主目录", "path": str(Path.home())},
            {"name": "/", "path": "/"},
        ]

    def browse(self, raw: str) -> dict[str, Any]:
        """列出 `raw` 下的子目录；空路径返回起点。不受当前工作区限制。"""
        text = raw.strip()
        if not text:
            return {"path": "", "parent": None, "dirs": self.browse_roots()}

        current = Path(text).expanduser().resolve()
        if not current.is_dir():
            raise SessionError(f"不是目录：{text}")

        dirs: list[dict[str, str]] = []
        for child in sorted(current.iterdir(), key=lambda item: item.name.lower()):
            if child.name.startswith("."):
                continue
            try:
                if not child.is_dir():
                    continue
            except OSError:
                continue
            dirs.append({"name": child.name, "path": str(child)})
            if len(dirs) >= 500:
                break

        parent = current.parent
        return {
            "path": str(current),
            "parent": None if parent == current else str(parent),
            "dirs": dirs,
        }

    async def send_sessions(self) -> None:
        path = self.session.session_path if self.session is not None else None
        await self.send(
            "session/list",
            {
                "sessions": self.list_sessions(),
                "activeId": path.stem if path is not None else None,
            },
        )

    def config_path(self) -> Path:
        return Path(self.args.config).expanduser() if self.args.config else default_config_path()

    def model_state(self) -> dict[str, Any]:
        """可选模型 + 当前选中项；`models` 为空时只剩当前模型一条。"""
        if self.session is None:
            return {"activeId": None, "models": [], "active": None}

        settings = self.settings
        spec = settings.spec
        models: list[dict[str, Any]] = []
        active_id = ""
        for index, choice in enumerate(settings.models):
            item = {
                "id": f"m{index}",
                "name": choice.name,
                "provider": choice.spec.provider,
                "model": choice.spec.model,
            }
            models.append(item)
            if choice.spec == spec:
                active_id = item["id"]

        summary = model_summary(settings)
        if not active_id:
            # 当前模型不在候选表里（来自环境变量）：补一条占位，界面才有东西可显示。
            models.insert(0, {"id": "current", **summary})
            active_id = "current"

        return {"activeId": active_id, "models": models, "active": summary}

    def settings_state(self) -> dict[str, Any]:
        """设置页的输入：候选表（不含 key）、可选服务商与配置文件路径。"""
        settings = self.settings
        models = [
            {
                "id": f"m{index}",
                "name": choice.name,
                "provider": choice.spec.provider,
                "model": choice.spec.model,
                "baseUrl": choice.spec.base_url,
                "hasKey": bool(choice.api_key),
                # 只回**显式**写过的窗口/输出：`spec` 里那个是推导后的实际值，
                # 拿它回填会让「没配」在界面上看起来像「配了 128000」。
                "contextWindow": choice.context_window,
                "maxOutputTokens": choice.max_output_tokens,
                "windowLimit": choice.spec.window_limit,
                "outputLimit": choice.spec.output_limit,
                # 推导后的实际口径：界面显示「现在按多大管」用这两个。
                "effectiveWindow": choice.spec.context_window,
                "effectiveOutput": choice.spec.max_output_tokens,
            }
            for index, choice in enumerate(settings.models)
        ]
        return {
            "path": str(self.config_path()),
            "services": [
                {"name": name, "provider": provider, "baseUrl": url}
                for name, (provider, url) in sorted(SERVICES.items())
            ],
            "models": models,
            "current": model_summary(settings),
            "keepPreset": settings.keep_preset,
            "presets": preset_catalog(),
        }

    async def send_usage_state(self) -> None:
        await self.send("usage/state", usage_totals_payload(self.session.usage_totals))

    async def send_model_state(self) -> None:
        await self.send("model/state", self.model_state())

    async def handle_model_select(self, model_id: str) -> None:
        session = self.session
        if session is None or not model_id:
            return

        settings = self.settings
        if model_id != "current":
            try:
                choice = settings.models[int(model_id.removeprefix("m"))]
            except (ValueError, IndexError):
                await self.send(
                    "session/status",
                    {
                        "status": "error",
                        "error": {"kind": "config", "message": f"未知模型：{model_id}"},
                    },
                )
                return
            target = with_choice(settings, choice)
        else:
            return  # 已经在当前模型上

        if self.run_task is not None and not self.run_task.done():
            await self.send(
                "session/status",
                {
                    "status": "error",
                    "error": {"kind": "config", "message": "正在生成，先停止再切换模型"},
                },
            )
            return

        try:
            await session.switch_model(target)
        except (SessionError, RuntimeError, ConfigError, OSError) as exc:
            await self.send(
                "session/status",
                {"status": "error", "error": {"kind": "config", "message": str(exc)}},
            )
            return

        self.settings = target
        try:
            # 记到配置文件，下次启动（或新连接）仍停在这个候选上。
            await asyncio.to_thread(save_active, self.args.config, choice.name)
        except (ConfigError, OSError):
            pass  # 记不住不影响这次切换
        await self.send_model_state()
        await self.send("session/status", {"status": "idle"})

    async def handle_settings_get(self) -> None:
        await self.send("settings/state", self.settings_state())

    async def handle_settings_save(self, entries: Any) -> None:
        """保存候选表：写回配置文件，重读后广播新的候选与配置路径。"""
        if not isinstance(entries, list):
            await self.send("settings/error", {"message": "models 必须是数组"})
            return
        if self.run_task is not None and not self.run_task.done():
            await self.send("settings/error", {"message": "正在生成，先停止再修改配置"})
            return

        try:
            await asyncio.to_thread(save_models, self.args.config, entries)
            fresh = load(overrides={}, config=self.args.config)
        except (ConfigError, OSError) as exc:
            await self.send("settings/error", {"message": str(exc)})
            return

        # 保存候选表不该把当前选中的模型顶掉：仍按本连接记着的名字切回去，
        # 该候选被删掉时 `with_active` 会保持顶层配置的模型。
        self.settings = with_active(replace(fresh, active=self.settings.active))
        await self.send("settings/state", self.settings_state())
        await self.send_model_state()

    async def handle_settings_preset(self, preset: str) -> None:
        """切换保留量预设：写回配置文件顶层，重读后广播新预算。

        预设是「下一次压缩用多少保留量」，改动不影响正在跑的这一轮，所以不需要
        像 `settings/save` 那样拒绝运行中的会话。
        """
        try:
            await asyncio.to_thread(save_keep_preset, self.args.config, preset)
            fresh = load(overrides={}, config=self.args.config)
        except (ConfigError, OSError) as exc:
            await self.send("settings/error", {"message": str(exc)})
            return

        self.settings = with_active(replace(fresh, active=self.settings.active))
        # 会话已经建好时，预算跟着改：换预设要让下一次压缩就用新值。
        session = self.session
        if session is not None:
            try:
                await session.apply_settings(self.settings)
            except (SessionError, RuntimeError, ConfigError, OSError):
                pass
        await self.send("settings/state", self.settings_state())
        await self.send_model_state()

    async def switch(self, workspace: Path | None, session_id: str | None) -> None:
        # 切换前先把在跑的这一轮收干净，免得事件落到新会话上。
        if self.run_task is not None and not self.run_task.done():
            if self.session is not None:
                await self.session.abort()
            try:
                await asyncio.wait_for(self.run_task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                self.run_task.cancel()
        self.run_task = None

        try:
            if session_id:
                path = self.session_dir() / f"{session_id}.jsonl"
                if not path.is_file():
                    raise SessionError(f"会话不存在：{session_id}")
                await self.connect_session(resume=path)
            else:
                if workspace is not None and not workspace.is_dir():
                    raise SessionError(f"工作区不存在：{workspace}")
                await self.connect_session(workspace=workspace)
        except (SessionError, McpConfigError, ConfigError, OSError) as exc:
            await self.send(
                "session/status",
                {"status": "error", "error": {"kind": "config", "message": str(exc)}},
            )
            return

        await self.send(
            "session/snapshot",
            snapshot_payload(self.session, self.capabilities),
        )
        await self.send_sessions()
        await self.send_model_state()
        await self.send("session/status", {"status": "idle"})

    def resolve_path(self, relative: str) -> Path:
        """把相对路径解析到工作区内；越界一律拒绝。"""
        root = (self.session.workspace if self.session is not None else self.workspace).resolve()
        target = (root / relative).resolve()
        if target != root and root not in target.parents:
            raise SessionError(f"路径越界：{relative}")
        return target

    def list_entries(self, relative: str) -> list[dict[str, Any]]:
        root = (self.session.workspace if self.session is not None else self.workspace).resolve()
        target = self.resolve_path(relative)
        if not target.is_dir():
            raise SessionError(f"不是目录：{relative}")

        entries: list[dict[str, Any]] = []
        for child in sorted(target.iterdir(), key=lambda item: (item.is_file(), item.name.lower())):
            if child.name in self.SKIP_DIRS or child.name.startswith("."):
                continue
            entries.append(
                {
                    "name": child.name,
                    "path": child.relative_to(root).as_posix(),
                    "dir": child.is_dir(),
                }
            )
            if len(entries) >= 500:
                break
        return entries

    def read_entry(self, relative: str) -> dict[str, Any]:
        target = self.resolve_path(relative)
        if not target.is_file():
            raise SessionError(f"不是文件：{relative}")

        size = target.stat().st_size
        data = target.read_bytes()[: self.MAX_FILE_BYTES]
        binary = b"\x00" in data
        return {
            "path": relative,
            "content": "" if binary else data.decode("utf-8", errors="replace"),
            "binary": binary,
            "truncated": size > self.MAX_FILE_BYTES,
        }

    async def handle(self, command: Any) -> None:
        if not isinstance(command, dict):
            return
        kind = command.get("type")

        if kind == "session/prompt":
            text = str(command.get("text") or "")
            if not text.strip():
                return
            if self.switch_task is not None and not self.switch_task.done():
                return  # 正在切换会话，输入先丢弃
            if self.run_task is not None and not self.run_task.done():
                return  # 一次只跑一轮；并发输入由前端禁用发送
            self.run_task = asyncio.create_task(self.run_prompt(text))
        elif kind == "session/steer":
            await self.queue_user_message(
                "steer",
                str(command.get("text") or ""),
            )
        elif kind == "session/follow_up":
            await self.queue_user_message(
                "follow_up",
                str(command.get("text") or ""),
            )
        elif kind == "session/cancel":
            if self.session is not None:
                await self.session.abort()
        elif kind == "session/create":
            workspace = str(command.get("workspace") or "").strip()
            self.start_switch(Path(workspace).expanduser() if workspace else None, None)
        elif kind == "session/open":
            self.start_switch(None, str(command.get("id") or ""))
        elif kind == "session/rename":
            await self.handle_rename(
                str(command.get("id") or ""), str(command.get("title") or "")
            )
        elif kind == "session/delete":
            await self.handle_delete(str(command.get("id") or ""))
        elif kind == "model/select":
            await self.handle_model_select(str(command.get("id") or ""))
        elif kind == "approval/mode":
            if self.session is not None:
                try:
                    self.session.set_approval_mode(
                        str(command.get("mode") or "")
                    )
                except ValueError as exc:
                    await self.send("approval/error", {"message": str(exc)})
                else:
                    await self.send(
                        "approval/state",
                        {"mode": self.session.approval_mode},
                    )
        elif kind == "settings/get":
            await self.handle_settings_get()
        elif kind == "settings/save":
            await self.handle_settings_save(command.get("models"))
        elif kind == "settings/preset":
            await self.handle_settings_preset(str(command.get("preset") or ""))
        elif kind == "memory/list":
            await self.send_memory_state()
        elif kind == "memory/create":
            await self.start_memory_command(self.handle_memory_create(command))
        elif kind == "memory/search":
            await self.handle_memory_search(command)
        elif kind == "memory/read":
            await self.handle_memory_read(str(command.get("name") or ""))
        elif kind == "memory/archive":
            await self.start_memory_command(
                self.handle_memory_archive(str(command.get("name") or ""))
            )
        elif kind == "memory/restore":
            await self.start_memory_command(
                self.handle_memory_restore(str(command.get("name") or ""))
            )
        elif kind == "memory/conflict-resolve":
            await self.start_memory_command(
                self.handle_memory_conflict_resolve(command)
            )
        elif kind == "memory/rebuild-retry":
            await self.start_memory_command(
                self.handle_memory_rebuild_retry(command)
            )
        elif kind == "memory/verify":
            await self.handle_memory_verify(str(command.get("name") or ""))
        elif kind == "memory/priority":
            await self.start_memory_command(
                self.handle_memory_priority(
                    str(command.get("name") or ""),
                    str(command.get("priority") or "normal"),
                )
            )
        elif kind == "fs/list":
            await self.handle_list(str(command.get("path") or ""))
        elif kind == "fs/read":
            await self.handle_read(str(command.get("path") or ""))
        elif kind == "workspace/browse":
            await self.handle_browse(str(command.get("path") or ""))
        elif kind == "workspace/pick":
            await self.handle_pick(str(command.get("path") or ""))
        elif kind == "interaction/answer":
            self.confirm.resolve(str(command.get("id") or ""), bool(command.get("ok")))

    async def start_memory_command(
        self,
        operation: Coroutine[Any, Any, None],
    ) -> None:
        """Run confirmation-bearing memory commands outside the receive loop."""
        if self.memory_task is not None and not self.memory_task.done():
            operation.close()
            await self.send(
                "memory/error",
                {"message": "another memory operation is already in progress"},
            )
            return
        self.memory_task = asyncio.create_task(operation)

    def start_switch(self, workspace: Path | None, session_id: str | None) -> None:
        if self.switch_task is not None and not self.switch_task.done():
            return
        self.switch_task = asyncio.create_task(self.switch(workspace, session_id))

    def memory_services(self) -> MemoryServices | None:
        if not self.settings.memory_enabled:
            return None
        return build_memory_services(
            self.workspace,
            bootstrap_tokens=self.settings.memory_bootstrap_tokens,
        )

    def memory_payload(self) -> dict[str, Any]:
        services = self.memory_services()
        if services is None:
            return {"enabled": False, "facts": [], "quality": [], "warnings": []}
        now = datetime.now(timezone.utc)
        return {
            "enabled": True,
            "facts": [
                _memory_fact_payload(
                    record,
                    services.runtime.sources(record.id),
                )
                for record in services.runtime.visible_records(now=now)
            ],
            "archivedFacts": [
                _memory_fact_payload(
                    record,
                    services.runtime.sources(record.id),
                )
                for record in services.runtime.archived_records()
            ],
            "conflicts": [
                {
                    "id": conflict.conflict_id,
                    "noteIds": list(conflict.note_ids),
                    "reason": conflict.reason,
                    "details": conflict.details,
                    "createdAt": conflict.created_at.isoformat(),
                    "history": [
                        {
                            "status": event["status"],
                            "actor": event["actor"],
                            "resolution": event["resolution"],
                            "createdAt": event["created_at"].isoformat(),
                        }
                        for event in services.runtime.conflict_events(
                            conflict.conflict_id
                        )
                    ],
                }
                for conflict in services.runtime.conflicts(
                    status=MemoryConflictStatus.OPEN
                )
            ],
            "quality": [],
            "warnings": [],
            "dreaming": (
                {"enabled": False}
                if self.session is None
                else self.session.dreaming_status
            ),
            "maintenance": (
                {"enabled": False}
                if self.session is None
                else self.session.maintenance_status
            ),
        }

    async def send_memory_state(self) -> None:
        try:
            payload = await asyncio.to_thread(self.memory_payload)
        except (OSError, UnicodeError, ValueError) as exc:
            payload = {"enabled": True, "facts": [], "warnings": [str(exc)]}
        await self.send("memory/state", payload)

    async def handle_memory_search(self, command: dict[str, Any]) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        query = str(command.get("query") or "").strip()
        try:
            result = await asyncio.to_thread(
                services.runtime.search,
                SearchRequest(
                    query=query,
                    domain=SearchDomain.MEMORY,
                    limit=int(command.get("limit") or self.settings.memory_search_limit),
                    excerpt_chars=self.settings.memory_excerpt_chars,
                ),
            )
        except (ValueError, TypeError) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        hits = []
        for hit in result.hits:
            record = services.runtime.get(hit.note_id or "")
            if record is None:
                continue
            hits.append(
                {
                    **_memory_fact_payload(
                        record,
                        services.runtime.sources(record.id),
                    ),
                    "score": hit.score,
                    "snippet": hit.excerpt,
                    "freshness": record.state.value,
                    "lineStart": hit.line_start,
                    "lineEnd": hit.line_end,
                }
            )
        await self.send(
            "memory/search",
            {
                "query": query,
                "text": f"{len(hits)} memory result(s)",
                "hits": hits,
                "omitted": 0,
                "unreadable": [],
            },
        )

    async def handle_memory_create(self, command: dict[str, Any]) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        try:
            name = str(command.get("name") or "").strip()
            content = str(command.get("body") or command.get("content") or "")
            path = str(command.get("path") or "").strip()
            priority = _memory_priority(command.get("priority"))
            if not name:
                raise ValueError("name is required")
            if not content:
                raise ValueError("body is required")
            if not path:
                path = f"notes/{_memory_slug(name)}.md"
        except ValueError as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        approved = await self.confirm.ask(
            f"Save memory note {name!r} at {path}?"
        )
        if not approved:
            await self.send("memory/error", {"message": "memory create was not approved"})
            return
        try:
            saved = await asyncio.to_thread(
                services.runtime.create_memory,
                path,
                content,
                representation=representation_for_path(path),
                note_id=name,
                priority_hint=priority,
            )
        except (InvalidRecordError, OSError, UnicodeError) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        await self.send(
            "memory/created",
            {"name": saved.id, "id": saved.id, "revision": saved.revision},
        )
        await self.send_memory_state()

    async def handle_memory_read(self, name: str) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        record = services.runtime.get(name)
        if record is None:
            await self.send("memory/error", {"message": f"memory {name!r} was not found"})
            return
        try:
            body = services.runtime.read_memory_content(name)
        except (RecordNotFound, OSError, UnicodeError) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        await self.send(
            "memory/fact",
            {
                **_memory_fact_payload(
                    record,
                    services.runtime.sources(record.id),
                ),
                "body": body,
                "text": body,
            },
        )

    async def handle_memory_archive(self, name: str) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        record = services.runtime.get(name)
        if record is None:
            await self.send("memory/error", {"message": f"memory {name!r} was not found"})
            return
        approved = await self.confirm.ask(
            f"Archive memory note {record.id!r} at {record.path}?"
        )
        if not approved:
            await self.send("memory/error", {"message": "memory archive was not approved"})
            return
        try:
            evidence = await asyncio.to_thread(
                services.runtime.append_evidence,
                f"web-memory-archive-{record.id}",
                (
                    f"Actor web requested archive of {record.id} at "
                    f"{record.path}; reason=web=archive"
                ),
                kind="memory_lifecycle",
            )
            await asyncio.to_thread(
                services.runtime.transition,
                record.id,
                MemoryState.ARCHIVED,
                expected_revision=record.revision,
                expected_generation=services.runtime.status().generation,
                actor="web",
                reason="web=archive",
                evidence_refs=(evidence,),
            )
        except (
            GenerationConflict,
            InvalidRecordError,
            RecordNotFound,
            RevisionConflict,
            OSError,
            UnicodeError,
        ) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        await self.send(
            "memory/archived",
            {"name": record.id, "id": record.id, "path": record.path},
        )
        await self.send_memory_state()

    async def handle_memory_restore(self, name: str) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        record = services.runtime.get(name)
        if record is None:
            await self.send(
                "memory/error",
                {"message": f"memory {name!r} was not found"},
            )
            return
        if record.state is not MemoryState.ARCHIVED:
            await self.send(
                "memory/error",
                {"message": f"memory {name!r} is not archived"},
            )
            return
        approved = await self.confirm.ask(
            f"Restore archived memory note {record.id!r} at {record.path}?"
        )
        if not approved:
            await self.send(
                "memory/error",
                {"message": "memory restore was not approved"},
            )
            return
        try:
            evidence = await asyncio.to_thread(
                services.runtime.append_evidence,
                f"web-memory-restore-{record.id}",
                (
                    f"Actor web requested restore of {record.id} at "
                    f"{record.path}; reason=web=restore"
                ),
                kind="memory_lifecycle",
            )
            restored = await asyncio.to_thread(
                services.runtime.transition,
                record.id,
                MemoryState.ACTIVE,
                expected_revision=record.revision,
                actor="web",
                reason="web=restore",
                evidence_refs=(evidence,),
            )
        except (
            GenerationConflict,
            InvalidRecordError,
            RecordNotFound,
            RevisionConflict,
            OSError,
            UnicodeError,
        ) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        await self.send(
            "memory/restored",
            {"name": restored.id, "id": restored.id, "path": restored.path},
        )
        await self.send_memory_state()

    async def handle_memory_conflict_resolve(
        self,
        command: dict[str, Any],
    ) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        conflict_id = str(command.get("id") or "").strip()
        resolution = str(command.get("resolution") or "").strip()
        supersede = str(command.get("supersede") or "").strip()
        successor = str(command.get("by") or "").strip()
        dismiss = bool(command.get("dismiss"))
        if not conflict_id or not resolution:
            await self.send(
                "memory/error",
                {"message": "conflict id and resolution are required"},
            )
            return
        conflict = next(
            (
                item
                for item in services.runtime.conflicts()
                if item.conflict_id == conflict_id
            ),
            None,
        )
        if conflict is None:
            await self.send(
                "memory/error",
                {"message": f"memory conflict {conflict_id!r} was not found"},
            )
            return
        if bool(supersede) != bool(successor):
            await self.send(
                "memory/error",
                {"message": "supersede and by must be provided together"},
            )
            return
        approved = await self.confirm.ask(
            f"Resolve memory conflict {conflict_id} as {resolution!r}?"
        )
        if not approved:
            await self.send(
                "memory/error",
                {"message": "memory conflict resolution was not approved"},
            )
            return
        try:
            if supersede:
                if {supersede, successor} - set(conflict.note_ids):
                    raise ValueError(
                        "supersede notes must belong to the conflict"
                    )
                current = services.runtime.get(supersede)
                if current is None:
                    raise RecordNotFound(
                        f"memory note {supersede!r} was not found"
                    )
                evidence = await asyncio.to_thread(
                    services.runtime.append_evidence,
                    f"web-conflict-resolve-{conflict_id}",
                    (
                        f"Actor web resolved conflict {conflict_id} by "
                        f"superseding {supersede} with {successor}; "
                        f"reason={resolution}"
                    ),
                    kind="memory_conflict",
                )
                resolved, _updated = await asyncio.to_thread(
                    services.runtime.resolve_conflict_with_supersede,
                    conflict_id,
                    superseded_note_id=supersede,
                    successor_note_id=successor,
                    expected_revision=current.revision,
                    expected_generation=services.runtime.status().generation,
                    resolution=resolution,
                    actor="web",
                    evidence_refs=(evidence,),
                )
            else:
                resolved = await asyncio.to_thread(
                    services.runtime.resolve_conflict,
                    conflict_id,
                    resolution=resolution,
                    status=(
                        MemoryConflictStatus.DISMISSED
                        if dismiss
                        else MemoryConflictStatus.RESOLVED
                    ),
                    actor="web",
                    details={
                        "supersede": None,
                        "by": None,
                    },
                )
        except (
            GenerationConflict,
            InvalidRecordError,
            RecordNotFound,
            RevisionConflict,
            OSError,
            UnicodeError,
            ValueError,
        ) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        await self.send(
            "memory/conflict-resolved",
            {
                "id": resolved.conflict_id,
                "status": resolved.status.value,
            },
        )
        await self.send_memory_state()

    async def handle_memory_rebuild_retry(
        self,
        command: dict[str, Any],
    ) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        derived_note_id = str(
            command.get("derivedNoteId") or ""
        ).strip() or None
        try:
            count = await asyncio.to_thread(
                services.runtime.retry_rebuilds,
                derived_note_id,
            )
        except (InvalidRecordError, OSError, UnicodeError) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        if self.session is not None:
            self.session.notify_maintenance()
        await self.send(
            "memory/rebuild-retry",
            {"requeued": count},
        )
        await self.send_memory_state()

    async def handle_memory_verify(self, name: str) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        record = services.runtime.get(name)
        if record is None:
            await self.send("memory/error", {"message": f"memory {name!r} was not found"})
            return
        try:
            verified = await asyncio.to_thread(
                services.runtime.verify,
                name,
                expected_revision=record.revision,
            )
        except (RecordNotFound, OSError, UnicodeError) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        await self.send(
            "memory/verified",
            {
                "name": verified.id,
                "id": verified.id,
                "revision": verified.revision,
                "lastVerifiedAt": (
                    None
                    if verified.last_verified_at is None
                    else verified.last_verified_at.isoformat()
                ),
            },
        )
        await self.send_memory_state()

    async def handle_memory_priority(
        self,
        name: str,
        priority_value: str,
    ) -> None:
        services = self.memory_services()
        if services is None:
            await self.send(
                "memory/error",
                {"message": "persistent memory is disabled for this workspace"},
            )
            return
        record = services.runtime.get(name)
        if record is None:
            await self.send("memory/error", {"message": f"memory {name!r} was not found"})
            return
        try:
            priority = _memory_priority(priority_value)
        except ValueError as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        approved = await self.confirm.ask(
            f"Set memory priority for {record.id!r} to "
            f"{priority.value if priority is not None else 'normal'}?"
        )
        if not approved:
            await self.send("memory/error", {"message": "memory priority was not approved"})
            return
        try:
            updated = await asyncio.to_thread(
                services.runtime.set_priority_hint,
                record.id,
                priority,
                expected_revision=record.revision,
            )
        except (InvalidRecordError, RecordNotFound, RevisionConflict) as exc:
            await self.send("memory/error", {"message": str(exc)})
            return
        await self.send(
            "memory/priority",
            {
                "name": updated.id,
                "priority": (
                    updated.priority_hint.value
                    if updated.priority_hint is not None
                    else "normal"
                ),
            },
        )
        await self.send_memory_state()

    async def handle_list(self, relative: str) -> None:
        try:
            entries = await asyncio.to_thread(self.list_entries, relative)
        except (SessionError, OSError) as exc:
            await self.send("fs/error", {"message": str(exc)})
            return
        await self.send("fs/entries", {"path": relative, "entries": entries})

    async def handle_read(self, relative: str) -> None:
        try:
            payload = await asyncio.to_thread(self.read_entry, relative)
        except (SessionError, OSError) as exc:
            await self.send("fs/error", {"message": str(exc)})
            return
        await self.send("fs/file", payload)

    async def handle_rename(self, session_id: str, title: str) -> None:
        try:
            if not session_id:
                raise SessionError("缺少会话 id")
            await asyncio.to_thread(self.rename_session, session_id, title)
        except (SessionError, OSError, json.JSONDecodeError) as exc:
            await self.send(
                "session/status",
                {"status": "error", "error": {"kind": "config", "message": str(exc)}},
            )
            return
        await self.send_sessions()

    async def handle_delete(self, session_id: str) -> None:
        try:
            if not session_id:
                raise SessionError("缺少会话 id")
            await self.delete_session(session_id)
        except (SessionError, OSError, json.JSONDecodeError) as exc:
            await self.send(
                "session/status",
                {"status": "error", "error": {"kind": "config", "message": str(exc)}},
            )
            return
        await self.send_sessions()

    async def handle_browse(self, path: str) -> None:
        try:
            payload = await asyncio.to_thread(self.browse, path)
        except (SessionError, OSError) as exc:
            await self.send("workspace/error", {"message": str(exc)})
            return
        await self.send("workspace/dirs", payload)

    async def handle_pick(self, path: str) -> None:
        """原生「选择文件夹」；结果仍走 `workspace/dirs`，前端当成一次普通跳转。"""
        if not NATIVE_PICKER:
            await self.send(
                "workspace/error", {"message": "当前环境没有可用的系统目录对话框"}
            )
            return
        try:
            chosen = await asyncio.to_thread(pick_directory, path)
        except Exception as exc:  # Tk 起不来的方式很多，报给前端而不是静默失败
            await self.send("workspace/error", {"message": f"打开目录选择器失败：{exc}"})
            return
        if chosen is None:
            return  # 用户取消：不发帧，对话框保持原样
        await self.handle_browse(chosen)

    async def run_prompt(self, text: str) -> None:
        session = self.session
        if session is None:
            return

        await self.send(
            "session/message",
            {"id": f"u-{self.next_id()}", "role": "user", "text": text},
        )
        await self.send("session/status", {"status": "running"})

        error: dict[str, Any] | None = None
        try:
            events = session.prompt(text)
        except Exception as exc:  # 未预期的异常也要让前端看到，而不是静默断开
            error = {"kind": "internal", "message": str(exc)}
        else:
            error = await self._pump(events)

        await self._finish_turn(error)

    async def shutdown(self) -> None:
        # 先停时钟与调度：否则关会话的同时它们还在点火下一条。
        self.pending_user_messages.clear()
        await self.stop_clock()
        await self.stop_team()

        memory_task = self.memory_task
        self.memory_task = None
        if memory_task is not None:
            if not memory_task.done():
                memory_task.cancel()
            try:
                await memory_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        session = self.session
        if session is None:
            return

        try:
            await session.abort()
        except Exception:
            pass
        self.confirm.reject_all()

        if self.run_task is not None:
            try:
                await asyncio.wait_for(self.run_task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                self.run_task.cancel()

        if (
            self.switch_task is not None
            and not self.switch_task.done()
            and self.switch_task is not asyncio.current_task()
        ):
            self.switch_task.cancel()

        try:
            await session.aclose()
        except Exception:
            pass

        self.discard_empty(session)


def _memory_fact_payload(
    record: MemoryRecord,
    sources: tuple[MemorySource, ...] = (),
) -> dict[str, Any]:
    title = Path(record.path).stem.replace("-", " ").replace("_", " ").title()
    return {
        "id": record.id,
        "name": record.id,
        "title": title,
        "description": record.path,
        "representation": record.representation.value,
        "bucket": record.bucket.value,
        "priorityHint": (
            None if record.priority_hint is None else record.priority_hint.value
        ),
        "type": "project",
        "scope": record.scope.value,
        "activation": "relevant",
        "subjectKey": None,
        "revision": record.revision,
        "freshness": record.state.value,
        "validUntil": (
            None if record.valid_until is None else record.valid_until.isoformat()
        ),
        "lastVerifiedAt": (
            None
            if record.last_verified_at is None
            else record.last_verified_at.isoformat()
        ),
        "importance": 2,
        "confidence": 1.0,
        "evidence": [ref.source_id for ref in record.evidence_refs],
        "keywords": [],
        "updatedAt": record.updated_at.isoformat(),
        "sources": [
            {
                "kind": source.kind.value,
                "locator": source.locator,
                "fingerprint": source.fingerprint,
                "status": source.status.value,
                "checkedAt": (
                    None
                    if source.checked_at is None
                    else source.checked_at.isoformat()
                ),
                "intervalSeconds": source.check_interval_seconds,
            }
            for source in sources
        ],
    }


def _memory_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", value.casefold()).strip("._-")
    return slug or "memory"


def _memory_priority(value: object) -> MemoryPriority | None:
    if value is None or value == "" or value == "normal":
        return None
    if value == "pinned":
        return MemoryPriority.PINNED
    if value == "user_explicit":
        return MemoryPriority.USER_EXPLICIT
    raise ValueError("priority must be normal, pinned, or user_explicit")


def build_app(settings: Any, args: argparse.Namespace, token: str) -> Starlette:
    async def ws_endpoint(websocket: WebSocket) -> None:
        if websocket.query_params.get("token") != token:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        await Connection(websocket, settings, args).run()

    def index(_request: Any) -> HTMLResponse:
        return HTMLResponse(NO_BUILD_PAGE, status_code=200)

    routes: list[Any] = [WebSocketRoute("/ws", ws_endpoint)]
    if DIST.is_dir():
        routes.append(Mount("/", app=StaticFiles(directory=str(DIST), html=True), name="web"))
    else:
        routes.append(Route("/", index))

    return Starlette(routes=routes)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    base = Path(args.workspace).expanduser() if args.workspace else Path.cwd()
    if args.workspace and not base.is_dir():
        print(f"workspace not found: {base}", file=sys.stderr)
        return 2

    load_env_file(base / ".env")
    try:
        settings = load(overrides={}, config=args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    token = args.token or secrets.token_urlsafe(16)
    app = build_app(settings, args, token)

    host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
    print(f"Gradus web · {settings.spec.model} · {base.resolve()}")
    print(f"open: http://{host}:{args.port}/?token={token}")
    if not DIST.is_dir():
        print("web/dist 不存在：先执行 npm run build，或用 npm run dev 走代理", file=sys.stderr)

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def cli() -> None:
    raise SystemExit(main())
