from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel

from research_team.core.errors import BudgetExceededError, RunCancelledError
from research_team.llm.base import AllProvidersFailedError, ProviderError, ProviderErrorKind
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.llm.types import LLMRequest, Message, ModelTier
from tests.fakes import PRICING, FakeProvider, make_ctx

FAST_POLICY = GatewayPolicy(max_retries=1, retry_base_delay=0, retry_max_delay=0,
                            timeout_seconds=1.0, requests_per_minute=10_000)


class Answer(BaseModel):
    answer: str
    confidence: float


def request(schema: type[BaseModel] | None = None, max_out: int = 100) -> LLMRequest:
    return LLMRequest(purpose="planner.plan", tier=ModelTier.STRONG, system="sys",
                      messages=(Message("user", "hello"),), response_schema=schema,
                      max_output_tokens=max_out)


def server_error(provider: str) -> ProviderError:
    return ProviderError(provider, ProviderErrorKind.SERVER, "boom", status=500)


def gateway(*providers: FakeProvider, policy: GatewayPolicy = FAST_POLICY) -> LLMGateway:
    return LLMGateway(list(providers), PRICING, policy=policy)


async def test_primary_success_does_not_touch_fallback() -> None:
    primary, fallback = FakeProvider("openai", default="hi"), FakeProvider("anthropic", default="x")
    ctx, emitter = make_ctx()
    result = await gateway(primary, fallback).generate(request(), ctx)
    assert (result.provider, result.text, result.used_fallback) == ("openai", "hi", False)
    assert fallback.calls == []
    assert result.cost_usd == pytest.approx(PRICING.cost("fake-strong", 100, 50))
    assert ctx.budget.spent.cost_usd == pytest.approx(result.cost_usd)
    assert len(emitter.of_type("llm_call")) == 1


async def test_failover_sends_identical_request_to_fallback() -> None:
    primary = FakeProvider("openai", script=[server_error("openai"), server_error("openai")])
    fallback = FakeProvider("anthropic", default="from fallback")
    ctx, emitter = make_ctx()
    result = await gateway(primary, fallback).generate(request(), ctx)
    assert result.provider == "anthropic" and result.used_fallback
    assert len(primary.calls) == 2  # 1 try + 1 retry
    assert fallback.calls[0] == primary.calls[0]  # same system prompt, history, schema
    [failover] = emitter.of_type("llm_failover")
    assert failover.payload["from"] == "openai" and failover.payload["to"] == "anthropic"


async def test_non_retryable_error_fails_over_without_retry() -> None:
    auth = ProviderError("openai", ProviderErrorKind.AUTH, "bad key", status=401)
    primary, fallback = FakeProvider("openai", script=[auth]), FakeProvider("anthropic", default="ok")
    result = await gateway(primary, fallback).generate(request())
    assert len(primary.calls) == 1 and result.provider == "anthropic"


async def test_circuit_opens_and_skips_unhealthy_provider() -> None:
    policy = GatewayPolicy(max_retries=0, breaker_failure_threshold=2, breaker_cooldown_seconds=60,
                           retry_base_delay=0, requests_per_minute=10_000)
    primary = FakeProvider("openai", default=server_error("openai"))
    fallback = FakeProvider("anthropic", default="ok")
    gw = gateway(primary, fallback, policy=policy)
    for _ in range(2):
        await gw.generate(request())
    assert gw.health()[0]["circuit"] == "open"
    result = await gw.generate(request())
    assert len(primary.calls) == 2  # third request skipped the open circuit
    assert result.attempts[0].error_kind == ProviderErrorKind.CIRCUIT_OPEN


async def test_all_providers_failing_raises_with_every_error() -> None:
    gw = gateway(FakeProvider("openai", default=server_error("openai")),
                 FakeProvider("anthropic", default=server_error("anthropic")))
    with pytest.raises(AllProvidersFailedError) as info:
        await gw.generate(request())
    assert [e.provider for e in info.value.errors] == ["openai", "anthropic"]


async def test_structured_output_validates_and_repairs_once() -> None:
    primary = FakeProvider("openai", script=['{"answer": "x"}', '{"answer": "x", "confidence": 0.9}'])
    parsed, result = await gateway(primary).structured(request(Answer), Answer)
    assert parsed == Answer(answer="x", confidence=0.9)
    assert "failed schema validation" in primary.calls[1].messages[-1].content
    assert result.tokens_in == 200  # both calls are paid for


async def test_invalid_output_after_repair_fails_over() -> None:
    primary = FakeProvider("openai", default="not json")
    fallback = FakeProvider("anthropic", default='{"answer": "y", "confidence": 1}')
    parsed, result = await gateway(primary, fallback).structured(request(Answer), Answer)
    assert parsed.answer == "y" and result.attempts[0].error_kind == ProviderErrorKind.INVALID_OUTPUT


async def test_markdown_fenced_json_is_accepted() -> None:
    primary = FakeProvider("openai", default='```json\n{"answer": "z", "confidence": 0.5}\n```')
    parsed, _ = await gateway(primary).structured(request(Answer), Answer)
    assert parsed.answer == "z"


async def test_timeout_is_enforced_and_fails_over() -> None:
    policy = GatewayPolicy(max_retries=0, timeout_seconds=0.05, requests_per_minute=10_000)
    slow, fallback = FakeProvider("openai", default="late", delay=1), FakeProvider("anthropic", default="ok")
    result = await gateway(slow, fallback, policy=policy).generate(request())
    assert result.provider == "anthropic"
    assert result.attempts[0].error_kind == ProviderErrorKind.TIMEOUT


async def test_budget_is_reserved_before_the_call() -> None:
    primary = FakeProvider("openai", default="hi")
    ctx, _ = make_ctx(max_cost=0.0001)  # far below worst-case reservation
    with pytest.raises(BudgetExceededError):
        await gateway(primary).generate(request(max_out=10_000), ctx)
    assert primary.calls == []  # never spent a cent


async def test_failed_attempt_tokens_are_still_charged() -> None:
    truncated = ProviderError("openai", ProviderErrorKind.INVALID_OUTPUT, "cut", tokens_in=500, tokens_out=100)
    primary, fallback = FakeProvider("openai", script=[truncated]), FakeProvider("anthropic", default="ok")
    ctx, _ = make_ctx()
    await gateway(primary, fallback).generate(request(), ctx)
    assert ctx.budget.spent.tokens_in == 600  # 500 failed + 100 successful


async def test_parallel_calls_cannot_overshoot_cost_cap() -> None:
    worst_case = PRICING.cost("fake-strong", 10, 1000)  # roughly one reservation
    ctx, _ = make_ctx(max_cost=worst_case * 2.5)
    primary = FakeProvider("openai", default="ok", delay=0.05)
    results = await asyncio.gather(
        *(gateway(primary).generate(request(max_out=1000), ctx) for _ in range(5)),
        return_exceptions=True,
    )
    assert sum(isinstance(r, BudgetExceededError) for r in results) >= 3
    assert ctx.budget.spent.cost_usd <= ctx.budget.limits.max_cost_usd


async def test_cancelled_run_stops_before_calling() -> None:
    primary = FakeProvider("openai", default="hi")
    ctx, _ = make_ctx()
    ctx.cancel_event.set()
    with pytest.raises(RunCancelledError):
        await gateway(primary).generate(request(), ctx)
    assert primary.calls == []


async def test_pinned_run_uses_only_its_provider_and_never_fails_over() -> None:
    first = FakeProvider("openai", default="from openai")
    second = FakeProvider("gemini", script=[server_error("gemini"), server_error("gemini")])
    ctx, emitter = make_ctx()
    ctx.llm_provider = "gemini"
    with pytest.raises(AllProvidersFailedError) as caught:
        await gateway(first, second).generate(request(), ctx)
    assert first.calls == [], "a pinned run must not leak calls to other vendors"
    assert [e.provider for e in caught.value.errors] == ["gemini"]
    assert emitter.of_type("llm_failover") == []


async def test_pinned_run_succeeds_on_a_non_primary_provider() -> None:
    first, second = FakeProvider("openai", default="no"), FakeProvider("gemini", default="from gemini")
    ctx, _ = make_ctx()
    ctx.llm_provider = "gemini"
    result = await gateway(first, second).generate(request(), ctx)
    assert (result.provider, result.text, result.used_fallback) == ("gemini", "from gemini", False)
    assert first.calls == []


async def test_pinning_an_unconfigured_provider_fails_fast() -> None:
    primary = FakeProvider("openai", default="hi")
    ctx, _ = make_ctx()
    ctx.llm_provider = "gemini"
    with pytest.raises(AllProvidersFailedError, match="not configured"):
        await gateway(primary).generate(request(), ctx)
    assert primary.calls == []


async def test_unpinned_run_still_uses_the_full_failover_chain() -> None:
    primary = FakeProvider("openai", script=[server_error("openai"), server_error("openai")])
    fallback = FakeProvider("gemini", default="rescued")
    ctx, _ = make_ctx()
    assert ctx.llm_provider is None
    result = await gateway(primary, fallback).generate(request(), ctx)
    assert (result.provider, result.used_fallback) == ("gemini", True)
