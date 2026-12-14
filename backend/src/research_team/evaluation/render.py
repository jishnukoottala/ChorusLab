"""Markdown rendering of a scorecard."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from research_team.evaluation.metrics import ModeSummary, Proportion
from research_team.evaluation.records import ClaimJudgement, IntentFit, RunObservation
from research_team.evaluation.scorecard import Scorecard


def _p(p: Proportion) -> str:
    return "n/a" if p.rate is None else f"{p.rate:.2f} ({p.low:.2f}-{p.high:.2f}) {p.successes}/{p.total}"


def _f(value: float | None, fmt: str) -> str:
    return "n/a" if value is None else format(value, fmt)


ROWS: list[tuple[str, Callable[[ModeSummary], str]]] = [
    ("Runs", lambda s: str(s.runs)),
    ("Report produced", lambda s: _p(s.completion)),
    ("Status counts", lambda s: ", ".join(f"{k}: {v}" for k, v in sorted(s.status_counts.items()))),
    ("Latency P50 / P95 / max (s)",
     lambda s: f"{_f(s.latency_p50, '.0f')} / {_f(s.latency_p95, '.0f')} / {_f(s.latency_max, '.0f')}"),
    ("Cost mean / P95 / max (USD)",
     lambda s: f"{_f(s.cost_mean, '.3f')} / {_f(s.cost_p95, '.3f')} / {_f(s.cost_max, '.3f')}"),
    ("Cost total (USD)", lambda s: f"{s.cost_total:.3f}"),
    ("Tokens per run (mean)", lambda s: _f(s.tokens_mean, ',.0f')),
    ("Steps / revisions per run (mean)", lambda s: f"{_f(s.steps_mean, '.1f')} / {_f(s.revisions_mean, '.1f')}"),
    ("Claims per report (mean)", lambda s: _f(s.claims_mean, '.1f')),
    ("Quote found in cited source (deterministic)", lambda s: _p(s.grounding)),
    ("Citation accuracy, strict (judge)", lambda s: _p(s.judge_supported)),
    ("Citation accuracy, lenient (judge: supported or partial)", lambda s: _p(s.judge_lenient)),
    ("Critic's own verdict: supported (not comparable across modes)", lambda s: _p(s.critic_supported)),
    ("Passed all topic expectations", lambda s: _p(s.expectations)),
    ("Provider failovers / tool failures", lambda s: f"{s.failovers} / {s.tool_failures}"),
]


def render_markdown(
    card: Scorecard, observations: Sequence[RunObservation], judgements: Sequence[ClaimJudgement],
    intent_fits: Sequence[IntentFit] = (),
) -> str:
    judge = card.judge
    out = [
        "# Evaluation scorecard", "",
        f"- Created: {card.created_at}",
        f"- Dataset version {card.dataset_version}, {card.repetitions} repetition(s), modes: {', '.join(card.modes)}",
        f"- Generator models: {', '.join(card.generator_models) or 'n/a'}",
        f"- Judge: {', '.join(judge.models) or 'n/a'} via {', '.join(judge.providers) or 'n/a'} "
        f"({'independent vendor' if judge.independent_of_generator else 'SAME VENDOR as generator, not independent'})",
        f"- Spend: ${card.total_cost_usd:.3f} total, of which ${card.judge_cost_usd:.3f} for judging", "",
        "## Checks against the thresholds", "",
        "| Requirement | Mode | Measured | Verdict |", "|---|---|---|---|",
    ]
    out += [f"| {c.requirement} | {c.mode} | {c.measured} | **{c.verdict}** |" for c in card.checks]
    out += ["", "Rates show the 95% interval. A rate passes only if its whole interval clears the threshold.", "",
            "## Results by mode", "", "| Metric | " + " | ".join(card.modes) + " |", "|---|" + "---|" * len(card.modes)]
    out += [f"| {label} | " + " | ".join(fn(card.summaries[m]) for m in card.modes) + " |" for label, fn in ROWS]
    out += ["", "## Multi-agent versus single-agent", ""] + [f"- {line}" for line in card.comparison]
    out += ["", "## Is the judge trustworthy?", "",
            "Every run hides two control claims among the real ones. A verbatim quote must be labelled supported; "
            "a true-but-unrelated claim must be labelled unsupported.", "",
            "| Control | Correct |", "|---|---|",
            f"| Verbatim quote (expect supported) | {_p(judge.positive_controls)} |",
            f"| Unrelated true claim (expect unsupported) | {_p(judge.negative_controls)} |",
            f"| All controls | {_p(judge.controls)} |"]

    judged = {(j.run_id, j.claim_id): j.verdict for j in judgements}
    out += ["", "## Per-run results", "",
            "| Topic | Mode | Status | Claims | Judge supported | Quote found | Expectations | Cost | Time |",
            "|---|---|---|---|---|---|---|---|---|"]
    for o in observations:
        verdicts = [judged[(o.run_id, c.id)] for c in o.claims if (o.run_id, c.id) in judged]
        out.append(
            f"| {o.topic_id} | {o.mode} | {o.status} | {len(o.claims)} | {verdicts.count('supported')}/{len(verdicts)} "
            f"| {sum(c.grounded for c in o.claims)}/{len(o.claims)} "
            f"| {'ok' if not o.expectation_failures else '; '.join(o.expectation_failures)} "
            f"| ${o.cost_usd:.3f} | {o.wall_seconds:.0f}s |")
    if intent_fits:
        out += render_fits(intent_fits)
    out += ["", "## Caveats (read before quoting any number)", ""] + [f"- {c}" for c in card.caveats]
    return "\n".join(out) + "\n"


def render_fits(fits: Sequence[IntentFit]) -> list[str]:
    """Fit to purpose (ADR-009 part C): the judge's 1-5 rating and the required sections found, per intent."""
    out = ["", "## Fit to purpose", "",
           "Rating 1-5 by the judge model (fit only, not truth). Sections: the intent's required lead and tail "
           "headings found in the report; the writer may drop one it has no evidence for.", "",
           "| Intent | Reports | Mean rating | Sections found | In order | Unsourced text |",
           "|---|---|---|---|---|---|"]
    for intent in sorted({f.intent for f in fits}):
        group = [f for f in fits if f.intent == intent]
        rated = [f.rating for f in group if f.rating is not None]
        found = sum(len(f.present_sections) for f in group)
        expected = sum(len(f.expected_sections) for f in group)
        mean = f"{sum(rated) / len(rated):.2f} ({len(rated)} rated)" if rated else "n/a"
        out.append(f"| {intent} | {len(group)} | {mean} | {found}/{expected} | {sum(f.in_order for f in group)}"
                   f"/{len(group)} | {sum(bool(f.unsourced_text) for f in group)}/{len(group)} |")
    out += ["", "| Topic | Intent | Rating | Sections found | Reason |", "|---|---|---|---|---|"]
    out += [f"| {f.topic_id} | {f.intent} | {f.rating or 'n/a'} | {', '.join(f.present_sections) or 'none'} "
            f"| {f.reason.replace('|', '/')} |" for f in fits]
    return out
