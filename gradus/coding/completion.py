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
_COMMAND_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\||&|\r?\n)\s*")
_MASKED_FAILURE = re.compile(r"\|\|\s*(?:true|:|exit\s+0)\b", re.IGNORECASE)
_BACKGROUND_COMMAND = re.compile(r"(?<!&)&(?!&)")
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
            if _is_verification_command(command):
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


def _is_verification_command(command: str) -> bool:
    if (
        not command.strip()
        or _MASKED_FAILURE.search(command)
        or _BACKGROUND_COMMAND.search(command)
    ):
        return False
    segments = [
        segment for segment in _COMMAND_SPLIT.split(command) if segment.strip()
    ]
    return bool(segments) and _segment_is_verification(segments[-1])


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

