"""Which step of a run is executing now: stage, plan question, revision and follow-up round (T-126 / T-128).

Parallel researchers share one gateway and one tool layer, so a model or tool call cannot tell on its own which plan
question it serves. Each graph node opens a `step_scope`; the gateway and the tool instrument read `scope_fields()` and
stamp it on every `llm_call`, `llm_retry`, `llm_failover` and `tool_call` event and on the Langfuse observation.

A `ContextVar` is copied into every asyncio task when the task is created, so each parallel researcher keeps its own
scope without any locking, and a scope opened inside one task never leaks into another.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class StepScope:
    stage: str  # the graph node: plan, replan, research, write, critique, verify, followup_plan, single_agent, ...
    sub_question: str | None = None  # plan question id (q1, q2, ...) for a researcher; None for whole-report steps
    revision: int | None = None  # writer and critic rounds: 0 for the first draft
    followup_round: int | None = None  # "Not what I needed" round (ADR-009); None outside follow-ups

    def fields(self) -> dict[str, Any]:
        """As event payload fields, leaving out what does not apply."""
        return {key: value for key, value in asdict(self).items() if value is not None}


_current: ContextVar[StepScope | None] = ContextVar("research_team_step_scope", default=None)


@contextmanager
def step_scope(scope: StepScope) -> Iterator[StepScope]:
    token = _current.set(scope)
    try:
        yield scope
    finally:
        _current.reset(token)


def current_scope() -> StepScope | None:
    return _current.get()


def scope_fields() -> dict[str, Any]:
    """The current scope as event payload fields, leaving out what is not set (no scope = no fields)."""
    scope = _current.get()
    return {} if scope is None else scope.fields()
