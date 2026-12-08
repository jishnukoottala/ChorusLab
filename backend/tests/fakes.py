"""Test doubles. Live under tests/ only: never imported by production code."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from research_team.core.budget import BudgetGuard, RunLimits
from research_team.core.context import RunContext, TraceEvent
from research_team.llm.base import ProviderError
from research_team.llm.pricing import ModelPrice, PriceTable
from research_team.llm.types import LLMRequest, ModelTier, ProviderResponse

PRICING = PriceTable(
    models={"fake-strong": ModelPrice(1.0, 2.0), "fake-fast": ModelPrice(0.1, 0.2)},
    unknown_model=ModelPrice(10.0, 20.0),
    tools={"tavily_search": 0.008},
)
REPO_ROOT = Path(__file__).resolve().parents[2]

# A scripted step is either a text payload, a ProviderError to raise, or a callable
# that inspects the request and returns text (lets agent tests answer by purpose).
Step = str | ProviderError | Callable[[LLMRequest], str]


@dataclass
class FakeProvider:
    name: str
    script: list[Step] = field(default_factory=list)
    default: Step | None = None
    delay: float = 0.0
    calls: list[LLMRequest] = field(default_factory=list)
    tokens_in: int = 100
    tokens_out: int = 50

    def model_for(self, tier: ModelTier) -> str:
        return "fake-strong" if tier is ModelTier.STRONG else "fake-fast"

    async def complete(self, request: LLMRequest, model: str) -> ProviderResponse:
        self.calls.append(request)
        if self.delay:
            await asyncio.sleep(self.delay)
        step = self.script.pop(0) if self.script else self.default
        if step is None:
            raise AssertionError(f"FakeProvider {self.name} has no scripted response")
        if isinstance(step, ProviderError):
            raise step
        text = step(request) if callable(step) else step
        return ProviderResponse(self.name, model, text, self.tokens_in, self.tokens_out, 1.0)


class ListEmitter:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    async def emit(self, event: TraceEvent) -> None:
        self.events.append(event)

    def of_type(self, event_type: str) -> list[TraceEvent]:
        return [e for e in self.events if e.type == event_type]


def make_ctx(
    *, max_cost: float = 10.0, max_tokens: int = 10_000_000, max_steps: int = 100, max_revisions: int = 2
) -> tuple[RunContext, ListEmitter]:
    emitter = ListEmitter()
    limits = RunLimits(max_steps=max_steps, max_tokens=max_tokens, max_cost_usd=max_cost,
                       max_revisions=max_revisions)
    return RunContext(run_id="run-test", budget=BudgetGuard(limits), emitter=emitter), emitter
