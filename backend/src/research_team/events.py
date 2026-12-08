"""In-process event bus: persist every trace event, then fan out to live SSE subscribers.

Seq numbers are allocated per run here (single writer per run), which gives SSE clients
a gap-free cursor for Last-Event-ID replay. Multi-replica deployments would swap the
fan-out for Postgres LISTEN/NOTIFY or Redis pub/sub behind the same interface.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from research_team.core.context import TraceEvent
from research_team.persistence.repository import RunRepository

logger = logging.getLogger(__name__)
SUBSCRIBER_QUEUE_SIZE = 1_000


@dataclass(frozen=True)
class PublishedEvent:
    seq: int
    run_id: str
    type: str
    agent: str
    payload: dict[str, Any]
    tokens_in: int
    tokens_out: int
    cost_usd: float
    ts: str

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()


class RunEventBus:
    def __init__(self, repository: RunRepository) -> None:
        self._repository = repository
        self._seq: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._subscribers: dict[str, set[asyncio.Queue[PublishedEvent]]] = defaultdict(set)

    async def publish(self, run_id: str, event: TraceEvent) -> PublishedEvent:
        async with self._locks[run_id]:
            if run_id not in self._seq:  # first event since (re)start: continue after persisted seq
                self._seq[run_id] = await self._repository.max_seq(run_id)
            self._seq[run_id] += 1
            seq = self._seq[run_id]
            await self._repository.append_event(run_id, seq, event)
        published = PublishedEvent(
            seq=seq, run_id=run_id, type=event.type, agent=event.agent, payload=event.payload,
            tokens_in=event.tokens_in, tokens_out=event.tokens_out, cost_usd=event.cost_usd,
            ts=event.ts.isoformat(),
        )
        for queue in list(self._subscribers[run_id]):
            try:
                queue.put_nowait(published)
            except asyncio.QueueFull:  # slow client: drop live events; it can replay from the DB
                logger.warning("SSE subscriber queue full for run %s", run_id)
        return published

    def subscribe(self, run_id: str) -> asyncio.Queue[PublishedEvent]:
        queue: asyncio.Queue[PublishedEvent] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)
        self._subscribers[run_id].add(queue)
        return queue

    def unsubscribe(self, run_id: str, queue: asyncio.Queue[PublishedEvent]) -> None:
        self._subscribers[run_id].discard(queue)
        if not self._subscribers[run_id]:
            self._subscribers.pop(run_id, None)

    def forget(self, run_id: str) -> None:
        """Drop the in-memory cursor once a run is finished (memory hygiene)."""
        self._seq.pop(run_id, None)
        self._locks.pop(run_id, None)


class BusEmitter:
    """Adapter: RunContext.emit -> RunEventBus.publish."""

    def __init__(self, bus: RunEventBus, run_id: str) -> None:
        self._bus = bus
        self._run_id = run_id

    async def emit(self, event: TraceEvent) -> None:
        await self._bus.publish(self._run_id, event)
