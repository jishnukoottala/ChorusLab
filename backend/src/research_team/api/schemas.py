"""API request/response contracts (see docs/API_SPECIFICATION.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from research_team.agents.intent import DEFAULT_INTENT, MAX_AUDIENCE_CHARS, MAX_WRITER_NOTE_CHARS, Intent
from research_team.agents.schemas import (
    MAX_FEEDBACK_CHARS,
    MAX_FOLLOWUP_TEXT_CHARS,
    MAX_OUTLINE_ITEMS,
    MAX_QUERIES_PER_QUESTION,
    FollowupRequest,
    ResearchPlan,
)
from research_team.config import ProviderName
from research_team.core.domains import DomainError, normalise_list
from research_team.cost_estimate import CostEstimator
from research_team.input_gate import MAX_TOPIC_CHARS, MIN_TOPIC_CHARS
from research_team.persistence.models import ReportVersionRecord, RunRecord
from research_team.service import FollowupState, PlanReviewState


class LimitsIn(BaseModel):
    """Optional per-run limits. They can only TIGHTEN the server defaults, never loosen them."""

    model_config = ConfigDict(extra="forbid")
    max_steps: int | None = Field(default=None, ge=5)
    max_tokens: int | None = Field(default=None, ge=10_000)
    max_cost_usd: float | None = Field(default=None, gt=0)
    max_revisions: int | None = Field(default=None, ge=0)


class CreateRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(min_length=MIN_TOPIC_CHARS, max_length=MAX_TOPIC_CHARS)
    mode: Literal["multi", "single"] = "multi"
    llm_provider: ProviderName | None = None  # None = automatic failover chain; a name pins the run
    # Plan review is always on for multi-agent runs from the UI (ADR-008). Only API callers such as the evaluation
    # harness turn it off, explicitly. Single mode has no planner, so it never pauses.
    require_plan_approval: bool = True
    limits: LimitsIn | None = None
    # Sites to use exclusively / never use (ADR-007). Bare domains only; anything else is refused, not repaired.
    allow_domains: list[str] = Field(default_factory=list)
    block_domains: list[str] = Field(default_factory=list)
    # What the report is for and who reads it (ADR-009 part C). Fixed once the run starts. The input gate enforces the
    # audience limit with a readable message; this bound only caps the body.
    intent: Intent = DEFAULT_INTENT
    audience: str | None = Field(default=None, max_length=4 * MAX_AUDIENCE_CHARS)
    # The person's wishes for the report (sections, order, what to include), given to the planner and the writer.
    writer_note: str | None = Field(default=None, max_length=4 * MAX_WRITER_NOTE_CHARS)
    # Credits (ADR-011): the most a regular user lets this run spend, in credits (1 credit = 1 US cent). Users only;
    # omitted = the most they may choose. The allowed range is a server setting (USER_MIN/MAX_RUN_CREDITS).
    credit_cap: int | None = Field(default=None, ge=1, le=10_000)

    @field_validator("topic")
    @classmethod
    def _clean_topic(cls, value: str) -> str:
        # Only whitespace is tidied here. Hidden and control characters are NOT silently removed: the input gate
        # (ADR-006) rejects them, so a request that hides something is refused rather than quietly altered.
        value = " ".join(value.split())
        if len(value) < MIN_TOPIC_CHARS:
            raise ValueError(f"topic must contain at least {MIN_TOPIC_CHARS} visible characters")
        return value

    @field_validator("allow_domains", "block_domains")
    @classmethod
    def _valid_domains(cls, value: list[str]) -> list[str]:
        """Each entry must be a bare domain (canonicalised); at most 20; no duplicates."""
        try:
            return normalise_list(value)
        except DomainError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _lists_do_not_overlap(self) -> CreateRunIn:
        """A site cannot be both required and refused."""
        if overlap := sorted(set(self.allow_domains) & set(self.block_domains)):
            raise ValueError(f"{overlap[0]!r} is in both the allowed and the blocked sites")
        return self


class PlanDecisionIn(BaseModel):
    """The answer to a paused plan (ADR-008). Approve carries no plan: research runs on the plan that was shown."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "revise"]
    edits: ResearchPlan | None = None  # revise only: the person's edited plan
    # revise only. The input gate enforces the 500-character limit with a readable message; this bounds the body.
    feedback: str | None = Field(default=None, max_length=4 * MAX_FEEDBACK_CHARS)

    @model_validator(mode="after")
    def _consistent(self) -> PlanDecisionIn:
        if self.action != "revise" and (self.edits is not None or self.feedback):
            raise ValueError("only 'revise' carries edits or a note; 'approve' runs the plan you were shown")
        if self.action == "revise" and self.edits is None and not (self.feedback or "").strip():
            raise ValueError("send your edits, a note to the planner, or both")
        if self.edits is not None:
            if not self.edits.sub_questions:
                raise ValueError("keep at least one sub-question")
            for sq in self.edits.sub_questions:
                if not sq.question.strip():
                    raise ValueError(f"question {sq.id} is empty")
                if len(sq.search_queries) > MAX_QUERIES_PER_QUESTION:
                    raise ValueError(f"question {sq.id} has more than {MAX_QUERIES_PER_QUESTION} searches")
            if len(self.edits.report_outline) > MAX_OUTLINE_ITEMS:
                raise ValueError(f"the outline has more than {MAX_OUTLINE_ITEMS} sections")
        return self


class FollowupIn(BaseModel):
    """"Not what I needed" (ADR-009): what is missing, in four optional parts, at least one given. The input gate
    enforces the per-item limits with readable messages; these bounds only cap the request body."""

    model_config = ConfigDict(extra="forbid")
    missing_questions: list[str] = Field(default_factory=list, max_length=10)
    missing_sections: list[str] = Field(default_factory=list, max_length=10)
    angle: str | None = Field(default=None, max_length=4 * MAX_FOLLOWUP_TEXT_CHARS)
    note: str | None = Field(default=None, max_length=4 * MAX_FEEDBACK_CHARS)

    @field_validator("missing_questions", "missing_sections")
    @classmethod
    def _bounded_items(cls, value: list[str]) -> list[str]:
        if any(len(item) > 4 * MAX_FOLLOWUP_TEXT_CHARS for item in value):
            raise ValueError("an item is far too long")
        return value

    def to_request(self) -> FollowupRequest:
        return FollowupRequest(missing_questions=self.missing_questions, missing_sections=self.missing_sections,
                               angle=self.angle, note=self.note)


class EstimateOut(BaseModel):
    typical_usd: float  # for the plan as shown
    high_usd: float
    per_question_usd: float  # lets the card update the estimate while the person adds or removes questions
    spent_usd: float
    cap_usd: float


class PlanReviewOut(BaseModel):
    """Shown on the review card while a run awaits approval. Times are the server's (the card counts down from
    `server_time`, not the browser clock)."""

    round: int
    max_rounds: int
    awaiting_since: datetime
    expires_at: datetime
    server_time: datetime
    updated: list[str]
    estimate: EstimateOut

    @classmethod
    def of(cls, review: PlanReviewState, run: RunRecord, estimator: CostEstimator, now: datetime) -> PlanReviewOut:
        questions = len((run.plan or {}).get("sub_questions", []))
        estimate = estimator.estimate(questions)
        return cls(
            round=review.round, max_rounds=review.max_rounds, awaiting_since=review.awaiting_since,
            expires_at=review.expires_at, server_time=now, updated=review.updated,
            estimate=EstimateOut(typical_usd=estimate.typical_usd, high_usd=estimate.high_usd,
                                 per_question_usd=round(estimator.per_question_usd, 6),
                                 spent_usd=round(run.cost_usd, 6),
                                 cap_usd=float(run.limits.get("max_cost_usd", 0.0))),
        )


class FollowupOut(BaseModel):
    """Follow-up rounds on this run (ADR-009). `pending_plan` and `estimate` only while a gap plan awaits an answer."""

    round: int  # approved rounds so far
    max_rounds: int
    can_request: bool
    cap_usd: float  # each round's own allowance
    pending_plan: dict[str, Any] | None = None
    estimate: EstimateOut | None = None
    awaiting_since: datetime | None = None
    expires_at: datetime | None = None
    server_time: datetime | None = None

    @classmethod
    def of(cls, state: FollowupState, run: RunRecord, estimator: CostEstimator, now: datetime) -> FollowupOut:
        estimate = None
        if state.pending_plan is not None:
            questions = len(state.pending_plan.get("sub_questions", []))
            cost = estimator.estimate(questions)
            cap = float(run.limits.get("max_cost_usd", 0.0))
            # Shown against the round's own allowance: spent and cap both count from the round's start.
            start = max(0.0, cap - state.cap_usd)
            estimate = EstimateOut(typical_usd=min(cost.typical_usd, state.cap_usd),
                                   high_usd=min(cost.high_usd, state.cap_usd),
                                   per_question_usd=round(estimator.per_question_usd, 6),
                                   spent_usd=round(max(0.0, run.cost_usd - start), 6), cap_usd=state.cap_usd)
        return cls(round=state.round, max_rounds=state.max_rounds, can_request=state.can_request,
                   cap_usd=state.cap_usd, pending_plan=state.pending_plan, estimate=estimate,
                   awaiting_since=state.awaiting_since, expires_at=state.expires_at,
                   server_time=now if state.pending_plan is not None else None)


class VersionOut(BaseModel):
    version: int
    trigger: str  # initial | followup
    created_at: datetime
    cost_usd: float  # the run's spend when this version was saved

    @classmethod
    def of(cls, record: ReportVersionRecord) -> VersionOut:
        return cls(version=record.version, trigger=record.trigger, created_at=record.created_at,
                   cost_usd=record.cost_usd)


class UsageOut(BaseModel):
    steps: int
    tokens_in: int
    tokens_out: int
    cost_usd: float


class RunOut(BaseModel):
    id: str
    topic: str
    mode: str
    llm_provider: str | None
    allow_domains: list[str]
    block_domains: list[str]
    status: str
    require_plan_approval: bool
    limits: dict[str, Any]
    plan: dict[str, Any] | None
    error: str | None
    usage: UsageOut
    has_report: bool
    intent: str = "general"
    audience: str | None = None
    writer_note: str | None = None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None

    @classmethod
    def of(cls, run: RunRecord) -> RunOut:
        return cls(
            id=run.id, topic=run.topic, mode=run.mode, llm_provider=run.llm_provider, status=run.status,
            allow_domains=list(run.allow_domains or []), block_domains=list(run.block_domains or []),
            require_plan_approval=run.require_plan_approval, limits=run.limits, plan=run.plan,
            error=run.error, has_report=bool(run.report_markdown),
            intent=run.intent or "general", audience=run.audience, writer_note=run.writer_note,
            usage=UsageOut(steps=run.steps, tokens_in=run.tokens_in, tokens_out=run.tokens_out,
                           cost_usd=run.cost_usd),
            created_at=run.created_at, updated_at=run.updated_at, finished_at=run.finished_at,
        )


class RunDetailOut(RunOut):
    report_markdown: str | None
    result: dict[str, Any] | None
    review: PlanReviewOut | None = None  # only while the run awaits plan approval
    followup: FollowupOut | None = None  # multi-agent runs only
    versions: list[VersionOut] = Field(default_factory=list)

    @classmethod
    def of(cls, run: RunRecord, review: PlanReviewOut | None = None, followup: FollowupOut | None = None,
           versions: list[VersionOut] | None = None) -> RunDetailOut:
        return cls(**RunOut.of(run).model_dump(), report_markdown=run.report_markdown, result=run.result,
                   review=review, followup=followup, versions=versions or [])


class RunListOut(BaseModel):
    items: list[RunOut]
    total: int
    limit: int
    offset: int


class ErrorOut(BaseModel):
    code: str
    message: str
