"""Pure metric functions and the per-mode summary. No I/O, no models: easy to test exactly."""

from __future__ import annotations

import math
from collections.abc import Sequence

from pydantic import BaseModel

from research_team.evaluation.dataset import Expectation
from research_team.evaluation.records import ClaimJudgement, ClaimRecord, RunObservation

Z_95 = 1.96


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolation percentile, q in [0, 100]. None for no data."""
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def wilson_interval(successes: int, total: int, z: float = Z_95) -> tuple[float, float]:
    """95% Wilson score interval for a proportion. With no data it is the uninformative (0, 1)."""
    if total == 0:
        return 0.0, 1.0
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)


class Proportion(BaseModel):
    successes: int
    total: int
    rate: float | None  # None when there is nothing to measure
    low: float
    high: float

    @classmethod
    def of(cls, successes: int, total: int) -> Proportion:
        low, high = wilson_interval(successes, total)
        return cls(successes=successes, total=total, rate=successes / total if total else None, low=low, high=high)


def check_expectations(
    expect: Expectation, report: str | None, claims: Sequence[ClaimRecord], cited_sources: int
) -> list[str]:
    """Deterministic sanity checks; returns human-readable failures (empty = all passed)."""
    failures: list[str] = []
    if expect.min_claims is not None and len(claims) < expect.min_claims:
        failures.append(f"{len(claims)} claims, expected at least {expect.min_claims}")
    if expect.max_claims is not None and len(claims) > expect.max_claims:
        failures.append(f"{len(claims)} claims, expected at most {expect.max_claims}")
    if expect.min_sources is not None and cited_sources < expect.min_sources:
        failures.append(f"{cited_sources} cited sources, expected at least {expect.min_sources}")
    if expect.keywords_any:
        text = (report or "").lower()
        if not any(keyword.lower() in text for keyword in expect.keywords_any):
            failures.append(f"report mentions none of {expect.keywords_any}")
    return failures


class ModeSummary(BaseModel):
    mode: str
    runs: int
    completion: Proportion  # produced a report (NFR-12 is 1 minus this)
    status_counts: dict[str, int]
    latency_p50: float | None
    latency_p95: float | None
    latency_max: float | None
    cost_mean: float | None
    cost_p95: float | None
    cost_max: float | None
    cost_total: float
    tokens_mean: float | None
    steps_mean: float | None
    revisions_mean: float | None
    claims_mean: float | None
    grounding: Proportion  # deterministic quote-in-source rate, claim level
    critic_supported: Proportion  # the system's own verdicts: NOT comparable across modes
    judge_supported: Proportion  # independent judge, strict (citation accuracy)
    judge_lenient: Proportion  # supported or partial
    expectations: Proportion  # runs that passed every sanity expectation
    failovers: int
    tool_failures: int


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def summarise(mode: str, runs: Sequence[RunObservation], judgements: Sequence[ClaimJudgement]) -> ModeSummary:
    """Summarise the runs of one mode. `judgements` must be for these runs' claims only."""
    claims = [claim for run in runs for claim in run.claims]
    reported = [run for run in runs if run.produced_report]
    judged = {(j.run_id, j.claim_id): j.verdict for j in judgements}
    verdicts = [judged[(run.run_id, c.id)] for run in runs for c in run.claims if (run.run_id, c.id) in judged]
    latencies = [run.wall_seconds for run in runs]
    costs = [run.cost_usd for run in runs]
    status_counts: dict[str, int] = {}
    for run in runs:
        status_counts[run.status] = status_counts.get(run.status, 0) + 1
    return ModeSummary(
        mode=mode,
        runs=len(runs),
        completion=Proportion.of(len(reported), len(runs)),
        status_counts=status_counts,
        latency_p50=percentile(latencies, 50), latency_p95=percentile(latencies, 95),
        latency_max=max(latencies, default=None),
        cost_mean=_mean(costs), cost_p95=percentile(costs, 95), cost_max=max(costs, default=None),
        cost_total=sum(costs),
        tokens_mean=_mean([run.tokens_in + run.tokens_out for run in runs]),
        steps_mean=_mean([run.steps for run in runs]),
        revisions_mean=_mean([run.revisions for run in runs]),
        claims_mean=_mean([len(run.claims) for run in reported]),
        grounding=Proportion.of(sum(c.grounded for c in claims), len(claims)),
        critic_supported=Proportion.of(sum(c.critic_verdict == "supported" for c in claims), len(claims)),
        judge_supported=Proportion.of(verdicts.count("supported"), len(verdicts)),
        judge_lenient=Proportion.of(verdicts.count("supported") + verdicts.count("partial"), len(verdicts)),
        expectations=Proportion.of(sum(not run.expectation_failures for run in reported), len(reported)),
        failovers=sum(run.failovers for run in runs),
        tool_failures=sum(run.tool_failures for run in runs),
    )
