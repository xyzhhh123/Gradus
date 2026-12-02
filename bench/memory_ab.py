"""Paired memory-on/off evaluation using the existing bench runner.

The two runs share the same task list and model config. Only the isolated
``GRADUS_HOME`` and memory environment flags differ. Memory writes are disabled
for the on run so tasks cannot mutate the seeded knowledge mid-suite.

    python bench/memory_ab.py --ab-id memory-01 \
        --tasks bench/tasks.jsonl \
        --memory-seed H:/profiles/memory/global-memory
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.common import (  # noqa: E402
    TaskResult,
    format_report,
    load_tasks,
    read_results,
    summarize,
    write_text_lf,
)
from gradus.coding import config as cfg  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "bench" / "runs"
SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]+$")
SuiteRunner = Callable[[list[str], dict[str, str]], int]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run paired memory-on/off benchmark suites and report deltas."
    )
    parser.add_argument("--ab-id", required=True)
    parser.add_argument("--tasks", required=True)
    parser.add_argument("--memory-seed", required=True)
    parser.add_argument(
        "--config",
        default=str(cfg.default_config_path()),
        help="Gradus config path. Defaults to GRADUS_HOME/config.json.",
    )
    parser.add_argument("--model", default="")
    parser.add_argument("--minutes", type=float, default=45.0)
    parser.add_argument("--max-tasks", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--max-turns", type=int, default=60)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--self-checks", type=int, default=2)
    parser.add_argument(
        "--mode",
        choices=("container", "exec", "host"),
        default="exec",
    )
    parser.add_argument("--sandbox", default="local")
    parser.add_argument("--allow-network", action="store_true")
    parser.add_argument(
        "--order",
        choices=("off-on", "on-off"),
        default="off-on",
        help="Execution order. Use on-off on a second run to check ordering bias.",
    )
    parser.add_argument(
        "--skip-run",
        action="store_true",
        help="Analyze existing <ab-id>-on/off result directories.",
    )
    return parser.parse_args(argv)


def _validate_ab_id(value: str) -> str:
    if not SAFE_ID.fullmatch(value):
        raise ValueError("ab-id may only contain letters, digits, dot, dash, underscore")
    return value


def _copy_seed(source: Path, target_home: Path) -> Path:
    seed = source.expanduser().resolve()
    if not seed.is_dir():
        raise ValueError(f"memory seed is not a directory: {seed}")
    for path in seed.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"memory seed contains a symlink: {path}")
    target = target_home / "memory"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(seed, target)
    return target


def _suite_command(
    args: argparse.Namespace,
    *,
    run_id: str,
    tasks: Path,
    config: Path,
) -> list[str]:
    command = [
        sys.executable,
        str(ROOT / "bench" / "run.py"),
        "--run-id",
        run_id,
        "--tasks",
        str(tasks),
        "--config",
        str(config),
        "--minutes",
        str(args.minutes),
        "--max-tasks",
        str(args.max_tasks),
        "--timeout",
        str(args.timeout),
        "--max-turns",
        str(args.max_turns),
        "--workers",
        str(args.workers),
        "--self-checks",
        str(args.self_checks),
        "--mode",
        args.mode,
        "--sandbox",
        args.sandbox,
    ]
    if args.model:
        command.extend(["--model", args.model])
    if args.allow_network:
        command.append("--allow-network")
    return command


def _execute(command: list[str], env: dict[str, str]) -> int:
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        check=False,
    )
    return completed.returncode


def _run_suite(
    command: list[str],
    *,
    home: Path,
    memory_enabled: bool,
    runner: SuiteRunner = _execute,
) -> int:
    env = os.environ.copy()
    env["GRADUS_HOME"] = str(home)
    env["GRADUS_MEMORY"] = "1" if memory_enabled else "0"
    env["GRADUS_MEMORY_RECALL"] = "1" if memory_enabled else "0"
    # Evaluation memory is seeded and read-only: one task must not teach the next.
    env["GRADUS_MEMORY_PROACTIVE"] = "off"
    return runner(command, env)


def _median(values: list[int | float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def compare_results(
    *,
    task_count: int,
    on_results: dict[str, TaskResult],
    off_results: dict[str, TaskResult],
) -> dict[str, Any]:
    paired = [
        (task_id, off_results[task_id], on_results[task_id])
        for task_id in sorted(on_results.keys() & off_results.keys())
        if off_results[task_id].status == "done"
        and on_results[task_id].status == "done"
        and off_results[task_id].resolved is not None
        and on_results[task_id].resolved is not None
    ]
    won_on = sum(1 for _, off, on in paired if on.resolved and not off.resolved)
    won_off = sum(1 for _, off, on in paired if off.resolved and not on.resolved)
    ties = len(paired) - won_on - won_off
    paired_on_rate = (
        sum(1 for _, _, on in paired if on.resolved) / len(paired)
        if paired
        else 0.0
    )
    paired_off_rate = (
        sum(1 for _, off, _ in paired if off.resolved) / len(paired)
        if paired
        else 0.0
    )
    on_summary = summarize(on_results.values(), task_count)
    off_summary = summarize(off_results.values(), task_count)
    on_turns = [on.turns for _, _, on in paired]
    off_turns = [off.turns for _, off, _ in paired]
    on_tokens = [on.input + on.output for _, _, on in paired]
    off_tokens = [off.input + off.output for _, off, _ in paired]
    return {
        "paired": len(paired),
        "memory_on_only": won_on,
        "memory_off_only": won_off,
        "ties": ties,
        "rate_delta": paired_on_rate - paired_off_rate,
        "turns_median_delta": _median(on_turns) - _median(off_turns),
        "tokens_median_delta": _median(on_tokens) - _median(off_tokens),
        "tool_errors_delta": on_summary["tool_errors"] - off_summary["tool_errors"],
        "on": on_summary,
        "off": off_summary,
        "tasks": [
            {
                "id": task_id,
                "off_resolved": off.resolved,
                "on_resolved": on.resolved,
                "off_turns": off.turns,
                "on_turns": on.turns,
                "off_tokens": off.input + off.output,
                "on_tokens": on.input + on.output,
                "off_tool_errors": off.tool_errors,
                "on_tool_errors": on.tool_errors,
            }
            for task_id, off, on in paired
        ],
    }


def _read_plan(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def format_comparison(
    comparison: dict[str, Any],
    ab_id: str,
    *,
    on_plan: dict[str, Any] | None = None,
    off_plan: dict[str, Any] | None = None,
) -> str:
    on_plan = on_plan or {}
    off_plan = off_plan or {}
    return "\n".join(
        [
            f"Memory A/B {ab_id}",
            (
                f"paired {comparison['paired']} | on-only {comparison['memory_on_only']} "
                f"| off-only {comparison['memory_off_only']} | ties {comparison['ties']}"
            ),
            (
                f"resolved delta {comparison['rate_delta'] * 100:+.1f} pp | "
                f"turns median delta {comparison['turns_median_delta']:+.1f} | "
                f"tokens median delta {comparison['tokens_median_delta']:+.0f} | "
                f"tool errors delta {comparison['tool_errors_delta']:+d}"
            ),
            "",
            "Memory off",
            format_report(
                comparison["off"],
                {
                    **off_plan,
                    "dataset": "memory-off",
                    "trials": off_plan.get("trials", 1),
                },
            ),
            "",
            "Memory on",
            format_report(
                comparison["on"],
                {
                    **on_plan,
                    "dataset": "memory-on",
                    "trials": on_plan.get("trials", 1),
                },
            ),
        ]
    )


def main(
    argv: list[str] | None = None,
    *,
    runner: SuiteRunner = _execute,
) -> int:
    args = parse_args(argv)
    try:
        ab_id = _validate_ab_id(args.ab_id)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    tasks_path = Path(args.tasks).expanduser().resolve()
    if not tasks_path.is_file():
        print(f"task file not found: {tasks_path}", file=sys.stderr)
        return 2
    config_path = Path(args.config).expanduser().resolve()
    seed = Path(args.memory_seed).expanduser().resolve()
    run_root = RUNS / ab_id
    on_home = run_root / "home-memory-on"
    off_home = run_root / "home-memory-off"
    on_id = f"{ab_id}-on"
    off_id = f"{ab_id}-off"

    if not args.skip_run:
        if (RUNS / on_id).exists() or (RUNS / off_id).exists():
            print(
                f"run directories already exist for {ab_id}; use --skip-run "
                "or a new --ab-id",
                file=sys.stderr,
            )
            return 2
        if not config_path.is_file():
            print(f"config file not found: {config_path}", file=sys.stderr)
            return 2
        run_root.mkdir(parents=True, exist_ok=True)
        for home in (on_home, off_home):
            if home.exists():
                shutil.rmtree(home)
            home.mkdir(parents=True)
        try:
            seeded = _copy_seed(seed, on_home)
        except (OSError, ValueError) as exc:
            print(f"memory seed error: {exc}", file=sys.stderr)
            return 2
        order = (
            [("off", off_id, off_home, False), ("on", on_id, on_home, True)]
            if args.order == "off-on"
            else [("on", on_id, on_home, True), ("off", off_id, off_home, False)]
        )
        results: dict[str, int] = {}
        for label, run_id, home, enabled in order:
            command = _suite_command(
                args,
                run_id=run_id,
                tasks=tasks_path,
                config=config_path,
            )
            print(f"running memory-{label}: {' '.join(command)}", flush=True)
            results[label] = _run_suite(
                command,
                home=home,
                memory_enabled=enabled,
                runner=runner,
            )
            if results[label] != 0:
                print(
                    f"memory-{label} run failed with exit code {results[label]}",
                    file=sys.stderr,
                )
                return results[label]
    else:
        seeded = on_home / "memory"

    on_results = read_results(RUNS / on_id / "tasks.jsonl")
    off_results = read_results(RUNS / off_id / "tasks.jsonl")
    if not on_results or not off_results:
        print("missing on/off results; run without --skip-run first", file=sys.stderr)
        return 2
    task_count = len(load_tasks(tasks_path))
    comparison = compare_results(
        task_count=task_count,
        on_results=on_results,
        off_results=off_results,
    )
    on_plan = _read_plan(RUNS / on_id / "plan.json")
    off_plan = _read_plan(RUNS / off_id / "plan.json")
    payload = {
        "ab_id": ab_id,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "tasks": str(tasks_path),
        "config": str(config_path),
        "memory_seed": str(seeded),
        "order": args.order,
        "run_ids": {"on": on_id, "off": off_id},
        "plans": {"on": on_plan, "off": off_plan},
        "comparison": comparison,
    }
    run_root.mkdir(parents=True, exist_ok=True)
    write_text_lf(run_root / "memory-ab.json", json.dumps(payload, ensure_ascii=False, indent=2))
    report = format_comparison(
        comparison,
        ab_id,
        on_plan=on_plan,
        off_plan=off_plan,
    )
    write_text_lf(run_root / "memory-ab.md", report + "\n")
    print()
    print(report)
    return 0


def cli() -> None:
    raise SystemExit(main())


if __name__ == "__main__":
    cli()
