"""Graph state. Values are plain JSON-able dicts so checkpoints are portable (SQLite/Postgres)."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


def merge_dicts(left: dict[str, Any] | None, right: dict[str, Any] | None) -> dict[str, Any]:
    """Reducer: parallel researchers each add their sources without clobbering others."""
    return {**(left or {}), **(right or {})}


class ResearchState(TypedDict, total=False):
    topic: str
    intent: str  # ADR-009 part C: fixed when the run starts; missing in old checkpoints (reads as general)
    audience: str | None
    writer_note: str | None  # the person's note to the report writer, given with the topic (screened)
    max_revisions: int  # per-run limit, part of the run input (NFR-02)
    plan: dict[str, Any]
    plan_approved: bool
    plan_max_rounds: int  # per-run limit on planner revisions during review, part of the run input (ADR-008)
    plan_rounds: int  # planner revisions done so far
    plan_decision: dict[str, Any] | None  # the last PlanDecision, read by the router and the revision node
    sources: Annotated[dict[str, dict[str, Any]], merge_dicts]
    notes: Annotated[list[dict[str, Any]], operator.add]
    draft: dict[str, Any]
    verdicts: list[dict[str, Any]]
    followup_queries: list[str]
    revisions: int
    report_markdown: str
    citations: dict[str, int]  # source_id -> citation number in the rendered report
    outcome: str  # completed | completed_with_warnings | rejected
    # Follow-up rounds (ADR-009): a finished run's thread is invoked again with `followup_request`.
    followup_request: dict[str, Any] | None  # the screened request; cleared when the round ends
    followup_plan: dict[str, Any] | None  # the gap plan shown to the person
    followup_decision: dict[str, Any] | None  # approve | reject, from the interrupt
    followup_round: int  # 1, 2, ...: set by the service with the request
    followup_drafted: bool  # the writer has revised the draft for this round's request (later writes are revisions)
    gap_questions: Annotated[list[dict[str, Any]], operator.add]  # every approved gap question, all rounds
    # The report check of the current draft (ADR-009 part B); cleared whenever the writer changes the draft.
    assessment: dict[str, Any] | None


class ResearchTask(TypedDict):
    """Payload of one parallel researcher (sent with LangGraph's Send API)."""

    topic: str
    sub_question: dict[str, Any]
