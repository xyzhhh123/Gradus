"""运行中待注入消息的队列。

`PendingMessageQueue` 暂存带 ID 与 delivery 的消息并负责排空；
具体注入时机仍由 `run_loop` 的 drain 点决定。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from ..ai.types import UserMessage

QueueMode = Literal["all", "one-at-a-time"]
QueueDelivery = Literal["steer", "follow_up"]

DEFAULT_MAX_PENDING_MESSAGES = 10


class QueueFullError(RuntimeError):
    """A steering or follow-up queue reached its configured capacity."""


@dataclass(frozen=True)
class QueuedUserMessage:
    """A user message waiting for a real run-loop drain point."""

    id: str
    delivery: QueueDelivery
    message: UserMessage


class PendingMessageQueue:
    """steering / follow-up 共用的带身份消息队列。

    `all`：一次 drain 取走全部；
    `one-at-a-time`：一次 drain 只取最早一条，其余留到下一个 drain 点。
    """

    def __init__(
        self,
        mode: QueueMode = "all",
        *,
        max_size: int = DEFAULT_MAX_PENDING_MESSAGES,
    ) -> None:
        if mode not in ("all", "one-at-a-time"):
            raise ValueError(f"unknown queue mode: {mode}")
        if max_size < 1:
            raise ValueError("max_size must be positive")
        self._mode = mode
        self._max_size = max_size
        self._messages: list[QueuedUserMessage] = []

    @property
    def mode(self) -> QueueMode:
        return self._mode

    def push(
        self,
        message: UserMessage | QueuedUserMessage,
        *,
        delivery: QueueDelivery = "steer",
        id: str | None = None,
    ) -> QueuedUserMessage:
        if len(self._messages) >= self._max_size:
            raise QueueFullError(
                f"{delivery} queue is full ({self._max_size} pending messages)"
            )
        if isinstance(message, QueuedUserMessage):
            item = message
        else:
            item = QueuedUserMessage(
                id=id or f"{delivery}-{uuid4().hex[:12]}",
                delivery=delivery,
                message=message,
            )
        self._messages.append(item)
        return item

    def drain(self) -> list[QueuedUserMessage]:
        if self._mode == "one-at-a-time":
            if not self._messages:
                return []
            return [self._messages.pop(0)]

        messages = self._messages
        self._messages = []
        return messages

    def clear(self) -> None:
        self._messages.clear()

    def __len__(self) -> int:
        return len(self._messages)
