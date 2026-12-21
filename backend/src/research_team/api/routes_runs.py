"""Run endpoints, including the SSE live trace (FR-07, FR-08, FR-09, FR-11, FR-12, FR-13)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse, Response, StreamingResponse

from research_team.agents.schemas import FollowupDecision, PlanDecision
from research_team.api.schemas import (
    CreateRunIn,
    FollowupIn,
    FollowupOut,
    LimitsIn,
    PlanDecisionIn,
    PlanReviewOut,
    RunDetailOut,
    RunListOut,
    RunOut,
    VersionOut,
)
from research_team.api.security import Caller, limit_run_creation, require_token, screened
from research_team.api.user_views import UserRunDetailOut, UserRunListOut, UserRunOut, user_event
from research_team.container import Container
from research_team.core.budget import RunLimits
from research_team.core.domains import DomainPolicy
from research_team.events import PublishedEvent
from research_team.exports.pdf import to_pdf
from research_team.exports.tables import XLSX_MEDIA_TYPE, to_csv, to_xlsx
from research_team.persistence.models import RunEventRecord, RunRecord
from research_team.service import TERMINAL, RunNotFoundError, RunRequest

router = APIRouter(prefix="/api/runs", tags=["runs"])
KEEPALIVE_SECONDS = 15.0
# Fields only the admin may set (ADR-011, Q-4). A regular user who sends any of them, even with an allowed value,
# gets 403: the form never sends them, so a request that does was built by hand.
ADMIN_ONLY_FIELDS = frozenset({"mode", "llm_provider", "require_plan_approval", "limits"})


def container(request: Request) -> Container:
    return request.app.state.container  # type: ignore[no-any-return]


def tighten[N: (int, float)](requested: N | None, cap: N) -> N:
    """Clients may tighten a limit but never exceed the server's cap (NFR-01)."""
    return cap if requested is None else min(requested, cap)


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=RunOut | UserRunOut)
async def create_run(
    body: CreateRunIn, request: Request, caller: Caller = Depends(limit_run_creation),
    c: Container = Depends(container),
) -> RunOut | UserRunOut:
    if not caller.is_admin and (refused_fields := sorted(ADMIN_ONLY_FIELDS & body.model_fields_set)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Only the admin can set: {', '.join(refused_fields)}")
    s, req = c.settings, body.limits or LimitsIn()
    if body.credit_cap is not None and caller.is_admin:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "credit_cap is for regular users; the admin sets limits.max_cost_usd instead")
    if body.credit_cap is not None and not s.user_min_run_credits <= body.credit_cap <= s.user_max_run_credits:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Choose between {s.user_min_run_credits} and {s.user_max_run_credits} credits for a run.")
    topic = screened(request, caller.owner, lambda: c.gate.screen_topic(body.topic))  # before any run exists (ADR-006)
    audience = screened(request, caller.owner, lambda: c.gate.screen_audience(body.audience))
    writer_note = screened(request, caller.owner, lambda: c.gate.screen_writer_note(body.writer_note))
    if body.llm_provider is not None and body.llm_provider not in c.gateway.provider_names:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"LLM provider {body.llm_provider!r} is not configured (available: {c.gateway.provider_names})",
        )
    server_blocked = DomainPolicy(operator_block=tuple(s.blocked_domains))
    if refused := next((d for d in body.allow_domains if server_blocked.blocked_reason(d)), None):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{refused!r} cannot be used: this server blocks it")
    limits = RunLimits(
        max_steps=tighten(req.max_steps, s.max_steps),
        max_tokens=tighten(req.max_tokens, s.max_tokens),
        max_cost_usd=tighten(req.max_cost_usd, s.max_cost_usd),
        max_revisions=tighten(req.max_revisions, s.max_revisions),
    )
    run = await c.service.start(RunRequest(
        topic=topic, mode=body.mode, require_plan_approval=body.require_plan_approval,
        limits=limits, owner=caller.owner, user_id=caller.user_id, login=caller.login, llm_provider=body.llm_provider,
        allow_domains=tuple(body.allow_domains), block_domains=tuple(body.block_domains),
        intent=body.intent, audience=audience, writer_note=writer_note,
        credit_cap=None if caller.is_admin else (body.credit_cap or 0),  # a regular user's run is paid in credits
    ))
    out = RunOut.of(run)
    return out if caller.is_admin else UserRunOut.of(out)


@router.get("", response_model=RunListOut | UserRunListOut)
async def list_runs(
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
    caller: Caller = Depends(require_token), c: Container = Depends(container),
) -> RunListOut | UserRunListOut:
    rows, total = await c.repository.list(limit, offset, owner=caller.owner, user_id=caller.user_id)
    rows = [await c.service.expire_if_overdue(r) for r in rows]  # lazy expiry (ADR-008): no timer to rely on
    items = [RunOut.of(r) for r in rows]
    if caller.is_admin:
        return RunListOut(items=items, total=total, limit=limit, offset=offset)
    return UserRunListOut(items=[UserRunOut.of(i) for i in items], total=total, limit=limit, offset=offset)


async def owned_run(
    run_id: str, caller: Caller = Depends(require_token), c: Container = Depends(container)
) -> RunRecord:
    """The run, if the caller may see it (T-44): the signed-in person who started it, or the token that did.
    Someone else's run and a missing run are both 404, so run ids cannot be probed for existence."""
    run = await c.repository.get_owned(run_id, caller.owner, caller.user_id)
    if run is None:
        raise RunNotFoundError(run_id)
    return run


@router.get("/{run_id}", response_model=RunDetailOut | UserRunDetailOut)
async def get_run(
    run: RunRecord = Depends(owned_run), caller: Caller = Depends(require_token), c: Container = Depends(container)
) -> RunDetailOut | UserRunDetailOut:
    run = await c.service.expire_if_overdue(run)
    now = c.service.clock()
    review = await c.service.plan_review(run)
    followup = await c.service.followup_state(run)
    versions = [VersionOut.of(v) for v in await c.repository.versions(run.id)]
    out = RunDetailOut.of(run, PlanReviewOut.of(review, run, c.estimator, now) if review else None,
                          FollowupOut.of(followup, run, c.estimator, now) if followup else None, versions)
    return out if caller.is_admin else UserRunDetailOut.of(out)


@router.get("/{run_id}/report.md", response_class=PlainTextResponse)
async def download_report(run: RunRecord = Depends(owned_run)) -> PlainTextResponse:
    if not run.report_markdown:
        return PlainTextResponse("No report available for this run yet.", status_code=404)
    return PlainTextResponse(run.report_markdown, media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="research-report-{run.id[:8]}.md"'})


def _export_name(run: RunRecord, extension: str) -> dict[str, str]:
    return {"Content-Disposition": f'attachment; filename="research-report-{run.id[:8]}.{extension}"'}


def _require_report(run: RunRecord) -> None:
    if not run.report_markdown or not run.result:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No report available for this run yet.")


@router.get("/{run_id}/report.pdf", response_class=Response)
async def download_pdf(run: RunRecord = Depends(owned_run), c: Container = Depends(container)) -> Response:
    """The latest report as PDF, report check included (T-91, FR-16). Built on request from the stored report."""
    _require_report(run)
    assert run.report_markdown is not None
    body = await asyncio.to_thread(to_pdf, run.report_markdown, run_id=run.id, intent=run.intent,
                                   generated=c.service.clock().date())
    return Response(body, media_type="application/pdf", headers=_export_name(run, "pdf"))


@router.get("/{run_id}/report.xlsx", response_class=Response)
async def download_xlsx(run: RunRecord = Depends(owned_run)) -> Response:
    """Questions, claims and sources sheets (T-92)."""
    _require_report(run)
    body = await asyncio.to_thread(to_xlsx, run.result or {}, run.topic, run.intent)
    return Response(body, media_type=XLSX_MEDIA_TYPE, headers=_export_name(run, "xlsx"))


@router.get("/{run_id}/claims.csv", response_class=Response)
async def download_csv(run: RunRecord = Depends(owned_run)) -> Response:
    """The claims sheet as CSV (T-92)."""
    _require_report(run)
    return Response(to_csv(run.result or {}), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="research-claims-{run.id[:8]}.csv"'})


@router.get("/{run_id}/versions/{version}/report.md", response_class=PlainTextResponse)
async def download_version(
    version: int, run: RunRecord = Depends(owned_run), c: Container = Depends(container)
) -> PlainTextResponse:
    """An earlier (or the latest) report version (ADR-009); owner-scoped like every run route."""
    record = await c.repository.get_version(run.id, version)
    if record is None:
        return PlainTextResponse("No such report version.", status_code=404)
    return PlainTextResponse(record.report_markdown, media_type="text/markdown; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="research-report-{run.id[:8]}-v{version}.md"'})


@router.post("/{run_id}/followup", status_code=status.HTTP_202_ACCEPTED)
async def request_followup(
    run_id: str, body: FollowupIn, request: Request,
    run: RunRecord = Depends(owned_run), c: Container = Depends(container),
) -> dict[str, str]:
    """"Not what I needed" (ADR-009): the request is screened first (a refusal is a 422 and uses no round), then the
    gap planner runs and the run pauses with the gap plan and its estimate, before any search."""
    screened_request = screened(request, run.owner, lambda: c.gate.screen_followup(body.to_request()))
    await c.service.request_followup(run_id, screened_request)
    return {"status": "accepted"}


@router.post("/{run_id}/approve", status_code=status.HTTP_202_ACCEPTED)
async def decide_plan(
    run_id: str, body: PlanDecisionIn, request: Request,
    run: RunRecord = Depends(owned_run), c: Container = Depends(container),
) -> dict[str, str]:
    """Approve, reject, or revise a paused plan (ADR-008). Every person-written string is screened by the input gate
    before any model sees it; a refusal is a 422 and uses up no planner round. A gap plan from a follow-up request
    (ADR-009) takes approve or reject only."""
    if await c.service.awaiting_followup(run):
        if body.action == "revise":
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                                "a follow-up plan has no revise rounds: approve it, or reject it and ask again")
        await c.service.answer_followup(run_id, FollowupDecision(action=body.action))
        return {"status": "accepted"}
    edits, note = body.edits, (body.feedback or "").strip()
    if edits is not None and len(edits.sub_questions) > c.settings.max_sub_questions:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"a plan has at most {c.settings.max_sub_questions} sub-questions")
    screened_edits = screened(request, run.owner, lambda: c.gate.screen_plan(edits)) if edits is not None else None
    screened_note = screened(request, run.owner, lambda: c.gate.screen_feedback(note)) if note else None
    await c.service.approve_plan(run_id, PlanDecision(action=body.action, edits=screened_edits,
                                                      feedback=screened_note))
    return {"status": "accepted"}


@router.post("/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(owned_run)])
async def cancel_run(run_id: str, c: Container = Depends(container)) -> dict[str, str]:
    await c.service.cancel(run_id)
    return {"status": "accepted"}


@router.post("/{run_id}/resume", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(owned_run)])
async def resume_run(run_id: str, c: Container = Depends(container)) -> dict[str, str]:
    await c.service.resume(run_id)
    return {"status": "accepted"}


def _sse(event: PublishedEvent | RunEventRecord, admin: bool = True) -> str | None:
    """One SSE frame, or None when a regular user may not see this event (ADR-011)."""
    data: dict[str, Any] | None
    if isinstance(event, RunEventRecord):
        data = {"seq": event.seq, "run_id": event.run_id, "type": event.type, "agent": event.agent,
                "payload": event.payload, "tokens_in": event.tokens_in, "tokens_out": event.tokens_out,
                "cost_usd": event.cost_usd, "ts": event.created_at.isoformat()}
    else:
        data = event.to_json()
    if not admin and (data := user_event(data)) is None:
        return None
    return f"id: {data['seq']}\ndata: {json.dumps(data, default=str)}\n\n"


@router.get("/{run_id}/events", dependencies=[Depends(owned_run)])
async def stream_events(
    run_id: str,
    request: Request,
    after: int = Query(0, ge=0),
    last_event_id: str | None = Header(None),
    caller: Caller = Depends(require_token),
    c: Container = Depends(container),
) -> StreamingResponse:
    """Replay persisted events after the cursor, then stream live ones (gap-free via seq). A regular user gets the
    allow-listed progress events only (ADR-011); the cursor still moves past the ones they do not see."""
    admin = caller.is_admin
    cursor = int(last_event_id) if last_event_id and last_event_id.isdigit() else after
    queue = c.bus.subscribe(run_id)  # subscribe BEFORE replay so nothing falls in between

    async def generate() -> AsyncIterator[str]:
        nonlocal cursor
        try:
            for record in await c.repository.events_after(run_id, cursor):
                if frame := _sse(record, admin):
                    yield frame
                cursor = record.seq
            while not await request.is_disconnected():
                run = await c.repository.get(run_id)
                if run is not None and run.status in TERMINAL and queue.empty():
                    yield "event: end\ndata: {}\n\n"
                    return
                try:
                    live = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_SECONDS)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if live.seq > cursor:
                    if frame := _sse(live, admin):
                        yield frame
                    cursor = live.seq
        finally:
            c.bus.unsubscribe(run_id, queue)

    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
