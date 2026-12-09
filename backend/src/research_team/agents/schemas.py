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


class ClaimVerdict(BaseModel):
    claim_id: str
    verdict: VerdictLabel
    reason: str


class CriticAssessment(BaseModel):
    verdicts: list[ClaimVerdict]
    followup_queries: list[str] = Field(
        default_factory=list,
        description="Up to 3 web searches that would find evidence for insufficient claims",
    )


class AgentStep(BaseModel):
    """Single-agent baseline (FR-10): one model decides to search again or finish."""

    thought: str
    action: Literal["search", "finish"]
    query: str = Field(default="", description="Search query when action == 'search'")
