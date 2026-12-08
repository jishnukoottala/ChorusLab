"""The cost model (scripts/cost_model.py): its arithmetic, its levers, its extraction, and that the docs match it."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from types import ModuleType

import pytest

from research_team.llm.pricing import ModelPrice, PriceTable

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("cost_model", REPO_ROOT / "scripts" / "cost_model.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # @dataclass resolves string annotations through sys.modules
    spec.loader.exec_module(module)
    return module


MODEL = _load_script()
PRICES = PriceTable(
    models={"gpt-4.1": ModelPrice(2.0, 8.0), "gpt-4.1-mini": ModelPrice(0.4, 1.6),
            "claude-sonnet-4-5": ModelPrice(3.0, 15.0), "claude-haiku-4-5": ModelPrice(1.0, 5.0)},
    unknown_model=ModelPrice(15.0, 60.0),
    tools={"tavily_search": 0.01},
)


def make_profile() -> object:
    """A tiny, round-number profile so every expectation below can be checked by hand."""
    return MODEL.Profile(
        mode="multi", runs=10, recorded_mean_usd=0.0, recorded_p95_usd=0.0, searches=8.0,
        stages=(
            MODEL.Stage("planner.plan", "gpt-4.1", 1.0, 1_000_000, 0),          # $2.00
            MODEL.Stage("researcher.extract", "gpt-4.1-mini", 4.0, 1_000_000, 0),  # 4 x $0.40 = $1.60
            MODEL.Stage("writer.draft", "gpt-4.1", 1.0, 0, 1_000_000),          # $8.00
            MODEL.Stage("writer.revise", "gpt-4.1", 0.5, 1_000_000, 0),         # 0.5 x $2.00 = $1.00
            MODEL.Stage("critic.verify", "gpt-4.1", 1.5, 1_000_000, 0),         # 1.5 x $2.00 = $3.00
        ),
    )


# ------------------------------------------------------------------ arithmetic


def test_run_cost_is_calls_times_tokens_times_price_plus_searches() -> None:
    assert MODEL.run_cost(make_profile(), PRICES) == pytest.approx(2.00 + 1.60 + 8.00 + 1.00 + 3.00 + 8 * 0.01)


def test_an_unknown_model_is_priced_pessimistically() -> None:
    profile = MODEL.Profile("multi", 1, 0, 0, 0.0, (MODEL.Stage("x", "mystery-model", 1.0, 1_000_000, 0),))
    assert MODEL.run_cost(profile, PRICES) == pytest.approx(15.0)


# ------------------------------------------------------------------ levers: each does exactly what its docstring says


def test_levers_never_change_the_profile_they_are_given() -> None:
    profile = make_profile()
    for scenario in MODEL.SCENARIOS:
        scenario.apply(profile)
    assert profile == make_profile()


def test_half_the_searches_halves_only_the_search_cost() -> None:
    profile = make_profile()
    saved = MODEL.run_cost(profile, PRICES) - MODEL.run_cost(MODEL.half_the_searches(profile), PRICES)
    assert saved == pytest.approx(4 * 0.01)


def test_no_revisions_drops_the_revise_calls_and_all_but_the_first_critic_pass() -> None:
    profile = MODEL.no_revisions(make_profile())
    assert "writer.revise" not in [s.purpose for s in profile.stages]
    assert next(s for s in profile.stages if s.purpose == "critic.verify").calls == 1.0
    assert MODEL.run_cost(profile, PRICES) == pytest.approx(2.00 + 1.60 + 8.00 + 2.00 + 0.08)


def test_a_critic_that_ran_less_than_once_is_not_inflated_by_the_no_revisions_lever() -> None:
    profile = MODEL.Profile("multi", 1, 0, 0, 0.0, (MODEL.Stage("critic.verify", "gpt-4.1", 0.5, 1_000_000, 0),))
    assert MODEL.no_revisions(profile).stages[0].calls == 0.5


def test_half_the_revisions_halves_revise_calls_and_the_extra_critic_passes() -> None:
    stages = {s.purpose: s for s in MODEL.half_the_revisions(make_profile()).stages}
    assert stages["writer.revise"].calls == pytest.approx(0.25)
    assert stages["critic.verify"].calls == pytest.approx(1.25)  # the first pass stays; the 0.5 extra becomes 0.25


def test_failing_over_reprices_the_same_tokens_on_the_other_vendor() -> None:
    profile = make_profile()
    failed_over = MODEL.fail_over_to_anthropic(profile)
    assert {s.model for s in failed_over.stages} == {"claude-sonnet-4-5", "claude-haiku-4-5"}
    assert [s.tokens_in for s in failed_over.stages] == [s.tokens_in for s in profile.stages]
    assert MODEL.run_cost(failed_over, PRICES) > MODEL.run_cost(profile, PRICES)


def test_three_sources_scales_only_the_researcher_input() -> None:
    before, after = make_profile(), MODEL.three_sources_not_four(make_profile())
    for old, new in zip(before.stages, after.stages, strict=True):
        expected = old.tokens_in * 0.75 if old.purpose == "researcher.extract" else old.tokens_in
        assert new.tokens_in == expected


def test_writer_on_the_fast_model_touches_only_writer_stages() -> None:
    changed = {s.purpose: s.model for s in MODEL.writer_on_fast_model(make_profile()).stages}
    assert changed["writer.draft"] == changed["writer.revise"] == MODEL.FAST_MODEL
    assert changed["planner.plan"] == changed["critic.verify"] == "gpt-4.1"


def test_every_lever_saves_money_except_failover_which_costs_more() -> None:
    profile = make_profile()
    baseline = MODEL.run_cost(profile, PRICES)
    for scenario in MODEL.SCENARIOS:
        cost = MODEL.run_cost(scenario.apply(profile), PRICES)
        if scenario.apply is MODEL.fail_over_to_anthropic:
            assert cost > baseline
        else:
            assert cost <= baseline, f"{scenario.name} should not raise the cost"


# ------------------------------------------------------------------ extraction (database -> profile)


def _database(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """CREATE TABLE runs (id TEXT, mode TEXT, cost_usd REAL);
           CREATE TABLE run_events (run_id TEXT, type TEXT, payload TEXT, tokens_in INTEGER, tokens_out INTEGER);"""
    )
    runs = [("r1", "multi", 0.10), ("r2", "multi", 0.30), ("r3", "single", 0.05)]
    con.executemany("INSERT INTO runs VALUES (?, ?, ?)", runs)

    def event(run: str, kind: str, payload: dict[str, object], tin: int = 0, tout: int = 0) -> None:
        con.execute("INSERT INTO run_events VALUES (?, ?, ?, ?, ?)", (run, kind, json.dumps(payload), tin, tout))

    for run, writer_calls in (("r1", 1), ("r2", 3)):  # r1 wrote once, r2 wrote three times (two revisions)
        for _ in range(writer_calls):
            event(run, "llm_call", {"purpose": "writer.draft", "model": "gpt-4.1"}, 1000, 200)
        event(run, "tool_call", {"tool": "tavily_search"})
        event(run, "tool_call", {"tool": "page_fetch"})  # fetches are free and must not be counted as searches
    event("r2", "tool_call", {"tool": "tavily_search"})
    event("r3", "llm_call", {"purpose": "agent.step", "model": "gpt-4.1"}, 500, 50)
    con.commit()
    con.close()


def test_extraction_averages_per_run_and_per_call_and_ignores_other_modes(tmp_path: Path) -> None:
    db = tmp_path / "eval.db"
    _database(db)
    extracted = MODEL.extract_profile(db)["modes"]

    multi = extracted["multi"]
    assert multi["runs"] == 2
    assert multi["recorded_mean_usd"] == pytest.approx(0.20)
    assert multi["searches_per_run"] == pytest.approx(1.5)  # 3 searches over 2 runs; page fetches excluded
    [writer] = multi["stages"]
    assert (writer["purpose"], writer["model"]) == ("writer.draft", "gpt-4.1")
    assert writer["calls_per_run"] == pytest.approx(2.0)  # 4 calls over 2 runs
    assert (writer["tokens_in_per_call"], writer["tokens_out_per_call"]) == (1000, 200)

    assert extracted["single"]["runs"] == 1 and extracted["single"]["stages"][0]["purpose"] == "agent.step"


# ------------------------------------------------------------------ the committed profile and the docs


def test_the_committed_profile_still_reprices_to_what_the_runs_actually_cost() -> None:
    """Fails when config/pricing.yaml changes without re-extracting: the model would then be quoting stale prices."""
    profiles = MODEL.load_profiles(MODEL.PROFILE)
    prices = PriceTable.load(MODEL.PRICING)
    for profile in profiles.values():
        assert MODEL.run_cost(profile, prices) == pytest.approx(profile.recorded_mean_usd, rel=0.02), (
            f"{profile.mode}: re-priced usage no longer matches the recorded cost; re-run "
            "`scripts/cost_model.py extract <eval.db>` or revisit config/pricing.yaml"
        )


def test_cost_model_doc_contains_exactly_what_the_script_generates() -> None:
    import yaml

    constraints = yaml.safe_load(MODEL.MATRIX.read_text())["workload_profile"]["constraints"]
    generated = MODEL.render_markdown(
        MODEL.load_profiles(MODEL.PROFILE), PriceTable.load(MODEL.PRICING),
        constraints["daily_volume"], constraints["monthly_budget_usd"],
    ).strip()
    doc = (REPO_ROOT / "docs" / "COST_MODEL.md").read_text()
    block = doc.split("<!-- cost-model:begin -->")[1].split("<!-- cost-model:end -->")[0].strip()
    assert block == generated, (
        "docs/COST_MODEL.md is out of date: run `scripts/cost_model.py project` and paste the output"
    )
