"""有状态 Agent：在 `run_loop` 之上保存历史与运行状态。

M6 先做最小门面：

- `prompt()` 追加一条用户消息并启动一次运行；
- `continue_()` 不追加消息，直接在现有历史上再跑一次；
- `abort()` 取消当前运行，已完成的轮次保留在历史里；
- `wait_for_idle()` 等待当前运行结束；
- `reset()` 清空历史；
- `aclose()` 取消运行并关闭自建的连接池。

`connect()` 是另一个构造入口：自己建 Provider 与 `httpx.AsyncClient`，让连接池跨轮复用，
寿命与本实例一致。

事件仍然来自 `run_loop`，本模块不改事件形状。运行放在内部 task 里，
事件经队列转发，因此 `abort()` 可以真正取消模型流或工具执行。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import suppress
from dataclasses import replace
from typing import Any, Literal

import httpx

from ..ai.base import ModelSpec, Provider
from ..ai.providers import create_provider
from ..ai.types import Message, UserMessage
from .base import LoopConfig
from .loop import run_loop
from .queues import (
    DEFAULT_MAX_PENDING_MESSAGES,
    PendingMessageQueue,
    QueueFullError,
    QueueMode,
)
from .types import AgentDone, AgentError, AgentEvent, TurnEnd

AgentState = Literal["idle", "running"]

_END = object()


class Agent:
    """保存历史的单次运行门面。

    `prompt()` / `continue_()` 会立即启动运行，并返回事件迭代器；
    即使调用方不消费事件，运行也会继续，完成后写入历史。
    运行中再次调用 `prompt()` / `continue_()` 会抛 `RuntimeError`。
    """

    def __init__(
        self,
        provider: Provider,
        config: LoopConfig,
        messages: list[Message] | None = None,
        *,
        steering_mode: QueueMode = "all",
        follow_up_mode: QueueMode = "all",
        max_pending_messages: int = DEFAULT_MAX_PENDING_MESSAGES,
    ) -> None:
        self._provider = provider
        self._config = config
        self._messages: list[Message] = list(messages or [])
        self._state: AgentState = "idle"
        self._task: asyncio.Task[None] | None = None
        self._events: asyncio.Queue[Any] | None = None
        self._ended = False
        self._steering_mode = steering_mode
        self._follow_up_mode = follow_up_mode
        self._max_pending_messages = max_pending_messages
        self._queue_counter = 0
        self._steering: PendingMessageQueue | None = None
        self._follow_up: PendingMessageQueue | None = None
        self._client: httpx.AsyncClient | None = None
        self._owns_client = False
        self._closed = False

    @classmethod
    async def connect(
        cls,
        spec: ModelSpec,
        config: LoopConfig,
        *,
        api_key: str = "",
        client: httpx.AsyncClient | None = None,
        headers: Mapping[str, str] | None = None,
        messages: list[Message] | None = None,
        steering_mode: QueueMode = "all",
        follow_up_mode: QueueMode = "all",
        max_pending_messages: int = DEFAULT_MAX_PENDING_MESSAGES,
    ) -> Agent:
        """建 Provider，并把连接池的寿命绑到本实例。

        `client=None` 时自建一个并拥有它，`aclose()` 负责关闭；传入 `client` 时只借用，
        `aclose()` 不关闭——同一个池子可以给多个 Agent / Provider 共用，由创建者统一关。
        传 `None` 且不调 `aclose()` 会泄漏，这条与 ai 层 `create_provider` 的约定一致。
        `headers` 是配置里的自定义请求头（网关要求的 org id / 会话 id 之类），转给 Provider。
        """
        owned = client is None
        if client is None:
            client = httpx.AsyncClient()

        try:
            provider = create_provider(spec, api_key, client=client, headers=headers)
        except BaseException:
            if owned:
                await client.aclose()
            raise

        agent = cls(
            provider,
            config,
            messages,
            steering_mode=steering_mode,
            follow_up_mode=follow_up_mode,
            max_pending_messages=max_pending_messages,
        )
        agent._client = client
        agent._owns_client = owned
        return agent

    @property
    def state(self) -> AgentState:
        return self._state

    @property
    def messages(self) -> tuple[Message, ...]:
        """当前历史的只读快照。"""
        return tuple(self._messages)

    def prompt(
        self,
        text: str,
        *,
        origin: Literal["user", "harness"] = "user",
    ) -> AsyncIterator[AgentEvent]:
        """带着一条新提问启动一次运行。

        提问不直接写进 `_messages`：它只进入本次运行的 transcript，并在终止事件的
        `new_messages` 里回来。取消时因此天然不会留下没人回答的提问。
        `origin="harness"` 用于运行时发起的一轮（例如定时任务），只影响来源标记。
        """
        self._ensure_idle()
        return self._start(prompt=UserMessage(text, origin=origin))

    def continue_(self, prompt: UserMessage | None = None) -> AsyncIterator[AgentEvent]:
        """不追加用户消息，直接在现有历史上再跑一次。

        `prompt` 供重试使用：上一轮如果一轮都没完成，提问还没进历史，
        重试时把它带回来即可；已经答过的重试传 `None`，避免重复。
        """
        self._ensure_idle()
        return self._start(prompt=prompt)

    def steer(self, text: str) -> str:
        """运行中插话；空闲时调用会抛 `RuntimeError`。"""
        return self._push(self._steering, text, "steer", "steer")

    def follow_up(
        self,
        text: str,
        *,
        origin: Literal["user", "harness"] = "user",
    ) -> str:
        """追加一个“做完当前任务后”的任务；空闲时抛 `RuntimeError`。

        `origin="harness"` 用于运行时排入的任务（例如定时触发），
        与 `notify` 的区别是它只在“这一轮本来要结束”时才被取走。
        """
        return self._push(
            self._follow_up,
            text,
            "follow_up",
            "follow_up",
            origin,
        )

    def notify(self, text: str) -> None:
        """注入一条非用户来源的消息（如后台任务完成通知）。

        与 `steer` 的唯一区别：空闲时静默丢弃，不抛异常——后台完成的时机不由
        调用方决定，没有可返回错误的调用栈。排队与 drain 点与 steering 完全一致，
        因此和插话一样属于单次运行，不会泄漏到下一次运行。
        """
        if self._state != "running" or self._steering is None:
            return
        try:
            self._steering.push(
                UserMessage(text, origin="harness"),
                id=self._next_queue_id("steer"),
                delivery="steer",
            )
        except QueueFullError:
            return

    def _push(
        self,
        queue: PendingMessageQueue | None,
        text: str,
        name: str,
        delivery: Literal["steer", "follow_up"],
        origin: Literal["user", "harness"] = "user",
    ) -> str:
        if self._state != "running" or queue is None:
            raise RuntimeError(f"cannot {name}: agent is not running")
        queue_id = self._next_queue_id(delivery)
        queue.push(
            UserMessage(text, origin=origin),
            id=queue_id,
            delivery=delivery,
        )
        return queue_id

    def _next_queue_id(self, delivery: Literal["steer", "follow_up"]) -> str:
        self._queue_counter += 1
        return f"{delivery}-{self._queue_counter:06d}"

    async def abort(self) -> None:
        """取消当前运行；已完成的轮次保留在历史里。"""
        task = self._task
        if task is None:
            return

        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await self._finish_if_needed()

    async def aclose(self) -> None:
        """取消当前运行，关闭自己创建的连接池；外部注入的 client 不关。

        幂等。关闭后 `prompt()` / `continue_()` / `reset()` 抛 `RuntimeError`。
        """
        if self._closed:
            return

        await self.abort()
        self._closed = True

        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None
            self._owns_client = False

    async def wait_for_idle(self) -> None:
        """等待当前运行结束，不取消它。"""
        task = self._task
        if task is None:
            return

        with suppress(asyncio.CancelledError):
            await task
        await self._finish_if_needed()

    def reset(self) -> None:
        """清空历史；运行中不允许重置。"""
        self._ensure_idle()
        self._messages.clear()

    def _ensure_idle(self) -> None:
        if self._closed:
            raise RuntimeError("agent is closed")
        if self._state != "idle":
            raise RuntimeError("agent is already running")

    def _start(self, prompt: UserMessage | None = None) -> AsyncIterator[AgentEvent]:
        self._state = "running"
        self._ended = False
        queue: asyncio.Queue[Any] = asyncio.Queue()
        self._events = queue
        self._steering = PendingMessageQueue(
            self._steering_mode,
            max_size=self._max_pending_messages,
        )
        self._follow_up = PendingMessageQueue(
            self._follow_up_mode,
            max_size=self._max_pending_messages,
        )

        config = replace(
            self._config,
            get_steering_messages=self._steering.drain,
            get_follow_up_messages=self._follow_up.drain,
        )
        self._task = asyncio.create_task(self._pump(queue, config, prompt))
        return self._consume(queue, self._task)

    async def _pump(
        self,
        queue: asyncio.Queue[Any],
        config: LoopConfig,
        prompt: UserMessage | None,
    ) -> None:
        """驱动 `run_loop`，转发事件，并把最终消息写入历史。"""

        turn_messages: list[Message] = []
        try:
            async for event in run_loop(
                self._provider,
                list(self._messages),
                config,
                prompt=prompt,
            ):
                await queue.put(event)

                if isinstance(event, TurnEnd):
                    turn_messages.append(event.assistant)
                    turn_messages.extend(event.tool_results)
                elif isinstance(event, (AgentDone, AgentError)):
                    self._messages.extend(event.new_messages)
                    turn_messages.clear()
        except asyncio.CancelledError:
            if turn_messages:
                # 取消时保留已经完成的轮次；提问由调用方补回最前面。
                self._messages.extend(
                    turn_messages if prompt is None else [prompt, *turn_messages]
                )
            raise
        finally:
            self._ended = True
            self._state = "idle"
            self._task = None
            self._steering = None
            self._follow_up = None
            await queue.put(_END)

    async def _consume(
        self, queue: asyncio.Queue[Any], task: asyncio.Task[None]
    ) -> AsyncIterator[AgentEvent]:
        try:
            while True:
                item = await queue.get()
                if item is _END:
                    break
                yield item
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            await self._finish_if_needed(queue)

    async def _finish_if_needed(
        self, queue: asyncio.Queue[Any] | None = None
    ) -> None:
        """任务在启动前就被取消时，`_pump` 的 `finally` 不会执行。

        `queue` 是这一次运行的队列。调用方中断消费后（例如重试前直接丢弃
        旧迭代器），旧迭代器可能在新一次运行开始之后才被回收；此时只能
        收尾它自己那一次运行，否则会把新一轮置回 idle 并塞进结束标记。
        """
        if queue is None:
            queue = self._events
        if queue is not self._events or self._ended:
            return

        self._ended = True
        self._state = "idle"
        self._task = None
        self._steering = None
        self._follow_up = None
        if self._events is not None:
            await self._events.put(_END)
