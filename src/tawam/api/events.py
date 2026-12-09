"""A tiny in-process fan-out for server-sent events.

SPDX-License-Identifier: Apache-2.0

Deliberately not a message broker. The browser needs to see three kinds of change while it
is open — new events, a cycle finishing, a proposal awaiting a person — and every one of
those is already a fact in the database. The bus only carries the *notification*; the
client refetches the authoritative projection. That keeps the API stateless across
restarts: a reconnect is just another GET.

Backpressure is handled by dropping the oldest notifications for a slow subscriber, never
by growing a queue without bound: a stale tick is worth less than a live one.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass(order=True)
class Notification:
    id: int
    topic: str
    data: dict[str, Any] = field(compare=False)


class EventBus:
    MAX_BACKLOG = 512

    def __init__(self) -> None:
        self._counter = itertools.count(1)
        self._backlog: deque[Notification] = deque(maxlen=self.MAX_BACKLOG)
        self._subscribers: set[asyncio.Queue[Notification]] = set()
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    # -- publish ----------------------------------------------------------
    def publish(self, topic: str, data: dict[str, Any]) -> None:
        """Safe from any thread: the simulator runs in a worker, the request in the loop."""
        note = Notification(next(self._counter), topic, data)
        with self._lock:
            self._backlog.append(note)
            queues = list(self._subscribers)
            loop = self._loop
        for queue in queues:
            try:
                if loop is not None and loop.is_running():
                    loop.call_soon_threadsafe(self._offer, queue, note)
                else:
                    self._offer(queue, note)
            except RuntimeError:  # pragma: no cover - loop shutting down
                pass

    @staticmethod
    def _offer(queue: asyncio.Queue[Notification], note: Notification) -> None:
        if queue.full():
            # Drop the oldest notification: a slow reader must not block the twin, and the
            # browser re-reads REST state after every hint anyway.
            with contextlib.suppress(asyncio.QueueEmpty):  # pragma: no cover
                queue.get_nowait()
        queue.put_nowait(note)

    # -- subscribe --------------------------------------------------------
    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, *, after: int = 0
                  ) -> tuple[asyncio.Queue[Notification], list[Notification]]:
        queue: asyncio.Queue[Notification] = asyncio.Queue(maxsize=256)
        with self._lock:
            replay = [n for n in self._backlog if n.id > after]
            self._subscribers.add(queue)
        return queue, replay

    def unsubscribe(self, queue: asyncio.Queue[Notification]) -> None:
        with self._lock:
            self._subscribers.discard(queue)

    @property
    def last_id(self) -> int:
        with self._lock:
            return self._backlog[-1].id if self._backlog else 0
