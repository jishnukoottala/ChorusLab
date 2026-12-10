"""Per-run context shared by the gateway, tools and graph nodes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Protocol

from research_team.core.budget import BudgetGuard
from research_team.core.domains import DomainPolicy
from research_team.core.errors import RunCancelledError


@dataclass(frozen=True)
class TraceEvent:
    """One step in the live trace (persisted + streamed over SSE, FR-07)."""

    type: str  # node_started | node_finished | llm_call | llm_failover | tool_call | ...
    agent: str  # planner | researcher | writer | critic | system | gateway
    payload: dict[str, Any] = field(default_factory=dict)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    ts: datetime = field(default_factory=lambda: datetime.now(UTC))


class EventEmitter(Protocol):
    async def emit(self, event: TraceEvent) -> None: ...


class NullEmitter:
    async def emit(self, event: TraceEvent) -> None:
        return None


@dataclass
class RunContext:
    run_id: str
    budget: BudgetGuard
    emitter: EventEmitter = field(default_factory=NullEmitter)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    llm_provider: str | None = None  # None = full failover chain; a name pins the run to that provider
    domains: DomainPolicy = field(default_factory=DomainPolicy)  # which sites this run may use (ADR-007)
    # The date agents treat as "now" (UTC, from the server's clock). Without it the models assume their training
    # cutoff and search for stale years. Set when the context is built, so a resumed run gets the resume date.
    today: date = field(default_factory=lambda: datetime.now(UTC).date())

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise RunCancelledError(f"run {self.run_id} was cancelled")

    async def emit(self, event: TraceEvent) -> None:
        await self.emitter.emit(event)
