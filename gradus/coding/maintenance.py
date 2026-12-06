"""Background source-maintenance worker independent of LLM Dreaming."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from .memory_context import MaintenanceResources
from .dreaming import notify_dreaming_worker

_workers: dict[str, "MaintenanceWorker"] = {}
_global_semaphore: tuple[
    asyncio.AbstractEventLoop,
    asyncio.Semaphore,
] | None = None


def _source_semaphore() -> asyncio.Semaphore:
    global _global_semaphore
    loop = asyncio.get_running_loop()
    if _global_semaphore is None or _global_semaphore[0] is not loop:
        _global_semaphore = (loop, asyncio.Semaphore(1))
    return _global_semaphore[1]


@dataclass(slots=True)
class MaintenanceWorker:
    resources: MaintenanceResources
    references: int = 0
    task: asyncio.Task[None] | None = None
    closed: bool = False
    busy: bool = False
    last_error: str = ""
    last_check: dict[str, object] = field(default_factory=dict)
    _last_check_at: float | None = None
    _check_requested: bool = False
    _wake: asyncio.Event = field(default_factory=asyncio.Event)

    def acquire(self) -> None:
        if self.closed:
            raise RuntimeError("maintenance worker is closed")
        self.references += 1
        if self.task is None or self.task.done():
            self._check_requested = self._last_check_at is None
            self.task = asyncio.create_task(
                self._run(),
                name=f"gradus-maintenance:{self.resources.worker_key}",
            )
        self._wake.set()

    def release(self) -> None:
        self.references = max(0, self.references - 1)
        if self.references > 0 or self._last_check_at is None:
            self._check_requested = True
        self._wake.set()

    def notify(self) -> None:
        self._check_requested = True
        self._wake.set()

    def status(self) -> dict[str, object]:
        return {
            "enabled": True,
            "workerAlive": bool(
                self.task is not None and not self.task.done()
            ),
            "busy": self.busy,
            "references": self.references,
            "intervalSeconds": self.resources.interval_seconds,
            "lastCheck": dict(self.last_check),
            "lastError": self.last_error,
        }

    async def aclose(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._wake.set()
        task = self.task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        try:
            while not self.closed:
                timeout = (
                    self.resources.interval_seconds
                    if self.resources.interval_seconds > 0
                    else None
                )
                if not self._wake.is_set():
                    try:
                        await asyncio.wait_for(
                            self._wake.wait(),
                            timeout=timeout,
                        )
                    except asyncio.TimeoutError:
                        pass
                self._wake.clear()
                if self.closed:
                    break
                due = (
                    self._last_check_at is None
                    or self.resources.interval_seconds <= 0
                    or time.monotonic() - self._last_check_at
                    >= self.resources.interval_seconds
                )
                if self._check_requested or due:
                    self._check_requested = False
                    await self._check()
                if self.references == 0:
                    break
        finally:
            self.closed = True
            if _workers.get(self.resources.worker_key) is self:
                _workers.pop(self.resources.worker_key, None)

    async def _check(self) -> None:
        self.busy = True
        started = time.perf_counter()
        try:
            async with _source_semaphore():
                result = await asyncio.to_thread(
                    self.resources.runtime.check_sources,
                )
            pending_rebuilds = self.resources.runtime.pending_rebuilds()
            rebuild_rows = self.resources.runtime.rebuilds(
                status=("pending", "failed")
            )
            self._last_check_at = time.monotonic()
            self.last_error = ""
            self.last_check = {
                "checked": result.checked,
                "skipped": result.skipped,
                "staleSources": len(result.stale_sources),
                "errorSources": len(result.error_sources),
                "staleNotes": list(result.stale_notes),
                "pendingDerivations": len(result.pending_derivations),
                "pendingRebuilds": len(pending_rebuilds),
                "failedRebuilds": len(
                    self.resources.runtime.rebuilds(status="failed")
                ),
                "rebuilds": [
                    {
                        "derivedNoteId": row["derived_note_id"],
                        "status": row["status"],
                        "attempts": row["attempts"],
                        "reason": row["reason"],
                        "lastError": row["last_error"],
                    }
                    for row in rebuild_rows
                ],
                "elapsedSeconds": time.perf_counter() - started,
            }
            if result.stale_notes or pending_rebuilds:
                notify_dreaming_worker(self.resources.dreaming_key)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._last_check_at = time.monotonic()
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.last_check = {
                "error": self.last_error,
                "elapsedSeconds": time.perf_counter() - started,
            }
        finally:
            self.busy = False


async def acquire_maintenance_worker(
    resources: MaintenanceResources,
) -> MaintenanceWorker:
    worker = _workers.get(resources.worker_key)
    if worker is None or worker.closed:
        worker = MaintenanceWorker(resources=resources)
        _workers[resources.worker_key] = worker
        worker.acquire()
        return worker
    try:
        worker.acquire()
    except RuntimeError:
        worker = MaintenanceWorker(resources=resources)
        _workers[resources.worker_key] = worker
        worker.acquire()
        return worker
    return worker


async def shutdown_maintenance_workers() -> None:
    workers = tuple(_workers.values())
    _workers.clear()
    await asyncio.gather(
        *(worker.aclose() for worker in workers),
        return_exceptions=True,
    )
