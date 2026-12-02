import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from gradus.agent.types import AgentDone, TurnEnd
from gradus.ai.base import ModelSpec
from gradus.ai.types import AssistantMessage, TextBlock, Usage
from gradus.coding.config import Settings
from gradus.coding.memory_context import (
    build_memory_services,
    project_scope_id,
    render_bootstrap,
)
from gradus.coding.session import Session
from gradus.coding.tools.memory import (
    ForgetTool,
    RememberTool,
    create_memory_tools,
)
from mneme import MemoryPriority

def services(tmp_path: Path):
    with patch.dict(os.environ, {"GRADUS_HOME": str(tmp_path / "home")}):
        return build_memory_services(tmp_path / "workspace", bootstrap_tokens=300)


def tools(services):
    return create_memory_tools(
        services.store,
        services.index,
        services.retrieval,
        services.usage,
        mode="auto",
        confirm=None,
        default_limit=5,
        default_excerpt_chars=200,
        default_read_chars=1_000,
    )


def test_project_scope_id_is_stable(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    assert project_scope_id(workspace) == project_scope_id(workspace)


def test_bootstrap_renders_active_memory_map(tmp_path: Path) -> None:
    runtime = services(tmp_path)
    runtime.store.create_note(
        "notes/one.md",
        "# One\n\nbody\n",
        note_id="one",
    )
    runtime.index.rebuild(runtime.store)
    from mneme import BootstrapBuilder

    context = BootstrapBuilder(runtime.store, runtime.index).build(
        token_budget=300
    )
    rendered = render_bootstrap(context)

    assert "<memory-context>" in rendered
    assert "notes/one.md: One" in rendered


def test_remember_search_read_forget_flow(tmp_path: Path) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        memory, remember, forget = tools(runtime)

        created = await remember.execute(
            "call-1",
            {
                "path": "notes/package-manager.md",
                "content": "# Package Manager\n\nUse pnpm.\n",
                "note_id": "package-manager",
            },
        )
        assert not created.is_error

        results = await memory.execute(
            "call-2",
            {
                "operation": "search",
                "query": "pnpm",
                "limit": 5,
                "excerpt_chars": 120,
            },
        )
        assert not results.is_error
        assert "notes/package-manager.md" in results.content

        read = await memory.execute(
            "call-3",
            {
                "operation": "read",
                "note_id": "package-manager",
                "line_start": 1,
                "line_end": 3,
                "max_chars": 100,
            },
        )
        assert not read.is_error
        assert "Use pnpm." in read.content

        deleted = await forget.execute(
            "call-4",
            {
                "note_id": "package-manager",
                "expected_revision": 1,
                "reason": "obsolete",
            },
        )
        assert not deleted.is_error
        after = await memory.execute("call-5", {"operation": "list"})
        assert "package-manager" not in after.content

    asyncio.run(run())


def test_main_agent_memory_tools_control_search_then_read(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        runtime.store.create_note(
            "notes/navigation.md",
            "# Navigation\n\nOpen the Ship action from the order toolbar.\n",
            note_id="navigation",
        )
        runtime.index.rebuild(runtime.store)
        memory, _, _ = tools(runtime)

        search = await memory.execute(
            "call-1",
            {
                "operation": "search",
                "query": "Ship toolbar",
                "domain": "memory",
                "limit": 5,
            },
        )
        assert not search.is_error
        assert "notes/navigation.md" in search.content

        read = await memory.execute(
            "call-2",
            {
                "operation": "read",
                "note_id": "navigation",
                "line_start": 1,
                "line_end": 3,
            },
        )
        assert not read.is_error
        assert "Open the Ship action" in read.content

    asyncio.run(run())


def test_ask_mode_requires_confirmation(tmp_path: Path) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        confirmations: list[str] = []

        async def deny(question: str) -> bool:
            confirmations.append(question)
            return False

        tool = RememberTool(
            runtime.store,
            runtime.index,
            mode="ask",
            confirm=deny,
        )
        result = await tool.execute(
            "call-1",
            {
                "path": "notes/denied.md",
                "content": "# Denied\n\nbody\n",
            },
        )

        assert result.is_error
        assert confirmations
        assert runtime.store.list_records() == ()

    asyncio.run(run())


def test_memory_tool_exposes_workspace_abi(tmp_path: Path) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        memory, remember, _ = tools(runtime)
        saved = await remember.execute(
            "call-1",
            {
                "path": "MEMORY.md",
                "content": "# My Memory\n\n- package-manager",
            },
        )
        assert not saved.is_error
        read = await memory.execute(
            "call-2",
            {"operation": "read", "path": "MEMORY.md"},
        )
        assert read.content == "# My Memory\n\n- package-manager"
        listing = await memory.execute(
            "call-3",
            {"operation": "workspace", "path": "notes"},
        )
        assert not listing.is_error

    asyncio.run(run())


def test_memory_tool_workspace_cannot_read_expired_note(tmp_path: Path) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        now = datetime.now(timezone.utc)
        runtime.store.create_note(
            "notes/expired.md",
            "# Expired\n\nsecret expired body",
            note_id="expired",
            valid_until=now - timedelta(seconds=1),
            now=now - timedelta(minutes=1),
        )
        runtime.index.rebuild(runtime.store)
        memory, _, _ = tools(runtime)

        listing = await memory.execute(
            "call-1",
            {"operation": "workspace", "path": "notes"},
        )
        read = await memory.execute(
            "call-2",
            {"operation": "read", "domain": "memory", "path": "notes/expired.md"},
        )

        assert "notes/expired.md" not in listing.content
        assert read.is_error
        assert "secret expired body" not in read.content

    asyncio.run(run())


def test_remember_tool_sets_and_clears_priority(tmp_path: Path) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        _, remember, _ = tools(runtime)

        created = await remember.execute(
            "call-1",
            {
                "path": "notes/pinned.md",
                "content": "# Pinned\n\nimportant",
                "note_id": "pinned",
                "priority_hint": "pinned",
            },
        )
        assert not created.is_error
        assert runtime.store.get("pinned").priority_hint is MemoryPriority.PINNED

        updated = await remember.execute(
            "call-2",
            {
                "path": "notes/pinned.md",
                "content": "# Pinned\n\nimportant",
                "note_id": "pinned",
                "expected_revision": 1,
                "priority_hint": "normal",
            },
        )
        assert not updated.is_error
        assert runtime.store.get("pinned").priority_hint is None

    asyncio.run(run())


def test_session_captures_user_request_and_completion_evidence(
    tmp_path: Path,
) -> None:
    class FakeAgent:
        messages: list = []

        def prompt(self, text: str, *, origin: str = "user"):
            async def stream():
                yield TurnEnd(
                    AssistantMessage(
                        [
                            TextBlock(
                                "Use pnpm.\n"
                                '<mneme-memory-citation><citation note_id="package-manager" '
                                'start="1" end="2">used setup</citation>'
                                "</mneme-memory-citation>"
                            )
                        ]
                    ),
                    [],
                    Usage(),
                )
                yield AgentDone([], Usage(), 1, "stop")

            return stream()

        async def aclose(self) -> None:
            return None

    async def run() -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        settings = Settings(
            spec=ModelSpec(
                provider="anthropic",
                model="claude-test",
                base_url="https://api.anthropic.com",
                context_window=65_536,
                max_output_tokens=4_096,
            ),
            api_key="sk-test",
            memory_enabled=True,
            memory_bootstrap_tokens=0,
        )
        with patch.dict(os.environ, {"GRADUS_HOME": str(tmp_path / "home")}):
            one = await Session.connect(settings, workspace=workspace)
            try:
                one._agent = FakeAgent()
                events = []
                async for _event in one._run("Use pnpm for this project."):
                    events.append(_event)
                assert one._memory_evidence_index is not None
                documents = one._memory_evidence_index.documents()
                assert {document.kind for document in documents} == {
                    "user_request",
                    "turn",
                    "agent_done",
                }
                turn = next(event for event in events if isinstance(event, TurnEnd))
                assert "<mneme-memory-citation>" not in turn.assistant.content[0].text
                assert one._memory_usage is not None
                assert one._memory_usage.get("package-manager").citation_count == 1
            finally:
                await one.aclose()

    asyncio.run(run())
