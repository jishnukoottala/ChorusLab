"""The report check (ADR-009 part B, FR-18): is this report valid? Code only; the model's part is in `relevance.py`.

It reuses the critic's final verdicts (no second citation judge) and adds:
  * which question each claim answers (T-82): the writer's `answers` ids, checked against the plan; a claim with no
    valid id falls back to its cited sources' question;
  * a status per question (T-82): the rule below is the floor, and the relevance call can only LOWER it (T-85);
  * machine-readable flags per claim (T-83) and the type, rating and date of every cited source (T-84).

Status rule (B-2):
  missing  = no supported claim maps to the question;
  partial  = at least one supported claim, but the researcher recorded a gap for it, or all its support comes from one
             source rated low;
  answered = otherwise.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from research_team.agents.deps import Source
from research_team.agents.schemas import ClaimVerdict, DraftReport, RelevanceJudgment, SubQuestion
from research_team.source_quality import AgeBucket, Rating, SourceQuality, age_bucket

QuestionStatus = Literal["answered", "partial", "missing"]
Severity = Literal["unsupported", "weak", "info", "ok"]
Relevance = Literal["core", "useful", "off_target"]
UNSUPPORTED_FLAGS = ("no_citation", "quote_not_found", "not_supported", "insufficient_evidence")
_RANK: dict[QuestionStatus, int] = {"missing": 0, "partial": 1, "answered": 2}
_JUDGE_STATUS: dict[str, QuestionStatus] = {"yes": "answered", "partly": "partial", "no": "missing"}
MAX_REASON_CHARS = 200


class QuestionCheck(BaseModel):
    id: str
    question: str
    status: QuestionStatus  # the lower of rule_status and judge_status
    rule_status: QuestionStatus
    judge_status: QuestionStatus | None = None  # None when the relevance call did not run
    reason: str
    claim_ids: list[str] = Field(default_factory=list)  # supported claims that answer it


class ClaimCheck(BaseModel):
    claim_id: str
    answers: list[str]  # validated question ids
    flags: list[str]
    severity: Severity


class SectionCheck(BaseModel):
    heading: str
    claims: int = 0  # a section without claims is not rendered
    relevance: Relevance | None = None  # None when the relevance call did not run
    reason: str = ""
    moved_to_appendix: bool = False


class SourceCheck(BaseModel):
    id: str
    domain: str
    type: str
    type_label: str
    rating: Rating
    published: str | None
    age: AgeBucket


class Coverage(BaseModel):
    answered: int
    partial: int
    missing: int
    total: int


class JudgeInfo(BaseModel):
    ran: bool = False
    route: list[str] = Field(default_factory=list)  # "provider:model" asked for, in order (empty = normal order)
    calibrated: bool = False  # True only after T-87's agreement bar is met; until then the UI says "checked by AI"
    skipped_reason: str | None = None
    note: str | None = None


class Assessment(BaseModel):
    questions: list[QuestionCheck]
    coverage: Coverage
    claims: list[ClaimCheck]
    sections: list[SectionCheck]
    sources: list[SourceCheck]
    mix: dict[str, dict[str, int]]
    judge: JudgeInfo = Field(default_factory=JudgeInfo)

    def moved_sections(self) -> set[int]:
        """Indexes (into the draft's sections) of the sections moved to the appendix."""
        return {i for i, s in enumerate(self.sections) if s.moved_to_appendix}


def lower(a: QuestionStatus, b: QuestionStatus) -> QuestionStatus:
    return a if _RANK[a] <= _RANK[b] else b


def map_claims(draft: DraftReport, question_ids: list[str], sources: dict[str, Source]) -> dict[str, list[str]]:
    """claim id -> the question ids it answers (B-1)."""
    valid = set(question_ids)
    mapping: dict[str, list[str]] = {}
    for claim in draft.all_claims():
        tagged = [q for q in dict.fromkeys(claim.answers) if q in valid]
        if not tagged:
            tagged = list(dict.fromkeys(
                sources[c].sub_question_id for c in claim.citations
                if c in sources and sources[c].sub_question_id in valid))
        mapping[claim.id] = tagged
    return mapping


def _claim_flags(cited: list[str], verdict: ClaimVerdict | None, checks: dict[str, SourceCheck]) -> list[str]:
    flags: list[str] = []
    if verdict is None:
        flags.append("not_supported")
    elif verdict.verdict != "supported":
        fallback = "insufficient_evidence" if verdict.verdict == "insufficient_evidence" else "not_supported"
        flags.append(verdict.code or fallback)
    known = [checks[c] for c in cited if c in checks]
    if verdict is not None and verdict.verdict == "supported" and len(known) == 1 and known[0].rating == "low":
        flags.append("single_low_quality_source")
    if known and all(s.age == "older_than_three_years" for s in known):
        flags.append("old_source")
    if known and all(s.age == "undated" for s in known):
        flags.append("undated_source")
    return flags


def _severity(flags: list[str]) -> Severity:
    if any(f in UNSUPPORTED_FLAGS for f in flags):
        return "unsupported"
    if "single_low_quality_source" in flags:
        return "weak"
    return "info" if flags else "ok"


def build_assessment(
    questions: list[SubQuestion],
    draft: DraftReport,
    verdicts: dict[str, ClaimVerdict],
    sources: dict[str, Source],
    notes: list[dict[str, Any]],
    quality: SourceQuality,
    today: date,
) -> Assessment:
    """The code part of the check (the floor). Deterministic, zero tokens."""
    claims = draft.all_claims()
    cited_ids = list(dict.fromkeys(c for claim in claims for c in claim.citations if c in sources))
    checks: dict[str, SourceCheck] = {}
    for sid in cited_ids:
        info = quality.classify(sources[sid].url)
        published = sources[sid].published
        checks[sid] = SourceCheck(id=sid, domain=info.domain, type=info.type, type_label=info.type_label,
                                  rating=info.rating, published=published, age=age_bucket(published, today))

    mapping = map_claims(draft, [q.id for q in questions], sources)
    claim_checks = []
    for claim in claims:
        flags = _claim_flags(claim.citations, verdicts.get(claim.id), checks)
        claim_checks.append(ClaimCheck(claim_id=claim.id, answers=mapping[claim.id], flags=flags,
                                       severity=_severity(flags)))

    gaps: dict[str, list[str]] = {}
    for note in notes:
        if note.get("gaps"):
            gaps.setdefault(note["sub_question_id"], []).extend(str(g) for g in note["gaps"])
    supported = {c.id: c for c in claims if (v := verdicts.get(c.id)) is not None and v.verdict == "supported"}
    question_checks = []
    for question in questions:
        answering = [cid for cid, qids in mapping.items() if question.id in qids and cid in supported]
        status, reason = _rule_status(question.id, answering, supported, checks, gaps, mapping)
        question_checks.append(QuestionCheck(id=question.id, question=question.question, status=status,
                                             rule_status=status, reason=reason, claim_ids=answering))
    return Assessment(
        questions=question_checks, coverage=coverage_of(question_checks), claims=claim_checks,
        sections=[SectionCheck(heading=s.heading, claims=len(s.claims)) for s in draft.sections],
        sources=list(checks.values()), mix=mix_of(list(checks.values())),
    )


def _rule_status(
    question_id: str, answering: list[str], supported: dict[str, Any], checks: dict[str, SourceCheck],
    gaps: dict[str, list[str]], mapping: dict[str, list[str]],
) -> tuple[QuestionStatus, str]:
    if not answering:
        tried = any(question_id in qids for qids in mapping.values())
        return "missing", ("Only unverified claims address it." if tried else "No verified claim answers it.")
    if gaps.get(question_id):
        return "partial", _clip(f"The research recorded a gap: {gaps[question_id][0]}")
    cited = {c for cid in answering for c in supported[cid].citations if c in checks}
    if len(cited) == 1 and checks[next(iter(cited))].rating == "low":
        return "partial", f"All of its support comes from one low-rated source ({checks[next(iter(cited))].domain})."
    claims = len(answering)
    return "answered", f"{claims} verified claim{'s' if claims != 1 else ''} from {len(cited)} " \
                       f"source{'s' if len(cited) != 1 else ''}."


def apply_judgment(
    assessment: Assessment, judgment: RelevanceJudgment | None, judge: JudgeInfo
) -> Assessment:
    """The model can only make a status worse (B-2), and off-target sections move to an appendix, never deleted (B-5).
    If the model calls every section with claims off-target, nothing moves: that verdict is more likely wrong than the
    whole report (moving core content away is the costly error)."""
    if judgment is None:
        return assessment.model_copy(update={"judge": judge})
    answers = {q.id: q for q in judgment.questions}
    questions = []
    for check in assessment.questions:
        said = answers.get(check.id)
        if said is None:
            questions.append(check)
            continue
        judged = _JUDGE_STATUS[said.answers]
        final = lower(check.rule_status, judged)
        reason = check.reason if final == check.rule_status else _clip(f"Checked by AI: {said.reason}")
        questions.append(check.model_copy(update={"judge_status": judged, "status": final, "reason": reason}))

    labels = {s.id: s for s in judgment.sections}
    sections = []
    for index, section in enumerate(assessment.sections):
        said_s = labels.get(f"s{index + 1}")
        if said_s is None:
            sections.append(section)
            continue
        sections.append(section.model_copy(update={
            "relevance": said_s.relevance, "reason": _clip(said_s.reason),
            "moved_to_appendix": said_s.relevance == "off_target"}))
    note = judge.note
    with_claims = {i for i, s in enumerate(sections) if s.claims}
    moved = {i for i, s in enumerate(sections) if s.moved_to_appendix and i in with_claims}
    if with_claims and moved == with_claims:
        sections = [s.model_copy(update={"moved_to_appendix": False}) for s in sections]
        note = "The AI check marked every section off-target, so nothing was moved."
    return assessment.model_copy(update={
        "questions": questions, "coverage": coverage_of(questions), "sections": sections,
        "judge": judge.model_copy(update={"ran": True, "note": note})})


def coverage_of(questions: list[QuestionCheck]) -> Coverage:
    counts = Counter(q.status for q in questions)
    return Coverage(answered=counts["answered"], partial=counts["partial"], missing=counts["missing"],
                    total=len(questions))


def mix_of(sources: list[SourceCheck]) -> dict[str, dict[str, int]]:
    by_rating = Counter(s.rating for s in sources)
    by_age = Counter(s.age for s in sources)
    return {
        "by_rating": {k: by_rating[k] for k in ("high", "medium", "low", "unknown")},
        "by_age": {k: by_age[k] for k in ("last_year", "one_to_three_years", "older_than_three_years", "undated")},
    }


def coverage_text(coverage: Coverage) -> str:
    """B-3: "3 of 5 questions answered, 1 partial, 1 missing". Partial is not counted as answered."""
    noun = "question" if coverage.total == 1 else "questions"
    text = f"{coverage.answered} of {coverage.total} {noun} answered"
    extra = [f"{n} {label}" for n, label in ((coverage.partial, "partial"), (coverage.missing, "missing")) if n]
    return ", ".join([text, *extra])


def mix_text(mix: dict[str, dict[str, int]]) -> str:
    """B-6: "7 sources: 3 high, 3 medium, 1 low. 4 from the last year, 2 older than 3 years, 1 undated." """
    rating, age = mix["by_rating"], mix["by_age"]
    total = sum(rating.values())
    if not total:
        return "No sources were cited."
    ratings = [f"{rating[k]} {label}" for k, label in
               (("high", "high"), ("medium", "medium"), ("low", "low"), ("unknown", "unrated")) if rating[k]]
    ages = [f"{age[k]} {label}" for k, label in (
        ("last_year", "from the last year"), ("one_to_three_years", "from one to three years ago"),
        ("older_than_three_years", "older than 3 years"), ("undated", "undated")) if age[k]]
    return f"{total} source{'s' if total != 1 else ''}: {', '.join(ratings)}. {', '.join(ages)}."


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_REASON_CHARS else text[: MAX_REASON_CHARS - 3].rstrip() + "..."
