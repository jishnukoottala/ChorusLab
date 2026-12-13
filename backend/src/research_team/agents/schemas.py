"""Structured outputs exchanged between agents (validated by the gateway)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Plan size limits. A plan written by a model is truncated to these (`normalize_plan`); one edited by a person is
# rejected if it exceeds them (the input gate, ADR-006). One definition, two enforcement points.
MAX_QUERIES_PER_QUESTION = 2
MAX_OUTLINE_ITEMS = 6
MAX_QUESTION_CHARS = 300
MAX_QUERY_CHARS = 200
MAX_RATIONALE_CHARS = 300
MAX_OUTLINE_ITEM_CHARS = 120
MAX_FEEDBACK_CHARS = 500  # the person's note to the planner during plan review (ADR-008)
# A "Not what I needed" follow-up request (ADR-009, FR-20). Rejected by the input gate past these, never truncated.
MAX_FOLLOWUP_ITEMS = 3  # missing questions; also wanted sections
MAX_FOLLOWUP_TEXT_CHARS = 300  # one missing question, or the different angle
MAX_GAP_QUESTIONS = 3  # what the gap planner may add per round (truncated in code)


class SubQuestion(BaseModel):
    id: str = Field(description="Short id like 'q1'")
    question: str
    search_queries: list[str] = Field(description="1-2 concise web search queries")
    rationale: str = Field(description="Why this sub-question matters for the topic")


class ResearchPlan(BaseModel):
    sub_questions: list[SubQuestion]
    report_outline: list[str] = Field(description="Section headings for the final report")


class PlanDecision(BaseModel):
    """How a person answers a paused plan (ADR-008). `approve` carries no plan: research runs on the plan shown."""

    model_config = ConfigDict(extra="forbid")  # a `plan` sent along with approve is refused, never used

    action: Literal["approve", "reject", "revise"]
    edits: ResearchPlan | None = None  # only with "revise": the person's edited plan
    feedback: str | None = None  # only with "revise": a note to the planner


class FollowupRequest(BaseModel):
    """What a person says is missing from a finished report (ADR-009). Every string is screened by the input gate."""

    model_config = ConfigDict(extra="forbid")

    missing_questions: list[str] = Field(default_factory=list)
    missing_sections: list[str] = Field(default_factory=list)
    angle: str | None = None
    note: str | None = None

    def is_empty(self) -> bool:
        return not (self.missing_questions or self.missing_sections or self.angle or self.note)


class GapPlan(BaseModel):
    """The gap planner's answer to a follow-up request: only new research, never the original questions again."""

    sub_questions: list[SubQuestion] = Field(description="At most 3 NEW sub-questions that close the gaps")
    sections_to_change: list[str] = Field(default_factory=list,
                                          description="Headings of existing report sections to change")
    new_sections: list[str] = Field(default_factory=list, description="Headings of sections to add")


class FollowupDecision(BaseModel):
    """How a person answers a gap plan: approve runs it as shown; there are no revise rounds (ADR-009)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["approve", "reject"]


class EvidenceItem(BaseModel):
    source_id: str = Field(description="Id of the source the quote comes from, e.g. 'S1a2b3c'")
    quote: str = Field(description="VERBATIM sentence(s) copied exactly from the source")
    relevance: str = Field(description="What this evidence shows for the sub-question")


class ResearchNotes(BaseModel):
    summary: str
    evidence: list[EvidenceItem]
    gaps: list[str] = Field(default_factory=list, description="What could not be answered")


class Claim(BaseModel):
    id: str = Field(description="Unique claim id like 'c1'")
    text: str = Field(description="One factual sentence for the report")
    citations: list[str] = Field(description="Source ids supporting the claim")
    quote: str = Field(description="Verbatim supporting quote taken from the evidence")
    # Which plan questions the claim answers (ADR-009 part B). Checked against the plan in code; a claim with no valid
    # id falls back to its cited sources' question. The default keeps drafts saved before T-82 loading.
    answers: list[str] = Field(default_factory=list, description="Ids of the questions this claim answers, e.g. ['q1']")


class ReportSection(BaseModel):
    heading: str
    claims: list[Claim]


class DraftReport(BaseModel):
    title: str
    sections: list[ReportSection]
    limitations: str = Field(default="", description="Known gaps; no factual claims here")

    def all_claims(self) -> list[Claim]:
        return [claim for section in self.sections for claim in section.claims]


VerdictLabel = Literal["supported", "unsupported", "insufficient_evidence"]
# Why a claim is not supported, in machine-readable form (ADR-009 part B, T-83). Set in code, never by a model.
VerdictCode = Literal["no_citation", "quote_not_found", "not_supported", "insufficient_evidence"]


class CriticVerdict(BaseModel):
    """What the critic model returns for one claim."""

    claim_id: str
    verdict: VerdictLabel
    reason: str


class ClaimVerdict(CriticVerdict):
    """A verdict as the run keeps it: the model's answer, or the deterministic check's, plus the cause in code."""

    code: VerdictCode | None = None  # None when supported, and for verdicts saved before T-83


class CriticAssessment(BaseModel):
    verdicts: list[CriticVerdict]
    followup_queries: list[str] = Field(
        default_factory=list,
        description="Up to 3 web searches that would find evidence for insufficient claims",
    )


class AgentStep(BaseModel):
    """Single-agent baseline (FR-10): one model decides to search again or finish."""

    thought: str
    action: Literal["search", "finish"]
    query: str = Field(default="", description="Search query when action == 'search'")


class SectionRelevance(BaseModel):
    id: str = Field(description="Section id as given, e.g. 's1'")
    relevance: Literal["core", "useful", "off_target"]
    reason: str = Field(description="One short sentence")


class QuestionAnswered(BaseModel):
    id: str = Field(description="Question id as given, e.g. 'q1'")
    answers: Literal["yes", "partly", "no"] = Field(description="Do the verified claims answer this question?")
    reason: str = Field(description="One short sentence")


class RelevanceJudgment(BaseModel):
    """The report check's one model call (ADR-009 part B, T-85): relevance per section, "answers it" per question."""

    sections: list[SectionRelevance]
    questions: list[QuestionAnswered]
