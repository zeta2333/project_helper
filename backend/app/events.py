from __future__ import annotations

import asyncio
import json
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any


@dataclass
class ProgressEvent:
    type: str
    message: str
    payload: dict[str, Any] | None = None

    def as_sse(self) -> dict[str, str]:
        return {"event": self.type, "data": json.dumps({"message": self.message, "payload": self.payload or {}}, ensure_ascii=False)}


class EventBroker:
    def __init__(self) -> None:
        self._queues: dict[str, set[asyncio.Queue[ProgressEvent]]] = defaultdict(set)
        self._history: dict[str, deque[ProgressEvent]] = defaultdict(lambda: deque(maxlen=80))
        self._lock = asyncio.Lock()

    async def subscribe(self, project_id: str) -> asyncio.Queue[ProgressEvent]:
        queue: asyncio.Queue[ProgressEvent] = asyncio.Queue()
        async with self._lock:
            self._queues[project_id].add(queue)
            for event in self._history[project_id]:
                queue.put_nowait(event)
        return queue

    async def unsubscribe(self, project_id: str, queue: asyncio.Queue[ProgressEvent]) -> None:
        async with self._lock:
            self._queues[project_id].discard(queue)

    async def publish(self, project_id: str, event_type: str, message: str, payload: dict[str, Any] | None = None) -> None:
        event = ProgressEvent(event_type, message, payload)
        async with self._lock:
            self._history[project_id].append(event)
            queues = list(self._queues[project_id])
        for queue in queues:
            queue.put_nowait(event)


broker = EventBroker()
