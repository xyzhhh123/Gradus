"""Background Dreaming worker shared by sessions in one host process."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from .memory_context import DreamingResources

_workers: dict[str, "DreamingWorker"] = {}
_global_drain_semaphore: tuple[
    asyncio.AbstractEventLoop,
    asyncio.Semaphore,
] | None = None


def _drain_semaphore() -> asyncio.Semaphore:
    global _global_drain_semaphore
    loop = asyncio.get_running_loop()
    if (
        _global_drain_semaphore is None
        or _global_drain_semaphore[0] is not loop
    ):
        _global_drain_semaphore = (loop, asyncio.Semaphore(1))
    return _global_drain_semaphore[1]


@dataclass(slots=True)
class DreamingWorker:
    resources: DreamingResources
    max_jobs: int = 1
    lease_seconds: float = 60.0
    timeout_seconds: float = 180.0
    max_attempts: int = 3
    repair_delay_seconds: float = 30.0
    idle_seconds: float = 30.0
    references: int = 0
    task: asyncio.Task[None] | None = None
    closed: bool = False
    busy: bool = False
    last_error: str = ""
    last_drain: dict[str, object] = field(default_factory=dict)
    _wake: asyncio.Event = field(default_factory=asyncio.Event)
    _work_requested: bool = False

    def acquire(self) -> None:
        if self.closed:
            raise RuntimeError("Dreaming worker is closed")
        self.references += 1
        if self.task is None or self.task.done():
            if self._has_runnable_jobs():
                self._work_requested = True
            self.task = asyncio.create_task(
                self._run(),
                name=f"gradus-dreaming:{self.resources.worker_key}",
            )
        self._wake.set()

    def release(self) -> None:
        self.references = max(0, self.references - 1)
        self._wake.set()

    def notify(self) -> None:
        self._work_requested = True
        self._wake.set()

    async def seal_session(self, session_id: str) -> None:
        """Rebuild one session's evidence, enqueue it, and wake the worker."""

        try:
            sealed = await asyncio.to_thread(
                self.resources.runtime.seal_session,
                session_id,
            )
            if sealed.evidence_documents == 0:
                return
            self.last_error = ""
            self.notify()
        except Exception as exc:
            self.last_error = f"seal session failed: {exc}"
            raise

    def status(self) -> dict[str, object]:
        try:
            session_jobs = self.resources.runtime.jobs()
            scope_jobs = self.resources.runtime.scope_jobs()
        except Exception as exc:
            return {
                "enabled": True,
                "workerAlive": bool(self.task is not None and not self.task.done()),
                "busy": self.busy,
                "error": str(exc),
            }
        counts: dict[str, int] = {}
        last_success_at = None
        for job in (*session_jobs, *scope_jobs):
            status = str(job.get("status", "unknown"))
            counts[status] = counts.get(status, 0) + 1
            if status == "completed":
                updated = float(job.get("updated_at", 0))
                if updated and (
                    last_success_at is None or updated > last_success_at
                ):
                    last_success_at = updated
        return {
            "enabled": True,
            "workerAlive": bool(self.task is not None and not self.task.done()),
            "busy": self.busy,
            "references": self.references,
            "provider": self.resources.provider,
            "model": self.resources.model,
            "semanticEnabled": self.resources.semantic_enabled,
            "counts": counts,
            "lastError": self.last_error,
            "lastDrain": dict(self.last_drain),
            "lastSuccessAt": last_success_at,
            "scopeKey": self.resources.worker_key,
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
                if not self._wake.is_set():
                    try:
                        await asyncio.wait_for(
                            self._wake.wait(),
                            timeout=self.idle_seconds,
                        )
                    except asyncio.TimeoutError:
                        pass
                self._wake.clear()
                if self.closed:
                    break
                if self._work_requested:
                    self._work_requested = False
                    if await self._drain():
                        self._work_requested = True
                        continue
                if self.references == 0:
                    break
        finally:
            self.closed = True
            if _workers.get(self.resources.worker_key) is self:
                _workers.pop(self.resources.worker_key, None)
            try:
                await self.resources.client.aclose()
            except Exception:
                pass

    def _has_runnable_jobs(self) -> bool:
        try:
            now = time.time()
            return any(
                (
                    str(job.get("status")) == "pending"
                    or (
                        str(job.get("status")) == "repair"
                        and float(job.get("next_attempt_at", 0)) <= now
                    )
                )
                for job in (
                    *self.resources.runtime.jobs(),
                    *self.resources.runtime.scope_jobs(),
                )
            )
        except Exception:
            return False

    async def _drain(self) -> bool:
        started = asyncio.get_running_loop().time()
        self.busy = True
        try:
            async with _drain_semaphore():
                result = await self.resources.runtime.drain(
                    max_jobs=self.max_jobs,
                    lease_seconds=self.lease_seconds,
                    timeout_seconds=self.timeout_seconds,
                    max_attempts=self.max_attempts,
                    repair_delay_seconds=self.repair_delay_seconds,
                )
            errors = [
                run.error
                for run in result.runs
                if run.error
            ]
            if result.scope_error:
                errors.append(result.scope_error)
            if (
                result.scope_synthesis is not None
                and result.scope_synthesis.error
            ):
                errors.append(result.scope_synthesis.error)
            self.last_error = "; ".join(errors)
            self.last_drain = {
                "queued": result.queued,
                "runs": [
                    {
                        "status": run.status,
                        "error": run.error,
                        "jobId": None if run.job is None else run.job.job_id,
                    }
                    for run in result.runs
                ],
                "scopeSynthesis": (
                    None
                    if result.scope_synthesis is None
                    else {
                        "status": result.scope_synthesis.status,
                        "error": result.scope_synthesis.error,
                        "cursor": (
                            None
                            if result.scope_synthesis.job is None
                            else result.scope_synthesis.job.cursor
                        ),
                        "nextCursor": (
                            None
                            if result.scope_synthesis.receipt is None
                            else result.scope_synthesis.receipt.next_cursor
                        ),
                    }
                ),
                "elapsedSeconds": (
                    asyncio.get_running_loop().time() - started
                ),
            }
            return self._has_runnable_jobs()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.last_error = str(exc)
            self.last_drain = {
                "error": str(exc),
                "elapsedSeconds": (
                    asyncio.get_running_loop().time() - started
                ),
            }
            return False
        finally:
            self.busy = False


async def acquire_dreaming_worker(
    resources: DreamingResources,
    *,
    max_jobs: int = 1,
    timeout_seconds: float = 180.0,
) -> DreamingWorker:
    worker = _workers.get(resources.worker_key)
    if worker is None or worker.closed:
        worker = DreamingWorker(
            resources=resources,
            max_jobs=max_jobs,
            timeout_seconds=timeout_seconds,
        )
        _workers[resources.worker_key] = worker
        worker.acquire()
        return worker
    try:
        worker.acquire()
    except RuntimeError:
        worker = DreamingWorker(
            resources=resources,
            max_jobs=max_jobs,
            timeout_seconds=timeout_seconds,
        )
        _workers[resources.worker_key] = worker
        worker.acquire()
        return worker
    await resources.client.aclose()
    return worker


async def shutdown_dreaming_workers() -> None:
    workers = tuple(_workers.values())
    _workers.clear()
    await asyncio.gather(
        *(worker.aclose() for worker in workers),
        return_exceptions=True,
    )


def notify_dreaming_worker(worker_key: str) -> None:
    worker = _workers.get(worker_key)
    if worker is not None and not worker.closed:
        worker.notify()
