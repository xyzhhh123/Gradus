from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from gradus.host.serve import Connection
from gradus.host.wire import MEMORY_CAPABILITY
from mneme import MemoryPriority, MemoryKind, MemoryState


class FakeWebSocket:
    def __init__(self) -> None:
        self.frames: list[dict] = []

    async def send_json(self, payload: dict) -> None:
        self.frames.append(payload)


class FakeConfirm:
    def __init__(self, approved: bool = True) -> None:
        self.approved = approved
        self.prompts: list[str] = []

    async def ask(self, prompt: str) -> bool:
        self.prompts.append(prompt)
        return self.approved


class MemoryNoteCommandsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        root = Path(self._temp.name)
        self.workspace = root / "repo"
        self.workspace.mkdir()
        self.ws = FakeWebSocket()
        self._env = patch.dict(os.environ, {"GRADUS_HOME": str(root / "home")})
        self._env.start()
        settings = SimpleNamespace(
            memory_enabled=True,
            memory_bootstrap_tokens=0,
            memory_search_limit=8,
            memory_excerpt_chars=200,
        )
        args = SimpleNamespace(
            workspace=str(self.workspace),
            confirm_timeout=1.0,
        )
        self.connection = Connection(self.ws, settings, args)
        self.connection.confirm = FakeConfirm()

    def tearDown(self) -> None:
        self._env.stop()
        self._temp.cleanup()

    def frame_types(self) -> list[str]:
        return [frame["type"] for frame in self.ws.frames]

    async def test_create_search_read_verify_archive(self) -> None:
        self.assertIn(MEMORY_CAPABILITY, self.connection.capabilities)
        await self.connection.handle(
            {
                "type": "memory/create",
                "name": "package-manager",
                "body": "# Package Manager\n\nUse pnpm in this repository.",
                "path": "topics/package-manager.md",
                "priority": "pinned",
            }
        )
        self.assertIsNotNone(self.connection.memory_task)
        await self.connection.memory_task
        self.assertIn("memory/created", self.frame_types())
        services = self.connection.memory_services()
        assert services is not None
        self.assertIs(
            services.runtime.get("package-manager").priority_hint,
            MemoryPriority.PINNED,
        )
        self.assertIs(
            services.runtime.get("package-manager").representation,
            MemoryKind.TOPIC,
        )

        await self.connection.handle(
            {
                "type": "memory/priority",
                "name": "package-manager",
                "priority": "user_explicit",
            }
        )
        self.assertIsNotNone(self.connection.memory_task)
        await self.connection.memory_task
        self.assertIn("memory/priority", self.frame_types())
        self.assertIs(
            services.runtime.get("package-manager").priority_hint,
            MemoryPriority.USER_EXPLICIT,
        )

        await self.connection.handle(
            {"type": "memory/search", "query": "pnpm"}
        )
        search = next(
            frame for frame in self.ws.frames if frame["type"] == "memory/search"
        )
        self.assertEqual(search["payload"]["hits"][0]["name"], "package-manager")

        await self.connection.handle(
            {"type": "memory/read", "name": "package-manager"}
        )
        detail = next(
            frame for frame in self.ws.frames if frame["type"] == "memory/fact"
        )
        self.assertIn("Use pnpm", detail["payload"]["body"])

        await self.connection.handle(
            {"type": "memory/verify", "name": "package-manager"}
        )
        self.assertIn("memory/verified", self.frame_types())

        await self.connection.handle(
            {"type": "memory/archive", "name": "package-manager"}
        )
        self.assertIsNotNone(self.connection.memory_task)
        await self.connection.memory_task
        services = self.connection.memory_services()
        record = services.runtime.get("package-manager")
        self.assertIsNotNone(record)
        assert record is not None
        self.assertIs(record.state, MemoryState.ARCHIVED)

        await self.connection.handle(
            {"type": "memory/restore", "name": "package-manager"}
        )
        self.assertIsNotNone(self.connection.memory_task)
        await self.connection.memory_task
        services = self.connection.memory_services()
        restored = services.runtime.get("package-manager")
        self.assertIsNotNone(restored)
        assert restored is not None
        self.assertIs(restored.state, MemoryState.ACTIVE)
        self.assertIn("memory/restored", self.frame_types())
        self.assertEqual(len(self.connection.confirm.prompts), 4)
