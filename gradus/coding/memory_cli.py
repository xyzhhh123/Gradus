"""Command-line management for the rebuilt Gradus memory core."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from mneme import (
    EvidenceIndex,
    GenerationConflict,
    MemoryIndex,
    MemoryPriority,
    MemoryScope,
    MemoryState,
    MemoryStore,
    RetrievalService,
    ScopeWorkspace,
    SearchDomain,
    SearchRequest,
    UsageStore,
    is_default_visible,
    scope_directory,
)
from .memory_context import memory_home, project_scope_id
from .memory_context import _build_semantic_index


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="gradus-memory",
        description="Inspect and manage Gradus persistent memory.",
    )
    parser.add_argument("--workspace", default=".", help="Project workspace.")
    parser.add_argument("--home", help="Mneme memory root (default: Gradus memory root).")
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="Create one memory note.")
    add.add_argument("note_id")
    add.add_argument("--path", required=True)
    add.add_argument("--content", required=True)
    add.add_argument(
        "--priority",
        choices=("normal", "pinned", "user_explicit"),
        default="normal",
    )

    commands.add_parser("list", help="List active notes.")

    search = commands.add_parser("search", help="Search memory or evidence.")
    search.add_argument("query")
    search.add_argument(
        "--domain",
        choices=("memory", "evidence"),
        default="memory",
    )
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--excerpt-chars", type=int, default=600)

    read = commands.add_parser("read", help="Read a note line range.")
    read.add_argument("note_id")
    read.add_argument("--line-start", type=int, default=1)
    read.add_argument("--line-end", type=int)
    read.add_argument("--max-chars", type=int, default=4_000)

    edit = commands.add_parser("edit", help="Replace a note body.")
    edit.add_argument("note_id")
    edit.add_argument("--content", required=True)
    edit.add_argument("--expected-revision", type=int)

    delete = commands.add_parser("delete", help="Delete a note.")
    delete.add_argument("note_id")
    delete.add_argument("--expected-revision", type=int)
    delete.add_argument("--hard", action="store_true")
    delete.add_argument("--yes", action="store_true")

    verify = commands.add_parser("verify", help="Verify hashes and rebuild indexes.")
    verify.add_argument("note_id")

    priority = commands.add_parser("priority", help="Set Bootstrap priority.")
    priority.add_argument("note_id")
    priority.add_argument(
        "priority_hint",
        choices=("normal", "pinned", "user_explicit"),
    )
    priority.add_argument("--expected-revision", type=int)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        services = _services(args.workspace, args.home)
        if args.command == "add":
            record = services.store.create_note(
                args.path,
                args.content,
                note_id=args.note_id,
                priority_hint=_priority(args.priority),
            )
            services.index.rebuild_note(services.store, record.id)
            _schedule_semantic_prebuild(services)
            print(
                f"created {record.id!r} revision={record.revision} path={record.path}"
            )
            return 0
        if args.command == "list":
            now = datetime.now(timezone.utc)
            records = tuple(
                record
                for record in services.store.list_records(
                    states=(MemoryState.ACTIVE,)
                )
                if is_default_visible(record, now=now)
            )
            if not records:
                print("No active memory notes.")
            for record in records:
                print(
                    f"{record.id}\trevision={record.revision}\t"
                    f"path={record.path}\tupdated={record.updated_at.isoformat()}"
                )
            return 0
        if args.command == "search":
            results = services.retrieval.search(
                SearchRequest(
                    query=args.query,
                    domain=SearchDomain(args.domain),
                    limit=args.limit,
                    excerpt_chars=args.excerpt_chars,
                )
            )
            if not results.hits:
                print("No results.")
            for hit in results.hits:
                if hit.domain is SearchDomain.MEMORY:
                    print(
                        f"{hit.note_id}\t{hit.path}:{hit.line_start}-{hit.line_end}"
                        f"\t{hit.excerpt}"
                    )
                else:
                    print(
                        f"{hit.session_id}#event-{hit.event_index}"
                        f"\t{hit.excerpt}"
                    )
            return 0
        if args.command == "read":
            record = services.store.get(args.note_id)
            if record is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            content = services.store.read_note(args.note_id)
            lines = content.splitlines()
            end = args.line_end or len(lines)
            selected = "\n".join(lines[args.line_start - 1 : end])
            if args.max_chars > 0:
                selected = selected[: args.max_chars]
            print(selected)
            return 0
        if args.command == "edit":
            current = services.store.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            updated = services.store.update_note(
                args.note_id,
                args.content,
                expected_revision=revision,
            )
            services.index.rebuild_note(services.store, args.note_id)
            _schedule_semantic_prebuild(services)
            print(f"updated {updated.id!r} to revision {updated.revision}")
            return 0
        if args.command == "delete":
            if not args.yes:
                print("Refusing to delete without --yes.", file=sys.stderr)
                return 2
            current = services.store.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            evidence = services.store.append_evidence(
                f"cli-memory-delete-{args.note_id}",
                (
                    f"Actor cli requested delete of {args.note_id}; "
                    "reason=cli=delete"
                ),
                kind="memory_lifecycle",
            )
            services.store.delete_note(
                args.note_id,
                expected_revision=revision,
                expected_generation=services.store.generation().generation,
                actor="cli",
                hard=args.hard,
                reason="cli=delete",
                evidence_refs=(evidence,),
            )
            services.index.rebuild_note(services.store, args.note_id)
            _schedule_semantic_prebuild(services)
            print(f"deleted {args.note_id!r}")
            return 0
        if args.command == "verify":
            current = services.store.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            services.store.verify_note(
                args.note_id,
                expected_revision=current.revision,
            )
            services.index.rebuild(services.store)
            services.evidence_index.rebuild()
            print(f"verified {args.note_id!r}")
            return 0
        if args.command == "priority":
            current = services.store.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            record = services.store.set_priority_hint(
                args.note_id,
                _priority(args.priority_hint),
                expected_revision=revision,
            )
            services.index.rebuild_note(services.store, record.id)
            print(
                f"priority {record.id!r}="
                f"{record.priority_hint.value if record.priority_hint else 'normal'}"
            )
            return 0
    except (
        OSError,
        UnicodeError,
        ValueError,
        KeyError,
        GenerationConflict,
    ) as exc:
        print(f"memory error: {exc}", file=sys.stderr)
        return 1
    return 2


def cli() -> None:
    raise SystemExit(main())


def _schedule_semantic_prebuild(services: _Services) -> None:
    semantic_index = services.retrieval.semantic_index
    if semantic_index is not None:
        semantic_index.schedule_prebuild()


def _priority(value: str) -> MemoryPriority | None:
    if value == "normal":
        return None
    if value == "pinned":
        return MemoryPriority.PINNED
    if value == "user_explicit":
        return MemoryPriority.USER_EXPLICIT
    raise ValueError("unknown memory priority")


class _Services:
    def __init__(
        self,
        store: MemoryStore,
        index: MemoryIndex,
        evidence_index: EvidenceIndex,
        retrieval: RetrievalService,
        usage: UsageStore,
    ) -> None:
        self.store = store
        self.index = index
        self.evidence_index = evidence_index
        self.retrieval = retrieval
        self.usage = usage


def _services(workspace: str, home: str | None) -> _Services:
    root = Path(workspace).expanduser().resolve()
    scope_id = project_scope_id(root)
    home_root = Path(home).expanduser().resolve() if home else memory_home()
    scope_root = scope_directory(home_root, MemoryScope.PROJECT, scope_id)
    workspace_layout = ScopeWorkspace(scope_root)
    store = MemoryStore(workspace_layout, MemoryScope.PROJECT, scope_id)
    index = MemoryIndex(workspace_layout)
    evidence_index = EvidenceIndex(workspace_layout)
    usage = UsageStore(workspace_layout)
    index.rebuild(store)
    evidence_index.rebuild()
    semantic_index = _build_semantic_index(
        workspace_layout,
        store,
        index,
        evidence_index,
    )
    return _Services(
        store,
        index,
        evidence_index,
        RetrievalService(
            store,
            index,
            evidence_index,
            semantic_index=semantic_index,
        ),
        usage,
    )
