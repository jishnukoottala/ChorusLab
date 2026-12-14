"""The whole evaluation pipeline, offline: real service and database, scripted models, fake judge (T-34)."""

from __future__ import annotations

import asyncio
import csv
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from research_team.config import Settings
from research_team.container import ContainerOverrides, open_container
from research_team.core.budget import RunLimits
from research_team.evaluation import cli as eval_cli
from research_team.evaluation import runner as runner_module
from research_team.evaluation.dataset import Expectation, GoldenTopic
from research_team.evaluation.intent_fit import FitAssessment, IntentJudge, structure
from research_team.evaluation.judge import ClaimJudge, JudgeAssessment, _Label
from research_team.evaluation.outputs import load_intent_fits, load_results, write_results
from research_team.evaluation.recorder import RecordingFetcher
from research_team.evaluation.records import RunObservation
from research_team.evaluation.render import render_markdown
from research_team.evaluation.runner import EvalOutcome, EvalRunner, run_evaluation
from research_team.evaluation.scorecard import Scorecard, Thresholds, build_scorecard
from research_team.llm.base import ProviderError, ProviderErrorKind
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.llm.types import LLMRequest
from research_team.observability.tracing import NoopTracer
from research_team.tools.fetch import PageFetcher
from tests.agent_fakes import FakeFetcher, FakeSearch, research_llm
from tests.fakes import PRICING, FakeProvider
from tests.migrations_util import migrate

REPO = Path(__file__).resolve().parents[3]
TOPIC = GoldenTopic(id="vector-dbs", topic="How do vector databases work?", category="technical",
                    difficulty="easy", expect=Expectation(min_claims=1, min_sources=1, keywords_any=["vector"]))
CLAIM_ID = re.compile(r'<claim id="([^"]+)"')


def judge_by_rule(verdict_for: Callable[[str], str]) -> Callable[[LLMRequest], str]:
    """A fake judge: labels every claim id in the request using `verdict_for(claim_id)`."""
    def respond(request: LLMRequest) -> str:
        ids = CLAIM_ID.findall(request.messages[-1].content)
        return JudgeAssessment(judgements=[
            _Label(claim_id=i, verdict=verdict_for(i), reason="scripted") for i in ids]).model_dump_json()  # type: ignore[arg-type]
    return respond


def sound_judge(claim_id: str) -> str:
    return "unsupported" if claim_id == "k2" else "supported"  # k1/k2 are the hidden controls


def sloppy_judge(claim_id: str) -> str:
    return "supported"  # says yes to everything, including the unrelated control claim


def make_judge(respond: Callable[[LLMRequest], str] | ProviderError, name: str = "fakejudge") -> ClaimJudge:
    provider = FakeProvider(name, default=respond if callable(respond) else None,
                            script=[respond] if isinstance(respond, ProviderError) else [])
    return ClaimJudge(LLMGateway([provider], PRICING, policy=GatewayPolicy(
        max_retries=0, requests_per_minute=100_000, breaker_failure_threshold=100)))


@dataclass
class Harness:
    runner: EvalRunner


@pytest.fixture
async def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Harness]:
    monkeypatch.setattr(runner_module, "POLL_SECONDS", 0.02)
    database_url = f"sqlite+aiosqlite:///{tmp_path}/eval.db"
    await asyncio.to_thread(migrate, database_url)
    settings = Settings(_env_file=None, app_env="test", api_tokens=[SecretStr("t")],  # type: ignore[call-arg]
                        database_url=database_url, openai_api_key=None, anthropic_api_key=None,
                        tavily_api_key=None, langfuse_public_key=None, langfuse_secret_key=None)
    holder: list[RecordingFetcher] = []

    def record(inner: PageFetcher) -> PageFetcher:
        holder.append(RecordingFetcher(inner))
        return holder[0]

    gateway = LLMGateway([FakeProvider("openai", default=research_llm())], PRICING, policy=GatewayPolicy(
        max_retries=0, requests_per_minute=100_000, breaker_failure_threshold=100))
    overrides = ContainerOverrides(gateway=gateway, search=FakeSearch(), fetcher=FakeFetcher(),
                                   tracer=NoopTracer(), checkpointer=InMemorySaver(), wrap_fetcher=record)
    async with open_container(settings, overrides) as container:
        limits = RunLimits(max_steps=40, max_tokens=1_000_000, max_cost_usd=10.0, max_revisions=2)
        yield Harness(EvalRunner(container, holder[0], limits=limits, run_timeout_seconds=30))


def card_for(outcome: EvalOutcome, judge: ClaimJudge) -> Scorecard:
    return build_scorecard(outcome, Thresholds.from_matrix(REPO / "config" / "decision_matrix.yaml"),
                           dataset_version=1, repetitions=1, judge_providers=sorted(judge.providers_used),
                           judge_models=sorted(judge.models_used))


async def evaluate(h: Harness, judge: ClaimJudge, modes: list[str], ceiling: float = 100.0) -> EvalOutcome:
    outcome = EvalOutcome()
    await run_evaluation(h.runner, judge, [TOPIC], modes, 1, ceiling, outcome)
    return outcome


async def test_full_pipeline_scores_both_modes(harness: Harness, tmp_path: Path) -> None:
    judge = make_judge(judge_by_rule(sound_judge))
    outcome = await evaluate(harness, judge, ["multi", "single"])

    assert [o.mode for o in outcome.observations] == ["multi", "single"]
    for obs in outcome.observations:
        assert obs.produced_report and obs.claims and obs.sources
        assert all(c.grounded for c in obs.claims), "recorded page text must contain the quotes the writer used"
        assert obs.providers_used == ["openai"] and obs.expectation_failures == []
        assert obs.source_texts == {}, "page text must be released after judging"
    assert {c.kind for c in outcome.controls} == {"positive", "negative"} and all(c.correct for c in outcome.controls)

    card = card_for(outcome, judge)
    assert card.summaries["multi"].judge_supported.rate == 1.0
    assert card.judge.controls.rate == 1.0 and card.judge.independent_of_generator
    assert card.summaries["single"].critic_supported.rate == 1.0  # deterministic-only verdicts in single mode
    assert any("same vendor" in c for c in card.caveats) is False
    assert any("No human labels" in c for c in card.caveats)

    write_results(tmp_path / "out", card, outcome.observations, outcome.judgements, outcome.controls)
    loaded, observations, judgements = load_results(tmp_path / "out" / "results.json")
    assert render_markdown(loaded, observations, judgements) == (tmp_path / "out" / "scorecard.md").read_text()
    assert "page_text" not in (tmp_path / "out" / "results.json").read_text()
    rows = list(csv.DictReader((tmp_path / "out" / "claims.csv").open()))
    assert len(rows) == sum(len(o.claims) for o in outcome.observations)
    assert {r["judge_verdict"] for r in rows} == {"supported"} and {r["human_label"] for r in rows} == {""}
    assert (tmp_path / "out" / "reports" / "vector-dbs-multi-1.md").exists()


async def test_a_sloppy_judge_is_exposed_by_its_controls(harness: Harness) -> None:
    judge = make_judge(judge_by_rule(sloppy_judge))
    outcome = await evaluate(harness, judge, ["multi"])
    card = card_for(outcome, judge)
    assert card.judge.negative_controls.rate == 0.0 and card.judge.positive_controls.rate == 1.0
    assert any("failed 1 of 2 control claims" in c for c in card.caveats)


async def test_a_judge_from_the_same_vendor_is_flagged(harness: Harness) -> None:
    judge = make_judge(judge_by_rule(sound_judge), name="openai")
    card = card_for(await evaluate(harness, judge, ["multi"]), judge)
    assert not card.judge.independent_of_generator
    assert any("same vendor" in c for c in card.caveats)


async def test_the_cost_ceiling_is_a_hard_cap_on_the_run_itself(harness: Harness) -> None:
    """Each run is limited to what is left of the ceiling, so the evaluation can never overspend it."""
    judge = make_judge(judge_by_rule(sound_judge))
    outcome = await evaluate(harness, judge, ["multi"], ceiling=0.001)
    run = outcome.observations[0]
    assert run.status == "budget_exceeded" and run.cost_usd <= 0.001


async def test_evaluation_stops_before_a_run_it_cannot_afford() -> None:
    class StubRunner:
        def __init__(self) -> None:
            self.caps: list[float] = []

        async def observe(self, topic: GoldenTopic, mode: str, repetition: int, max_cost: float,
                          intent: str = "general") -> RunObservation:
            self.caps.append(max_cost)
            return RunObservation(
                topic_id=topic.id, topic=topic.topic, category=topic.category, mode=mode, repetition=repetition,
                run_id=f"r{len(self.caps)}", status="completed", wall_seconds=1, cost_usd=1.0,
                tokens_in=1, tokens_out=1, steps=1, revisions=0, report_markdown="x")

    stub = StubRunner()
    outcome = EvalOutcome()
    await run_evaluation(stub, make_judge(judge_by_rule(sound_judge)), [TOPIC], ["multi", "single"],  # type: ignore[arg-type]
                         1, max_total_cost_usd=1.0, outcome=outcome)
    assert stub.caps == [1.0] and len(outcome.observations) == 1
    assert outcome.stopped_early and "ceiling $1.00 reached after 1 of 2 runs" in outcome.stopped_early


async def test_a_judge_outage_does_not_discard_finished_runs(harness: Harness) -> None:
    judge = make_judge(ProviderError("fakejudge", ProviderErrorKind.SERVER, "judge is down"))
    outcome = await evaluate(harness, judge, ["multi"])
    assert len(outcome.observations) == 1 and outcome.judge_failures == [outcome.observations[0].run_id]
    card = card_for(outcome, judge)
    assert card.summaries["multi"].judge_supported.total == 0
    assert any("could not be judged" in c for c in card.caveats)


async def test_comparison_flags_the_adr_001_revisit_trigger(harness: Harness) -> None:
    """Identical fakes in both modes: accuracy is indistinguishable, so the cheaper baseline must be flagged."""
    judge = make_judge(judge_by_rule(sound_judge))
    outcome = await evaluate(harness, judge, ["multi", "single"])
    outcome.observations[0].cost_usd = 0.30
    outcome.observations[1].cost_usd = 0.05
    comparison = " ".join(card_for(outcome, judge).comparison)
    assert "not distinguishable from noise" in comparison and "ADR-001 REVISIT TRIGGER MET" in comparison


def test_judge_provider_prefers_another_vendor() -> None:
    assert eval_cli.choose_judge_provider(["openai", "anthropic"], "openai") == "anthropic"
    assert eval_cli.choose_judge_provider(["openai"], "openai") == "openai"


# --- ADR-009 part C: runs per intent and a fit-to-purpose rating ---------------------------------------------------


def fit_judge(rating: int) -> Callable[[LLMRequest], str]:
    def respond(request: LLMRequest) -> str:
        assert request.purpose == "eval.intent_fit"
        return FitAssessment(rating=rating, unsourced_text=False, reason="fits").model_dump_json()
    return respond


async def test_intent_runs_are_rated_for_fit_and_saved(harness: Harness, tmp_path: Path) -> None:
    judge = make_judge(judge_by_rule(sound_judge))
    intent_judge = IntentJudge(make_judge(fit_judge(4))._gateway)
    outcome = EvalOutcome()
    await run_evaluation(harness.runner, None, [TOPIC], ["multi"], 1, 100.0, outcome,
                         intents=["general", "decision_brief"], intent_judge=intent_judge)
    assert [o.intent for o in outcome.observations] == ["general", "decision_brief"]
    assert outcome.judgements == []  # claim judging skipped on request
    (fit,) = outcome.intent_fits  # the general report is not rated
    assert fit.intent == "decision_brief" and fit.rating == 4
    assert fit.expected_sections == ["Answer", "Options", "Risks", "Open questions"]
    card = card_for(outcome, judge)
    write_results(tmp_path / "out", card, outcome.observations, [], [], outcome.intent_fits)
    text = (tmp_path / "out" / "scorecard.md").read_text()
    assert "## Fit to purpose" in text and "| decision_brief | 1 | 4.00 (1 rated) |" in text
    assert load_intent_fits(tmp_path / "out" / "results.json") == outcome.intent_fits
    assert (tmp_path / "out" / "reports" / f"{TOPIC.id}-multi-decision_brief-1.md").exists()


def test_structure_finds_required_sections_and_their_order() -> None:
    markdown = "# T\n\n## Answer\n\nx\n\n## Costs\n\ny\n\n## Risks\n\nz\n\n## Sources\n"
    assert structure(markdown, "decision_brief") == (["Answer", "Options", "Risks", "Open questions"],
                                                     ["Answer", "Risks"], True)
    assert structure("## Risks\n\n## Answer\n", "decision_brief")[2] is False
    assert structure(markdown, "general") == ([], [], True)
