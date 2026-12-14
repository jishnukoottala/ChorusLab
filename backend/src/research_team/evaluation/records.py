"""What the harness records about each run. Serialisable, and free of fetched page text."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

JudgeLabel = Literal["supported", "partial", "unsupported"]
ControlKind = Literal["positive", "negative"]


class ClaimRecord(BaseModel):
    id: str
    text: str
    citations: list[str]
    quote: str
    critic_verdict: str | None  # the system's OWN verdict; never used as the accuracy measure
    grounded: bool  # deterministic: the quote really occurs in a cited source


class SourceRecord(BaseModel):
    id: str
    url: str
    title: str
    chars: int
    injection_flags: list[str] = Field(default_factory=list)


class RunObservation(BaseModel):
    topic_id: str
    topic: str
    category: str
    mode: str
    repetition: int
    run_id: str
    intent: str = "general"  # ADR-009 part C; older results files have none
    status: str
    error: str | None = None
    wall_seconds: float
    cost_usd: float
    tokens_in: int
    tokens_out: int
    steps: int
    revisions: int
    report_markdown: str | None = None
    claims: list[ClaimRecord] = Field(default_factory=list)
    sources: list[SourceRecord] = Field(default_factory=list)
    providers_used: list[str] = Field(default_factory=list)
    models_used: list[str] = Field(default_factory=list)
    failovers: int = 0
    tool_failures: int = 0
    expectation_failures: list[str] = Field(default_factory=list)
    # Full page text is needed by the judge but is never written to disk (size, site terms).
    source_texts: dict[str, str] = Field(default_factory=dict, exclude=True, repr=False)

    @property
    def produced_report(self) -> bool:
        return bool(self.report_markdown)

    @property
    def cited_source_ids(self) -> set[str]:
        return {source_id for claim in self.claims for source_id in claim.citations}


class ClaimJudgement(BaseModel):
    run_id: str
    claim_id: str
    verdict: JudgeLabel
    reason: str


class ControlOutcome(BaseModel):
    """A judge self-check: a claim whose correct label is known in advance."""

    run_id: str
    kind: ControlKind
    expected: JudgeLabel
    got: JudgeLabel

    @property
    def correct(self) -> bool:
        return self.expected == self.got


class IntentFit(BaseModel):
    """Fit to purpose of one report (ADR-009 part C): structure in code, rating by the judge model."""

    run_id: str
    topic_id: str
    intent: str
    expected_sections: list[str]
    present_sections: list[str]
    in_order: bool
    rating: int | None = None  # None when the judge call failed
    unsourced_text: bool | None = None
    reason: str = ""
