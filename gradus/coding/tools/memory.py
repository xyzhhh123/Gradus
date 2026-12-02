"""Tools for searching, reading, writing, and forgetting durable memory."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from ...agent.base import AgentTool, ToolUpdateCallback
from ...agent.types import ToolCapability, ToolResult
from ...ai.base import ToolSpec
from mneme import (
    EvidenceIndex,
    GenerationConflict,
    InvalidRecordError,
    is_default_visible,
    MemoryIndex,
    MemoryPriority,
    MemoryState,
    MemoryStore,
    MemoryWorkspaceABI,
    RecordNotFound,
    RetrievalService,
    SearchDomain,
    SearchRequest,
    UsageStore,
)

MEMORY_CAPABILITY = ToolCapability(effects=("read",), result_kind="evidence")
WRITE_CAPABILITY = ToolCapability(effects=("write",), result_kind="output")
Confirm = Callable[[str], Awaitable[bool]]

MEMORY_SPEC = ToolSpec(
    name="memory",
    description=(
        "Search, list, or read durable memory and historical evidence. Memory "
        "results contain note paths and exact line ranges. Evidence results "
        "contain session and event indexes. Search first, then read only the "
        "evidence needed for the current task. When a memory note informs the "
        "final answer, append "
        '<mneme-memory-citation><citation note_id="..." start="1" end="3">'
        "reason</citation></mneme-memory-citation> outside code fences. "
        "The harness records and removes this block."
    ),
    parameters={
        "type": "object",
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["search", "list", "read", "workspace"],
            },
            "domain": {
                "type": "string",
                "enum": ["memory", "evidence"],
                "description": "Source to search or read. Defaults to memory.",
            },
            "query": {"type": "string"},
            "note_id": {"type": "string"},
            "session_id": {"type": "string"},
            "event_index": {"type": "integer", "minimum": 0},
            "content_hash": {"type": "string"},
            "line_start": {"type": "integer", "minimum": 1},
            "line_end": {"type": "integer", "minimum": 1},
            "limit": {"type": "integer", "minimum": 1},
            "excerpt_chars": {"type": "integer", "minimum": 1},
            "max_chars": {"type": "integer", "minimum": 1},
            "cursor": {"type": "integer", "minimum": 0},
            "match_mode": {
                "type": "string",
                "enum": ["all", "any"],
                "description": (
                    "Lexical FTS matching only; semantic vectors are "
                    "not affected."
                ),
            },
            "path_prefix": {
                "type": "string",
                "description": "Optional workspace-relative path prefix.",
            },
            "after": {
                "type": "string",
                "description": "Optional timezone-aware ISO-8601 lower bound.",
            },
            "before": {
                "type": "string",
                "description": "Optional timezone-aware ISO-8601 upper bound.",
            },
            "session_ids": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 16,
            },
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["operation"],
        "additionalProperties": False,
    },
)

REMEMBER_SPEC = ToolSpec(
    name="remember",
    description=(
        "Create or update a durable Markdown memory note. Use this only for "
        "information expected to help future sessions. Do not store temporary "
        "task state, secrets, or facts already obvious from the repository."
    ),
    parameters={
        "type": "object",
        "properties": {
            "note_id": {"type": "string"},
            "path": {"type": "string"},
            "content": {"type": "string"},
            "expected_revision": {"type": "integer", "minimum": 1},
            "priority_hint": {
                "type": "string",
                "enum": ["normal", "pinned", "user_explicit"],
            },
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    },
)

FORGET_SPEC = ToolSpec(
    name="forget",
    description=(
        "Delete a durable memory note when it is obsolete, wrong, or explicitly "
        "forgotten by the user. Soft delete preserves revision history; hard "
        "delete removes body text and revisions."
    ),
    parameters={
        "type": "object",
        "properties": {
            "note_id": {"type": "string"},
            "expected_revision": {"type": "integer", "minimum": 1},
            "hard": {"type": "boolean"},
            "reason": {"type": "string"},
        },
        "required": ["note_id", "expected_revision", "reason"],
        "additionalProperties": False,
    },
)


class MemoryTool:
    spec = MEMORY_SPEC
    execution_mode = "parallel"
    capability = MEMORY_CAPABILITY

    def __init__(
        self,
        store: MemoryStore,
        retrieval: RetrievalService,
        usage: UsageStore,
        *,
        default_limit: int,
        default_excerpt_chars: int,
        default_read_chars: int,
    ) -> None:
        self.store = store
        self.retrieval = retrieval
        self.usage = usage
        self.workspace = MemoryWorkspaceABI(store, MemoryIndex(store.workspace))
        self.default_limit = default_limit
        self.default_excerpt_chars = default_excerpt_chars
        self.default_read_chars = default_read_chars

    async def execute(
        self,
        call_id: str,
        arguments: dict[str, Any],
        on_update: ToolUpdateCallback | None = None,
    ) -> ToolResult:
        try:
            operation = _text(arguments, "operation")
            if operation == "search":
                return ToolResult(await self._search(arguments))
            if operation == "list":
                return ToolResult(self._list())
            if operation == "read":
                return ToolResult(await self._read(arguments))
            if operation == "workspace":
                path = _text(arguments, "path")
                entries = self.workspace.list(path)
                return ToolResult(
                    "\n".join(
                        f"{entry.kind}\t{entry.size}\t{entry.path}"
                        for entry in entries
                    )
                    or "No workspace entries."
                )
            raise ValueError("operation must be search, list, read, or workspace")
        except (
            GenerationConflict,
            InvalidRecordError,
            RecordNotFound,
            ValueError,
            OSError,
        ) as exc:
            return ToolResult(f"memory error: {exc}", is_error=True)

    async def _search(self, arguments: dict[str, Any]) -> str:
        query = _text(arguments, "query")
        if not query:
            raise ValueError("query is required for search")
        domain = _domain(arguments.get("domain"))
        match_mode = _match_mode(arguments.get("match_mode"))
        path_prefix = _optional_text(arguments.get("path_prefix"), "path_prefix")
        after = _optional_datetime(arguments.get("after"), "after")
        before = _optional_datetime(arguments.get("before"), "before")
        session_ids = _optional_string_list(
            arguments.get("session_ids"),
            "session_ids",
        )
        request = SearchRequest(
            query=query,
            domain=domain,
            limit=_bounded_positive(
                arguments.get("limit"),
                self.default_limit,
                32,
                "limit",
            ),
            excerpt_chars=_bounded_positive(
                arguments.get("excerpt_chars"),
                self.default_excerpt_chars,
                4000,
                "excerpt_chars",
            ),
            cursor=_bounded_non_negative(
                arguments.get("cursor"),
                0,
                1000,
                "cursor",
            ),
            match_mode=match_mode,
            path_prefix=path_prefix,
            after=after,
            before=before,
            session_ids=session_ids,
        )
        results = self.retrieval.search(request)
        if not results.hits:
            return f"No {domain.value} results for {query!r}."
        if domain is SearchDomain.MEMORY:
            note_ids = tuple(
                dict.fromkeys(
                    hit.note_id for hit in results.hits if hit.note_id
                )
            )
            if note_ids:
                await asyncio.to_thread(
                    self.usage.record_retrieval,
                    note_ids,
                    source_id=f"tool:memory-search:{query}",
                )
        lines = [f"{domain.value} results for {query!r}:"]
        for hit in results.hits:
            if hit.domain is SearchDomain.MEMORY:
                verified = (
                    "never"
                    if hit.last_verified_at is None
                    else hit.last_verified_at.isoformat()
                )
                valid_until = (
                    "none"
                    if hit.valid_until is None
                    else hit.valid_until.isoformat()
                )
                lines.append(
                    f"- note={hit.note_id} path={hit.path} "
                    f"kind={hit.representation or 'note'} "
                    f"priority={hit.priority_hint or 'normal'} "
                    f"state={hit.state.value if hit.state is not None else 'unknown'} "
                    f"verified={verified} valid_until={valid_until} "
                    f"lines={hit.line_start}-{hit.line_end} score={hit.score:.4f}\n"
                    f"  {hit.excerpt}"
                )
            else:
                lines.append(
                    f"- session={hit.session_id} event={hit.event_index} "
                    f"kind={hit.kind} score={hit.score:.4f}\n"
                    f"  {hit.excerpt}"
                )
        if results.next_cursor is not None:
            lines.append(f"next_cursor={results.next_cursor}")
        return "\n".join(lines)

    def _list(self) -> str:
        now = datetime.now(timezone.utc)
        records = tuple(
            record
            for record in self.store.list_records(states=(MemoryState.ACTIVE,))
            if is_default_visible(record, now=now)
        )
        if not records:
            return "No active memory notes."
        lines = ["Active memory notes:"]
        for record in records:
            verified = (
                "never"
                if record.last_verified_at is None
                else record.last_verified_at.isoformat()
            )
            lines.append(
                f"- note_id={record.id} revision={record.revision} "
                f"kind={record.representation.value} path={record.path} "
                f"priority="
                f"{record.priority_hint.value if record.priority_hint else 'normal'} "
                f"updated={record.updated_at.isoformat()} verified={verified}"
            )
        return "\n".join(lines)

    async def _read(self, arguments: dict[str, Any]) -> str:
        domain = _domain(arguments.get("domain"))
        max_chars = _positive(arguments.get("max_chars"), self.default_read_chars)
        if domain is SearchDomain.MEMORY:
            path = _text(arguments, "path")
            if path:
                content = self.workspace.read(path)
                return content[:max_chars] + (
                    "\n[truncated]" if len(content) > max_chars else ""
                )
            note_id = _text(arguments, "note_id")
            line_start = _required_positive(arguments, "line_start")
            line_end = _required_positive(arguments, "line_end")
            result = self.retrieval.read_memory(
                note_id,
                line_start=line_start,
                line_end=line_end,
                max_chars=max_chars,
            )
            await asyncio.to_thread(
                self.usage.record_read,
                note_id,
                source_id="tool:memory-read",
                line_start=line_start,
                line_end=line_end,
            )
            return _render_read(result)

        session_id = _text(arguments, "session_id")
        content_hash = _text(arguments, "content_hash")
        event_index = _optional_non_negative(arguments.get("event_index"))
        if event_index is None:
            raise ValueError("event_index is required for evidence reads")
        result = self.retrieval.read_evidence(
            session_id,
            event_index,
            content_hash,
            max_chars=max_chars,
        )
        return _render_read(result)


class RememberTool:
    spec = REMEMBER_SPEC
    execution_mode = "serial"
    capability = WRITE_CAPABILITY

    def __init__(
        self,
        store: MemoryStore,
        index: MemoryIndex,
        *,
        retrieval: RetrievalService | None = None,
        mode: str,
        confirm: Confirm | None,
    ) -> None:
        self.store = store
        self.index = index
        self.retrieval = retrieval
        self.mode = mode
        self.confirm = confirm
        self.workspace = MemoryWorkspaceABI(store, index)

    async def execute(
        self,
        call_id: str,
        arguments: dict[str, Any],
        on_update: ToolUpdateCallback | None = None,
    ) -> ToolResult:
        try:
            path = _text(arguments, "path")
            content = _raw_text(arguments, "content")
            note_id = _text(arguments, "note_id")
            revision = _optional_positive(arguments.get("expected_revision"))
            priority = _priority_hint(arguments.get("priority_hint"))
            if not path or not content:
                raise ValueError("path and content are required")
            if note_id and revision is None and self.store.get(note_id) is not None:
                raise ValueError("expected_revision is required for updates")

            approved = await _approved(
                self.mode,
                self.confirm,
                f"Save memory note {note_id or path!r}?",
            )
            if not approved:
                return ToolResult("memory write was not approved", is_error=True)

            if path == "MEMORY.md":
                self.workspace.write(path, content)
                _schedule_semantic_prebuild(self.retrieval)
                return ToolResult("Saved model-maintained MEMORY.md.")
            if note_id and revision is not None:
                record = self.store.update_note(
                    note_id,
                    content,
                    expected_revision=revision,
                )
            else:
                record = self.store.create_note(
                    path,
                    content,
                    note_id=note_id or None,
                    priority_hint=priority,
                )
            if (
                note_id
                and revision is not None
                and "priority_hint" in arguments
            ):
                record = self.store.set_priority_hint(
                    record.id,
                    priority,
                    expected_revision=record.revision,
                )
            self.index.rebuild_note(self.store, record.id)
            _schedule_semantic_prebuild(self.retrieval)
            return ToolResult(
                f"Saved memory note {record.id!r} revision={record.revision} "
                f"path={record.path}."
            )
        except (InvalidRecordError, RecordNotFound, ValueError, OSError) as exc:
            return ToolResult(f"cannot save memory: {exc}", is_error=True)


class ForgetTool:
    spec = FORGET_SPEC
    execution_mode = "serial"
    capability = WRITE_CAPABILITY

    def __init__(
        self,
        store: MemoryStore,
        index: MemoryIndex,
        *,
        retrieval: RetrievalService | None = None,
        mode: str,
        confirm: Confirm | None,
    ) -> None:
        self.store = store
        self.index = index
        self.retrieval = retrieval
        self.mode = mode
        self.confirm = confirm

    async def execute(
        self,
        call_id: str,
        arguments: dict[str, Any],
        on_update: ToolUpdateCallback | None = None,
    ) -> ToolResult:
        try:
            note_id = _text(arguments, "note_id")
            revision = _required_positive(arguments, "expected_revision")
            hard = bool(arguments.get("hard"))
            reason = _text(arguments, "reason")
            approved = await _approved(
                "ask",
                self.confirm,
                f"{'Hard delete' if hard else 'Delete'} memory note {note_id!r}?",
            )
            if not approved:
                return ToolResult("memory delete was not approved", is_error=True)
            evidence = self.store.append_evidence(
                f"memory-tool-delete-{note_id}",
                f"Actor gradus:memory-tool requested deletion of {note_id}: {reason}",
                kind="memory_lifecycle",
            )
            self.store.delete_note(
                note_id,
                expected_revision=revision,
                expected_generation=self.store.generation().generation,
                actor="gradus:memory-tool",
                hard=hard,
                reason=reason,
                evidence_refs=(evidence,),
            )
            self.index.rebuild_note(self.store, note_id)
            _schedule_semantic_prebuild(self.retrieval)
            return ToolResult(
                f"{'Hard-deleted' if hard else 'Deleted'} memory note {note_id!r}."
            )
        except (InvalidRecordError, RecordNotFound, ValueError, OSError) as exc:
            return ToolResult(f"cannot delete memory: {exc}", is_error=True)


def create_memory_tools(
    store: MemoryStore,
    index: MemoryIndex,
    retrieval: RetrievalService,
    usage: UsageStore,
    *,
    mode: str,
    confirm: Confirm | None,
    default_limit: int,
    default_excerpt_chars: int,
    default_read_chars: int,
) -> list[AgentTool]:
    if mode not in {"off", "ask", "auto"}:
        raise ValueError("memory write mode must be off, ask, or auto")
    tools: list[AgentTool] = [
        MemoryTool(
            store,
            retrieval,
            usage,
            default_limit=default_limit,
            default_excerpt_chars=default_excerpt_chars,
            default_read_chars=default_read_chars,
        )
    ]
    if mode != "off":
        tools.extend(
            [
                RememberTool(
                    store,
                    index,
                    retrieval=retrieval,
                    mode=mode,
                    confirm=confirm,
                ),
                ForgetTool(
                    store,
                    index,
                    retrieval=retrieval,
                    mode=mode,
                    confirm=confirm,
                ),
            ]
        )
    return tools


def _schedule_semantic_prebuild(
    retrieval: RetrievalService | None,
) -> None:
    semantic_index = (
        retrieval.semantic_index if retrieval is not None else None
    )
    if semantic_index is None:
        return
    semantic_index.schedule_prebuild()


def _render_read(result: Any) -> str:
    marker = "\n[truncated]" if result.truncated else ""
    return (
        f"domain={result.domain.value} source={result.source_id} "
        f"lines={result.line_start}-{result.line_end} "
        f"hash={result.content_hash}\n\n{result.content}{marker}"
    )


def _domain(value: object) -> SearchDomain:
    text = str(value or "memory")
    try:
        return SearchDomain(text)
    except ValueError as exc:
        raise ValueError("domain must be memory or evidence") from exc


async def _approved(
    mode: str,
    confirm: Confirm | None,
    question: str,
) -> bool:
    if mode == "auto":
        return True
    if mode == "off":
        raise ValueError("memory writes are disabled")
    return True if confirm is None else await confirm(question)


def _text(arguments: dict[str, Any], key: str) -> str:
    value = arguments.get(key)
    return value.strip() if isinstance(value, str) else ""


def _raw_text(arguments: dict[str, Any], key: str) -> str:
    value = arguments.get(key)
    return value if isinstance(value, str) else ""


def _positive(value: object, default: int) -> int:
    if value is None:
        return default
    return _as_positive(value)


def _optional_positive(value: object) -> int | None:
    return None if value is None else _as_positive(value)


def _required_positive(arguments: dict[str, Any], key: str) -> int:
    if key not in arguments:
        raise ValueError(f"{key} is required")
    return _as_positive(arguments[key])


def _as_positive(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("value must be a positive integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be a positive integer") from exc
    if number < 1:
        raise ValueError("value must be a positive integer")
    return number


def _optional_non_negative(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("value must be a non-negative integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be a non-negative integer") from exc
    if number < 0:
        raise ValueError("value must be a non-negative integer")
    return number


def _priority_hint(value: object) -> MemoryPriority | None:
    if value is None or value == "" or value == "normal":
        return None
    if value == "pinned":
        return MemoryPriority.PINNED
    if value == "user_explicit":
        return MemoryPriority.USER_EXPLICIT
    raise ValueError("priority_hint must be normal, pinned, or user_explicit")


def _non_negative(value: object, default: int) -> int:
    number = _optional_non_negative(value)
    return default if number is None else number


def _bounded_positive(
    value: object,
    default: int,
    maximum: int,
    name: str,
) -> int:
    number = _positive(value, default)
    if number > maximum:
        raise ValueError(f"{name} exceeds the maximum of {maximum}")
    return number


def _bounded_non_negative(
    value: object,
    default: int,
    maximum: int,
    name: str,
) -> int:
    number = _non_negative(value, default)
    if number > maximum:
        raise ValueError(f"{name} exceeds the maximum of {maximum}")
    return number


def _match_mode(value: object) -> str:
    if value is None:
        return "all"
    if value not in {"all", "any"}:
        raise ValueError("match_mode must be all or any")
    return str(value)


def _optional_text(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value.strip()


def _optional_datetime(value: object, name: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be an ISO-8601 datetime")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO-8601 datetime") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must include a timezone")
    return parsed


def _optional_string_list(value: object, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{name} must be a string list")
    return tuple(dict.fromkeys(item.strip() for item in value))
