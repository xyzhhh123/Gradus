"""Tools for searching, reading, writing, and forgetting durable memory."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...agent.base import AgentTool, ToolUpdateCallback
from ...agent.types import ToolCapability, ToolResult
from ...ai.base import ToolSpec
from mneme import (
    GenerationConflict,
    InvalidRecordError,
    MemoryKind,
    MemoryPriority,
    MemoryState,
    MemorySource,
    MemorySourceKind,
    MemorySourceStatus,
    MnemeRuntime,
    RecordNotFound,
    SearchDomain,
    SearchRequest,
    representation_for_path,
)
from ..memory_context import _source_observation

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
            "policy": {
                "type": "object",
                "description": (
                    "Optional per-call retrieval controls. Call "
                    "memory_help('retrieval') before using unfamiliar fields."
                ),
                "additionalProperties": True,
            },
        },
        "required": ["operation"],
        "additionalProperties": False,
    },
)

MEMORY_HELP_SPEC = ToolSpec(
    name="memory_help",
    description=(
        "Discover Mneme memory capabilities and optional tuning parameters. "
        "Call without a topic for a compact overview, or query retrieval, "
        "dreaming, or examples when the default behavior is insufficient."
    ),
    parameters={
        "type": "object",
        "properties": {
            "topic": {
                "type": "string",
                "description": (
                    "Optional help topic: retrieval, dreaming, examples, "
                    "or capabilities."
                ),
            },
        },
        "additionalProperties": False,
    },
)

MEMORY_PROMOTE_SPEC = ToolSpec(
    name="memory_promote",
    description=(
        "Create or update a durable topic, wiki, or playbook representation "
        "from active source Notes. Source Notes remain unchanged and the "
        "derivation keeps their revision, hash, and evidence."
    ),
    parameters={
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": ["topic", "wiki", "playbook"],
            },
            "title": {"type": "string"},
            "content": {"type": "string"},
            "source_note_ids": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 32,
            },
            "slug": {"type": "string"},
            "note_id": {
                "type": "string",
                "description": (
                    "Existing representation ID for an update; omit to create."
                ),
            },
            "expected_revision": {"type": "integer", "minimum": 1},
            "reason": {"type": "string"},
        },
        "required": ["kind", "title", "content", "source_note_ids"],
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
            "sources": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "kind": {
                            "type": "string",
                            "enum": [
                                "file",
                                "config",
                                "evidence",
                                "url",
                                "command",
                            ],
                        },
                        "locator": {"type": "string"},
                        "fingerprint": {"type": "string"},
                        "volatility": {
                            "type": "string",
                            "enum": ["volatile", "stable", "evergreen"],
                        },
                    },
                    "required": ["kind", "locator"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["path", "content"],
        "additionalProperties": False,
    },
)

FORGET_SPEC = ToolSpec(
    name="forget",
    description=(
        "Archive, restore, or delete a durable memory note. Prefer archive for "
        "obsolete memories that may need recovery. Soft delete preserves "
        "revision history; hard delete removes body text and revisions."
    ),
    parameters={
        "type": "object",
        "properties": {
            "note_id": {"type": "string"},
            "expected_revision": {"type": "integer", "minimum": 1},
            "hard": {"type": "boolean"},
            "reason": {"type": "string"},
            "action": {
                "type": "string",
                "enum": ["delete", "archive", "restore"],
            },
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
        runtime: MnemeRuntime,
        *,
        default_limit: int,
        default_excerpt_chars: int,
        default_read_chars: int,
    ) -> None:
        self.runtime = runtime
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
                entries = self.runtime.list_workspace(path)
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
                2_147_483_647,
                "cursor",
            ),
            match_mode=match_mode,
            path_prefix=path_prefix,
            after=after,
            before=before,
            session_ids=session_ids,
        )
        policy = _optional_policy(arguments.get("policy"))
        results = self.runtime.search(request, policy=policy)
        if not results.hits:
            return (
                f"No {domain.value} results for {query!r}. "
                "If this is unexpected, call memory_help('retrieval') "
                "before retrying with tuned policy."
            )
        if domain is SearchDomain.MEMORY:
            note_ids = tuple(
                dict.fromkeys(
                    hit.note_id for hit in results.hits if hit.note_id
                )
            )
            if note_ids:
                await asyncio.to_thread(
                    self.runtime.record_retrieval,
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
            if _has_relation_signal(results):
                lines.append(
                    "relation_page_truncated_hint=If this page misses linked "
                    "or multi-hop records, call memory_help('retrieval') and "
                    "consider graph_route_limit, relation_seed_limit, or "
                    "maximum_candidates."
                )
        if policy:
            lines.append(
                "effective_policy_overrides="
                + json.dumps(policy, ensure_ascii=False, sort_keys=True)
            )
        return "\n".join(lines)

    def _list(self) -> str:
        now = datetime.now(timezone.utc)
        records = self.runtime.visible_records(now=now)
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
                content = self.runtime.read_workspace(path)
                return content[:max_chars] + (
                    "\n[truncated]" if len(content) > max_chars else ""
                )
            note_id = _text(arguments, "note_id")
            line_start = _required_positive(arguments, "line_start")
            line_end = _required_positive(arguments, "line_end")
            result = self.runtime.read_memory(
                note_id,
                line_start=line_start,
                line_end=line_end,
                max_chars=max_chars,
            )
            await asyncio.to_thread(
                self.runtime.record_read,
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
        result = self.runtime.read_evidence(
            session_id,
            event_index,
            content_hash,
            max_chars=max_chars,
        )
        return _render_read(result)


class MemoryHelpTool:
    spec = MEMORY_HELP_SPEC
    execution_mode = "parallel"
    capability = MEMORY_CAPABILITY

    def __init__(self, runtime: MnemeRuntime) -> None:
        self.runtime = runtime

    async def execute(
        self,
        call_id: str,
        arguments: dict[str, Any],
        on_update: ToolUpdateCallback | None = None,
    ) -> ToolResult:
        try:
            topic = _text(arguments, "topic").casefold()
            if not topic or topic in {"capabilities", "memory"}:
                payload: dict[str, object] = {
                    "capabilities": {
                        "memory.search": (
                            "Search memory or evidence; result anchors can be "
                            "read with the same tool."
                        ),
                        "memory.list": "List active, non-conflicted memory.",
                        "memory.read": "Read an exact memory or evidence span.",
                        "remember": "Create or update a durable page.",
                        "forget": "Archive, restore, soft delete, or hard delete.",
                        "memory_promote": (
                            "Create a topic/wiki/playbook from source Notes while "
                            "retaining derivation provenance."
                        ),
                    },
                    "policyGroups": self.runtime.policy_help()["groups"],
                    "next": (
                        "Use defaults first. Query a policy group only after "
                        "a concrete recall, latency, or synthesis limitation."
                    ),
                }
            elif topic in {"retrieval", "dreaming"}:
                payload = self.runtime.policy_help(topic)
            elif topic == "examples":
                payload = {
                    "retrieval": {
                        "default": "search without policy",
                        "more_recall": {
                            "policy": {
                                "maximum_candidates": 300,
                                "neighbor_limit": 8,
                                "route_budgets": {
                                    "memory_graph": 16,
                                },
                            }
                        },
                        "rerank": {
                            "policy": {
                                "rerank_enabled": True,
                                "rerank_top_n": 32,
                                "rerank_fail_open": True,
                            }
                        },
                    },
                    "scope": {
                        "policy": {
                            "max_related_pages": 12,
                            "max_related_input_chars": 16000,
                        }
                    },
                    "promotion": {
                        "kind": "topic",
                        "title": "Package management",
                        "source_note_ids": ["package-manager", "lockfile"],
                        "content": "# Package management\n\nSynthesize the Notes.",
                    },
                    "rule": (
                        "Change one or two fields at a time and compare against "
                        "the default result."
                    ),
                }
            else:
                raise ValueError(
                    "topic must be retrieval, dreaming, examples, "
                    "capabilities, or omitted"
                )
            return ToolResult(
                json.dumps(
                    payload,
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
        except (ValueError, InvalidRecordError) as exc:
            return ToolResult(f"memory help error: {exc}", is_error=True)


class MemoryPromoteTool:
    spec = MEMORY_PROMOTE_SPEC
    execution_mode = "serial"
    capability = WRITE_CAPABILITY

    def __init__(
        self,
        runtime: MnemeRuntime,
        *,
        mode: str,
        confirm: Confirm | None,
    ) -> None:
        self.runtime = runtime
        self.mode = mode
        self.confirm = confirm

    async def execute(
        self,
        call_id: str,
        arguments: dict[str, Any],
        on_update: ToolUpdateCallback | None = None,
    ) -> ToolResult:
        try:
            raw_kind = _text(arguments, "kind")
            if raw_kind not in {"topic", "wiki", "playbook"}:
                raise ValueError("kind must be topic, wiki, or playbook")
            kind = MemoryKind(raw_kind)
            title = _text(arguments, "title")
            content = _raw_text(arguments, "content")
            source_note_ids = _optional_string_list(
                arguments.get("source_note_ids"),
                "source_note_ids",
            )
            note_id = _text(arguments, "note_id") or None
            revision = _optional_positive(arguments.get("expected_revision"))
            if not title or not content or not source_note_ids:
                raise ValueError(
                    "title, content, and source_note_ids are required"
                )
            if note_id is not None and revision is None:
                raise ValueError(
                    "expected_revision is required for a promotion update"
                )
            approved = await _approved(
                self.mode,
                self.confirm,
                f"Promote {len(source_note_ids)} Note(s) into a {kind.value}?",
            )
            if not approved:
                return ToolResult(
                    "memory promotion was not approved",
                    is_error=True,
                )
            result = await asyncio.to_thread(
                self.runtime.promote,
                kind=kind,
                title=title,
                content=content,
                source_note_ids=source_note_ids,
                slug=_text(arguments, "slug") or None,
                note_id=note_id,
                expected_revision=revision,
                reason=_text(arguments, "reason") or "model promotion",
            )
            return ToolResult(
                f"Promoted {len(source_note_ids)} source Note(s) to "
                f"{kind.value} {result.note_ids[0]!r}."
            )
        except (
            InvalidRecordError,
            RecordNotFound,
            ValueError,
            OSError,
        ) as exc:
            return ToolResult(
                f"cannot promote memory: {exc}; "
                "call memory_help('examples') for promotion context",
                is_error=True,
            )


class RememberTool:
    spec = REMEMBER_SPEC
    execution_mode = "serial"
    capability = WRITE_CAPABILITY

    def __init__(
        self,
        runtime: MnemeRuntime,
        *,
        project_root: Path | None = None,
        mode: str,
        confirm: Confirm | None,
    ) -> None:
        self.runtime = runtime
        self.project_root = project_root
        self.mode = mode
        self.confirm = confirm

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
            sources_provided = "sources" in arguments
            prepared_sources = self._prepare_sources(
                arguments.get("sources")
            )
            if not path or not content:
                raise ValueError("path and content are required")
            if path == "MEMORY.md" and prepared_sources:
                raise ValueError(
                    "MEMORY.md cannot use project source descriptors"
                )
            if (
                path != "MEMORY.md"
                and representation_for_path(path) is not MemoryKind.NOTE
            ):
                raise ValueError(
                    "non-Note representations must be created or updated "
                    "through memory_promote so source derivations are retained"
                )
            if (
                note_id
                and revision is None
                and self.runtime.get(note_id) is not None
            ):
                raise ValueError("expected_revision is required for updates")

            approved = await _approved(
                self.mode,
                self.confirm,
                f"Save memory note {note_id or path!r}?",
            )
            if not approved:
                return ToolResult("memory write was not approved", is_error=True)

            if path == "MEMORY.md":
                self.runtime.write_workspace(path, content)
                return ToolResult("Saved model-maintained MEMORY.md.")
            if note_id and revision is not None:
                if self.runtime.get(note_id) is None:
                    raise RecordNotFound(
                        f"memory note {note_id!r} was not found"
                    )
                record = self.runtime.update_memory(
                    note_id,
                    content,
                    expected_revision=revision,
                    sources=(
                        prepared_sources if sources_provided else None
                    ),
                )
            else:
                record = self.runtime.create_memory(
                    path,
                    content,
                    representation=representation_for_path(path),
                    note_id=note_id or None,
                    priority_hint=priority,
                    sources=(
                        prepared_sources if sources_provided else ()
                    ),
                )
            if (
                note_id
                and revision is not None
                and "priority_hint" in arguments
            ):
                record = self.runtime.set_priority_hint(
                    record.id,
                    priority,
                    expected_revision=record.revision,
                )
            return ToolResult(
                f"Saved memory note {record.id!r} revision={record.revision} "
                f"path={record.path}."
            )
        except (InvalidRecordError, RecordNotFound, ValueError, OSError) as exc:
            return ToolResult(f"cannot save memory: {exc}", is_error=True)

    def _prepare_sources(
        self,
        raw_sources: object,
    ) -> tuple[MemorySource, ...]:
        if raw_sources is None:
            return ()
        if not isinstance(raw_sources, list):
            raise ValueError("sources must be an array")
        if raw_sources and self.project_root is None:
            raise ValueError("project root is unavailable for source checks")
        existing: dict[
            tuple[MemorySourceKind, str],
            MemorySource,
        ] = {}
        checked_at = datetime.now(timezone.utc)
        for item in raw_sources:
            if not isinstance(item, dict):
                raise ValueError("each source must be an object")
            kind_value = item.get("kind")
            locator = item.get("locator")
            fingerprint = item.get("fingerprint")
            volatility = item.get("volatility", "stable")
            if kind_value not in {
                "file",
                "config",
                "evidence",
                "url",
                "command",
            }:
                raise ValueError(
                    "source kind must be file, config, evidence, url, or command"
                )
            if not isinstance(locator, str) or not locator.strip():
                raise ValueError("source locator is required")
            if fingerprint is not None and not isinstance(fingerprint, str):
                raise ValueError("source fingerprint must be a string")
            if volatility not in {"volatile", "stable", "evergreen"}:
                raise ValueError(
                    "source volatility must be volatile, stable, or evergreen"
                )
            kind = MemorySourceKind(kind_value)
            probe = MemorySource(
                note_id="pending",
                kind=kind,
                locator=locator,
                fingerprint=fingerprint or "unchecked",
            )
            observation = _source_observation(
                self.project_root,
                probe,
                evidence_hash_lookup=self.runtime.evidence_content_hash,
            )
            if observation is not None and observation.error:
                raise ValueError(
                    f"source {locator!r}: {observation.error}"
                )
            observed = (
                observation.fingerprint
                if observation is not None and observation.found
                else None
            )
            if (
                fingerprint
                and observed
                and fingerprint != observed
            ):
                raise ValueError(
                    f"source {locator!r} fingerprint does not match "
                    "the observed value"
                )
            observed = fingerprint or observed
            if not observed:
                raise ValueError(f"source {locator!r} was not found")
            identity = (kind, locator)
            if identity in existing:
                raise ValueError(
                    f"source {kind.value}:{locator!r} is duplicated"
                )
            existing[identity] = MemorySource(
                note_id="pending",
                kind=kind,
                locator=locator,
                fingerprint=observed,
                status=(
                    MemorySourceStatus.CURRENT
                    if observation is not None and observation.found
                    else MemorySourceStatus.UNCHECKED
                ),
                checked_at=(
                    checked_at
                    if observation is not None and observation.found
                    else None
                ),
                check_interval_seconds={
                    "volatile": 60,
                    "stable": 900,
                    "evergreen": 3_600,
                }[volatility],
                details=(
                    None if observation is None else observation.details
                ),
            )
        return tuple(existing.values())


class ForgetTool:
    spec = FORGET_SPEC
    execution_mode = "serial"
    capability = WRITE_CAPABILITY

    def __init__(
        self,
        runtime: MnemeRuntime,
        *,
        mode: str,
        confirm: Confirm | None,
    ) -> None:
        self.runtime = runtime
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
            action = _text(arguments, "action") or "delete"
            if action not in {"delete", "archive", "restore"}:
                raise ValueError(
                    "action must be delete, archive, or restore"
                )
            approved = await _approved(
                "ask",
                self.confirm,
                (
                    f"Restore memory note {note_id!r}?"
                    if action == "restore"
                    else f"Archive memory note {note_id!r}?"
                    if action == "archive"
                    else f"{'Hard delete' if hard else 'Delete'} "
                    f"memory note {note_id!r}?"
                ),
            )
            if not approved:
                return ToolResult(
                    f"memory {action} was not approved",
                    is_error=True,
                )
            evidence = self.runtime.append_evidence(
                f"memory-tool-{action}-{note_id}",
                (
                    f"Actor gradus:memory-tool requested {action} of "
                    f"{note_id}: {reason}"
                ),
                kind="memory_lifecycle",
            )
            if action in {"archive", "restore"}:
                target = (
                    MemoryState.ARCHIVED
                    if action == "archive"
                    else MemoryState.ACTIVE
                )
                self.runtime.transition(
                    note_id,
                    target,
                    expected_revision=revision,
                    expected_generation=(
                        self.runtime.status().generation
                    ),
                    actor="gradus:memory-tool",
                    reason=reason,
                    evidence_refs=(evidence,),
                )
                return ToolResult(
                    f"{action.title()}d memory note {note_id!r}."
                )
            self.runtime.forget(
                note_id,
                expected_revision=revision,
                expected_generation=self.runtime.status().generation,
                actor="gradus:memory-tool",
                hard=hard,
                reason=reason,
                evidence_refs=(evidence,),
            )
            return ToolResult(
                f"{'Hard-deleted' if hard else 'Deleted'} memory note {note_id!r}."
            )
        except (InvalidRecordError, RecordNotFound, ValueError, OSError) as exc:
            return ToolResult(f"cannot delete memory: {exc}", is_error=True)


def create_memory_tools(
    runtime: MnemeRuntime,
    *,
    project_root: Path | None = None,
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
            runtime,
            default_limit=default_limit,
            default_excerpt_chars=default_excerpt_chars,
            default_read_chars=default_read_chars,
        )
    ]
    if mode != "off":
        tools.extend(
            [
                RememberTool(
                    runtime,
                    project_root=project_root,
                    mode=mode,
                    confirm=confirm,
                ),
                ForgetTool(
                    runtime,
                    mode=mode,
                    confirm=confirm,
                ),
                MemoryPromoteTool(
                    runtime,
                    mode=mode,
                    confirm=confirm,
                ),
            ]
        )
    tools.append(MemoryHelpTool(runtime))
    return tools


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


def _optional_policy(value: object) -> dict[str, object] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("policy must be an object")
    if not value:
        return None
    return {
        str(key): item
        for key, item in value.items()
    }


def _has_relation_signal(results: object) -> bool:
    relation_routes = {
        "memory_graph",
        "memory_hierarchy",
        "evidence_hierarchy",
    }
    relation_hit_ids = {
        hit.source_id
        for hit in results.hits
        if any(
            contribution.route in relation_routes
            for contribution in hit.routes
        )
    }
    return len(relation_hit_ids) >= 2 or any(
        diagnostic.route in relation_routes
        and (diagnostic.candidate_count or 0) >= 2
        for diagnostic in results.route_diagnostics
    )
