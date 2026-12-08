"""Monthly cost model: per-run cost, projection against the budget, and what each lever would save.

Nothing is hand-typed. Prices come from config/pricing.yaml (the same file the runtime bills with), the volume and
the monthly budget from config/decision_matrix.yaml, and the usage profile from a real evaluation run:

    # 1. Snapshot a recorded evaluation into a committed profile (only when you have a new run to model)
    uv run --project backend python scripts/cost_model.py extract eval/results/full-1/eval.db

    # 2. Print the model as Markdown (docs/COST_MODEL.md embeds this output; a test keeps them identical)
    uv run --project backend python scripts/cost_model.py project

The model is arithmetic over measured usage: cost = sum over stages of calls x tokens x price, plus searches x price.
Each lever is a small pure function that edits the profile, so every row of the table says exactly what it assumed.
"""

from __future__ import annotations

import argparse
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from research_team.evaluation.metrics import percentile
from research_team.llm.pricing import PriceTable

ROOT = Path(__file__).resolve().parent.parent
PRICING = ROOT / "config" / "pricing.yaml"
PROFILE = ROOT / "config" / "cost_profile.yaml"
MATRIX = ROOT / "config" / "decision_matrix.yaml"
SEARCH_TOOL = "tavily_search"
DAYS_PER_MONTH = 30
# What the same call would be on the other vendor (used only to price a full failover).
ANTHROPIC_EQUIVALENT = {"gpt-4.1": "claude-sonnet-4-5", "gpt-4.1-mini": "claude-haiku-4-5"}
FAST_MODEL = "gpt-4.1-mini"


@dataclass(frozen=True)
class Stage:
    purpose: str
    model: str
    calls: float  # per run
    tokens_in: float  # per call
    tokens_out: float  # per call


@dataclass(frozen=True)
class Profile:
    mode: str
    runs: int
    recorded_mean_usd: float
    recorded_p95_usd: float
    searches: float  # per run
    stages: tuple[Stage, ...]


# --------------------------------------------------------------------------- extract (database -> profile)


def extract_profile(db: Path) -> dict[str, Any]:
    """Average usage per run for each mode, read from the run events of a recorded evaluation."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    modes: dict[str, Any] = {}
    for (mode,) in con.execute("SELECT DISTINCT mode FROM runs ORDER BY mode").fetchall():
        costs = [c for (c,) in con.execute("SELECT cost_usd FROM runs WHERE mode = ?", (mode,))]
        runs = len(costs)
        stage_rows = con.execute(
            """SELECT json_extract(e.payload, '$.purpose'), json_extract(e.payload, '$.model'),
                      COUNT(*), SUM(e.tokens_in), SUM(e.tokens_out)
               FROM run_events e JOIN runs r ON r.id = e.run_id
               WHERE e.type = 'llm_call' AND r.mode = ? GROUP BY 1, 2 ORDER BY 1, 2""", (mode,)).fetchall()
        searches = con.execute(
            """SELECT COUNT(*) FROM run_events e JOIN runs r ON r.id = e.run_id
               WHERE e.type = 'tool_call' AND r.mode = ? AND json_extract(e.payload, '$.tool') = ?""",
            (mode, SEARCH_TOOL)).fetchone()[0]
        modes[mode] = {
            "runs": runs,
            "recorded_mean_usd": round(sum(costs) / runs, 4),
            "recorded_p95_usd": round(percentile(costs, 95) or 0.0, 4),
            "searches_per_run": round(searches / runs, 2),
            "stages": [
                {"purpose": p, "model": m, "calls_per_run": round(n / runs, 2),
                 "tokens_in_per_call": round(t_in / n), "tokens_out_per_call": round(t_out / n)}
                for p, m, n, t_in, t_out in stage_rows
            ],
        }
    return {"source": {"database": str(db.relative_to(ROOT)) if db.is_relative_to(ROOT) else str(db),
                       "extracted": date.today().isoformat()}, "modes": modes}


def load_profiles(path: Path) -> dict[str, Profile]:
    raw = yaml.safe_load(path.read_text())
    return {
        mode: Profile(
            mode=mode, runs=m["runs"], recorded_mean_usd=m["recorded_mean_usd"], recorded_p95_usd=m["recorded_p95_usd"],
            searches=m["searches_per_run"],
            stages=tuple(Stage(s["purpose"], s["model"], s["calls_per_run"], s["tokens_in_per_call"],
                               s["tokens_out_per_call"]) for s in m["stages"]),
        )
        for mode, m in raw["modes"].items()
    }


# --------------------------------------------------------------------------- the model


def stage_cost(stage: Stage, prices: PriceTable) -> float:
    return stage.calls * prices.cost(stage.model, stage.tokens_in, stage.tokens_out)


def run_cost(profile: Profile, prices: PriceTable) -> float:
    return sum(stage_cost(s, prices) for s in profile.stages) + profile.searches * prices.tool_cost(SEARCH_TOOL)


# Levers: each edits a profile and nothing else, so a table row is exactly its docstring.


def _edit(profile: Profile, match: Callable[[Stage], bool], change: Callable[[Stage], Stage]) -> Profile:
    return replace(profile, stages=tuple(change(s) if match(s) else s for s in profile.stages))


def fail_over_to_anthropic(p: Profile) -> Profile:
    """Every call is answered by Anthropic's equivalent model, same tokens."""
    return _edit(p, lambda s: True, lambda s: replace(s, model=ANTHROPIC_EQUIVALENT.get(s.model, s.model)))


def half_the_searches(p: Profile) -> Profile:
    """One search query per sub-question instead of up to two. Answer quality is not measured."""
    return replace(p, searches=p.searches / 2)


def three_sources_not_four(p: Profile) -> Profile:
    """MAX_SOURCES_PER_QUESTION 4 to 3: researcher input is mostly page text, so scale it by 3/4 (approximation)."""
    return _edit(p, lambda s: s.purpose == "researcher.extract", lambda s: replace(s, tokens_in=s.tokens_in * 0.75))


def no_revisions(p: Profile) -> Profile:
    """MAX_REVISIONS=0: no revise calls, one critic pass. Ignores the follow-up searches a revision can add."""
    kept = tuple(replace(s, calls=min(s.calls, 1.0)) if s.purpose == "critic.verify" else s
                 for s in p.stages if s.purpose != "writer.revise")
    return replace(p, stages=kept)


def half_the_revisions(p: Profile) -> Profile:
    """HYPOTHETICAL: T-45 removes half of the wasted revisions. The real saving is not measured yet."""
    def halve(s: Stage) -> Stage:
        if s.purpose == "writer.revise":
            return replace(s, calls=s.calls / 2)
        if s.purpose == "critic.verify":
            return replace(s, calls=1.0 + (s.calls - 1.0) / 2)
        return s
    return replace(p, stages=tuple(halve(s) for s in p.stages))


def writer_on_fast_model(p: Profile) -> Profile:
    """The writer runs on the fast model. Quality is not measured and is the reason it is not done today."""
    return _edit(p, lambda s: s.purpose.startswith("writer."), lambda s: replace(s, model=FAST_MODEL))


def combined(p: Profile) -> Profile:
    """Half the searches, three sources per question, and half the revisions together."""
    return half_the_revisions(three_sources_not_four(half_the_searches(p)))


@dataclass(frozen=True)
class Scenario:
    name: str
    apply: Callable[[Profile], Profile]


SCENARIOS = (
    Scenario("Measured baseline (as recorded)", lambda p: p),
    Scenario("Every call fails over to Anthropic", fail_over_to_anthropic),
    Scenario("Half the searches", half_the_searches),
    Scenario("Three sources per question, not four", three_sources_not_four),
    Scenario("No revisions (`MAX_REVISIONS=0`)", no_revisions),
    Scenario("Half the revisions (hypothetical T-45 saving)", half_the_revisions),
    Scenario("Writer on the fast model (quality unmeasured)", writer_on_fast_model),
    Scenario("Searches, sources and revisions levers together", combined),
)


# --------------------------------------------------------------------------- rendering


def _usd(value: float, places: int = 3) -> str:
    return f"${value:,.{places}f}"


def _row(name: str, per_run: float, volume: int, ceiling: float) -> str:
    monthly = per_run * volume * DAYS_PER_MONTH
    headroom = (ceiling - monthly) / ceiling * 100
    capacity = ceiling / DAYS_PER_MONTH / per_run
    return f"| {name} | {_usd(per_run)} | {_usd(monthly, 0)} | {headroom:+.0f}% | {capacity:.0f} |"


def render_markdown(profiles: dict[str, Profile], prices: PriceTable, volume: int, ceiling: float) -> str:
    multi, single = profiles["multi"], profiles["single"]
    base = run_cost(multi, prices)
    out: list[str] = []

    out += ["### Where one multi-agent run's money goes", "",
            "| Item | Calls per run | Cost per run | Share |", "|---|---|---|---|"]
    lines = [(f"`{s.purpose}` ({s.model})", s.calls, stage_cost(s, prices)) for s in multi.stages]
    lines.append((f"Web searches ({SEARCH_TOOL}, {_usd(prices.tool_cost(SEARCH_TOOL))} each)", multi.searches,
                  multi.searches * prices.tool_cost(SEARCH_TOOL)))
    for name, calls, cost in sorted(lines, key=lambda line: -line[2]):
        out.append(f"| {name} | {calls:.1f} | {_usd(cost, 4)} | {cost / base * 100:.0f}% |")
    out.append(f"| **Total** | | **{_usd(base, 4)}** | 100% |")

    title = (f"### Monthly projection at {volume} runs a day, {DAYS_PER_MONTH} days, "
             f"against a {_usd(ceiling, 0)} ceiling")
    out += ["", title, "",
            "Headroom is how far under the ceiling the month lands (negative means over). "
            "The last column is the most runs a day the ceiling pays for.", "",
            "| Scenario (multi-agent unless stated) | Per run | Per month | Headroom | Max runs a day |",
            "|---|---|---|---|---|"]
    for scenario in SCENARIOS:
        out.append(_row(scenario.name, run_cost(scenario.apply(multi), prices), volume, ceiling))
    out.append(_row("Single-agent mode (the baseline, as recorded)", run_cost(single, prices), volume, ceiling))
    out.append(_row("Stress: every run costs the recorded P95", multi.recorded_p95_usd, volume, ceiling))

    out += ["", "### Volume sensitivity (measured baseline)", "",
            "| Runs a day | Per month | Headroom |", "|---|---|---|"]
    for runs_a_day in (10, 25, volume, 75, 100):
        monthly = base * runs_a_day * DAYS_PER_MONTH
        out.append(f"| {runs_a_day} | {_usd(monthly, 0)} | {(ceiling - monthly) / ceiling * 100:+.0f}% |")

    out += ["", "### Check against the recorded runs", "",
            "Re-pricing the recorded usage with today's `config/pricing.yaml` must give the cost the runs actually "
            "booked. A gap means the price table changed since the evaluation (re-extract the profile) or the model "
            "is wrong.", "",
            "| Mode | Runs | Recorded mean | Re-priced mean | Gap |", "|---|---|---|---|---|"]
    for profile in (multi, single):
        repriced = run_cost(profile, prices)
        gap = (repriced - profile.recorded_mean_usd) / profile.recorded_mean_usd * 100
        recorded = _usd(profile.recorded_mean_usd, 4)
        out.append(f"| {profile.mode} | {profile.runs} | {recorded} | {_usd(repriced, 4)} | {gap:+.1f}% |")
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    extract = sub.add_parser("extract", help="write config/cost_profile.yaml from a recorded evaluation database")
    extract.add_argument("database", type=Path)
    extract.add_argument("--out", type=Path, default=PROFILE)
    project = sub.add_parser("project", help="print the cost model as Markdown")
    project.add_argument("--profile", type=Path, default=PROFILE)
    constraints = yaml.safe_load(MATRIX.read_text())["workload_profile"]["constraints"]
    project.add_argument("--runs-per-day", type=int, default=constraints["daily_volume"])
    project.add_argument("--ceiling", type=float, default=constraints["monthly_budget_usd"])
    args = parser.parse_args()

    if args.command == "extract":
        header = "# Usage per run, snapshotted from a recorded evaluation by cost_model.py extract. Do not hand-edit.\n"
        args.out.write_text(header + yaml.safe_dump(extract_profile(args.database.resolve()), sort_keys=False))
        print(f"wrote {args.out}")
    else:
        print(render_markdown(load_profiles(args.profile), PriceTable.load(PRICING), args.runs_per_day, args.ceiling))


if __name__ == "__main__":
    main()
