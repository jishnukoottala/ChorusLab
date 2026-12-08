"""API request/response contracts (see docs/API_SPECIFICATION.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from research_team.agents.schemas import ResearchPlan
from research_team.config import ProviderName
from research_team.core.domains import DomainError, normalise_list
from research_team.input_gate import MAX_TOPIC_CHARS, MIN_TOPIC_CHARS
from research_team.persistence.models import RunRecord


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
    require_plan_approval: bool = False
    limits: LimitsIn | None = None
    # Sites to use exclusively / never use (ADR-007). Bare domains only; anything else is refused, not repaired.
    allow_domains: list[str] = Field(default_factory=list)
    block_domains: list[str] = Field(default_factory=list)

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


class ApprovePlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approved: bool
    plan: ResearchPlan | None = None  # optional human edits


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
            usage=UsageOut(steps=run.steps, tokens_in=run.tokens_in, tokens_out=run.tokens_out,
                           cost_usd=run.cost_usd),
            created_at=run.created_at, updated_at=run.updated_at, finished_at=run.finished_at,
        )


class RunDetailOut(RunOut):
    report_markdown: str | None
    result: dict[str, Any] | None

    @classmethod
    def of(cls, run: RunRecord) -> RunDetailOut:
        return cls(**RunOut.of(run).model_dump(), report_markdown=run.report_markdown, result=run.result)


class RunListOut(BaseModel):
    items: list[RunOut]
    total: int
    limit: int
    offset: int


class ErrorOut(BaseModel):
    code: str
    message: str
