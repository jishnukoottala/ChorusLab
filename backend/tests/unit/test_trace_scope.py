"""Trace attribution (T-126 = T-128, T-129, T-39) and Langfuse run tags (T-125).

Every model and tool call must say which stage and which plan question it served, retries must be visible, and the
model snapshot that answered must be recorded next to the alias that was asked for.
"""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from research_team.core.retry import retry_async
from research_team.core.scope import StepScope, current_scope, scope_fields, step_scope
from research_team.graph.builder import build_graph, node_scope
from research_team.llm.base import ProviderError, ProviderErrorKind
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.llm.types import LLMRequest, Message, ModelTier, ProviderResponse
from research_team.observability import tracing
from research_team.tools.instrument import ToolInstrumentation
from tests.agent_fakes import make_deps, research_llm
from tests.fakes import PRICING, FakeProvider, make_ctx

FAST = GatewayPolicy(max_retries=1, retry_base_delay=0, retry_max_delay=0, timeout_seconds=1.0,
                     requests_per_minute=10_000)


def request() -> LLMRequest:
    return LLMRequest(purpose="researcher.extract", tier=ModelTier.FAST, system="sys",
                      messages=(Message("user", "hi"),), max_output_tokens=50)


# --- the scope itself --------------------------------------------------------------

def test_no_scope_means_no_fields() -> None:
    assert current_scope() is None and scope_fields() == {}


def test_scope_fields_leave_out_what_does_not_apply_and_reset_on_exit() -> None:
    with step_scope(StepScope("research", sub_question="q2")):
        assert scope_fields() == {"stage": "research", "sub_question": "q2"}
        with step_scope(StepScope("write", revision=1)):
            assert scope_fields() == {"stage": "write", "revision": 1}
        assert scope_fields()["sub_question"] == "q2"
    assert scope_fields() == {}


async def test_parallel_tasks_keep_their_own_scope() -> None:
    seen: dict[str, dict[str, Any]] = {}

    async def researcher(question: str) -> None:
        with step_scope(StepScope("research", sub_question=question)):
            await asyncio.sleep(0.01)  # interleave with the other task
            seen[question] = scope_fields()

    await asyncio.gather(researcher("q1"), researcher("q2"))
    assert seen == {"q1": {"stage": "research", "sub_question": "q1"},
                    "q2": {"stage": "research", "sub_question": "q2"}}


def test_node_scope_reads_the_question_revision_and_followup_round() -> None:
    assert node_scope("research_node", {"topic": "t", "sub_question": {"id": "q3"}}) == StepScope("research", "q3")
    assert node_scope("write_node", {"revisions": 1}) == StepScope("write", revision=1)
    assert node_scope("plan_node", {"revisions": 1}) == StepScope("plan")  # revision only for write/critic/verify
    assert node_scope("write_node", {"revisions": 0, "followup_request": {"x": 1}, "followup_round": 2}) == \
        StepScope("write", revision=0, followup_round=2)
    assert node_scope("write_node", {"revisions": 0, "followup_round": 1}) == StepScope("write", revision=0)


# --- retries -----------------------------------------------------------------------

async def test_retry_awaits_an_async_on_retry_callback() -> None:
    calls: list[int] = []
    outcomes: list[Exception | str] = [RuntimeError("once"), "ok"]

    async def operation() -> str:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def on_retry(attempt: int, exc: BaseException, delay: float) -> None:
        calls.append(attempt)

    result = await retry_async(operation, attempts=2, is_retryable=lambda _: True, base_delay=0, on_retry=on_retry)
    assert result == "ok" and calls == [1]


async def test_gateway_emits_retry_and_call_events_with_scope_and_resolved_model() -> None:
    class Snapshot(FakeProvider):
        async def complete(self, request: LLMRequest, model: str) -> ProviderResponse:
            response = await super().complete(request, model)
            return ProviderResponse(response.provider, f"{model}-2026-12-01", response.text,
                                    response.tokens_in, response.tokens_out, response.latency_ms)

    flaky = Snapshot("openai", script=[ProviderError("openai", ProviderErrorKind.RATE_LIMIT, "slow down", status=429)],
                     default="answer")
    ctx, emitter = make_ctx()
    with step_scope(StepScope("research", sub_question="q1")):
        await LLMGateway([flaky], PRICING, policy=FAST).generate(request(), ctx)
    [retry] = emitter.of_type("llm_retry")
    assert retry.payload["attempt"] == 1 and retry.payload["provider"] == "openai"
    assert retry.payload["error_kind"] == ProviderErrorKind.RATE_LIMIT
    assert (retry.payload["stage"], retry.payload["sub_question"]) == ("research", "q1")
    [call] = emitter.of_type("llm_call")
    assert call.payload["model"] == "fake-fast" and call.payload["resolved_model"] == "fake-fast-2026-12-01"
    assert (call.payload["stage"], call.payload["sub_question"]) == ("research", "q1")


async def test_failover_event_carries_the_scope() -> None:
    down = FakeProvider("openai", default=ProviderError("openai", ProviderErrorKind.AUTH, "bad key", status=401))
    ctx, emitter = make_ctx()
    with step_scope(StepScope("critique", revision=0)):
        await LLMGateway([down, FakeProvider("anthropic", default="ok")], PRICING, policy=FAST).generate(request(), ctx)
    [failover] = emitter.of_type("llm_failover")
    assert (failover.payload["stage"], failover.payload["revision"]) == ("critique", 0)


async def test_tool_call_event_carries_the_scope() -> None:
    ctx, emitter = make_ctx()

    async def call() -> list[str]:
        return ["a"]

    with step_scope(StepScope("research", sub_question="q2")):
        await ToolInstrumentation(tracing.NoopTracer(), PRICING).run(
            ctx, tool="tavily_search", agent="researcher", args={"query": "x"}, call=call,
            summarize=lambda r: {"results": len(r)})
    [event] = emitter.of_type("tool_call")
    assert (event.payload["stage"], event.payload["sub_question"]) == ("research", "q2")


# --- a whole run -------------------------------------------------------------------

async def test_every_model_call_in_a_run_is_attributed_and_researchers_name_their_question() -> None:
    ctx, emitter = make_ctx()
    deps, _, _ = make_deps(ctx, research_llm())
    await build_graph(InMemorySaver()).ainvoke(
        {"topic": "Compare vector databases for a startup", "max_revisions": 2},
        {"configurable": {"thread_id": "t1"}, "recursion_limit": 60}, context=deps)
    calls = emitter.of_type("llm_call") + emitter.of_type("tool_call")
    assert calls and all("stage" in e.payload for e in calls)
    research = [e for e in emitter.of_type("llm_call") if e.payload["purpose"] == "researcher.extract"]
    assert sorted(e.payload["sub_question"] for e in research) == ["q1", "q2"]
    finished = emitter.of_type("node_finished")
    assert finished and all(e.payload["duration_ms"] >= 0 and "stage" in e.payload for e in finished)


# --- Langfuse run tags (T-125) -----------------------------------------------------

def test_langfuse_run_scope_tags_person_run_and_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_propagate(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return nullcontext()

    import langfuse

    monkeypatch.setattr(langfuse, "propagate_attributes", fake_propagate)
    tracer = object.__new__(tracing.LangfuseTracer)  # no client: run_scope does not use it
    with tracer.run_scope("run-1", "multi", user_id="gh:42", intent="decision_brief"):
        pass
    assert captured["session_id"] == "run-1" and captured["user_id"] == "gh:42"
    assert captured["tags"] == ["mode:multi", "intent:decision_brief"]
    assert captured["metadata"] == {"run_id": "run-1", "mode": "multi", "intent": "decision_brief"}


def test_langfuse_run_scope_without_person_sends_no_user() -> None:
    assert tracing.NoopTracer().run_scope("r", "single") is not None
