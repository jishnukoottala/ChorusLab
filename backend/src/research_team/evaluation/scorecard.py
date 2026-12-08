"""Scorecard: measured numbers against the thresholds in config/decision_matrix.yaml.

Verdicts are deliberately not just pass/fail. With a small sample a point estimate can look fine
by luck, so a rate passes only when its whole 95% interval is on the good side, fails only when the
whole interval is on the bad side, and is INCONCLUSIVE otherwise. Percentile metrics (latency, cost)
have no interval, so below MIN_RUNS_FOR_TAIL runs they are only ever INDICATIVE.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from research_team.evaluation.metrics import ModeSummary, Proportion, summarise
from research_team.evaluation.records import ControlOutcome
from research_team.evaluation.runner import EvalOutcome

Verdict = Literal["PASS", "FAIL", "INCONCLUSIVE", "INDICATIVE PASS", "INDICATIVE FAIL", "NO DATA"]
MIN_RUNS_FOR_TAIL = 20
GATED_MODE = "multi"  # the product; single-agent is the comparison baseline, not gated


class Thresholds(BaseModel):
    latency_p95_sec: float
    cost_ceiling_per_run_usd: float
    citation_accuracy_min: float
    max_failure_rate: float

    @classmethod
    def from_matrix(cls, path: Path) -> Thresholds:
        constraints = yaml.safe_load(path.read_text(encoding="utf-8"))["workload_profile"]["constraints"]
        return cls(**{name: constraints[name] for name in cls.model_fields})


class Check(BaseModel):
    requirement: str
    mode: str
    measured: str
    verdict: Verdict


class JudgeInfo(BaseModel):
    providers: list[str]
    models: list[str]
    independent_of_generator: bool
    controls: Proportion  # all controls answered correctly
    positive_controls: Proportion  # quotes correctly labelled supported
    negative_controls: Proportion  # unrelated true claims correctly labelled unsupported
    unjudged_runs: int


class Scorecard(BaseModel):
    created_at: str
    dataset_version: int
    repetitions: int
    modes: list[str]
    generator_providers: list[str]
    generator_models: list[str]
    thresholds: Thresholds
    judge: JudgeInfo
    summaries: dict[str, ModeSummary]
    checks: list[Check]
    comparison: list[str]
    caveats: list[str]
    stopped_early: str | None
    total_cost_usd: float
    judge_cost_usd: float


def at_least(p: Proportion, minimum: float) -> Verdict:
    if p.total == 0:
        return "NO DATA"
    return "PASS" if p.low >= minimum else "FAIL" if p.high < minimum else "INCONCLUSIVE"


def at_most(p: Proportion, maximum: float) -> Verdict:
    if p.total == 0:
        return "NO DATA"
    return "PASS" if p.high <= maximum else "FAIL" if p.low > maximum else "INCONCLUSIVE"


def tail_below(value: float | None, limit: float, runs: int) -> Verdict:
    if value is None:
        return "NO DATA"
    ok = value <= limit
    if runs >= MIN_RUNS_FOR_TAIL:
        return "PASS" if ok else "FAIL"
    return "INDICATIVE PASS" if ok else "INDICATIVE FAIL"


def _pct(p: Proportion) -> str:
    if p.rate is None:
        return "n/a"
    return f"{p.rate:.2f} ({p.low:.2f}-{p.high:.2f}), {p.successes}/{p.total}"


def _checks(mode: str, s: ModeSummary, t: Thresholds) -> list[Check]:
    failures = Proportion.of(s.completion.total - s.completion.successes, s.completion.total)
    p95_latency = f"{s.latency_p95:.0f}s" if s.latency_p95 is not None else "n/a"
    p95_cost = f"${s.cost_p95:.3f}" if s.cost_p95 is not None else "n/a"
    return [
        Check(requirement=f"NFR-12 failure rate <= {t.max_failure_rate:.0%}", mode=mode,
              measured=_pct(failures), verdict=at_most(failures, t.max_failure_rate)),
        Check(requirement=f"NFR-11 citation accuracy >= {t.citation_accuracy_min:.2f} (judge)", mode=mode,
              measured=_pct(s.judge_supported), verdict=at_least(s.judge_supported, t.citation_accuracy_min)),
        Check(requirement=f"NFR-10 latency P95 <= {t.latency_p95_sec:.0f}s", mode=mode, measured=p95_latency,
              verdict=tail_below(s.latency_p95, t.latency_p95_sec, s.runs)),
        Check(requirement=f"cost P95 <= ${t.cost_ceiling_per_run_usd:.2f} per run", mode=mode, measured=p95_cost,
              verdict=tail_below(s.cost_p95, t.cost_ceiling_per_run_usd, s.runs)),
    ]


def _accuracy_lines(multi: ModeSummary, single: ModeSummary) -> list[str]:
    m, s = multi.judge_supported, single.judge_supported
    if m.rate is None or s.rate is None:
        return ["Citation accuracy cannot be compared: one mode has no judged claims."]
    overlap = m.low <= s.high and s.low <= m.high
    verdict = ("overlap, so the difference is not distinguishable from noise at this sample size"
               if overlap else "do not overlap")
    lines = [f"Citation accuracy: multi {m.rate:.2f} versus single {s.rate:.2f} "
             f"({(m.rate - s.rate) * 100:+.1f} points); the intervals {verdict}."]
    cheaper = (multi.cost_mean is not None and single.cost_mean is not None
               and single.cost_mean < multi.cost_mean)
    if overlap and cheaper:
        lines.append("ADR-001 REVISIT TRIGGER MET: the single-agent baseline is not distinguishable from the graph "
                     "on citation accuracy and costs less. Gather more runs before concluding; "
                     "if it holds, a simpler design should win.")
    return lines


def _compare(summaries: dict[str, ModeSummary]) -> list[str]:
    multi, single = summaries.get("multi"), summaries.get("single")
    if multi is None or single is None:
        return ["Only one mode was run, so there is no single-versus-multi comparison."]
    lines = _accuracy_lines(multi, single)
    if multi.cost_mean and single.cost_mean:
        lines.append(f"Mean cost per run: multi ${multi.cost_mean:.3f} versus single ${single.cost_mean:.3f} "
                     f"({multi.cost_mean / single.cost_mean:.1f}x).")
    if multi.latency_p50 and single.latency_p50:
        lines.append(f"Median latency: multi {multi.latency_p50:.0f}s versus single {single.latency_p50:.0f}s.")
    lines.append("The 'critic supported' rate is not compared: single-agent mode has no critic, "
                 "only a deterministic quote check.")
    return lines


def _caveats(card: Scorecard, controls: list[ControlOutcome]) -> list[str]:
    caveats = ["No human labels yet: citation accuracy is estimated by the judge, "
               "not measured against ground truth (docs/EVALUATION.md)."]
    if not card.judge.independent_of_generator:
        vendors = ", ".join(card.judge.providers)
        caveats.append(f"The judge ({vendors}) is the same vendor as the generator, so they may share blind spots "
                       "and the judge may be over-lenient. Re-run with a different vendor as judge "
                       "for an independent estimate.")
    failed = card.judge.controls.total - card.judge.controls.successes
    if controls and failed:
        caveats.append(f"The judge failed {failed} of {card.judge.controls.total} control claims: "
                       "its labels are less trustworthy than the numbers suggest.")
    small = {m: s.runs for m, s in card.summaries.items() if s.runs < MIN_RUNS_FOR_TAIL}
    if small:
        caveats.append(f"Small sample ({small}): rates have wide intervals and P95 values are indicative only.")
    if card.judge.unjudged_runs:
        caveats.append(f"{card.judge.unjudged_runs} run(s) could not be judged; "
                       "their claims are missing from the accuracy figures.")
    if card.stopped_early:
        caveats.append(f"Stopped early: {card.stopped_early}.")
    caveats.append("Prices come from config/pricing.yaml (maintained by hand); "
                   "cost figures are only as good as that file.")
    return caveats


def build_scorecard(
    outcome: EvalOutcome, thresholds: Thresholds, *, dataset_version: int, repetitions: int,
    judge_providers: list[str], judge_models: list[str],
) -> Scorecard:
    modes = sorted({o.mode for o in outcome.observations}, key=lambda m: m != GATED_MODE)
    run_modes = {o.run_id: o.mode for o in outcome.observations}
    summaries = {
        mode: summarise(
            mode,
            [o for o in outcome.observations if o.mode == mode],
            [j for j in outcome.judgements if run_modes.get(j.run_id) == mode],
        )
        for mode in modes
    }
    generator_providers = sorted({p for o in outcome.observations for p in o.providers_used})
    positives = [c for c in outcome.controls if c.kind == "positive"]
    negatives = [c for c in outcome.controls if c.kind == "negative"]
    judge = JudgeInfo(
        providers=judge_providers, models=judge_models,
        independent_of_generator=bool(judge_providers) and not set(judge_providers) & set(generator_providers),
        controls=Proportion.of(sum(c.correct for c in outcome.controls), len(outcome.controls)),
        positive_controls=Proportion.of(sum(c.correct for c in positives), len(positives)),
        negative_controls=Proportion.of(sum(c.correct for c in negatives), len(negatives)),
        unjudged_runs=len(outcome.judge_failures),
    )
    card = Scorecard(
        created_at=datetime.now(UTC).isoformat(timespec="seconds"), dataset_version=dataset_version,
        repetitions=repetitions, modes=modes, generator_providers=generator_providers,
        generator_models=sorted({m for o in outcome.observations for m in o.models_used}),
        thresholds=thresholds, judge=judge, summaries=summaries,
        checks=[check for mode in modes for check in _checks(mode, summaries[mode], thresholds)],
        comparison=_compare(summaries), caveats=[], stopped_early=outcome.stopped_early,
        total_cost_usd=round(outcome.total_cost_usd, 4), judge_cost_usd=round(outcome.judge_cost_usd, 4),
    )
    card.caveats = _caveats(card, outcome.controls)
    return card
