"""Run one Gradus SWE-bench task inside a Modal Sandbox.

The agent sandbox uses a generic Python 3.13 image, not a SWE-bench instance
image: Gradus only needs to inspect and edit the repository.  The resulting
patch is judged separately by the official ``swebench --modal true`` path.
"""

from __future__ import annotations

import functools
import json
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bench.common import RESULT_FIELDS, Task, TaskResult
from gradus.coding.config import Settings

APP_NAME = "gradus-swebench-agent"
SRC_ROOT = Path(__file__).resolve().parents[1]


@functools.cache
def _modal_runtime() -> tuple[Any, Any, Any]:
    """Import Modal only when this executor is actually selected.

    Modal changes the Windows event-loop policy to Selector at import time.
    Importing it during pytest collection breaks every later asyncio subprocess
    test, so keep the import local to the Modal execution path.
    """
    import modal

    image = (
        modal.Image.debian_slim("3.13")
        .apt_install("git", "ripgrep", "curl", "ca-certificates")
        .add_local_file(SRC_ROOT / "pyproject.toml", "/opt/gradus-src/pyproject.toml", copy=True)
        .add_local_file(SRC_ROOT / "README.md", "/opt/gradus-src/README.md", copy=True)
        .add_local_file(SRC_ROOT / "LICENSE", "/opt/gradus-src/LICENSE", copy=True)
        .add_local_dir(SRC_ROOT / "gradus", "/opt/gradus-src/gradus", copy=True)
        .add_local_file(
            SRC_ROOT / "bench" / "container_task.py",
            "/opt/gradus-src/bench/container_task.py",
            copy=True,
        )
        .run_commands("cd /opt/gradus-src && python -m pip install --no-cache-dir -e .")
        .workdir("/workspace")
    )
    return modal, image


async def stop_modal_app() -> None:
    """Stop the shared Sandbox App after a batch has finished.

    Individual Sandboxes are terminated in ``run_task_modal``. Stopping the
    shared App as well clears its orchestration state; failures are ignored so
    cleanup never masks the benchmark result.
    """
    modal, _ = _modal_runtime()
    try:
        app = await modal.App.lookup.aio(APP_NAME)
        await app.stop.aio()
    except Exception:
        return


def _agent_env(settings: Settings, *, max_turns: int) -> dict[str, str]:
    """Translate the host Gradus settings into the sandbox environment."""
    env = {
        "GRADUS_PROVIDER": settings.spec.provider,
        "GRADUS_MODEL": settings.spec.model,
        "GRADUS_BASE_URL": settings.spec.base_url,
        "GRADUS_API_KEY": settings.api_key,
        "GRADUS_CONTEXT_WINDOW": str(settings.spec.context_window),
        "GRADUS_MAX_OUTPUT_TOKENS": str(settings.spec.max_output_tokens),
        "GRADUS_MAX_TURNS": str(max_turns),
        "GRADUS_SANDBOX": "local",
        "GRADUS_HOME": "/tmp/gradus-home",
    }
    if settings.headers:
        env["GRADUS_HEADERS"] = ";".join(
            f"{key}={value}" for key, value in settings.headers.items()
        )
    return env


def _model_domains(settings: Settings) -> list[str]:
    """Allow only the model endpoint so the agent cannot fetch upstream fixes."""
    host = urlparse(settings.spec.base_url).hostname
    return [host] if host else []


def _archive_directory(source: Path, target: Path) -> None:
    with tarfile.open(target, "w:gz") as archive:
        archive.add(source, arcname=".")


def _read_result(instance_id: str, output_dir: Path, wall_seconds: float) -> TaskResult:
    result_path = output_dir / f"{instance_id}.json"
    if not result_path.exists():
        return TaskResult(
            id=instance_id,
            status="failed",
            failure_class="modal:missing-result",
            wall_seconds=wall_seconds,
        )
    payload = json.loads(result_path.read_text(encoding="utf-8"))
    known = {key: payload[key] for key in RESULT_FIELDS if key in payload}
    known["id"] = instance_id
    known["wall_seconds"] = wall_seconds
    return TaskResult(**known)


async def _wait(process: object) -> int:
    return int(await process.wait.aio())  # type: ignore[attr-defined]


async def run_task_modal(
    task: Task,
    settings: Settings,
    *,
    run_dir: Path,
    timeout_seconds: float = 900.0,
    max_turns: int = 200,
    allow_network: bool = False,
) -> TaskResult:
    """Execute one task in Modal and persist patch/result under ``run_dir``."""
    workspace = Path(task.workspace).expanduser().resolve()
    if not workspace.is_dir():
        return TaskResult(id=task.id, status="failed", failure_class="workspace缺失")

    output_root = run_dir / "container" / task.id
    output_root.mkdir(parents=True, exist_ok=True)
    patches_dir = run_dir / "patches"
    patches_dir.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    sandbox = None
    with tempfile.TemporaryDirectory(prefix="gradus-modal-") as tmp:
        tmp_path = Path(tmp)
        repo_archive = tmp_path / "repo.tar.gz"
        output_archive = tmp_path / "output.tar.gz"
        _archive_directory(workspace, repo_archive)

        modal, agent_image = _modal_runtime()
        create_kwargs: dict[str, object] = {
            "image": agent_image,
            "timeout": int(timeout_seconds + 900),
            "cpu": 2.0,
            "memory": 4096,
            "env": _agent_env(settings, max_turns=max_turns),
        }
        if not allow_network:
            domains = _model_domains(settings)
            if not domains:
                return TaskResult(
                    id=task.id,
                    status="failed",
                    failure_class="modal:no-model-domain",
                )
            create_kwargs["outbound_policy"] = modal.OutboundPolicy(
                routes=[
                    modal.OutboundRoute.tls(domains=domains),
                    modal.OutboundRoute.any().block(),
                ]
            )

        app = await modal.App.lookup.aio(APP_NAME, create_if_missing=True)
        sandbox = await modal.Sandbox.create.aio(app=app, **create_kwargs)
        try:
            await sandbox.filesystem.copy_from_local.aio(
                repo_archive, "/tmp/repo.tar.gz"
            )
            await sandbox.filesystem.write_text.aio(
                task.instruction, "/tmp/instruction.txt"
            )
            setup = await sandbox.exec.aio(
                "tar", "-xzf", "/tmp/repo.tar.gz", "-C", "/workspace",
                workdir="/workspace", timeout=300,
            )
            if await _wait(setup) != 0:
                return TaskResult(
                    id=task.id,
                    status="failed",
                    failure_class="modal:repo-extract",
                    wall_seconds=time.monotonic() - started,
                )

            process = await sandbox.exec.aio(
                "python",
                "/opt/gradus-src/bench/container_task.py",
                "--task-id",
                task.id,
                "--workspace",
                "/workspace",
                "--instruction-file",
                "/tmp/instruction.txt",
                "--output-dir",
                "/output",
                "--timeout",
                str(timeout_seconds),
                workdir="/workspace",
                timeout=int(timeout_seconds + 300),
                stdout=modal.stream_type.StreamType.STDOUT,
                stderr=modal.stream_type.StreamType.STDOUT,
            )
            await _wait(process)

            pack = await sandbox.exec.aio(
                "tar", "-czf", "/tmp/output.tgz", "-C", "/output", ".",
                timeout=300,
            )
            if await _wait(pack) != 0:
                return TaskResult(
                    id=task.id,
                    status="failed",
                    failure_class="modal:output-pack",
                    wall_seconds=time.monotonic() - started,
                )
            await sandbox.filesystem.copy_to_local.aio(
                "/tmp/output.tgz", output_archive
            )
            with tarfile.open(output_archive, "r:gz") as archive:
                archive.extractall(output_root, filter="data")
        finally:
            if sandbox is not None:
                await sandbox.terminate.aio()

    wall_seconds = time.monotonic() - started
    result = _read_result(task.id, output_root, wall_seconds)
    patch = output_root / f"{task.id}.diff"
    if patch.exists():
        (patches_dir / f"{task.id}.diff").write_text(
            patch.read_text(encoding="utf-8"), encoding="utf-8"
        )
    return result
