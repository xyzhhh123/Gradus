"""PendingMessageQueue 的离线测试。"""

from __future__ import annotations

import unittest

from gradus.agent.queues import PendingMessageQueue, QueueFullError
from gradus.ai.types import UserMessage


class PendingMessageQueueTest(unittest.TestCase):
    def test_all_drains_everything(self):
        queue = PendingMessageQueue("all")
        queue.push(UserMessage("a"))
        queue.push(UserMessage("b"))

        self.assertEqual(len(queue), 2)
        self.assertEqual(
            [item.message.content for item in queue.drain()],
            ["a", "b"],
        )
        self.assertEqual(len(queue), 0)
        self.assertEqual(queue.drain(), [])

    def test_one_at_a_time_preserves_order(self):
        queue = PendingMessageQueue("one-at-a-time")
        queue.push(UserMessage("a"))
        queue.push(UserMessage("b"))

        self.assertEqual(
            [item.message.content for item in queue.drain()],
            ["a"],
        )
        self.assertEqual(
            [item.message.content for item in queue.drain()],
            ["b"],
        )
        self.assertEqual(queue.drain(), [])

    def test_clear_empties_queue(self):
        queue = PendingMessageQueue()
        queue.push(UserMessage("a"))

        queue.clear()

        self.assertEqual(len(queue), 0)
        self.assertEqual(queue.drain(), [])

    def test_invalid_mode_raises(self):
        with self.assertRaises(ValueError):
            PendingMessageQueue("invalid")  # type: ignore[arg-type]

    def test_items_have_ids_and_delivery(self):
        queue = PendingMessageQueue()
        first = queue.push(UserMessage("a"), id="steer-1", delivery="steer")
        second = queue.push(
            UserMessage("b"),
            id="follow-1",
            delivery="follow_up",
        )

        self.assertEqual(first.id, "steer-1")
        self.assertEqual(first.delivery, "steer")
        self.assertEqual(second.id, "follow-1")
        self.assertEqual(second.delivery, "follow_up")

    def test_queue_limit_is_enforced(self):
        queue = PendingMessageQueue(max_size=1)
        queue.push(UserMessage("a"))

        with self.assertRaises(QueueFullError):
            queue.push(UserMessage("b"))


if __name__ == "__main__":
    unittest.main()
