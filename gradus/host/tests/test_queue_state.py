"""Host queue_state lifecycle tests without opening a WebSocket server."""

from __future__ import annotations

import asyncio
import unittest
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from gradus.agent.types import AgentEvent, UserMessageInjected
from gradus.ai.types import UserMessage
from gradus.host.serve import Connection


class FakeWebSocket:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_json(self, frame: dict[str, Any]) -> None:
        self.frames.append(frame)


class DummyRunTask:
    def done(self) -> bool:
        return False


def make_connection(*, running: bool) -> Connection:
    connection = object.__new__(Connection)
    connection.ws = FakeWebSocket()
    connection.seq = 0
    connection.ids = 0
    connection.send_lock = asyncio.Lock()
    connection.switch_task = None
    connection.run_task = DummyRunTask() if running else None
    connection.pending_user_messages = {}
    connection.confirm = SimpleNamespace(reject_all=lambda: None)
    connection.session = SimpleNamespace(
        steer=lambda text: f"steer:{text}",
        follow_up=lambda text: f"follow:{text}",
    )
    return connection


class QueueStateTest(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_when_not_running(self) -> None:
        connection = make_connection(running=False)

        await connection.queue_user_message("steer", "change")

        payload = connection.ws.frames[-1]["payload"]
        self.assertEqual(payload["status"], "rejected")
        self.assertEqual(payload["reason"], "not_running")
        self.assertEqual(connection.pending_user_messages, {})

    async def test_queued_message_is_registered(self) -> None:
        connection = make_connection(running=True)

        await connection.handle({"type": "session/follow_up", "text": "then test"})

        payload = connection.ws.frames[-1]["payload"]
        self.assertEqual(payload["status"], "queued")
        self.assertEqual(payload["delivery"], "follow_up")
        self.assertEqual(connection.pending_user_messages[payload["id"]]["text"], "then test")

    async def test_injected_message_transitions_to_consumed(self) -> None:
        connection = make_connection(running=True)
        connection.pending_user_messages["steer-1"] = {
            "delivery": "steer",
            "text": "change",
        }

        async def events() -> AsyncIterator[AgentEvent]:
            yield UserMessageInjected(
                id="steer-1",
                delivery="steer",
                message=UserMessage("change"),
            )

        await connection._pump(events())

        queue_state = connection.ws.frames[-2]["payload"]
        message = connection.ws.frames[-1]["payload"]
        self.assertEqual(queue_state["status"], "consumed")
        self.assertEqual(queue_state["id"], "steer-1")
        self.assertEqual(message["id"], "steer-1")
        self.assertEqual(message["role"], "user")
        self.assertEqual(message["text"], "change")
        self.assertNotIn("steer-1", connection.pending_user_messages)

    async def test_drop_marks_all_pending(self) -> None:
        connection = make_connection(running=True)
        connection.pending_user_messages = {
            "steer-1": {"delivery": "steer", "text": "change"},
            "follow-1": {"delivery": "follow_up", "text": "then"},
        }

        await connection.drop_pending_messages("run_finished")

        payloads = [frame["payload"] for frame in connection.ws.frames]
        self.assertEqual([item["status"] for item in payloads], ["dropped", "dropped"])
        self.assertEqual(connection.pending_user_messages, {})


if __name__ == "__main__":
    unittest.main()
