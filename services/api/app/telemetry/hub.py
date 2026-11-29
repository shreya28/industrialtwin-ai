"""In-process publish/subscribe for WebSocket clients.

Each subscriber gets a bounded queue. Publishing never blocks: if a client is too slow, its
oldest event is dropped (live dashboards want the newest data, not a backlog).

Single-process only — running several API workers would need a shared bus (e.g. Redis
pub/sub) so every worker sees every event.
"""

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

logger = logging.getLogger(__name__)


class Subscription:
    def __init__(self, maxsize: int) -> None:
        self.queue: asyncio.Queue[str] = asyncio.Queue(maxsize=maxsize)
        self.dropped = 0

    def offer(self, message: str) -> None:
        try:
            self.queue.put_nowait(message)
        except asyncio.QueueFull:
            self.queue.get_nowait()  # discard oldest
            self.queue.put_nowait(message)
            self.dropped += 1


class Hub:
    def __init__(self, *, queue_size: int = 256) -> None:
        self._subscribers: set[Subscription] = set()
        self._queue_size = queue_size
        self.published = 0

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    @contextmanager
    def subscribe(self) -> Iterator[Subscription]:
        sub = Subscription(self._queue_size)
        self._subscribers.add(sub)
        try:
            yield sub
        finally:
            self._subscribers.discard(sub)
            if sub.dropped:
                logger.info("WebSocket client dropped %d events while slow", sub.dropped)

    def publish(self, event: dict[str, Any]) -> None:
        if not self._subscribers:
            return
        message = json.dumps(event, default=str, separators=(",", ":"))
        for sub in list(self._subscribers):
            sub.offer(message)
        self.published += 1
