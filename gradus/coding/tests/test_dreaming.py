from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from mneme import (
    CandidateAction,
    CandidateBatch,
    DreamCandidate,
    MemoryKind,
    ProviderBindings,
    RuntimeConfig,
    MemoryScope,
    build_mneme,
)

from gradus.coding.dreaming import DreamingWorker
from gradus.coding.memory_context import DreamingResources
from gradus.coding.session import Session, _dreaming_provider_config


class _Client:
    async def aclose(self) -> None:
        return None


def test_dreaming_worker_seals_session_and_drains_to_memory(tmp_path: Path) -> None:
    async def generate(_input):
        return CandidateBatch(
            (
                DreamCandidate(
                    action=CandidateAction.CREATE,
                    kind=MemoryKind.NOTE,
                    title="Package Manager",
                    slug="package-manager",
                    content="# Package Manager\n\nUse pnpm.",
                ),
            )
        )

    async def scope_generate(_input):
        return CandidateBatch(())

    runtime = build_mneme(
        RuntimeConfig(
            workspace_root=tmp_path / "scope",
            scope=MemoryScope.PROJECT,
            scope_id="project",
        ),
        providers=ProviderBindings(
            session_generator=generate,
            scope_generator=scope_generate,
        ),
    )
    runtime.capture(
        "session-one",
        (("turn", "Use pnpm for this repository."),),
    )
    resources = DreamingResources(
        runtime=runtime,
        client=_Client(),  # type: ignore[arg-type]
        worker_key="project:test",
        provider="fake",
        model="fake",
        semantic_enabled=False,
    )
    worker = DreamingWorker(resources, timeout_seconds=5)

    async def run() -> None:
        worker.acquire()
        await worker.seal_session("session-one")
        worker.release()
        assert worker.task is not None
        await worker.task

    asyncio.run(run())

    records = runtime.list_records()
    assert any(record.path == "notes/package-manager.md" for record in records)
    assert runtime.jobs(status="completed")


def test_session_close_seals_and_releases_dreaming_worker() -> None:
    class _Worker:
        released = 0

        async def seal_session(self, session_id: str) -> None:
            assert session_id == "session-one"

        def release(self) -> None:
            self.released += 1

    class _Agent:
        async def aclose(self) -> None:
            return None

    async def run() -> None:
        worker = _Worker()
        session = object.__new__(Session)
        session._closed = False
        session._dreaming_worker = worker
        session._memory_session_id = "session-one"
        session._memory_warnings = ()
        session._background = None
        session._memory_runtime = None
        session._agent = _Agent()
        session._mcp = None
        session._workspace_copy = None
        session._env = None

        await session.aclose()

        assert worker.released == 1
        assert session._dreaming_worker is None

    asyncio.run(run())


def test_dreaming_provider_can_use_independent_model_config(monkeypatch) -> None:
    monkeypatch.setenv("GRADUS_DREAMING_PROVIDER", "openai_compat")
    monkeypatch.setenv("GRADUS_DREAMING_MODEL", "memory-model")
    monkeypatch.setenv("GRADUS_DREAMING_BASE_URL", "https://memory.invalid/v1")
    monkeypatch.setenv("GRADUS_DREAMING_API_KEY", "memory-key")
    settings = SimpleNamespace(
        spec=SimpleNamespace(
            provider="anthropic",
            model="chat-model",
            base_url="https://chat.invalid",
            context_window=32_000,
            max_output_tokens=4_096,
        ),
        api_key="chat-key",
        headers={"x-test": "1"},
    )

    config = _dreaming_provider_config(settings)

    assert config is not None
    assert config.provider == "openai_compat"
    assert config.model == "memory-model"
    assert config.base_url == "https://memory.invalid/v1"
    assert config.api_key == "memory-key"
