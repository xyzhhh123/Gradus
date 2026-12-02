"""Read-only git diff tool tests."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import unittest
from pathlib import Path

from gradus.coding import session
from gradus.coding.permissions import Policy
from gradus.coding.tools.files import FileTracker
from gradus.coding.tools.gitdiff import GitDiffTool

GIT = shutil.which("git")


async def _git(*args: str, cwd: Path) -> str:
    process = await asyncio.create_subprocess_exec(
        GIT,
        *args,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        raise AssertionError(stderr.decode("utf-8", errors="replace"))
    return stdout.decode("utf-8", errors="replace")


@unittest.skipIf(GIT is None, "git is not installed")
class GitDiffToolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        await _git("init", "-q", cwd=self.root)
        await _git("config", "user.email", "a@b.c", cwd=self.root)
        await _git("config", "user.name", "test", cwd=self.root)
        (self.root / "a.py").write_text("old\n", encoding="utf-8")
        (self.root / "other.py").write_text("same\n", encoding="utf-8")
        await _git("add", "-A", cwd=self.root)
        await _git("commit", "-qm", "init", cwd=self.root)
        (self.root / "a.py").write_text("new\n", encoding="utf-8")
        (self.root / "untracked.py").write_text("new file\n", encoding="utf-8")
        self.tool = GitDiffTool(self.root)

    async def asyncTearDown(self) -> None:
        self._tmp.cleanup()

    async def test_status_includes_tracked_and_untracked_changes(self):
        result = await self.tool.execute("g1", {"mode": "status"})

        self.assertFalse(result.is_error)
        self.assertIn("M a.py", result.content)
        self.assertIn("?? untracked.py", result.content)

    async def test_stat_patch_and_check_modes(self):
        stat = await self.tool.execute("g1", {"mode": "stat"})
        patch = await self.tool.execute("g2", {"mode": "patch"})
        check = await self.tool.execute("g3", {"mode": "check"})

        self.assertIn("a.py", stat.content)
        self.assertIn("-old", patch.content)
        self.assertIn("+new", patch.content)
        self.assertIn("clean", check.content)

    async def test_paths_filter_the_patch(self):
        (self.root / "other.py").write_text("changed too\n", encoding="utf-8")

        result = await self.tool.execute(
            "g1",
            {"mode": "patch", "paths": ["a.py"]},
        )

        self.assertIn("a.py", result.content)
        self.assertNotIn("other.py", result.content)

    async def test_paths_filter_status(self):
        result = await self.tool.execute(
            "g1",
            {"mode": "status", "paths": ["a.py"]},
        )

        self.assertIn("a.py", result.content)
        self.assertNotIn("untracked.py", result.content)

    async def test_rejects_escaping_paths(self):
        result = await self.tool.execute(
            "g1",
            {"mode": "patch", "paths": ["../outside.py"]},
        )

        self.assertTrue(result.is_error)
        self.assertIn("must not contain", result.content)

    async def test_non_git_workspace_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            result = await GitDiffTool(Path(directory)).execute("g1", {"mode": "stat"})

        self.assertTrue(result.is_error)
        self.assertIn("git diff failed", result.content)

    def test_session_registers_git_diff_only_for_git_workspaces(self):
        tools, _, _, _ = session._build_tools(
            self.root,
            FileTracker(),
            None,
            Policy(workspace=self.root),
            None,
        )
        names = {tool.spec.name for tool in tools}

        self.assertIn("git_diff", names)

        with tempfile.TemporaryDirectory() as directory:
            tools, _, _, _ = session._build_tools(
                Path(directory),
                FileTracker(),
                None,
                Policy(workspace=Path(directory)),
                None,
            )
            self.assertNotIn("git_diff", {tool.spec.name for tool in tools})


if __name__ == "__main__":
    unittest.main()
