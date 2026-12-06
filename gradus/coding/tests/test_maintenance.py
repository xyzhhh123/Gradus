from __future__ import annotations

import asyncio
from pathlib import Path

from mneme import (
    MemoryKind,
    MemoryScope,
    MemorySource,
    MemorySourceKind,
    MemoryState,
    ProviderBindings,
    RuntimeConfig,
    SourceObservation,
    build_mneme,
)

from gradus.coding.maintenance import MaintenanceWorker
from gradus.coding.memory_context import MaintenanceResources


def test_maintenance_worker_is_independent_from_dreaming(
    tmp_path: Path,
) -> None:
    runtime = build_mneme(
        RuntimeConfig(
            workspace_root=tmp_path / "scope",
            scope=MemoryScope.PROJECT,
            scope_id="project",
        ),
        providers=ProviderBindings(
            source_resolver=lambda _source: SourceObservation(
                found=True,
                fingerprint="new",
            ),
        ),
    )
    note = runtime.create_memory(
        "notes/package-manager.md",
        "# Package Manager\n\nUse npm.",
        note_id="package-manager",
        representation=MemoryKind.NOTE,
    )
    runtime.replace_sources(
        note.id,
        (
            MemorySource(
                note_id=note.id,
                kind=MemorySourceKind.FILE,
                locator="package.json",
                fingerprint="old",
            ),
        ),
        expected_revision=note.revision,
    )
    resources = MaintenanceResources(
        runtime=runtime,
        worker_key="project:maintenance",
        dreaming_key="project",
        interval_seconds=0,
    )
    worker = MaintenanceWorker(resources)

    async def run() -> None:
        worker.acquire()
        worker.notify()
        worker.release()
        assert worker.task is not None
        await worker.task

    asyncio.run(run())

    current = runtime.get(note.id)
    assert current is not None
    assert current.state is MemoryState.STALE
    assert worker.last_check["staleNotes"] == [note.id]
