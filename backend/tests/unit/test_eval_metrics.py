"""Pure evaluation logic: statistics, expectations, verdict rules, dataset and threshold loading."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from research_team.evaluation.dataset import Expectation, GoldenDataset, load_dataset
from research_team.evaluation.metrics import (
    Proportion,
    check_expectations,
    percentile,
    summarise,
    wilson_interval,
)
from research_team.evaluation.records import ClaimJudgement, ClaimRecord, RunObservation
from research_team.evaluation.scorecard import Thresholds, at_least, at_most, tail_below

REPO = Path(__file__).resolve().parents[3]


def _claim(cid: str, grounded: bool = True, critic: str = "supported") -> ClaimRecord:
    return ClaimRecord(id=cid, text=f"claim {cid}", citations=["S1"], quote="q",
                       critic_verdict=critic, grounded=grounded)


def _run(run_id: str, *, claims: list[ClaimRecord], status: str = "completed", seconds: float = 10.0,
         cost: float = 0.1, report: str | None = "report") -> RunObservation:
    return RunObservation(
        topic_id="t", topic="topic", category="technical", mode="multi", repetition=1, run_id=run_id,
        status=status, wall_seconds=seconds, cost_usd=cost, tokens_in=100, tokens_out=50, steps=5, revisions=1,
        report_markdown=report, claims=claims,
    )


def test_percentile_interpolates() -> None:
    assert percentile([], 95) is None
    assert percentile([5.0], 95) == 5.0
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([0, 10], 95) == pytest.approx(9.5)


def test_wilson_interval_matches_known_values() -> None:
    assert wilson_interval(0, 0) == (0.0, 1.0)
    low, high = wilson_interval(5, 10)
    assert (low, high) == (pytest.approx(0.2366, abs=1e-3), pytest.approx(0.7634, abs=1e-3))
    low, high = wilson_interval(10, 10)
    assert low == pytest.approx(0.722, abs=1e-3) and high == pytest.approx(1.0)
    assert wilson_interval(0, 10)[0] == 0.0


def test_proportion_with_nothing_to_measure_has_no_rate() -> None:
    p = Proportion.of(0, 0)
    assert p.rate is None and (p.low, p.high) == (0.0, 1.0)


def test_small_samples_cannot_pass_a_threshold_by_luck() -> None:
    """3/3 looks perfect but its interval still includes failure rates above 5%, and accuracy below 0.85."""
    assert at_least(Proportion.of(3, 3), 0.85) == "INCONCLUSIVE"
    assert at_most(Proportion.of(0, 3), 0.05) == "INCONCLUSIVE"
    assert at_least(Proportion.of(100, 100), 0.85) == "PASS"
    assert at_most(Proportion.of(0, 100), 0.05) == "PASS"
    assert at_least(Proportion.of(10, 100), 0.85) == "FAIL"
    assert at_most(Proportion.of(50, 100), 0.05) == "FAIL"
    assert at_least(Proportion.of(0, 0), 0.85) == "NO DATA"


def test_tail_metrics_are_only_indicative_on_few_runs() -> None:
    assert tail_below(100.0, 240, runs=5) == "INDICATIVE PASS"
    assert tail_below(300.0, 240, runs=5) == "INDICATIVE FAIL"
    assert tail_below(100.0, 240, runs=50) == "PASS"
    assert tail_below(300.0, 240, runs=50) == "FAIL"
    assert tail_below(None, 240, runs=50) == "NO DATA"


def test_expectations_report_every_failure() -> None:
    expect = Expectation(min_claims=3, min_sources=2, keywords_any=["HNSW", "IVF"])
    assert check_expectations(expect, "uses HNSW graphs", [_claim("c1")] * 3, cited_sources=2) == []
    failures = check_expectations(expect, "nothing relevant", [_claim("c1")], cited_sources=1)
    assert len(failures) == 3
    assert check_expectations(Expectation(max_claims=2), None, [_claim("c1")] * 3, 0) == [
        "3 claims, expected at most 2"]


def test_summary_keeps_critic_and_judge_numbers_separate() -> None:
    """The critic calls both claims supported; the independent judge disagrees on one. Both must show."""
    runs = [_run("r1", claims=[_claim("c1"), _claim("c2", grounded=False)]),
            _run("r2", claims=[], status="failed", report=None, seconds=30, cost=0.2)]
    judgements = [ClaimJudgement(run_id="r1", claim_id="c1", verdict="supported", reason=""),
                  ClaimJudgement(run_id="r1", claim_id="c2", verdict="partial", reason="")]
    s = summarise("multi", runs, judgements)
    assert s.runs == 2 and s.completion.successes == 1
    assert s.status_counts == {"completed": 1, "failed": 1}
    assert s.critic_supported.rate == 1.0
    assert s.judge_supported.rate == 0.5 and s.judge_lenient.rate == 1.0
    assert s.grounding.rate == 0.5
    assert s.cost_total == pytest.approx(0.3) and s.latency_max == 30
    assert s.claims_mean == 2.0  # averaged over runs that produced a report only


def test_unjudged_claims_are_not_counted_as_judged() -> None:
    s = summarise("multi", [_run("r1", claims=[_claim("c1"), _claim("c2")])],
                  [ClaimJudgement(run_id="r1", claim_id="c1", verdict="supported", reason="")])
    assert s.judge_supported.total == 1 and s.grounding.total == 2


def test_golden_dataset_file_is_valid() -> None:
    dataset = load_dataset(REPO / "eval" / "golden" / "topics.yaml")
    assert dataset.version >= 1 and len(dataset.topics) >= 10
    assert {t.category for t in dataset.topics} >= {"technical", "contested", "recent", "thin_evidence"}
    assert len(dataset.select(limit=3)) == 3
    assert [t.id for t in dataset.select(only=["seasons"])] == ["seasons"]
    with pytest.raises(ValueError, match="unknown topic ids"):
        dataset.select(only=["nope"])


def test_dataset_rejects_duplicates_and_typos(tmp_path: Path) -> None:
    topic = {"id": "a", "topic": "A topic", "category": "technical", "difficulty": "easy"}
    with pytest.raises(ValidationError, match="duplicate topic ids"):
        GoldenDataset.model_validate({"version": 1, "topics": [topic, topic]})
    with pytest.raises(ValidationError):
        GoldenDataset.model_validate({"version": 1, "topics": [{**topic, "expect": {"min_claim": 3}}]})
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump({"version": 1, "topics": [topic]}))
    assert load_dataset(path).topics[0].id == "a"


def test_thresholds_come_from_the_decision_matrix() -> None:
    thresholds = Thresholds.from_matrix(REPO / "config" / "decision_matrix.yaml")
    matrix = yaml.safe_load((REPO / "config" / "decision_matrix.yaml").read_text())
    constraints = matrix["workload_profile"]["constraints"]
    assert thresholds.latency_p95_sec == constraints["latency_p95_sec"] == 240
    assert thresholds.citation_accuracy_min == constraints["citation_accuracy_min"]
    assert thresholds.max_failure_rate == constraints["max_failure_rate"]
