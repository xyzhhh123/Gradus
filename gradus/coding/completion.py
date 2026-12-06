"""Generic completion gate for workspace-changing tasks."""

from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from typing import Any

from ..agent.hooks import (
    FinishTurnContext,
    NextTurnUpdate,
    TurnAction,
)
from ..agent.types import ToolResult
from ..ai.types import UserMessage
from .permissions import detect_shell_source_writes

_CHANGE_TOOLS = frozenset(
    {
        "write_file",
        "edit",
        "delete_file",
        "apply_patch",
    }
)
_REDIRECTION = re.compile(r"(?:\*|\d*)>&\d*|&>\d*")
_COMMAND_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\r?\n)\s*")
_BASH_COMMAND_SPLIT = re.compile(r"\s*(?:&&|\|\||;|&|\r?\n)\s*")
_PIPE_SPLIT = re.compile(r"\s*\|\s*")
_MASKED_FAILURE = re.compile(r"\|\|\s*(?:true|:|exit\s+0)\b", re.IGNORECASE)
_BACKGROUND_COMMAND = re.compile(r"(?<!&)&(?!&)")
_POWERSHELL_OUTPUT_FILTERS = frozenset(
    {
        "format-list",
        "format-table",
        "out-host",
        "out-string",
        "select-object",
    }
)
_POSIX_OUTPUT_FILTERS = frozenset({"cat", "head", "tail"})
_POWERSHELL_STATUS_VAR = re.compile(r"(?i)\$(?:LASTEXITCODE|\?)")
_DIRECT_VERIFIERS = frozenset(
    {
        "pytest",
        "tox",
        "nox",
        "ruff",
        "mypy",
        "pyright",
        "tsc",
        "eslint",
        "prettier",
        "vitest",
        "jest",
    }
)

COMPLETION_REVIEW = (
    "Before finishing, verify the workspace changes you just made. Derive the "
    "requirements from the user's request, run the most relevant test/build/lint "
    "or inspection command, and compare the evidence against each requirement. "
    "If some requirement cannot be verified, state the exact remaining gap "
    "instead of treating the change as complete."
)


class CompletionGate:
    """Require one evidence-oriented review after the latest workspace change."""

    def __init__(self) -> None:
        self.change_version = 0
        self.verified_version = 0
        self.prompted_version = 0
        self._pending = False

    def observe(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        result: ToolResult,
    ) -> None:
        if result.is_error:
            return
        if tool_name in {"bash", "powershell"}:
            command = str(arguments.get("command") or "")
            if detect_shell_source_writes(command):
                self.change_version += 1
                self._pending = False
                return
            if _is_verification_command(command, tool_name):
                self.verified_version = self.change_version
            return
        if self._is_change(tool_name, result):
            self.change_version += 1
            self._pending = False

    async def finish_turn(self, context: FinishTurnContext) -> TurnAction | None:
        if context.assistant.stop_reason != "stop":
            return None
        if self.change_version <= self.verified_version:
            return None
        if self.change_version <= self.prompted_version:
            return None
        self.prompted_version = self.change_version
        self._pending = True
        return "continue"

    async def prepare_next_turn(
        self,
        context: Any,
    ) -> NextTurnUpdate | None:
        if not self._pending:
            return None
        self._pending = False
        return NextTurnUpdate(
            messages=(UserMessage(COMPLETION_REVIEW, origin="harness"),)
        )

    @staticmethod
    def _is_change(tool_name: str, result: ToolResult) -> bool:
        if tool_name in _CHANGE_TOOLS:
            return True
        value = result.structured_content
        return isinstance(value, dict) and bool(value.get("workspace_changes"))


def _is_verification_command(command: str, tool_name: str) -> bool:
    command = _REDIRECTION.sub(" ", command)
    if (
        not command.strip()
        or _MASKED_FAILURE.search(command)
        or (tool_name == "bash" and _BACKGROUND_COMMAND.search(command))
    ):
        return False
    splitter = _BASH_COMMAND_SPLIT if tool_name == "bash" else _COMMAND_SPLIT
    commands = [
        segment for segment in splitter.split(command) if segment.strip()
    ]
    if not commands:
        return False

    for index in range(len(commands) - 1, -1, -1):
        pipeline = [
            segment.strip()
            for segment in _PIPE_SPLIT.split(commands[index])
            if segment.strip()
        ]
        if _is_verification_pipeline(pipeline, tool_name, commands[:index]):
            return True
        if not _is_status_diagnostic(commands[index], tool_name):
            return False
    return False


def _is_verification_pipeline(
    pipeline: list[str],
    tool_name: str,
    preceding_commands: list[str],
) -> bool:
    if not pipeline or not _segment_is_verification(pipeline[0]):
        return False
    if len(pipeline) == 1:
        return True

    filters = (
        _POWERSHELL_OUTPUT_FILTERS
        if tool_name == "powershell"
        else _POSIX_OUTPUT_FILTERS
    )
    if not all(_is_output_filter(segment, filters) for segment in pipeline[1:]):
        return False

    # PowerShell is invoked with LASTEXITCODE propagation by ShellTool. Bash
    # without pipefail reports the last pipeline stage's status, so only trust a
    # Bash pipeline when pipefail was enabled explicitly.
    return tool_name == "powershell" or any(
        _enables_pipefail(segment) for segment in preceding_commands
    )


def _is_output_filter(segment: str, allowed: frozenset[str]) -> bool:
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        return False
    return bool(tokens) and tokens[0].lower() in allowed


def _enables_pipefail(segment: str) -> bool:
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        return False
    return bool(tokens) and tokens[0] == "set" and "pipefail" in tokens[1:]


def _is_status_diagnostic(segment: str, tool_name: str) -> bool:
    if tool_name != "powershell" or not _POWERSHELL_STATUS_VAR.search(segment):
        return False
    stripped = segment.strip()
    if stripped.startswith(('"', "'")):
        return True
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        return False
    return bool(tokens) and tokens[0].lower() in {
        "echo",
        "exit",
        "write-host",
        "write-output",
    }


def _segment_is_verification(segment: str) -> bool:
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        return False
    if not tokens:
        return False
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        tokens.pop(0)
    if not tokens:
        return False

    first = tokens[0].lower()
    if first in _DIRECT_VERIFIERS:
        return True
    if first in {"python", "python3"}:
        return len(tokens) >= 3 and tokens[1] == "-m" and tokens[2] in {
            "pytest",
            "mypy",
            "unittest",
        }
    if first == "uv" and len(tokens) >= 2 and tokens[1] == "run":
        return _segment_is_verification(shlex.join(tokens[2:]))
    if first in {"poetry", "pdm", "pipenv"}:
        if len(tokens) >= 2 and tokens[1] == "run":
            return _segment_is_verification(shlex.join(tokens[2:]))
        return False
    if first in {"npm", "pnpm", "yarn", "bun"}:
        rest = tokens[1:]
        if rest[:1] == ["run"]:
            rest = rest[1:]
        return bool(rest) and rest[0] in {
            "test",
            "lint",
            "check",
            "build",
            "typecheck",
        }
    if first == "npx":
        return len(tokens) >= 2 and tokens[1] in {
            "jest",
            "vitest",
            "eslint",
            "tsc",
        }
    if first == "cargo":
        return len(tokens) >= 2 and tokens[1] in {"test", "check", "build"}
    if first == "go":
        return len(tokens) >= 2 and tokens[1] == "test"
    if first == "dotnet":
        return len(tokens) >= 2 and tokens[1] in {"test", "build"}
    if first == "make":
        return len(tokens) >= 2 and tokens[1] in {"test", "check", "build"}
    return False

