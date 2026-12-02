"""Offline tests for the paired memory-on/off evaluation harness."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bench import memory_ab
from bench.common import TaskResult, append_result


class MemoryAbTest(unittest.TestCase):
    def test_compare_results_pairs_only_judged_tasks(self):
        on = {
            "a": TaskResult(id="a", resolved=True, turns=4, input=100, output=20),
            "b": TaskResult(id="b", resolved=False, turns=8, input=150, output=30),
            "c": TaskResult(id="c", resolved=None, turns=2),
        }
        off = {
            "a": TaskResult(id="a", resolved=False, turns=7, input=180, output=25),
            "b": TaskResult(id="b", resolved=False, turns=9, input=210, output=40),
            "c": TaskResult(id="c", resolved=True, turns=3),
        }

        result = memory_ab.compare_results(
            task_count=3,
            on_results=on,
            off_results=off,
        )

        self.assertEqual(result["paired"], 2)
        self.assertEqual(result["memory_on_only"], 1)
        self.assertEqual(result["memory_off_only"], 0)
        self.assertEqual(result["ties"], 1)
        self.assertGreater(result["rate_delta"], 0)

    def test_run_suite_uses_isolated_read_only_memory_environment(self):
        seen: dict[str, str] = {}

        def runner(_command, env):
            seen.update(env)
            return 0

        with tempfile.TemporaryDirectory() as temp:
            code = memory_ab._run_suite(
                ["runner"],
                home=Path(temp),
                memory_enabled=True,
                runner=runner,
            )

        self.assertEqual(code, 0)
        self.assertEqual(seen["GRADUS_HOME"], temp)
        self.assertEqual(seen["GRADUS_MEMORY"], "1")
        self.assertEqual(seen["GRADUS_MEMORY_RECALL"], "1")
        self.assertEqual(seen["GRADUS_MEMORY_PROACTIVE"], "off")

    def test_skip_run_writes_paired_report(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runs = root / "runs"
            on_dir = runs / "demo-on"
            off_dir = runs / "demo-off"
            on_dir.mkdir(parents=True)
            off_dir.mkdir(parents=True)
            tasks = root / "tasks.jsonl"
            tasks.write_text(
                json.dumps(
                    {
                        "id": "task-a",
                        "instruction": "Do task A",
                        "workspace": str(root / "repo"),
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            append_result(
                on_dir / "tasks.jsonl",
                TaskResult(id="task-a", resolved=True, turns=4),
            )
            append_result(
                off_dir / "tasks.jsonl",
                TaskResult(id="task-a", resolved=False, turns=6),
            )
            out = io.StringIO()

            with (
                patch.object(memory_ab, "RUNS", runs),
                redirect_stdout(out),
            ):
                code = memory_ab.main(
                    [
                        "--ab-id",
                        "demo",
                        "--tasks",
                        str(tasks),
                        "--memory-seed",
                        str(root / "unused-seed"),
                        "--skip-run",
                    ]
                )

            self.assertEqual(code, 0)
            report = (runs / "demo" / "memory-ab.json").read_text(encoding="utf-8")
            payload = json.loads(report)
            self.assertEqual(payload["comparison"]["memory_on_only"], 1)
            self.assertIn("Memory A/B demo", out.getvalue())

    def test_main_runs_both_variants_with_isolated_environments(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runs = root / "runs"
            tasks = root / "tasks.jsonl"
            tasks.write_text(
                json.dumps(
                    {
                        "id": "task-a",
                        "instruction": "Do task A",
                        "workspace": str(root / "repo"),
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            config = root / "config.json"
            config.write_text("{}", encoding="utf-8")
            seed = root / "seed"
            (seed / "global" / "facts").mkdir(parents=True)
            calls: list[tuple[str, str, str]] = []

            def runner(command, env):
                run_id = command[command.index("--run-id") + 1]
                calls.append((run_id, env["GRADUS_MEMORY"], env["GRADUS_HOME"]))
                target = runs / run_id
                target.mkdir(parents=True)
                append_result(
                    target / "tasks.jsonl",
                    TaskResult(
                        id="task-a",
                        resolved=run_id.endswith("-on"),
                        turns=4 if run_id.endswith("-on") else 6,
                    ),
                )
                return 0

            with patch.object(memory_ab, "RUNS", runs):
                code = memory_ab.main(
                    [
                        "--ab-id",
                        "exec-demo",
                        "--tasks",
                        str(tasks),
                        "--memory-seed",
                        str(seed),
                        "--config",
                        str(config),
                        "--mode",
                        "host",
                    ],
                    runner=runner,
                )

            self.assertEqual(code, 0)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][1], "0")
            self.assertEqual(calls[1][1], "1")
            self.assertNotEqual(calls[0][2], calls[1][2])
            self.assertTrue((runs / "exec-demo" / "memory-ab.json").exists())


if __name__ == "__main__":
    unittest.main()
