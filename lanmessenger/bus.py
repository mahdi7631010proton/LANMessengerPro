"""A tiny thread safe publish/subscribe bus used to stream UI events."""

from __future__ import annotations

import queue
import threading
from typing import Any, Dict, List, Set


class EventBus:
    def __init__(self, max_queue: int = 400) -> None:
        self._subscribers: Set[queue.Queue] = set()
        self._lock = threading.Lock()
        self._max_queue = max_queue

    def subscribe(self) -> queue.Queue:
        channel: queue.Queue = queue.Queue(maxsize=self._max_queue)
        with self._lock:
            self._subscribers.add(channel)
        return channel

    def unsubscribe(self, channel: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(channel)

    def publish(self, event: Dict[str, Any]) -> None:
        with self._lock:
            targets: List[queue.Queue] = list(self._subscribers)
        for channel in targets:
            try:
                channel.put_nowait(event)
            except queue.Full:
                try:
                    channel.get_nowait()
                    channel.put_nowait(event)
                except Exception:
                    pass

