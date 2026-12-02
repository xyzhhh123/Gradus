"""Read-only workspace diff inspection for model review."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ...agent.base import AgentTool, ToolUpdateCallback
from ...agent.types import ToolCapability, ToolResult
from ...ai.base import ToolSpec
from ..paths import WorkspacePathError, workspace_path
from .spill import SpillStore

DEFAULT_TIMEOUT = 30.0

GIT_DIFF_SPEC = ToolSpec(
    name="git_diff",
    description=(
        "Inspect workspace changes without shelling out to arbitrary commands. "
        "Use status for tracked/untracked files, stat for a compact summary, patch "
        "for the actual unified diff, or check for whitespace errors. Paths are "
        "workspace-relative and the .gradus state directory is excluded."
    ),
    parameters={
        "type": "object",
        "properties": {
            "mode": {
                "type": "string",
                "enum": ["status", "stat", "patch", "check"],
                "description": "Diff view to return (default: patch)",
            },
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional workspace-relative path filters",
            },
        },
        "additionalProperties": False,
    },
)

CAPABILITY = ToolCapability(
    effects=("read",),
    result_kind="evidence",
    workspace_paths=True,
)


class GitDiffTool:
    """Run Git inspection commands with bounded, filtered output."""

    spec = GIT_DIFF_SPEC
    execution_mode = "parallel"
    capability = CAPABILITY

    def __init__(
        self,
        root: Path,
        spill_store: SpillStore | None = None,
        *,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._root = root.resolve()
        self._spill = spill_store or SpillStore(
            self._root / ".gradus" / "spill",
            display_root=self._root,
        )
        self._timeout = timeout

    async def execute(
        self,
        call_id: str,
        arguments: dict[str, Any],
        on_update: ToolUpdateCallback | None = None,
    ) -> ToolResult:
        mode = str(arguments.get("mode") or "patch")
        if mode not in {"status", "stat", "patch", "check"}:
            return ToolResult(
                "mode must be one of: status, stat, patch, check",
                is_error=True,
            )

        raw_paths = arguments.get("paths")
        if raw_paths is None:
            raw_paths = []
        if not isinstance(raw_paths, list):
            return ToolResult("paths must be an array of strings", is_error=True)

        paths: list[str] = []
        try:
            for raw in raw_paths:
                if not isinstance(raw, str):
                    return ToolResult("paths must contain only strings", is_error=True)
                path = workspace_path(self._root, raw, allow_root=True)
                paths.append(path.relative_to(self._root).as_posix())
        except WorkspacePathError as exc:
            return ToolResult(str(exc), is_error=True)

        command = ["git", "-C", str(self._root)]
        if mode == "status":
            command += [
                "status",
                "--short",
                "--untracked-files=all",
                "--",
                *(paths or ["."]),
                ":(exclude).gradus/**",
            ]
        else:
            command += ["diff", "--no-ext-diff", "--no-color", "--no-textconv"]
            if mode == "stat":
                command += ["--stat"]
            elif mode == "check":
                command += ["--check"]
            command += ["--"]
            command += paths or ["."]
            command += [":(exclude).gradus/**"]

        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(self._root),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=self._timeout,
            )
        except asyncio.TimeoutError:
            if "process" in locals() and process.returncode is None:
                process.kill()
                await process.wait()
            return ToolResult(
                f"git_diff timed out after {self._timeout:g}s",
                is_error=True,
            )
        except OSError as exc:
            return ToolResult(f"cannot run git: {exc}", is_error=True)

        output = stdout.decode("utf-8", errors="replace")
        error = stderr.decode("utf-8", errors="replace").strip()
        if mode == "status":
            output = "\n".join(
                line
                for line in output.splitlines()
                if not line.startswith("?? .gradus/")
            )
        if process.returncode not in (0, 1 if mode == "check" else 0):
            detail = error or output or f"exit code {process.returncode}"
            return ToolResult(f"git diff failed: {detail}", is_error=True)

        if mode == "status" and not output.strip():
            return ToolResult("(clean working tree)")
        if mode == "check" and not output.strip() and not error:
            return ToolResult("git diff --check: clean")
        text = output
        if error:
            text = f"{text}\n[stderr]\n{error}" if text else error
        text = self._spill.with_pointer(text, 30_000, hint="git-diff")
        return ToolResult(text, is_error=mode == "check" and bool(output.strip()))
