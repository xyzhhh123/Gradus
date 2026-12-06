"""Command-line management for the rebuilt Gradus memory core."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from mneme import (
    DreamingPolicy,
    GenerationConflict,
    MemoryConflictStatus,
    MemoryPolicies,
    MemoryPriority,
    MnemeRuntime,
    ProviderBindings,
    RetrievalPolicy,
    RuntimeConfig,
    ScopeOwnerKind,
    ScopeRequest,
    build_mneme,
    MemorySource,
    MemorySourceKind,
    MemorySourceStatus,
    MemoryState,
    SearchDomain,
    SearchRequest,
    representation_for_path,
    scope_directory,
)
from .memory_context import (
    _source_observation,
    _build_embedding_provider,
    GradusScopeResolver,
    memory_home,
)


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

    archive = commands.add_parser("archive", help="Archive a note.")
    archive.add_argument("note_id")
    archive.add_argument("--expected-revision", type=int)
    archive.add_argument("--yes", action="store_true")

    restore = commands.add_parser("restore", help="Restore an archived/stale note.")
    restore.add_argument("note_id")
    restore.add_argument("--expected-revision", type=int)

    supersede = commands.add_parser(
        "supersede",
        help="Mark one note superseded by another active note.",
    )
    supersede.add_argument("note_id")
    supersede.add_argument("successor_id")
    supersede.add_argument("--expected-revision", type=int)
    supersede.add_argument("--reason", default="superseded by CLI")

    source_add = commands.add_parser(
        "source-add",
        help="Register a file/config source for a note.",
    )
    source_add.add_argument("note_id")
    source_add.add_argument(
        "kind",
        choices=("file", "config", "evidence", "url", "command"),
    )
    source_add.add_argument("locator")
    source_add.add_argument("--fingerprint")
    source_add.add_argument("--interval", type=int, default=900)

    sources = commands.add_parser("sources", help="List sources for a note.")
    sources.add_argument("note_id")

    commands.add_parser(
        "check-sources",
        help="Check registered file/config sources and mark changed notes stale.",
    )
    retry_rebuilds = commands.add_parser(
        "retry-rebuilds",
        help="Reset failed representation rebuilds to pending.",
    )
    retry_rebuilds.add_argument("--derived-note-id")

    conflicts = commands.add_parser(
        "conflicts",
        help="List durable memory conflicts.",
    )
    conflicts.add_argument("--all", action="store_true")

    resolve_conflict = commands.add_parser(
        "resolve-conflict",
        help="Resolve or dismiss a durable memory conflict.",
    )
    resolve_conflict.add_argument("conflict_id")
    resolve_conflict.add_argument("resolution")
    resolve_conflict.add_argument("--dismiss", action="store_true")
    resolve_conflict.add_argument("--supersede")
    resolve_conflict.add_argument("--by")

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
            record = services.runtime.create_memory(
                args.path,
                args.content,
                representation=representation_for_path(args.path),
                note_id=args.note_id,
                priority_hint=_priority(args.priority),
            )
            print(
                f"created {record.id!r} revision={record.revision} path={record.path}"
            )
            return 0
        if args.command == "list":
            now = datetime.now(timezone.utc)
            records = services.runtime.visible_records(now=now)
            if not records:
                print("No active memory notes.")
            for record in records:
                print(
                    f"{record.id}\trevision={record.revision}\t"
                    f"path={record.path}\tupdated={record.updated_at.isoformat()}"
                )
            return 0
        if args.command == "search":
            results = services.runtime.search(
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
            record = services.runtime.get(args.note_id)
            if record is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            content = services.runtime.read_memory_content(args.note_id)
            lines = content.splitlines()
            end = args.line_end or len(lines)
            selected = "\n".join(lines[args.line_start - 1 : end])
            if args.max_chars > 0:
                selected = selected[: args.max_chars]
            print(selected)
            return 0
        if args.command == "edit":
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            updated = services.runtime.update_memory(
                args.note_id,
                args.content,
                expected_revision=revision,
            )
            print(f"updated {updated.id!r} to revision {updated.revision}")
            return 0
        if args.command == "delete":
            if not args.yes:
                print("Refusing to delete without --yes.", file=sys.stderr)
                return 2
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            evidence = services.runtime.append_evidence(
                f"cli-memory-delete-{args.note_id}",
                (
                    f"Actor cli requested delete of {args.note_id}; "
                    "reason=cli=delete"
                ),
                kind="memory_lifecycle",
            )
            services.runtime.forget(
                args.note_id,
                expected_revision=revision,
                expected_generation=services.runtime.status().generation,
                actor="cli",
                hard=args.hard,
                reason="cli=delete",
                evidence_refs=(evidence,),
            )
            print(f"deleted {args.note_id!r}")
            return 0
        if args.command == "archive":
            if not args.yes:
                print("Refusing to archive without --yes.", file=sys.stderr)
                return 2
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            evidence = services.runtime.append_evidence(
                f"cli-memory-archive-{args.note_id}",
                (
                    f"Actor cli requested archive of {args.note_id}; "
                    "reason=cli=archive"
                ),
                kind="memory_lifecycle",
            )
            archived = services.runtime.transition(
                args.note_id,
                MemoryState.ARCHIVED,
                expected_revision=revision,
                expected_generation=services.runtime.status().generation,
                actor="cli",
                reason="cli=archive",
                evidence_refs=(evidence,),
            )
            print(f"archived {args.note_id!r}")
            return 0
        if args.command == "restore":
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            evidence = services.runtime.append_evidence(
                f"cli-memory-restore-{args.note_id}",
                (
                    f"Actor cli requested restore of {args.note_id}; "
                    "reason=cli=restore"
                ),
                kind="memory_lifecycle",
            )
            restored = services.runtime.transition(
                args.note_id,
                MemoryState.ACTIVE,
                expected_revision=revision,
                actor="cli",
                reason="cli=restore",
                evidence_refs=(evidence,),
            )
            print(f"restored {args.note_id!r}")
            return 0
        if args.command == "supersede":
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            evidence = services.runtime.append_evidence(
                f"cli-memory-supersede-{args.note_id}",
                (
                    f"Actor cli superseded {args.note_id} with "
                    f"{args.successor_id}; reason={args.reason}"
                ),
                kind="memory_lifecycle",
            )
            superseded = services.runtime.supersede(
                args.note_id,
                args.successor_id,
                expected_revision=revision,
                expected_generation=services.runtime.status().generation,
                actor="cli",
                reason=args.reason,
                evidence_refs=(evidence,),
            )
            print(
                f"superseded {args.note_id!r} with {args.successor_id!r}"
            )
            return 0
        if args.command == "source-add":
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            kind = MemorySourceKind(args.kind)
            observation = _source_observation(
                Path(args.workspace).expanduser().resolve(),
                MemorySource(
                    note_id=args.note_id,
                    kind=kind,
                    locator=args.locator,
                    fingerprint=args.fingerprint or "unchecked",
                ),
                evidence_hash_lookup=services.runtime.evidence_content_hash,
            )
            if observation is not None and observation.error:
                raise ValueError(
                    f"source {args.locator!r}: {observation.error}"
                )
            observed = (
                observation.fingerprint
                if observation is not None and observation.found
                else None
            )
            if (
                args.fingerprint
                and observed
                and args.fingerprint != observed
            ):
                raise ValueError(
                    "source fingerprint does not match the observed value"
                )
            fingerprint = args.fingerprint or observed
            if not fingerprint:
                raise ValueError(
                    "source must exist or --fingerprint must be provided"
                )
            checked_at = datetime.now(timezone.utc)
            source = MemorySource(
                note_id=args.note_id,
                kind=kind,
                locator=args.locator,
                fingerprint=fingerprint,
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
                check_interval_seconds=args.interval,
                details=(
                    None if observation is None else observation.details
                ),
            )
            existing = tuple(
                source
                for source in services.runtime.sources(args.note_id)
                if not (
                    source.kind is kind
                    and source.locator == args.locator
                )
            )
            services.runtime.replace_sources(
                args.note_id,
                (*existing, source),
                expected_revision=current.revision,
            )
            print(
                f"source {kind.value}:{args.locator!r} registered for "
                f"{args.note_id!r}"
            )
            return 0
        if args.command == "sources":
            for source in services.runtime.sources(args.note_id):
                print(
                    f"{source.kind.value}\t{source.status.value}\t"
                    f"{source.locator}\t{source.fingerprint}"
                )
            return 0
        if args.command == "check-sources":
            result = services.runtime.check_sources(force=True)
            print(
                f"checked={result.checked} skipped={result.skipped} "
                f"stale_notes={len(result.stale_notes)} "
                f"pending_derivations={len(result.pending_derivations)}"
            )
            return 0
        if args.command == "retry-rebuilds":
            count = services.runtime.retry_rebuilds(
                args.derived_note_id,
            )
            print(f"requeued={count}")
            return 0
        if args.command == "conflicts":
            records = services.runtime.conflicts(
                status=None
                if args.all
                else MemoryConflictStatus.OPEN
            )
            for conflict in records:
                print(
                    f"{conflict.conflict_id}\t{conflict.status.value}\t"
                    f"{','.join(conflict.note_ids)}\t{conflict.reason}"
                )
            return 0
        if args.command == "resolve-conflict":
            existing = next(
                (
                    item
                    for item in services.runtime.conflicts()
                    if item.conflict_id == args.conflict_id
                ),
                None,
            )
            if existing is None:
                raise ValueError(
                    f"memory conflict {args.conflict_id!r} was not found"
                )
            if args.supersede or args.by:
                if not args.supersede or not args.by:
                    raise ValueError(
                        "--supersede and --by must be provided together"
                    )
                if {
                    args.supersede,
                    args.by,
                } - set(existing.note_ids):
                    raise ValueError(
                        "supersede notes must belong to the conflict"
                    )
                current = services.runtime.get(args.supersede)
                if current is None:
                    raise ValueError(
                        f"memory note {args.supersede!r} was not found"
                    )
                evidence = services.runtime.append_evidence(
                    f"cli-conflict-resolve-{args.conflict_id}",
                    (
                        f"Actor cli resolved conflict {args.conflict_id} by "
                        f"superseding {args.supersede} with {args.by}; "
                        f"reason={args.resolution}"
                    ),
                    kind="memory_conflict",
                )
                conflict, _updated = (
                    services.runtime.resolve_conflict_with_supersede(
                        args.conflict_id,
                        superseded_note_id=args.supersede,
                        successor_note_id=args.by,
                        expected_revision=current.revision,
                        expected_generation=(
                            services.runtime.status().generation
                        ),
                        resolution=args.resolution,
                        actor="cli",
                        evidence_refs=(evidence,),
                    )
                )
                print(
                    f"{conflict.conflict_id}="
                    f"{conflict.status.value}"
                )
                return 0
            conflict = services.runtime.resolve_conflict(
                args.conflict_id,
                resolution=args.resolution,
                status=(
                    MemoryConflictStatus.DISMISSED
                    if args.dismiss
                    else MemoryConflictStatus.RESOLVED
                ),
                actor="cli",
                details={
                    "supersede": args.supersede,
                    "by": args.by,
                },
            )
            print(
                f"{conflict.conflict_id}="
                f"{conflict.status.value}"
            )
            return 0
        if args.command == "verify":
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            services.runtime.verify(
                args.note_id,
                expected_revision=current.revision,
            )
            services.runtime.rebuild_indexes()
            print(f"verified {args.note_id!r}")
            return 0
        if args.command == "priority":
            current = services.runtime.get(args.note_id)
            if current is None:
                raise ValueError(f"memory note {args.note_id!r} was not found")
            revision = args.expected_revision or current.revision
            record = services.runtime.set_priority_hint(
                args.note_id,
                _priority(args.priority_hint),
                expected_revision=revision,
            )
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


def _priority(value: str) -> MemoryPriority | None:
    if value == "normal":
        return None
    if value == "pinned":
        return MemoryPriority.PINNED
    if value == "user_explicit":
        return MemoryPriority.USER_EXPLICIT
    raise ValueError("unknown memory priority")


class _Services:
    def __init__(self, runtime: MnemeRuntime) -> None:
        self.runtime = runtime


def _services(workspace: str, home: str | None) -> _Services:
    root = Path(workspace).expanduser().resolve()
    resolution = GradusScopeResolver().resolve(
        ScopeRequest(
            namespace="project",
            resource_id=str(root),
            owner_kind=ScopeOwnerKind.SYSTEM,
            owner_id="gradus-memory-cli",
        )
    )
    home_root = Path(home).expanduser().resolve() if home else memory_home()
    scope_root = scope_directory(
        home_root,
        resolution.scope,
        resolution.scope_id,
    )
    runtime: MnemeRuntime | None = None

    def source_resolver(source):
        return _source_observation(
            root,
            source,
            evidence_hash_lookup=(
                None
                if runtime is None
                else runtime.evidence_content_hash
            ),
        )

    runtime = build_mneme(
        RuntimeConfig(
            workspace_root=scope_root,
            scope=resolution.scope,
            scope_id=resolution.scope_id,
            scope_resolution=resolution,
        ),
        providers=ProviderBindings(
            embedding_provider=_build_embedding_provider(),
            source_resolver=source_resolver,
        ),
        policies=MemoryPolicies(
            retrieval=RetrievalPolicy(),
            dreaming=DreamingPolicy(),
        ),
    )
    return _Services(runtime)
