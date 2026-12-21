"""Run lifecycle: start, execute (graph or single-agent), plan review, follow-up rounds, cancel, resume
(FR-08/09/11/20, ADR-008, ADR-009)."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from research_team.agents.assessment import JudgeInfo
from research_team.agents.deps import AgentConfig, AgentDeps, Source
from research_team.agents.intent import writer_brief
from research_team.agents.report import render_report
from research_team.agents.schemas import ClaimVerdict, DraftReport, FollowupDecision, FollowupRequest, PlanDecision
from research_team.agents.single_agent import run_single_agent
from research_team.core.budget import BudgetGuard, RunLimits, Usage, describe_stop
from research_team.core.context import RunContext, TraceEvent
from research_team.core.domains import DomainPolicy
from research_team.core.errors import BudgetExceededError, ResearchTeamError, RunCancelledError
from research_team.core.scope import StepScope, step_scope
from research_team.core.spend import DAILY_WINDOW, MONTHLY_WINDOW, SpendCeilings, SpendStatus, SpendWindow
from research_team.credits import CreditService
from research_team.events import BusEmitter, RunEventBus
from research_team.graph.builder import code_check
from research_team.llm.base import AllProvidersFailedError
from research_team.observability.tracing import Tracer
from research_team.persistence.models import ReportVersionRecord, RunRecord
from research_team.persistence.repository import RunRepository

logger = logging.getLogger(__name__)
TERMINAL = {"completed", "completed_with_warnings", "failed", "cancelled", "budget_exceeded", "expired"}
AWAITING = "awaiting_approval"
RESUMABLE = {"interrupted", "failed"}
FOLLOWUP_FROM = {"completed", "completed_with_warnings", "budget_exceeded"}  # finished with a report (ADR-009)
DepsFactory = Callable[[RunContext, AgentConfig], AgentDeps]


class RunNotFoundError(ResearchTeamError):
    pass


class RunConflictError(ResearchTeamError):
    """Requested transition is invalid for the run's current status."""


class CapacityError(ResearchTeamError):
    """Too many concurrent runs (explicit backpressure instead of unbounded queueing)."""


class SpendCeilingError(ResearchTeamError):
    """Starting this run could push aggregate spend over a daily or monthly ceiling (T-19). The message names USD
    amounts and settings, so it is for the admin; `user_message` is what a regular user is told (ADR-011)."""

    def __init__(self, message: str, *, personal: bool = False) -> None:
        super().__init__(message)
        self.user_message = (
            "You have reached today's research limit. Please try again tomorrow." if personal
            else "The research service has reached its spending limit for now. Please try again later."
        )


@dataclass(frozen=True)
class RunRequest:
    topic: str
    mode: Literal["multi", "single"]
    require_plan_approval: bool
    limits: RunLimits
    owner: str  # caller fingerprint
    llm_provider: str | None = None  # None = failover chain; a name pins every call to that provider
    allow_domains: tuple[str, ...] = ()  # validated, canonical; empty = any site
    block_domains: tuple[str, ...] = ()
    user_id: str | None = None  # the signed-in person ("gh:<id>"); None for token callers
    login: str | None = None  # their display login, stored on their users row
    intent: str = "general"  # ADR-009 part C: fixed for the run's life
    audience: str | None = None  # screened by the input gate
    writer_note: str | None = None  # the person's note to the report writer, screened by the input gate
    # Credits (ADR-011): a regular user's run is paid in credits; None = not paid (admins, API tokens). The value is
    # the cap the person chose, 0 meaning "the most I may choose".
    credit_cap: int | None = None

@dataclass(frozen=True)
class FollowupPolicy:
    """Bounds on "Not what I needed" rounds (ADR-009). Each round gets its own allowance on top of what the run has
    already spent, so a follow-up never pushes the original run over its cap."""

    max_rounds: int = 2  # approved rounds per run
    max_cost_usd: float = 0.15  # per round
    max_steps: int = 40  # per round
    max_tokens: int = 300_000  # per round


@dataclass(frozen=True)
class FollowupState:
    """Where a run stands on follow-ups, from persisted events (so it survives a restart)."""

    round: int  # approved rounds so far
    max_rounds: int
    can_request: bool
    cap_usd: float  # the allowance of one round
    pending_plan: dict[str, Any] | None  # the gap plan awaiting an answer
    awaiting_since: datetime | None
    expires_at: datetime | None


@dataclass(frozen=True)
class PlanReviewState:
    """Where a paused plan stands (ADR-008): the round counter, the deadline, and what the last round changed."""

    round: int
    max_rounds: int
    awaiting_since: datetime
    expires_at: datetime
    updated: list[str]  # ids of questions the planner added or changed in the last round


def _aware(value: datetime) -> datetime:
    """SQLite hands back naive datetimes; every time we store is UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass
class _RunHandle:
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None


class RunService:
    def __init__(
        self,
        *,
        repository: RunRepository,
        bus: RunEventBus,
        graph: CompiledStateGraph[Any, Any, Any, Any],
        deps_factory: DepsFactory,
        agent_config: AgentConfig,
        tracer: Tracer,
        max_concurrent_runs: int,
        spend_ceilings: SpendCeilings,
        blocked_domains: tuple[str, ...] = (),
        plan_approval_ttl: timedelta = timedelta(hours=24),
        followup: FollowupPolicy = FollowupPolicy(),
        credits: CreditService | None = None,
    ) -> None:
        self._repo = repository
        self._bus = bus
        self._graph = graph
        self._deps_factory = deps_factory
        self._agent_config = agent_config
        self._tracer = tracer
        self._max_concurrent = max_concurrent_runs
        self._spend_ceilings = spend_ceilings
        self._blocked_domains = blocked_domains  # the operator's list: applies to every run, wins over everything
        self._start_lock = asyncio.Lock()  # check-then-create must be atomic, or two requests both pass the check
        self._active: dict[str, _RunHandle] = {}
        self._plan_approval_ttl = plan_approval_ttl
        self._followup = followup
        self._credits = credits
        self.clock: Callable[[], datetime] = lambda: datetime.now(UTC)  # a test seam for plan expiry

    @property
    def active_runs(self) -> int:
        return len(self._active)

    def is_active(self, run_id: str) -> bool:
        """True while the run's task is alive. A run shows its new status (paused, failed, ...) a moment before its
        task ends, and approve or resume refuses it until then."""
        return run_id in self._active

    # --- commands ----------------------------------------------------------------------

    async def start(self, request: RunRequest) -> RunRecord:
        async with self._start_lock:
            self._ensure_capacity()
            await self._ensure_within_spend_ceilings(request.limits.max_cost_usd)
            await self._ensure_within_user_ceiling(request.owner, request.user_id, request.limits.max_cost_usd)
            limits, settled = request.limits, None
            if request.credit_cap is not None and request.user_id is not None and self._credits is not None:
                # Ceilings (429) first, then credits (402): nobody asks for credits while the service is paused.
                cap = await self._credits.cap_for_new_run(request.user_id, request.login, request.credit_cap or None)
                limits, settled = replace(limits, max_cost_usd=min(limits.max_cost_usd, cap / 100)), 0
            if request.user_id is not None:
                await self._repo.touch_user(request.user_id, request.login)
            run = RunRecord(
                id=str(uuid.uuid4()), topic=request.topic, mode=request.mode, status="pending",
                llm_provider=request.llm_provider,
                allow_domains=list(request.allow_domains), block_domains=list(request.block_domains),
                owner=request.owner, user_id=request.user_id, require_plan_approval=request.require_plan_approval,
                limits=asdict(limits), steps=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
                intent=request.intent, audience=request.audience, writer_note=request.writer_note,
                credits_settled_micro=settled,
            )
            await self._repo.create(run)
            self._spawn(run.id, {"topic": request.topic, "intent": request.intent, "audience": request.audience,
                                 "writer_note": request.writer_note,
                                 "max_revisions": limits.max_revisions,
                                 "plan_max_rounds": self._agent_config.plan_max_rounds})
        return run

    async def spend_status(self) -> SpendStatus:
        """Committed spend against each aggregate ceiling (see core/spend.py for the accounting rule)."""
        now = datetime.now(UTC)
        return SpendStatus(
            daily=SpendWindow("24-hour", await self._repo.committed_cost(now - DAILY_WINDOW),
                              self._spend_ceilings.daily_usd),
            monthly=SpendWindow("30-day", await self._repo.committed_cost(now - MONTHLY_WINDOW),
                                self._spend_ceilings.monthly_usd),
        )

    async def approve_plan(self, run_id: str, decision: PlanDecision) -> None:
        """Answer a paused plan: approve it as shown, reject it, or send edits and a note back to the planner.

        The input gate has already screened any person-written text (the API does that before calling here).
        """
        async with self._start_lock:  # the spend check and the status change must be atomic, as in `start`
            run = await self.expire_if_overdue(await self._require(run_id))
            if run.status != AWAITING or run_id in self._active:
                raise RunConflictError(f"run is {run.status}, not awaiting approval")
            if await self.awaiting_followup(run):
                raise RunConflictError("this run awaits an answer to a follow-up plan, not a research plan")
            if decision.action == "revise":
                rounds = await self._repo.count_events(run_id, "plan_revised")
                if rounds >= self._agent_config.plan_max_rounds:
                    raise RunConflictError(
                        f"the plan was already revised {rounds} times, the most a run allows: approve or reject it")
            if decision.action == "approve":
                # A paused run counts at what it spent so far; going ahead may cost up to the rest of its cap.
                remaining = max(0.0, float(run.limits.get("max_cost_usd", 0.0)) - run.cost_usd)
                await self._ensure_within_spend_ceilings(remaining)
                await self._ensure_within_user_ceiling(run.owner, run.user_id, remaining)
                fields = await self._credit_limits(run, remaining)  # reserve on approve (ADR-011)
            else:
                fields = {}
            self._ensure_capacity()
            if not await self._repo.update_if_status(run_id, AWAITING, status="running", error=None, **fields):
                raise RunConflictError("run is no longer awaiting approval")
            self._spawn(run_id, Command(resume=decision.model_dump()))

    async def plan_review(self, run: RunRecord) -> PlanReviewState | None:
        """The review state of a paused run, from its persisted events (so it survives a restart); None otherwise."""
        if run.status != AWAITING or await self.awaiting_followup(run):
            return None
        paused = await self._repo.last_event(run.id, AWAITING)
        since = _aware(paused.created_at if paused is not None else run.updated_at)
        rounds = await self._repo.count_events(run.id, "plan_revised")
        revised = await self._repo.last_event(run.id, "plan_revised") if rounds else None
        updated = [str(i) for i in revised.payload.get("updated", [])] if revised is not None else []
        return PlanReviewState(rounds, self._agent_config.plan_max_rounds, since,
                               since + self._plan_approval_ttl, updated)

    async def expire_if_overdue(self, run: RunRecord) -> RunRecord:
        """A plan not answered in time expires (ADR-008). Checked lazily on read, list, approve and at startup,
        because a sleeping free instance cannot keep a timer. The graph checkpoint is left as is (retention is T-20)."""
        if run.status != AWAITING or run.id in self._active:
            return run
        if await self.awaiting_followup(run):
            return await self._expire_followup_if_overdue(run)
        review = await self.plan_review(run)
        now = self.clock()
        if review is None or now < review.expires_at:
            return run
        if await self._repo.update_if_status(run.id, AWAITING, status="expired", finished_at=now):
            hours = self._plan_approval_ttl.total_seconds() / 3600
            await self._bus.publish(run.id, TraceEvent(type="plan_expired", agent="system", payload={
                "status": "expired", "ttl_hours": hours, "awaiting_since": review.awaiting_since.isoformat()}))
            self._bus.forget(run.id)
        return await self._require(run.id)

    async def expire_overdue_plans(self) -> int:
        """At startup: expire every paused plan past its deadline. Returns how many expired."""
        expired = 0
        for run_id in await self._repo.ids_with_status(AWAITING):
            run = await self._repo.get(run_id)
            if run is not None and (await self.expire_if_overdue(run)).status == "expired":
                expired += 1
        return expired

    async def resume(self, run_id: str) -> None:
        run = await self._require(run_id)
        if run.mode != "multi" or run.status not in RESUMABLE or run_id in self._active:
            raise RunConflictError(f"run ({run.mode}, {run.status}) cannot be resumed")
        async with self._start_lock:
            remaining = max(0.0, float(run.limits.get("max_cost_usd", 0.0)) - run.cost_usd)
            if fields := await self._credit_limits(run, remaining):
                await self._repo.update(run_id, **fields)
            self._ensure_capacity()
            self._spawn(run_id, None)  # None = continue from the last LangGraph checkpoint

    async def cancel(self, run_id: str) -> None:
        run = await self._require(run_id)
        handle = self._active.get(run_id)
        if handle is not None:
            handle.cancel_event.set()
            if handle.task is not None:
                handle.task.cancel()
                await asyncio.gather(handle.task, return_exceptions=True)
                self._active.pop(run_id, None)  # a task cancelled while saving its end never removes itself
            # The task may have saved its last status (a paused plan, say) just before the cancel reached it:
            # the person asked to cancel, so a run that did not end on its own ends cancelled.
            if (await self._require(run_id)).status not in TERMINAL:
                await self._repo.update(run_id, status="cancelled", finished_at=datetime.now(UTC))
            return
        if run.status in TERMINAL:
            raise RunConflictError(f"run is already {run.status}")
        if await self.awaiting_followup(run):  # cancelling a gap plan keeps the report it was about
            await self._end_followup(run_id, AWAITING, "followup_cancelled")
            return
        await self._repo.update(run_id, status="cancelled", finished_at=datetime.now(UTC))

    # --- follow-up rounds (ADR-009) ----------------------------------------------------

    async def request_followup(self, run_id: str, request: FollowupRequest) -> None:
        """"Not what I needed": plan only the gaps, then pause for the person's answer before any search.

        The input gate has already screened the request. The round gets its own allowance on top of what the run has
        spent (`FollowupPolicy`), reserved against the aggregate ceilings now and re-checked on approval."""
        async with self._start_lock:
            run = await self.expire_if_overdue(await self._require(run_id))
            if run.mode != "multi" or run.status not in FOLLOWUP_FROM or not run.report_markdown \
                    or run_id in self._active:
                raise RunConflictError(f"a follow-up needs a finished multi-agent report; this run is {run.status}")
            used = await self._repo.count_events(run_id, "followup_approved")
            if used >= self._followup.max_rounds:
                raise RunConflictError(f"this run already had {used} follow-up rounds, the most a run allows")
            cap = self._followup.max_cost_usd
            await self._ensure_within_spend_ceilings(cap)
            await self._ensure_within_user_ceiling(run.owner, run.user_id, cap)
            if self._credits is not None:
                cap = await self._credits.followup_allowance(run, cap)
            self._ensure_capacity()
            limits = RunLimits(**run.limits)
            round_limits = RunLimits(
                max_steps=run.steps + self._followup.max_steps,
                max_tokens=run.tokens_in + run.tokens_out + self._followup.max_tokens,
                max_cost_usd=round(run.cost_usd + cap, 6), max_revisions=limits.max_revisions)
            if not await self._repo.update_if_status(run_id, run.status, status="running", error=None,
                                                     limits=asdict(round_limits)):
                raise RunConflictError("the run changed while the follow-up was being requested")
            # Counts only, never the person's text (that lives in the graph state and the saved version).
            await self._bus.publish(run_id, TraceEvent(type="followup_requested", agent="system", payload={
                "round": used + 1, "from_status": run.status, "from_error": run.error, "cap_usd": cap,
                "questions": len(request.missing_questions), "sections": len(request.missing_sections),
                "angle": request.angle is not None, "note": request.note is not None}))
            self._spawn(run_id, {
                "followup_request": request.model_dump(), "followup_round": used + 1, "followup_drafted": False,
                "followup_plan": None, "followup_decision": None, "max_revisions": 1, "outcome": ""})

    async def answer_followup(self, run_id: str, decision: FollowupDecision) -> None:
        """Approve the gap plan as shown, or reject it (the report stays as it was and no round is used)."""
        async with self._start_lock:
            run = await self.expire_if_overdue(await self._require(run_id))
            if run.status != AWAITING or run_id in self._active or not await self.awaiting_followup(run):
                raise RunConflictError(f"run is {run.status}, not awaiting an answer to a follow-up plan")
            fields: dict[str, Any] = {}
            if decision.action == "approve":
                remaining = max(0.0, float(run.limits.get("max_cost_usd", 0.0)) - run.cost_usd)
                await self._ensure_within_spend_ceilings(remaining)
                await self._ensure_within_user_ceiling(run.owner, run.user_id, remaining)
                fields = await self._credit_limits(run, remaining)
            self._ensure_capacity()
            if not await self._repo.update_if_status(run_id, AWAITING, status="running", error=None, **fields):
                raise RunConflictError("run is no longer awaiting approval")
            self._spawn(run_id, Command(resume=decision.model_dump()))

    async def awaiting_followup(self, run: RunRecord) -> bool:
        """True if the run is paused on a gap plan rather than on its research plan."""
        if run.status != AWAITING:
            return False
        paused = await self._repo.last_event(run.id, AWAITING)
        return paused is not None and paused.payload.get("kind") == "followup"

    async def followup_state(self, run: RunRecord) -> FollowupState | None:
        if run.mode != "multi":
            return None
        used = await self._repo.count_events(run.id, "followup_approved")
        pending, since, expires = None, None, None
        if await self.awaiting_followup(run):
            paused = await self._repo.last_event(run.id, AWAITING)
            assert paused is not None
            pending, since = paused.payload.get("followup_plan"), _aware(paused.created_at)
            expires = since + self._plan_approval_ttl
        can_request = (run.status in FOLLOWUP_FROM and bool(run.report_markdown) and used < self._followup.max_rounds
                       and run.id not in self._active)
        return FollowupState(used, self._followup.max_rounds, can_request, self._followup.max_cost_usd, pending,
                             since, expires)

    async def _followup_from(self, run_id: str) -> tuple[str, dict[str, Any]]:
        """The status (and error, say why a budget stop) the run had before its latest follow-up request: where it
        returns if the round does not run."""
        requested = await self._repo.last_event(run_id, "followup_requested")
        payload = requested.payload if requested is not None else {}
        status = str(payload.get("from_status", "completed"))
        return (status if status in FOLLOWUP_FROM else "completed"), {"error": payload.get("from_error")}

    async def _end_followup(self, run_id: str, expected: str, event: str) -> None:
        """A gap plan that will not run (cancelled or expired): the run goes back to its report as it was. The graph
        stays paused at the gap plan; the next request starts again from START, which LangGraph allows (T-77)."""
        status, fields = await self._followup_from(run_id)
        if await self._repo.update_if_status(run_id, expected, status=status, **fields):
            await self._bus.publish(run_id, TraceEvent(type=event, agent="system", payload={"status": status}))
            self._bus.forget(run_id)

    async def _expire_followup_if_overdue(self, run: RunRecord) -> RunRecord:
        state = await self.followup_state(run)
        if state is not None and state.expires_at is not None and self.clock() >= state.expires_at:
            await self._end_followup(run.id, AWAITING, "followup_expired")
        return await self._require(run.id)

    async def shutdown(self) -> None:
        """Cancel in-flight runs; they persist as 'interrupted' and can be resumed later."""
        tasks = [h.task for h in self._active.values() if h.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # --- execution ---------------------------------------------------------------------

    async def _credit_limits(self, run: RunRecord, remaining_usd: float) -> dict[str, Any]:
        return await self._credits.limits_to_go_on(run, remaining_usd) if self._credits is not None else {}

    def _ensure_capacity(self) -> None:
        if len(self._active) >= self._max_concurrent:
            raise CapacityError(f"max {self._max_concurrent} concurrent runs; try again shortly")

    async def _ensure_within_spend_ceilings(self, run_cap_usd: float) -> None:
        status = await self.spend_status()
        blocked = status.blocking_window(run_cap_usd)
        if blocked is not None:
            raise SpendCeilingError(
                f"{blocked.label} spend ceiling reached: ${blocked.committed_usd:.2f} already spent or reserved, "
                f"and this run could cost up to ${run_cap_usd:.2f}, which would exceed the "
                f"${blocked.ceiling_usd:.2f} ceiling. Lower the run's cost cap, wait for the window to roll over, "
                "or raise MAX_DAILY_COST_USD / MAX_MONTHLY_COST_USD."
            )

    async def _ensure_within_user_ceiling(self, owner: str, user_id: str | None, run_cap_usd: float) -> None:
        ceiling = self._spend_ceilings.user_daily_usd
        if ceiling is None:
            return
        committed = await self._repo.committed_cost(datetime.now(UTC) - DAILY_WINDOW, owner, user_id)
        window = SpendWindow("24-hour", committed, ceiling)
        if not window.admits(run_cap_usd):
            raise SpendCeilingError(
                f"Your personal 24-hour spend limit is reached: ${window.committed_usd:.2f} already spent or reserved, "
                f"and this run could cost up to ${run_cap_usd:.2f}, which would exceed your ${ceiling:.2f} limit. "
                "Lower the run's cost cap or try again later.",
                personal=True,
            )

    async def _require(self, run_id: str) -> RunRecord:
        run = await self._repo.get(run_id)
        if run is None:
            raise RunNotFoundError(run_id)
        return run

    def _spawn(self, run_id: str, payload: Any) -> None:
        handle = _RunHandle()
        self._active[run_id] = handle
        handle.task = asyncio.create_task(self._execute(run_id, payload, handle), name=f"run-{run_id}")

    async def _execute(self, run_id: str, payload: Any, handle: _RunHandle) -> None:
        run = await self._require(run_id)
        limits = RunLimits(**run.limits)
        # Resumed runs continue the same budget: already-spent cost counts against the cap.
        budget = BudgetGuard(limits, Usage(run.steps, run.tokens_in, run.tokens_out, run.cost_usd))
        ctx = RunContext(
            run_id, budget, BusEmitter(self._bus, run_id), handle.cancel_event, llm_provider=run.llm_provider,
            domains=DomainPolicy(tuple(run.allow_domains), tuple(run.block_domains), self._blocked_domains),
        )
        deps = self._deps_factory(ctx, replace(self._agent_config, require_plan_approval=run.require_plan_approval))
        await self._repo.update(run_id, status="running", error=None)
        in_followup = run.mode == "multi" and bool(run.report_markdown)  # only a finished report has one before the end
        resumed = payload is None or isinstance(payload, Command)
        started = {"mode": run.mode, "resumed": resumed, "llm_provider": run.llm_provider or "auto"}
        await ctx.emit(TraceEvent(type="run_started", agent="system", payload=started))
        status, shutdown = "failed", False
        fields: dict[str, Any] = {}
        try:
            with self._tracer.run_scope(run_id, run.mode, user_id=run.user_id, intent=run.intent), \
                    self._tracer.observe("research_run", as_type="chain", input={"topic": run.topic}):
                if run.mode == "single":
                    with step_scope(StepScope("single_agent")):  # no graph nodes: one scope for the whole run
                        status, fields = await self._run_single(deps, run.topic, run.intent, run.audience,
                                                                run.writer_note)
                else:
                    status, fields = await self._run_graph(deps, run_id, payload, limits, in_followup)
        except BudgetExceededError as exc:
            partial = await self._partial_report(run_id, run.mode)
            await ctx.emit(TraceEvent(type="budget_stopped", agent="system",
                                      payload={"limit": exc.limit, "detail": str(exc)}))  # the raw text, for the trace
            message = describe_stop(exc, ctx.budget.spent, bool(partial.get("report_markdown")))
            status, fields = "budget_exceeded", {"error": message, **partial}
        except RunCancelledError:
            status = "cancelled"
        except asyncio.CancelledError:
            status = "cancelled" if handle.cancel_event.is_set() else "interrupted"
            shutdown = not handle.cancel_event.is_set()
        except AllProvidersFailedError as exc:
            status, fields = "failed", {"error": str(exc)[:2_000]}
        except Exception as exc:
            logger.exception("Run %s crashed", run_id)
            status, fields = "failed", {"error": f"internal error: {exc!r}"[:2_000]}
        finally:
            if in_followup and status == "cancelled":
                status, fields = await self._followup_from(run_id)  # a cancelled round keeps the report it was about
            await self._finish(run_id, run.mode, ctx, status, fields)
        if shutdown:
            raise asyncio.CancelledError

    async def _finish(self, run_id: str, mode: str, ctx: RunContext, status: str, fields: dict[str, Any]) -> None:
        spent = ctx.budget.spent
        terminal = status in TERMINAL
        if terminal and fields.get("report_markdown") and fields.get("result"):
            fields = await self._save_version(run_id, mode, fields, spent.cost_usd)
        await self._repo.update(
            run_id, status=status, steps=spent.steps, tokens_in=spent.tokens_in, tokens_out=spent.tokens_out,
            cost_usd=round(spent.cost_usd, 6), finished_at=datetime.now(UTC) if terminal else None, **fields,
        )
        if self._credits is not None:
            await self._credits.settle(run_id, status)  # every pause and end: debit what was spent since the last one
        await ctx.emit(TraceEvent(type="run_finished" if terminal else "run_paused", agent="system", payload={
            "status": status, "cost_usd": round(spent.cost_usd, 6), "tokens": spent.tokens,
            "steps": spent.steps, "error": fields.get("error")}))
        self._active.pop(run_id, None)
        if terminal:
            self._bus.forget(run_id)
        await asyncio.to_thread(self._tracer.flush)

    def _graph_config(self, run_id: str, limits: RunLimits | None = None) -> RunnableConfig:
        config: RunnableConfig = {"configurable": {"thread_id": run_id}}
        if limits is not None:
            config["recursion_limit"] = limits.max_steps + 10  # backstop behind our step budget
        return config

    async def _run_graph(
        self, deps: AgentDeps, run_id: str, payload: Any, limits: RunLimits, in_followup: bool = False
    ) -> tuple[str, dict[str, Any]]:
        state = await self._graph.ainvoke(payload, self._graph_config(run_id, limits), context=deps)
        interrupts = state.get("__interrupt__") or ()
        if interrupts and interrupts[0].value.get("kind") == "followup":
            value = interrupts[0].value
            await deps.ctx.emit(TraceEvent(type=AWAITING, agent="system", payload={
                "kind": "followup", "followup_plan": value["followup_plan"], "round": value["round"]}))
            return AWAITING, {}
        if in_followup and (state.get("followup_decision") or {}).get("action") == "reject":
            return await self._followup_from(run_id)  # the report stays as it was
        if interrupts:
            await deps.ctx.emit(TraceEvent(type=AWAITING, agent="system", payload={
                "plan": state["plan"], "round": state.get("plan_rounds", 0)}))
            return AWAITING, {"plan": state["plan"]}
        if state.get("outcome") == "rejected":
            return "cancelled", {"plan": state.get("plan"), "error": "plan rejected by user"}
        return state["outcome"], {"plan": state.get("plan"), **self._report_fields(state)}

    async def _run_single(
        self, deps: AgentDeps, topic: str, intent: str, audience: str | None, note: str | None = None
    ) -> tuple[str, dict[str, Any]]:
        draft, sources, verdicts = await run_single_agent(deps, topic, writer_brief(intent, audience, note) or None)
        rendered = render_report(draft, verdicts, sources, deps.ctx.today, intent=intent)
        state = {"draft": draft.model_dump(), "verdicts": [v.model_dump() for v in verdicts.values()],
                 "sources": {sid: s.model_dump() for sid, s in sources.items()},
                 "citations": rendered.citation_numbers, "report_markdown": rendered.markdown, "revisions": 0}
        return ("completed" if rendered.all_supported else "completed_with_warnings"), self._report_fields(state)

    async def _partial_report(self, run_id: str, mode: str) -> dict[str, Any]:
        """BR-04: keep the best available draft when a limit stops the run."""
        if mode != "multi":
            return {}
        snapshot = await self._graph.aget_state(self._graph_config(run_id))
        values = dict(snapshot.values or {})
        if not values.get("draft"):
            return {"plan": values.get("plan")}
        sources = {sid: Source.model_validate(s) for sid, s in values.get("sources", {}).items()}
        verdicts = {v["claim_id"]: ClaimVerdict.model_validate(v) for v in values.get("verdicts", [])}
        # The report check's code part still applies to a kept draft; the AI call is not made for it.
        assessment = code_check(values, self._agent_config.source_quality, self.clock().date()).model_copy(
            update={"judge": JudgeInfo(skipped_reason="the run stopped before the AI relevance check")})
        rendered = render_report(DraftReport.model_validate(values["draft"]), verdicts, sources, self.clock().date(),
                                 assessment=assessment, intent=values.get("intent"))
        values.update(report_markdown=rendered.markdown, citations=rendered.citation_numbers,
                      assessment=assessment.model_dump())
        return {"plan": values.get("plan"), **self._report_fields(values)}

    async def _save_version(self, run_id: str, mode: str, fields: dict[str, Any], cost_usd: float) -> dict[str, Any]:
        """Keep every report (ADR-009). The run row still holds the previous report here. A round that ends with the
        draft it started from (a cap hit before the writer, say) saves no version and keeps the latest one's fields.
        A follow-up version marks the claims that are new since the previous version."""
        versions = list(await self._repo.versions(run_id))
        run = await self._require(run_id)
        draft = fields["result"].get("draft")
        if versions and versions[-1].result.get("draft") == draft:
            return {**fields, "report_markdown": versions[-1].report_markdown, "result": versions[-1].result}
        if not versions and run.report_markdown and run.result:  # a report from before versions were kept
            versions.append(await self._repo.add_version(ReportVersionRecord(
                run_id=run_id, version=1, trigger="initial", request=None, report_markdown=run.report_markdown,
                result={**run.result, "version": 1, "new_claims": []}, cost_usd=run.cost_usd)))
        number = len(versions) + 1
        request: dict[str, Any] | None = None
        new_claims: list[str] = []
        if versions:
            if mode == "multi":
                request = (await self._graph.aget_state(self._graph_config(run_id))).values.get("followup_request")
            before = {c.text for c in _claims(versions[-1].result.get("draft"))}
            new_claims = [c.id for c in _claims(draft) if c.text not in before]
        result = {**fields["result"], "version": number, "new_claims": new_claims}
        await self._repo.add_version(ReportVersionRecord(
            run_id=run_id, version=number, trigger="followup" if versions else "initial", request=request,
            report_markdown=fields["report_markdown"], result=result, cost_usd=round(cost_usd, 6)))
        return {**fields, "result": result}

    @staticmethod
    def _report_fields(state: dict[str, Any]) -> dict[str, Any]:
        citations: dict[str, int] = state.get("citations", {})
        sources = [
            {"id": sid, "url": s["url"], "title": s["title"], "citation": citations.get(sid),
             "injection_flags": s.get("injection_flags", [])}
            for sid, s in state.get("sources", {}).items()
        ]
        sources.sort(key=lambda s: (s["citation"] is None, s["citation"] or 0))
        return {
            "report_markdown": state.get("report_markdown"),
            "result": {"sources": sources, "verdicts": state.get("verdicts", []),
                       "revisions": state.get("revisions", 0), "draft": state.get("draft"),
                       "assessment": state.get("assessment")},
        }


def _claims(draft: dict[str, Any] | None) -> list[Any]:
    return DraftReport.model_validate(draft).all_claims() if draft else []
