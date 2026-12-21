"""What a regular user may see of a run (ADR-011, BR-11).

Built as allow-lists from the admin view, so a field added to the admin schemas never reaches a user by default.
A user never receives the run mode, provider, limits, token counts, USD amounts, model or provider names, or raw
error text (which can name providers or quote a USD cap). Money is shown in credits: 1 credit = 1 US cent.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from research_team.api.schemas import EstimateOut, FollowupOut, PlanReviewOut, RunDetailOut, RunOut, VersionOut

CREDITS_PER_USD = 100

# Plain words per status, in place of the raw error (which is for the admin).
_USER_ERRORS = {
    "budget_exceeded": "This run used its whole budget, so the report was finished with what had been found.",
    "failed": "Something went wrong on our side and the run stopped. Please try again later.",
    "interrupted": "The run was interrupted by a restart. You can resume it.",
}


def credits(usd: float) -> float:
    return round(usd * CREDITS_PER_USD, 1)


class UserEstimateOut(BaseModel):
    typical_credits: float
    high_credits: float
    per_question_credits: float
    spent_credits: float
    cap_credits: float

    @classmethod
    def of(cls, e: EstimateOut) -> UserEstimateOut:
        return cls(typical_credits=credits(e.typical_usd), high_credits=credits(e.high_usd),
                   per_question_credits=credits(e.per_question_usd), spent_credits=credits(e.spent_usd),
                   cap_credits=credits(e.cap_usd))


class UserPlanReviewOut(BaseModel):
    round: int
    max_rounds: int
    awaiting_since: datetime
    expires_at: datetime
    server_time: datetime
    updated: list[str]
    estimate: UserEstimateOut

    @classmethod
    def of(cls, r: PlanReviewOut) -> UserPlanReviewOut:
        return cls(round=r.round, max_rounds=r.max_rounds, awaiting_since=r.awaiting_since, expires_at=r.expires_at,
                   server_time=r.server_time, updated=r.updated, estimate=UserEstimateOut.of(r.estimate))


class UserFollowupOut(BaseModel):
    round: int
    max_rounds: int
    can_request: bool
    cap_credits: float
    pending_plan: dict[str, Any] | None = None
    estimate: UserEstimateOut | None = None
    awaiting_since: datetime | None = None
    expires_at: datetime | None = None
    server_time: datetime | None = None

    @classmethod
    def of(cls, f: FollowupOut) -> UserFollowupOut:
        return cls(round=f.round, max_rounds=f.max_rounds, can_request=f.can_request, cap_credits=credits(f.cap_usd),
                   pending_plan=f.pending_plan, estimate=UserEstimateOut.of(f.estimate) if f.estimate else None,
                   awaiting_since=f.awaiting_since, expires_at=f.expires_at, server_time=f.server_time)


class UserVersionOut(BaseModel):
    version: int
    trigger: str
    created_at: datetime

    @classmethod
    def of(cls, v: VersionOut) -> UserVersionOut:
        return cls(version=v.version, trigger=v.trigger, created_at=v.created_at)


class UserRunOut(BaseModel):
    id: str
    topic: str
    allow_domains: list[str]
    block_domains: list[str]
    status: str
    plan: dict[str, Any] | None
    error: str | None
    has_report: bool
    intent: str
    audience: str | None
    writer_note: str | None
    credits_used: float
    credit_cap: float  # the most this run may spend, in credits (what the person chose, or lowered to what they had)
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None

    @classmethod
    def fields_of(cls, r: RunOut) -> dict[str, Any]:
        return dict(id=r.id, topic=r.topic, allow_domains=r.allow_domains, block_domains=r.block_domains,
                    status=r.status, plan=r.plan, error=_USER_ERRORS.get(r.status) if r.error else None,
                    has_report=r.has_report, intent=r.intent, audience=r.audience, writer_note=r.writer_note,
                    credits_used=credits(r.usage.cost_usd),
                    credit_cap=credits(float(r.limits.get("max_cost_usd", 0.0))),
                    created_at=r.created_at, updated_at=r.updated_at,
                    finished_at=r.finished_at)

    @classmethod
    def of(cls, r: RunOut) -> UserRunOut:
        return cls(**cls.fields_of(r))


class UserRunDetailOut(UserRunOut):
    report_markdown: str | None
    result: dict[str, Any] | None
    review: UserPlanReviewOut | None = None
    followup: UserFollowupOut | None = None
    versions: list[UserVersionOut] = Field(default_factory=list)

    @classmethod
    def of(cls, r: RunOut) -> UserRunDetailOut:
        assert isinstance(r, RunDetailOut)
        return cls(**cls.fields_of(r), report_markdown=r.report_markdown, result=_user_result(r.result),
                   review=UserPlanReviewOut.of(r.review) if r.review else None,
                   followup=UserFollowupOut.of(r.followup) if r.followup else None,
                   versions=[UserVersionOut.of(v) for v in r.versions])


class UserRunListOut(BaseModel):
    items: list[UserRunOut]
    total: int
    limit: int
    offset: int


def _user_result(result: dict[str, Any] | None) -> dict[str, Any] | None:
    """The stored result minus the report check's model route (it names providers and models)."""
    if not result or not isinstance(result.get("assessment"), dict):
        return result
    assessment = dict(result["assessment"])
    if isinstance(assessment.get("judge"), dict):
        assessment["judge"] = {k: v for k, v in assessment["judge"].items() if k != "route"}
    return {**result, "assessment": assessment}


# The live trace a regular user receives (ADR-011, BR-11): only these event types, and only these payload keys of
# each. Everything else (model and provider names, prompts, search queries, URLs, error text, tokens, USD) is admin
# only. The progress screen needs which step is running, for which question, and the milestones that make the run
# page re-fetch the run.
_STEP = ("node", "stage", "sub_question", "revision", "followup_round", "duration_ms")
_USER_EVENTS: dict[str, tuple[str, ...]] = {
    "run_started": (),
    "node_started": _STEP,
    "node_finished": _STEP,
    "plan_created": (),
    "plan_revised": ("round",),
    "plan_approved": ("rounds",),
    "plan_expired": ("status",),
    "awaiting_approval": ("kind", "round"),
    "followup_requested": ("followup_round",),
    "followup_planned": ("round",),
    "followup_approved": ("round",),
    "followup_rejected": ("status",),
    "followup_cancelled": ("status",),
    "followup_expired": ("status",),
    "research_notes": ("sub_question", "sources"),
    "source_excluded": (),
    "draft_written": (),
    "critic_verdicts": (),
    "report_checked": (),
    "budget_stopped": (),
    "run_paused": ("status",),
    "run_finished": ("status",),
}


def user_event(data: dict[str, Any]) -> dict[str, Any] | None:
    """The event as a regular user may see it, or None when they may not see it at all."""
    keys = _USER_EVENTS.get(str(data.get("type")))
    if keys is None:
        return None
    payload = data.get("payload") or {}
    return {"seq": data["seq"], "run_id": data["run_id"], "type": data["type"], "agent": data["agent"],
            "payload": {k: payload[k] for k in keys if k in payload},
            "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "ts": data["ts"]}
