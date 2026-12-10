"""Agents know today's date from the server, the planner runs on its own cheap route, reports carry their date.

Without the date, models assume their training cutoff: the planner wrote searches such as
"latest Chinese large language models 2024" in December 2026.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from research_team.agents.prompts import format_date, load_prompt
from research_team.agents.report import render_report
from research_team.agents.schemas import Claim, ClaimVerdict, DraftReport, ReportSection
from research_team.config import Settings
from research_team.graph.builder import build_graph
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.llm.pricing import PriceTable
from research_team.llm.types import RouteStep, parse_route
from tests.agent_fakes import make_deps, research_llm
from tests.fakes import PRICING, FakeProvider, make_ctx

DAY = date(2026, 12, 10)
AGENT_PROMPTS = ["planner", "planner_revise", "researcher", "writer", "critic", "single_agent"]
POLICY = GatewayPolicy(max_retries=0, retry_base_delay=0, retry_max_delay=0, requests_per_minute=100_000)


@pytest.mark.parametrize("prompt", AGENT_PROMPTS)
def test_every_agent_prompt_states_todays_date(prompt: str) -> None:
    rendered = load_prompt(prompt, today=DAY, MAX_SUB_QUESTIONS=5, MAX_SEARCHES=3)
    assert "Thursday 10 December 2026 (2026-12-10)" in rendered
    assert "Do not put a year in a web search query" in rendered


@pytest.mark.parametrize("prompt", AGENT_PROMPTS)
def test_an_agent_prompt_without_a_date_fails_fast(prompt: str) -> None:
    with pytest.raises(ValueError, match="Unrendered placeholder"):
        load_prompt(prompt, MAX_SUB_QUESTIONS=5, MAX_SEARCHES=3)


def test_format_date_reads_the_same_everywhere() -> None:
    assert format_date(date(2027, 1, 5)) == "5 January 2027"


def test_run_context_date_comes_from_the_server_clock() -> None:
    ctx, _ = make_ctx()
    assert ctx.today == datetime.now(UTC).date()


async def test_a_full_run_gives_every_agent_the_run_date_and_the_planner_its_route() -> None:
    ctx, emitter = make_ctx()
    ctx.today = DAY
    respond = research_llm()
    deps, openai, _ = make_deps(ctx, respond)
    anthropic = FakeProvider("anthropic", default=respond)
    deps.gateway = LLMGateway([openai, anthropic], PRICING, policy=POLICY)
    deps.config = replace(deps.config, planner_route=(RouteStep("anthropic", "claude-haiku-5-5"),))
    state = await build_graph(InMemorySaver()).ainvoke(
        {"topic": "Compare vector databases", "max_revisions": 2},
        {"configurable": {"thread_id": "t"}, "recursion_limit": 60}, context=deps)

    assert state["outcome"] == "completed"
    assert [r.purpose for r in anthropic.calls] == ["planner.plan"]
    [planner_call] = [e for e in emitter.of_type("llm_call") if e.payload["purpose"] == "planner.plan"]
    assert (planner_call.payload["provider"], planner_call.payload["model"]) == ("anthropic", "claude-haiku-5-5")
    assert "planner.plan" not in {r.purpose for r in openai.calls}
    for call in [*anthropic.calls, *openai.calls]:
        assert "10 December 2026" in call.system, call.purpose
    assert "_Published 10 December 2026_" in state["report_markdown"]


def test_report_states_when_it_was_published() -> None:
    claim = Claim(id="c1", text="Water boils at 100 C at sea level.", citations=[], quote="boils")
    draft = DraftReport(title="Boiling", sections=[ReportSection(heading="Facts", claims=[claim])])
    verdicts = {"c1": ClaimVerdict(claim_id="c1", verdict="supported", reason="ok")}
    markdown = render_report(draft, verdicts, {}, DAY).markdown
    assert markdown.startswith("# Boiling\n\n_Published 10 December 2026_\n\n## Facts")


def test_settings_default_planner_is_the_newest_cheap_model_of_each_provider() -> None:
    assert parse_route(Settings(_env_file=None).planner_route) == (  # type: ignore[call-arg]
        RouteStep("openai", "gpt-6-luna"), RouteStep("anthropic", "claude-haiku-5-5"),
        RouteStep("gemini", "gemini-3.1-flash-lite"))


def test_settings_refuse_an_unknown_planner_provider() -> None:
    with pytest.raises(ValidationError, match="PLANNER_ROUTE names unknown provider"):
        Settings(_env_file=None, planner_route="mistral:small")  # type: ignore[call-arg]


def test_every_planner_model_has_a_price() -> None:
    """A model missing from pricing.yaml is billed at the pessimistic unknown rate: the planner would eat the cap."""
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    pricing = PriceTable.load(settings.pricing_file)
    for step in parse_route(settings.planner_route):
        assert step.model in pricing.models, step.model
