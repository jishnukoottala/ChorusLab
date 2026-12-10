"""Per-call provider routes: the critic on its own provider and model, with failover (CRITIC_ROUTE)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from research_team.config import Settings
from research_team.graph.builder import build_graph
from research_team.llm.base import ProviderError, ProviderErrorKind
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.llm.types import LLMRequest, Message, ModelTier, RouteStep, parse_route
from tests.agent_fakes import make_deps, research_llm
from tests.fakes import PRICING, FakeProvider, make_ctx

POLICY = GatewayPolicy(max_retries=0, retry_base_delay=0, retry_max_delay=0, requests_per_minute=100_000)
ROUTE = (RouteStep("gemini", "gemini-4-hydrogen"), RouteStep("anthropic"))


def request(route: tuple[RouteStep, ...] = ROUTE) -> LLMRequest:
    return LLMRequest(purpose="critic.verify", tier=ModelTier.STRONG, system="sys",
                      messages=(Message("user", "claims"),), route=route)


def down(provider: str) -> ProviderError:
    return ProviderError(provider, ProviderErrorKind.SERVER, "boom", status=503)


def test_parse_route() -> None:
    assert parse_route("gemini:gemini-4-hydrogen, anthropic") == ROUTE
    assert parse_route("") == () and parse_route(" , ") == ()
    with pytest.raises(ValueError, match="no provider"):
        parse_route(":gemini-4-hydrogen")


def test_settings_default_critic_is_anthropic_then_gemini_hydrogen() -> None:
    expected = (RouteStep("anthropic"), RouteStep("gemini", "gemini-4-hydrogen"))
    assert parse_route(Settings(_env_file=None).critic_route) == expected  # type: ignore[call-arg]


def test_settings_refuse_an_unknown_critic_provider() -> None:
    with pytest.raises(ValidationError, match="unknown provider"):
        Settings(_env_file=None, critic_route="mistral")  # type: ignore[call-arg]


async def test_route_picks_its_provider_and_model() -> None:
    openai, gemini, anthropic = FakeProvider("openai", default="o"), FakeProvider("gemini", default="g"), \
        FakeProvider("anthropic", default="a")
    ctx, _ = make_ctx()
    result = await LLMGateway([openai, gemini, anthropic], PRICING, policy=POLICY).generate(request(), ctx)
    assert (result.provider, result.model, result.used_fallback) == ("gemini", "gemini-4-hydrogen", False)
    assert openai.calls == [] and anthropic.calls == []


async def test_route_falls_back_to_anthropic_and_says_so_in_the_trace() -> None:
    openai = FakeProvider("openai", default="o")
    gemini = FakeProvider("gemini", default=down("gemini"))
    anthropic = FakeProvider("anthropic", default="a")
    ctx, emitter = make_ctx()
    result = await LLMGateway([openai, gemini, anthropic], PRICING, policy=POLICY).generate(request(), ctx)
    assert (result.provider, result.model, result.used_fallback) == ("anthropic", "fake-strong", True)
    assert openai.calls == []
    [failover] = emitter.of_type("llm_failover")
    assert (failover.payload["from"], failover.payload["to"]) == ("gemini", "anthropic")


async def test_route_skips_providers_without_a_key() -> None:
    openai, anthropic = FakeProvider("openai", default="o"), FakeProvider("anthropic", default="a")
    ctx, _ = make_ctx()
    result = await LLMGateway([openai, anthropic], PRICING, policy=POLICY).generate(request(), ctx)
    assert result.provider == "anthropic" and openai.calls == []


async def test_route_with_nothing_configured_uses_the_normal_order() -> None:
    openai = FakeProvider("openai", default="o")
    ctx, _ = make_ctx()
    result = await LLMGateway([openai], PRICING, policy=POLICY).generate(request(), ctx)
    assert result.provider == "openai"


async def test_a_pinned_run_ignores_the_route() -> None:
    openai, gemini = FakeProvider("openai", default="o"), FakeProvider("gemini", default="g")
    ctx, _ = make_ctx()
    ctx.llm_provider = "openai"
    result = await LLMGateway([openai, gemini], PRICING, policy=POLICY).generate(request(), ctx)
    assert (result.provider, result.model) == ("openai", "fake-strong") and gemini.calls == []


async def test_only_the_critic_uses_the_route_in_a_full_run() -> None:
    ctx, _ = make_ctx()
    respond = research_llm()
    deps, openai, _ = make_deps(ctx, respond)
    gemini = FakeProvider("gemini", default=respond)
    deps.gateway = LLMGateway([openai, gemini], PRICING, policy=POLICY)
    deps.config = replace(deps.config, critic_route=(RouteStep("gemini", "gemini-4-hydrogen"),))
    graph = build_graph(InMemorySaver())
    state = await graph.ainvoke({"topic": "Compare vector databases", "max_revisions": 2},
                                {"configurable": {"thread_id": "t"}, "recursion_limit": 60}, context=deps)
    assert state["outcome"] == "completed"
    assert {r.purpose for r in gemini.calls} == {"critic.verify"}
    assert "critic.verify" not in {r.purpose for r in openai.calls}
