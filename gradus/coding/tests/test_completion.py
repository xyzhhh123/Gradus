"""Completion gate tests."""

from __future__ import annotations

import unittest

from gradus.agent.hooks import FinishTurnContext
from gradus.agent.types import ToolResult
from gradus.ai.types import AssistantMessage
from gradus.coding.completion import COMPLETION_REVIEW, CompletionGate


def _finish(gate: CompletionGate):
    return gate.finish_turn(
        FinishTurnContext(
            assistant=AssistantMessage([], stop_reason="stop"),
            tool_results=(),
            new_messages=(),
            turn=1,
        )
    )


class CompletionGateTest(unittest.IsolatedAsyncioTestCase):
    async def test_change_requires_one_review_before_finishing(self):
        gate = CompletionGate()
        gate.observe("apply_patch", {}, ToolResult("ok"))

        self.assertEqual(await _finish(gate), "continue")
        update = await gate.prepare_next_turn(None)
        self.assertEqual(update.messages[0].content, COMPLETION_REVIEW)
        self.assertIsNone(await _finish(gate))

    async def test_successful_verification_removes_gate(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "uv run pytest -q"},
            ToolResult("1 passed"),
        )

        self.assertIsNone(await _finish(gate))

    async def test_python_unittest_removes_gate(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "python -m unittest discover -s tests -q"},
            ToolResult("OK"),
        )

        self.assertIsNone(await _finish(gate))

    async def test_powershell_output_pipeline_counts_as_verification(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "powershell",
            {
                "command": (
                    "python -m pytest test_calc.py -q 2>&1 "
                    "| Select-Object -Last 10"
                )
            },
            ToolResult("2 passed"),
        )

        self.assertIsNone(await _finish(gate))

    async def test_powershell_status_output_after_verification_counts(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "powershell",
            {
                "command": (
                    "python -m pytest test_calc.py -q 2>&1 "
                    '| Select-Object -Last 10; "EXIT=$LASTEXITCODE"'
                )
            },
            ToolResult("2 passed\nEXIT=0"),
        )

        self.assertIsNone(await _finish(gate))

    async def test_powershell_status_output_does_not_mask_failed_verification(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "powershell",
            {
                "command": (
                    "python -m pytest test_calc.py -q 2>&1 "
                    '| Select-Object -Last 10; "EXIT=$LASTEXITCODE"'
                )
            },
            ToolResult("1 failed\nEXIT=7", is_error=True),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_bash_pipeline_without_pipefail_does_not_count(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "pytest -q | tail -20"},
            ToolResult("1 passed"),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_bash_pipeline_with_pipefail_counts_as_verification(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "set -o pipefail; pytest -q | tail -20"},
            ToolResult("1 passed"),
        )

        self.assertIsNone(await _finish(gate))

    async def test_non_display_pipeline_does_not_count_as_verification(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "powershell",
            {"command": "pytest -q | Remove-Item important.txt"},
            ToolResult("removed"),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_text_mentioning_pytest_does_not_count_as_verification(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "echo pytest"},
            ToolResult("pytest"),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_masked_verification_failure_does_not_count(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "uv run pytest || true"},
            ToolResult("0"),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_trailing_command_cannot_mask_verification_status(self):
        for command in (
            "uv run pytest; true",
            "uv run pytest && echo ok",
            "uv run pytest &",
        ):
            with self.subTest(command=command):
                gate = CompletionGate()
                gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
                gate.observe(
                    "bash",
                    {"command": command},
                    ToolResult("0"),
                )

                self.assertEqual(await _finish(gate), "continue")

    async def test_shell_source_write_requires_review(self):
        gate = CompletionGate()
        gate.observe(
            "bash",
            {"command": "sed -i 's/a/b/' src/a.py"},
            ToolResult("ok"),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_powershell_source_write_requires_review(self):
        gate = CompletionGate()
        gate.observe(
            "powershell",
            {"command": "Set-Content -Path src/a.py -Value 'new'"},
            ToolResult("ok"),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_failed_verification_does_not_remove_gate(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "uv run pytest -q"},
            ToolResult("failed", is_error=True),
        )

        self.assertEqual(await _finish(gate), "continue")

    async def test_new_change_after_verification_requires_another_review(self):
        gate = CompletionGate()
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))
        gate.observe(
            "bash",
            {"command": "uv run pytest -q"},
            ToolResult("1 passed"),
        )
        gate.observe("edit", {"path": "a.py"}, ToolResult("ok"))

        self.assertEqual(await _finish(gate), "continue")


if __name__ == "__main__":
    unittest.main()
