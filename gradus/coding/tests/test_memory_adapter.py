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
    GradusScopeResolver,
    build_memory_services,
    project_scope_id,
    render_bootstrap,
)
from gradus.coding.session import Session
from gradus.coding.tools.memory import (
    RememberTool,
    create_memory_tools,
)
from mneme import (
    MemoryKind,
    MemoryPriority,
    MemoryScope,
    ScopeOwnerKind,
    ScopeRequest,
)

def services(tmp_path: Path):
    with patch.dict(os.environ, {"GRADUS_HOME": str(tmp_path / "home")}):
        return build_memory_services(tmp_path / "workspace", bootstrap_tokens=300)


def all_tools(services):
    return create_memory_tools(
        services.runtime,
        mode="auto",
        confirm=None,
        default_limit=5,
        default_excerpt_chars=200,
        default_read_chars=1_000,
    )


def tools(services):
    return all_tools(services)[:3]


def test_project_scope_id_is_stable(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    assert project_scope_id(workspace) == project_scope_id(workspace)


def test_gradus_scope_resolver_is_stable_and_auditable(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    resolver = GradusScopeResolver()

    first = resolver.resolve(
        ScopeRequest(
            namespace="project",
            resource_id=str(workspace),
            owner_kind=ScopeOwnerKind.USER,
            owner_id="user-one",
        )
    )
    second = resolver.resolve(
        ScopeRequest(
            namespace="project",
            resource_id=str(workspace),
            owner_kind=ScopeOwnerKind.USER,
            owner_id="user-one",
        )
    )

    assert first == second
    assert first.scope is MemoryScope.PROJECT
    assert first.resolver_id == "gradus"
    assert dict(first.audit)["identity_source"] == "workspace-root"
    assert dict(first.audit)["owner_id"] == "user-one"


def test_bootstrap_renders_active_memory_map(tmp_path: Path) -> None:
    runtime = services(tmp_path)
    runtime.runtime.create_memory(
        "notes/one.md",
        "# One\n\nbody\n",
        note_id="one",
    )
    context = runtime.runtime.bootstrap_context(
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
        runtime.runtime.create_memory(
            "notes/navigation.md",
            "# Navigation\n\nOpen the Ship action from the order toolbar.\n",
            note_id="navigation",
        )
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
            runtime.runtime,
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
        assert runtime.runtime.list_records() == ()

    asyncio.run(run())


def test_remember_tool_registers_workspace_sources(tmp_path: Path) -> None:
    async def run() -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / "package.json").write_text(
            '{"packageManager":"pnpm@10"}\n',
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"GRADUS_HOME": str(tmp_path / "home")}):
            runtime = build_memory_services(workspace, bootstrap_tokens=300)
        tool = RememberTool(
            runtime.runtime,
            project_root=workspace,
            mode="auto",
            confirm=None,
        )

        result = await tool.execute(
            "call-source",
            {
                "path": "notes/package-manager.md",
                "content": "# Package Manager\n\nUse pnpm.\n",
                "sources": [
                    {
                        "kind": "file",
                        "locator": "package.json",
                    },
                ],
            },
        )

        assert not result.is_error
        record = next(
            item
            for item in runtime.runtime.list_records()
            if item.path == "notes/package-manager.md"
        )
        sources = runtime.runtime.sources(record.id)
        assert len(sources) == 1
        assert sources[0].kind.value == "file"
        assert sources[0].locator == "package.json"
        assert len(sources[0].fingerprint) == 64

    asyncio.run(run())


def test_remember_tool_invalid_source_does_not_save_note(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        with patch.dict(os.environ, {"GRADUS_HOME": str(tmp_path / "home")}):
            runtime = build_memory_services(workspace, bootstrap_tokens=300)
        tool = RememberTool(
            runtime.runtime,
            project_root=workspace,
            mode="auto",
            confirm=None,
        )

        result = await tool.execute(
            "call-source",
            {
                "path": "notes/package-manager.md",
                "content": "# Package Manager\n\nUse pnpm.\n",
                "sources": [
                    {
                        "kind": "file",
                        "locator": "missing.json",
                    },
                ],
            },
        )

        assert result.is_error
        assert runtime.runtime.list_records() == ()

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
        runtime.runtime.create_memory(
            "notes/expired.md",
            "# Expired\n\nsecret expired body",
            note_id="expired",
            valid_until=now - timedelta(seconds=1),
            now=now - timedelta(minutes=1),
        )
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


def test_memory_tool_accepts_snapshot_cursor_above_legacy_boundary(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        for index in range(4):
            links = (
                "\n\n"
                + "\n".join(
                    f"- [Shared {target}](shared-{target}.md)"
                    for target in range(1, 4)
                )
                if index == 0
                else ""
            )
            runtime.runtime.create_memory(
                f"notes/shared-{index}.md",
                f"# Shared {index}\n\nshared cursor token{links}",
                note_id=f"shared-{index}",
            )
        memory = tools(runtime)[0]
        first = await memory.execute(
            "cursor-1",
            {
                "operation": "search",
                "query": "shared cursor",
                "limit": 1,
            },
        )
        cursor_line = next(
            line
            for line in first.content.splitlines()
            if line.startswith("next_cursor=")
        )
        cursor = int(cursor_line.split("=", 1)[1])
        assert cursor >= 10_000
        assert "relation_page_truncated_hint=" in first.content
        assert "memory_help('retrieval')" in first.content

        second = await memory.execute(
            "cursor-2",
            {
                "operation": "search",
                "query": "shared cursor",
                "limit": 1,
                "cursor": cursor,
            },
        )
        assert not second.is_error
        assert "memory results" in second.content

    asyncio.run(run())


def test_memory_help_is_progressive_and_policy_is_compact(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        help_tool = next(
            tool
            for tool in all_tools(runtime)
            if tool.spec.name == "memory_help"
        )
        memory_tool = next(
            tool
            for tool in all_tools(runtime)
            if tool.spec.name == "memory"
        )

        overview = await help_tool.execute("help-1", {})
        assert not overview.is_error
        assert "policyGroups" in overview.content
        assert "rerank_enabled" not in overview.content

        detail = await help_tool.execute(
            "help-2",
            {"topic": "retrieval"},
        )
        assert not detail.is_error
        assert '"rerank_enabled"' in detail.content
        assert '"default": false' in detail.content
        assert '"cost": "high"' in detail.content
        assert '"recipes"' in detail.content
        assert "multi-hop question" in detail.content

        examples = await help_tool.execute(
            "help-3",
            {"topic": "examples"},
        )
        assert not examples.is_error
        assert '"route_budgets"' in examples.content
        assert "graph_enabled" not in examples.content

        policy_schema = memory_tool.spec.parameters["properties"]["policy"]
        assert policy_schema["type"] == "object"
        assert "rerank_enabled" not in policy_schema.get("properties", {})

        rejected = await memory_tool.execute(
            "call-policy",
            {
                "operation": "search",
                "query": "memory",
                "policy": {"rerank_enabeld": True},
            },
        )
        assert rejected.is_error
        assert "memory_help('retrieval')" in rejected.content
        assert "rerank_enabled" in rejected.content

    asyncio.run(run())


def test_memory_search_suggests_help_only_after_empty_result(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        memory = tools(runtime)[0]
        empty = await memory.execute(
            "call-empty",
            {
                "operation": "search",
                "query": "missing-topic",
            },
        )
        assert not empty.is_error
        assert "memory_help('retrieval')" in empty.content

    asyncio.run(run())


def test_memory_promote_tool_uses_atomic_representation_path(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        for note_id, title in (
            ("package-manager", "Package Manager"),
            ("lockfile", "Lockfile"),
        ):
            runtime.runtime.create_memory(
                f"notes/{note_id}.md",
                f"# {title}\n\nDurable fact.",
                note_id=note_id,
                representation=MemoryKind.NOTE,
            )
        promote = next(
            tool
            for tool in all_tools(runtime)
            if tool.spec.name == "memory_promote"
        )

        result = await promote.execute(
            "promote-1",
            {
                "kind": "topic",
                "title": "Package Management",
                "slug": "package-management",
                "content": "# Package Management\n\nSynthesize both Notes.",
                "source_note_ids": ["package-manager", "lockfile"],
            },
        )

        assert not result.is_error
        topic = next(
            record
            for record in runtime.runtime.list_records()
            if record.path == "topics/package-management.md"
        )
        assert topic.representation is MemoryKind.TOPIC
        assert {
            item.source_note_id
            for item in runtime.runtime.derivations(topic.id)
        } == {"package-manager", "lockfile"}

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
        assert (
            runtime.runtime.get("pinned").priority_hint
            is MemoryPriority.PINNED
        )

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
        assert runtime.runtime.get("pinned").priority_hint is None

    asyncio.run(run())


def test_remember_tool_requires_promotion_for_non_note_paths(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        runtime = services(tmp_path)
        _, remember, _ = tools(runtime)

        created = await remember.execute(
            "call-1",
            {
                "path": "topics/package-manager.md",
                "content": "# Package Manager\n\nUse pnpm.",
                "note_id": "package-manager-topic",
            },
        )

        assert created.is_error
        assert "memory_promote" in created.content
        assert runtime.runtime.get("package-manager-topic") is None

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
                assert one.memory_runtime is not None
                documents = one.memory_runtime.evidence_documents()
                assert {document.kind for document in documents} == {
                    "user_request",
                    "turn",
                    "agent_done",
                }
                turn = next(event for event in events if isinstance(event, TurnEnd))
                assert "<mneme-memory-citation>" not in turn.assistant.content[0].text
                usage = one.memory_runtime.usage_record("package-manager")
                assert usage is not None
                assert usage.citation_count == 1
            finally:
                await one.aclose()

    asyncio.run(run())
