"""Run lifecycle: start, execute (graph or single-agent), approve, cancel, resume (FR-08/09/11)."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from research_team.agents.deps import AgentConfig, AgentDeps, Source
from research_team.agents.report import render_report
from research_team.agents.schemas import ClaimVerdict, DraftReport
from research_team.agents.single_agent import run_single_agent
from research_team.core.budget import BudgetGuard, RunLimits, Usage
from research_team.core.context import RunContext, TraceEvent
from research_team.core.domains import DomainPolicy
from research_team.core.errors import BudgetExceededError, ResearchTeamError, RunCancelledError
from research_team.core.spend import DAILY_WINDOW, MONTHLY_WINDOW, SpendCeilings, SpendStatus, SpendWindow
from research_team.events import BusEmitter, RunEventBus
from research_team.llm.base import AllProvidersFailedError
from research_team.observability.tracing import Tracer
from research_team.persistence.models import RunRecord
from research_team.persistence.repository import RunRepository

logger = logging.getLogger(__name__)
TERMINAL = {"completed", "completed_with_warnings", "failed", "cancelled", "budget_exceeded"}
RESUMABLE = {"interrupted", "failed"}
DepsFactory = Callable[[RunContext, AgentConfig], AgentDeps]


class RunNotFoundError(ResearchTeamError):
    pass


class RunConflictError(ResearchTeamError):
    """Requested transition is invalid for the run's current status."""


class CapacityError(ResearchTeamError):
    """Too many concurrent runs (explicit backpressure instead of unbounded queueing)."""


class SpendCeilingError(ResearchTeamError):
    """Starting this run could push aggregate spend over a daily or monthly ceiling (T-19)."""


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

    @property
    def active_runs(self) -> int:
        return len(self._active)

    # --- commands ----------------------------------------------------------------------

    async def start(self, request: RunRequest) -> RunRecord:
        async with self._start_lock:
            self._ensure_capacity()
            await self._ensure_within_spend_ceilings(request.limits.max_cost_usd)
            await self._ensure_within_user_ceiling(request.owner, request.user_id, request.limits.max_cost_usd)
            if request.user_id is not None:
                await self._repo.touch_user(request.user_id, request.login)
            run = RunRecord(
                id=str(uuid.uuid4()), topic=request.topic, mode=request.mode, status="pending",
                llm_provider=request.llm_provider,
                allow_domains=list(request.allow_domains), block_domains=list(request.block_domains),
                owner=request.owner, user_id=request.user_id, require_plan_approval=request.require_plan_approval,
                limits=asdict(request.limits), steps=0, tokens_in=0, tokens_out=0, cost_usd=0.0,
            )
            await self._repo.create(run)
            self._spawn(run.id, {"topic": request.topic, "max_revisions": request.limits.max_revisions})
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

    async def approve_plan(self, run_id: str, approved: bool, plan: dict[str, Any] | None) -> None:
        run = await self._require(run_id)
        if run.status != "awaiting_approval" or run_id in self._active:
            raise RunConflictError(f"run is {run.status}, not awaiting approval")
        self._ensure_capacity()
        self._spawn(run_id, Command(resume={"approved": approved, "plan": plan}))

    async def resume(self, run_id: str) -> None:
        run = await self._require(run_id)
        if run.mode != "multi" or run.status not in RESUMABLE or run_id in self._active:
            raise RunConflictError(f"run ({run.mode}, {run.status}) cannot be resumed")
        self._ensure_capacity()
        self._spawn(run_id, None)  # None = continue from the last LangGraph checkpoint

    async def cancel(self, run_id: str) -> None:
        run = await self._require(run_id)
        handle = self._active.get(run_id)
        if handle is not None:
            handle.cancel_event.set()
            if handle.task is not None:
                handle.task.cancel()
            return
        if run.status in TERMINAL:
            raise RunConflictError(f"run is already {run.status}")
        await self._repo.update(run_id, status="cancelled", finished_at=datetime.now(UTC))

    async def shutdown(self) -> None:
        """Cancel in-flight runs; they persist as 'interrupted' and can be resumed later."""
        tasks = [h.task for h in self._active.values() if h.task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # --- execution ---------------------------------------------------------------------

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
                "Lower the run's cost cap or try again later."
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
        resumed = payload is None or isinstance(payload, Command)
        started = {"mode": run.mode, "resumed": resumed, "llm_provider": run.llm_provider or "auto"}
        await ctx.emit(TraceEvent(type="run_started", agent="system", payload=started))
        status, shutdown = "failed", False
        fields: dict[str, Any] = {}
        try:
            with self._tracer.run_scope(run_id, run.mode), \
                    self._tracer.observe("research_run", as_type="chain", input={"topic": run.topic}):
                if run.mode == "single":
                    status, fields = await self._run_single(deps, run.topic)
                else:
                    status, fields = await self._run_graph(deps, run_id, payload, limits)
        except BudgetExceededError as exc:
            status, fields = "budget_exceeded", {"error": str(exc), **await self._partial_report(run_id, run.mode)}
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
            await self._finish(run_id, ctx, status, fields)
        if shutdown:
            raise asyncio.CancelledError

    async def _finish(self, run_id: str, ctx: RunContext, status: str, fields: dict[str, Any]) -> None:
        spent = ctx.budget.spent
        terminal = status in TERMINAL
        await self._repo.update(
            run_id, status=status, steps=spent.steps, tokens_in=spent.tokens_in, tokens_out=spent.tokens_out,
            cost_usd=round(spent.cost_usd, 6), finished_at=datetime.now(UTC) if terminal else None, **fields,
        )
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
        self, deps: AgentDeps, run_id: str, payload: Any, limits: RunLimits
    ) -> tuple[str, dict[str, Any]]:
        state = await self._graph.ainvoke(payload, self._graph_config(run_id, limits), context=deps)
        if state.get("__interrupt__"):
            await deps.ctx.emit(TraceEvent(type="awaiting_approval", agent="system", payload={"plan": state["plan"]}))
            return "awaiting_approval", {"plan": state["plan"]}
        if state.get("outcome") == "rejected":
            return "cancelled", {"plan": state.get("plan"), "error": "plan rejected by user"}
        return state["outcome"], {"plan": state.get("plan"), **self._report_fields(state)}

    async def _run_single(self, deps: AgentDeps, topic: str) -> tuple[str, dict[str, Any]]:
        draft, sources, verdicts = await run_single_agent(deps, topic)
        rendered = render_report(draft, verdicts, sources)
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
        rendered = render_report(DraftReport.model_validate(values["draft"]), verdicts, sources)
        values.update(report_markdown=rendered.markdown, citations=rendered.citation_numbers)
        return {"plan": values.get("plan"), **self._report_fields(values)}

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
                       "revisions": state.get("revisions", 0), "draft": state.get("draft")},
        }
