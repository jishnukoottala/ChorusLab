"""Runs the golden dataset through the real run service and judges the results.

Runs are sequential on purpose: latency is one of the measured metrics, and parallel runs would
inflate it (and make the page recorder ambiguous). A hard total-cost ceiling stops the evaluation
before it can overspend; whatever finished is still scored.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from research_team.agents.verification import ground_claim
from research_team.container import Container
from research_team.core.budget import RunLimits
from research_team.evaluation.dataset import GoldenTopic
from research_team.evaluation.judge import ClaimJudge
from research_team.evaluation.metrics import check_expectations
from research_team.evaluation.recorder import RecordingFetcher
from research_team.evaluation.records import (
    ClaimJudgement,
    ClaimRecord,
    ControlOutcome,
    RunObservation,
    SourceRecord,
)
from research_team.persistence.models import RunRecord
from research_team.service import TERMINAL, RunRequest

Progress = Callable[[str], None]
POLL_SECONDS = 0.5


@dataclass
class EvalOutcome:
    observations: list[RunObservation] = field(default_factory=list)
    judgements: list[ClaimJudgement] = field(default_factory=list)
    controls: list[ControlOutcome] = field(default_factory=list)
    judge_cost_usd: float = 0.0
    judge_failures: list[str] = field(default_factory=list)  # run ids whose claims could not be judged
    stopped_early: str | None = None

    @property
    def run_cost_usd(self) -> float:
        return sum(o.cost_usd for o in self.observations)

    @property
    def total_cost_usd(self) -> float:
        return self.run_cost_usd + self.judge_cost_usd


def _claims_and_sources(run: RunRecord, texts: dict[str, str]) -> tuple[list[ClaimRecord], list[SourceRecord]]:
    result: dict[str, Any] = run.result or {}
    verdicts = {v["claim_id"]: v["verdict"] for v in result.get("verdicts", [])}
    sections = (result.get("draft") or {}).get("sections", [])
    claims = [
        ClaimRecord(
            id=c["id"], text=c["text"], citations=list(c["citations"]), quote=c["quote"],
            critic_verdict=verdicts.get(c["id"]),
            grounded=ground_claim(c["id"], c["quote"], c["citations"], texts).grounded,
        )
        for section in sections for c in section["claims"]
    ]
    sources = [
        SourceRecord(id=s["id"], url=s["url"], title=s["title"], chars=len(texts.get(s["id"], "")),
                     injection_flags=list(s.get("injection_flags", [])))
        for s in result.get("sources", [])
    ]
    return claims, sources


class EvalRunner:
    def __init__(
        self, container: Container, recorder: RecordingFetcher, *, limits: RunLimits,
        run_timeout_seconds: float = 600.0, owner: str = "evaluation",
    ) -> None:
        self._container = container
        self._recorder = recorder
        self._limits = limits
        self._timeout = run_timeout_seconds
        self._owner = owner

    async def observe(self, topic: GoldenTopic, mode: str, repetition: int, max_cost: float) -> RunObservation:
        service, repository = self._container.service, self._container.repository
        limits = RunLimits(self._limits.max_steps, self._limits.max_tokens,
                           min(self._limits.max_cost_usd, max_cost), self._limits.max_revisions)
        self._recorder.take()  # discard anything left over from a previous run
        started = time.monotonic()
        # The harness runs unattended, so it skips plan review explicitly (ADR-008: the API default is to pause).
        record = await service.start(RunRequest(topic.topic, "single" if mode == "single" else "multi",
                                                require_plan_approval=False, limits=limits, owner=self._owner))
        timed_out = False
        deadline = started + self._timeout
        while True:
            current = await repository.get(record.id)
            assert current is not None
            if current.status in TERMINAL:
                break
            if time.monotonic() > deadline:
                timed_out = True
                await service.cancel(record.id)
                await asyncio.sleep(POLL_SECONDS)
                current = await repository.get(record.id)
                assert current is not None
                break
            await asyncio.sleep(POLL_SECONDS)
        wall = time.monotonic() - started

        texts = self._recorder.take()
        claims, sources = _claims_and_sources(current, texts)
        cited = {sid for c in claims for sid in c.citations} & {s.id for s in sources}
        events = await repository.events_after(record.id, 0)
        providers = sorted({str(e.payload.get("provider")) for e in events if e.type == "llm_call"})
        models = sorted({str(e.payload.get("model")) for e in events if e.type == "llm_call"})
        return RunObservation(
            topic_id=topic.id, topic=topic.topic, category=topic.category, mode=mode, repetition=repetition,
            run_id=record.id, status=current.status, error="evaluation timeout" if timed_out else current.error,
            wall_seconds=round(wall, 2), cost_usd=current.cost_usd, tokens_in=current.tokens_in,
            tokens_out=current.tokens_out, steps=current.steps,
            revisions=int((current.result or {}).get("revisions", 0)),
            report_markdown=current.report_markdown, claims=claims, sources=sources, providers_used=providers,
            models_used=models,
            failovers=sum(e.type == "llm_failover" for e in events),
            tool_failures=sum(e.type == "tool_call" and e.payload.get("ok") is False for e in events),
            expectation_failures=check_expectations(topic.expect, current.report_markdown, claims, len(cited)),
            source_texts={sid: text for sid, text in texts.items() if sid in {s.id for s in sources}},
        )


async def run_evaluation(
    runner: EvalRunner, judge: ClaimJudge, topics: list[GoldenTopic], modes: list[str], repetitions: int,
    max_total_cost_usd: float, outcome: EvalOutcome, progress: Progress = lambda _: None,
) -> EvalOutcome:
    """Fills `outcome` as it goes, so a caller can still save partial results if this is interrupted."""
    total = len(topics) * len(modes) * repetitions
    done = 0
    for topic in topics:
        for repetition in range(1, repetitions + 1):
            for mode in modes:
                remaining = max_total_cost_usd - outcome.total_cost_usd
                if remaining <= 0:
                    outcome.stopped_early = (
                        f"total cost ceiling ${max_total_cost_usd:.2f} reached after {done} of {total} runs")
                    progress(outcome.stopped_early)
                    return outcome
                done += 1
                progress(f"[{done}/{total}] {topic.id} ({mode}, rep {repetition}), ${outcome.total_cost_usd:.3f} spent")
                observation = await runner.observe(topic, mode, repetition, remaining)
                outcome.observations.append(observation)
                try:
                    judged = await judge.judge_run(observation)
                except Exception as exc:  # a judge outage must not discard runs that are already paid for
                    outcome.judge_failures.append(observation.run_id)
                    progress(f"    judge failed for this run ({type(exc).__name__}); its claims are left unjudged")
                else:
                    outcome.judgements += judged.judgements
                    outcome.controls += judged.controls
                    outcome.judge_cost_usd += judged.cost_usd
                observation.source_texts = {}  # judged (or not): free the memory, never persisted
                progress(f"    {observation.status} in {observation.wall_seconds:.0f}s, ${observation.cost_usd:.3f}, "
                         f"{len(observation.claims)} claims")
    return outcome
