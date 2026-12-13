"""The report check's code part and how the AI call may change it (ADR-009 part B, T-82, T-83, T-85, FR-18)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from research_team.agents.assessment import (
    Assessment,
    JudgeInfo,
    apply_judgment,
    build_assessment,
    coverage_text,
    mix_text,
)
from research_team.agents.critic import grounding_verdicts, with_code
from research_team.agents.deps import Source
from research_team.agents.report import APPENDIX_HEADING, render_report
from research_team.agents.schemas import (
    Claim,
    ClaimVerdict,
    CriticVerdict,
    DraftReport,
    QuestionAnswered,
    RelevanceJudgment,
    ReportSection,
    SectionRelevance,
    SubQuestion,
)
from research_team.source_quality import default_source_quality

TODAY = date(2026, 12, 13)
QUESTIONS = [SubQuestion(id=q, question=f"Question {q}?", search_queries=["s"], rationale="r") for q in ("q1", "q2")]
TEXT = "Vector databases index embeddings for similarity search."


def source(sid: str, url: str, question: str = "q1", published: str | None = "2026-06-01") -> Source:
    return Source(id=sid, url=url, title=sid, text=TEXT, sub_question_id=question, published=published)


SOURCES = {
    "S1": source("S1", "https://www.nist.gov/a"),
    "S2": source("S2", "https://someone.medium.com/b", question="q2"),
    "S3": source("S3", "https://example.com/c", question="q2", published=None),
    "S4": source("S4", "https://www.reuters.com/d", published="2020-01-01"),
}


def claim(cid: str, citations: list[str], answers: list[str] | None = None) -> Claim:
    return Claim(id=cid, text=f"Claim {cid}.", citations=citations, quote=TEXT, answers=answers or [])


def ok(cid: str) -> ClaimVerdict:
    return ClaimVerdict(claim_id=cid, verdict="supported", reason="ok")


def check(claims: list[Claim], verdicts: list[ClaimVerdict], notes: list[dict[str, Any]] | None = None,
          sections: list[list[Claim]] | None = None) -> Assessment:
    draft = DraftReport(title="T", sections=[ReportSection(heading=f"H{i}", claims=c)
                                             for i, c in enumerate(sections or [claims], start=1)])
    return build_assessment(QUESTIONS, draft, {v.claim_id: v for v in verdicts}, SOURCES, notes or [],
                            default_source_quality(), TODAY)


def by_id(assessment: Assessment) -> dict[str, Any]:
    return {q.id: q for q in assessment.questions}


# --- T-82: mapping and status ------------------------------------------------------------------------------------

def test_a_claim_maps_to_its_tagged_question_and_bad_ids_fall_back_to_its_sources() -> None:
    result = check([claim("c1", ["S1"], ["q2"]), claim("c2", ["S1"], ["q9"]), claim("c3", ["S1", "S2"])],
                   [ok("c1"), ok("c2"), ok("c3")])
    answers = {c.claim_id: c.answers for c in result.claims}
    assert answers == {"c1": ["q2"], "c2": ["q1"], "c3": ["q1", "q2"]}


def test_missing_when_no_supported_claim_answers_it() -> None:
    bad = ClaimVerdict(claim_id="c2", verdict="unsupported", reason="no", code="not_supported")
    result = check([claim("c1", ["S1"], ["q1"]), claim("c2", ["S2"], ["q2"])], [ok("c1"), bad])
    q2 = by_id(result)["q2"]
    assert q2.status == "missing" and q2.reason == "Only unverified claims address it." and q2.claim_ids == []


def test_partial_when_the_researcher_recorded_a_gap() -> None:
    notes = [{"sub_question_id": "q1", "gaps": ["No 2026 pricing was found."]}]
    result = check([claim("c1", ["S1"], ["q1"])], [ok("c1")], notes)
    q1 = by_id(result)["q1"]
    assert q1.status == q1.rule_status == "partial" and "No 2026 pricing" in q1.reason


def test_partial_when_all_support_is_one_low_rated_source_and_answered_otherwise() -> None:
    result = check([claim("c1", ["S1"], ["q1"]), claim("c2", ["S2"], ["q2"])], [ok("c1"), ok("c2")])
    assert by_id(result)["q1"].status == "answered"
    assert by_id(result)["q2"].status == "partial" and "medium.com" in by_id(result)["q2"].reason


def test_coverage_counts_partial_apart_from_answered() -> None:
    result = check([claim("c1", ["S1"], ["q1"]), claim("c2", ["S2"], ["q2"])], [ok("c1"), ok("c2")])
    assert coverage_text(result.coverage) == "1 of 2 questions answered, 1 partial"


# --- T-83: flags ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("verdict", "flag"), [
    (ClaimVerdict(claim_id="c1", verdict="unsupported", reason="x", code="no_citation"), "no_citation"),
    (ClaimVerdict(claim_id="c1", verdict="unsupported", reason="x", code="quote_not_found"), "quote_not_found"),
    (ClaimVerdict(claim_id="c1", verdict="unsupported", reason="x", code="not_supported"), "not_supported"),
    (ClaimVerdict(claim_id="c1", verdict="insufficient_evidence", reason="x"), "insufficient_evidence"),
    (ClaimVerdict(claim_id="c1", verdict="unsupported", reason="saved before T-83"), "not_supported"),
])
def test_unsupported_flags_come_from_the_verdict_code(verdict: ClaimVerdict, flag: str) -> None:
    result = check([claim("c1", ["S1"])], [verdict])
    assert result.claims[0].flags == [flag] and result.claims[0].severity == "unsupported"


def test_weak_old_and_undated_flags() -> None:
    result = check([claim("c1", ["S2"]), claim("c2", ["S4"]), claim("c3", ["S3"]), claim("c4", ["S1", "S2"])],
                   [ok("c1"), ok("c2"), ok("c3"), ok("c4")])
    flags = {c.claim_id: (c.flags, c.severity) for c in result.claims}
    assert flags["c1"] == (["single_low_quality_source"], "weak")
    assert flags["c2"] == (["old_source"], "info")
    assert flags["c3"] == (["undated_source"], "info")
    assert flags["c4"] == ([], "ok")  # a second source lifts the weak flag


def test_the_critic_sets_the_code_in_code() -> None:
    draft = DraftReport(title="T", sections=[ReportSection(heading="H", claims=[
        claim("c1", []), claim("c2", ["S404"]),
        Claim(id="c3", text="x", citations=["S1"], quote="A sentence that is not in the page at all, anywhere.")])])
    grounding = grounding_verdicts(draft, SOURCES)
    assert [grounding[c].code for c in ("c1", "c2", "c3")] == ["no_citation", "no_citation", "quote_not_found"]
    assert with_code(CriticVerdict(claim_id="c", verdict="unsupported", reason="r")).code == "not_supported"
    assert with_code(CriticVerdict(claim_id="c", verdict="supported", reason="r")).code is None


# --- T-84: source mix ----------------------------------------------------------------------------------------------

def test_the_source_mix_covers_cited_sources_only() -> None:
    result = check([claim("c1", ["S1", "S2"]), claim("c2", ["S3"])], [ok("c1"), ok("c2")])
    assert [s.id for s in result.sources] == ["S1", "S2", "S3"]  # S4 is not cited
    assert mix_text(result.mix) == "3 sources: 1 high, 1 low, 1 unrated. 2 from the last year, 1 undated."


# --- T-85: the AI call can only lower a status; off-target goes to an appendix ---------------------------------------

def judgment(answers: dict[str, str], sections: dict[str, str] | None = None) -> RelevanceJudgment:
    return RelevanceJudgment(
        questions=[QuestionAnswered(id=q, answers=a, reason=f"said {a}") for q, a in answers.items()],  # type: ignore[arg-type]
        sections=[SectionRelevance(id=s, relevance=r, reason="why") for s, r in (sections or {}).items()],  # type: ignore[arg-type]
    )


def test_the_lower_status_wins_and_the_model_never_raises_one() -> None:
    base = check([claim("c1", ["S1"], ["q1"]), claim("c2", ["S2"], ["q2"])], [ok("c1"), ok("c2")])
    result = apply_judgment(base, judgment({"q1": "no", "q2": "yes"}), JudgeInfo())
    q = by_id(result)
    assert (q["q1"].rule_status, q["q1"].judge_status, q["q1"].status) == ("answered", "missing", "missing")
    assert q["q1"].reason == "Checked by AI: said no"
    assert (q["q2"].rule_status, q["q2"].judge_status, q["q2"].status) == ("partial", "answered", "partial")
    assert result.judge.ran and not result.judge.calibrated
    assert result.coverage.model_dump() == {"answered": 0, "partial": 1, "missing": 1, "total": 2}


def test_an_off_target_section_moves_to_the_appendix_and_stays_in_the_report() -> None:
    first, second = [claim("c1", ["S1"], ["q1"])], [claim("c2", ["S4"], ["q1"])]
    base = check(first + second, [ok("c1"), ok("c2")], sections=[first, second])
    result = apply_judgment(base, judgment({}, {"s1": "core", "s2": "off_target"}), JudgeInfo())
    assert [s.moved_to_appendix for s in result.sections] == [False, True]
    draft = DraftReport(title="T", sections=[ReportSection(heading="Main", claims=first),
                                             ReportSection(heading="Aside", claims=second)])
    report = render_report(draft, {"c1": ok("c1"), "c2": ok("c2")}, SOURCES, TODAY, assessment=result).markdown
    assert report.index("## Main") < report.index(f"## {APPENDIX_HEADING}") < report.index("### Aside")
    assert "Claim c2." in report and "## Report check" in report and "checked by AI" in report


def test_nothing_moves_when_every_section_is_called_off_target() -> None:
    base = check([claim("c1", ["S1"])], [ok("c1")])
    result = apply_judgment(base, judgment({}, {"s1": "off_target"}), JudgeInfo())
    assert not result.sections[0].moved_to_appendix and result.judge.note


def test_without_the_ai_call_the_report_says_the_status_is_code_only() -> None:
    base = check([claim("c1", ["S1"], ["q1"])], [ok("c1")])
    result = apply_judgment(base, None, JudgeInfo(skipped_reason="the AI relevance check failed"))
    assert not result.judge.ran and by_id(result)["q1"].judge_status is None
    draft = DraftReport(title="T", sections=[ReportSection(heading="Main", claims=[claim("c1", ["S1"], ["q1"])])])
    report = render_report(draft, {"c1": ok("c1")}, SOURCES, TODAY, assessment=result).markdown
    assert "code check only: the AI relevance check failed" in report
    assert "1 of 2 questions answered, 1 missing." in report
