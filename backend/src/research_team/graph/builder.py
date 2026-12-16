"""LangGraph orchestration: Planner -> [review <-> re-plan] -> parallel Researchers -> Writer <-> Critic -> Check.

A finished run's thread can be invoked again with a follow-up request (ADR-009): the router at START then sends it to
the gap planner -> review (approve or reject) -> parallel Researchers on the gap questions only -> Writer <-> Critic
-> Check. The report check (`verify`, ADR-009 part B) runs once, after the critic's last verdict, on every round.

Routing is code, decided from schema-validated verdicts and decisions (BR-05). Loops are bounded by
`max_revisions` (NFR-02), `plan_max_rounds` (ADR-008), the run's step budget, and LangGraph's recursion_limit.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import date
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Checkpointer, Send, interrupt

from research_team.agents.assessment import Assessment, JudgeInfo, apply_judgment, build_assessment
from research_team.agents.critic import critique
from research_team.agents.deps import DEFAULT_PLAN_MAX_ROUNDS, AgentDeps, Source
from research_team.agents.followup import plan_followup, write_followup
from research_team.agents.intent import intent_brief, writer_brief
from research_team.agents.planner import create_plan, revise_plan
from research_team.agents.relevance import judge_relevance
from research_team.agents.report import render_report
from research_team.agents.researcher import research_sub_question
from research_team.agents.schemas import (
    ClaimVerdict,
    DraftReport,
    FollowupDecision,
    FollowupRequest,
    GapPlan,
    PlanDecision,
    RelevanceJudgment,
    ResearchNotes,
    ResearchPlan,
    SubQuestion,
)
from research_team.agents.writer import render_evidence, write_report
from research_team.core.context import TraceEvent
from research_team.core.errors import BudgetExceededError, RunCancelledError
from research_team.core.scope import StepScope, step_scope
from research_team.graph.state import ResearchState, ResearchTask
from research_team.source_quality import SourceQuality, default_source_quality

logger = logging.getLogger(__name__)
NodeFn = Callable[[Any, AgentDeps], Awaitable[dict[str, Any]]]


def agent_node(agent: str) -> Callable[[NodeFn], Callable[..., Awaitable[dict[str, Any]]]]:
    """Cross-cutting node behaviour: cancel check, step budget, events, Langfuse span (DRY)."""

    def decorate(fn: NodeFn) -> Callable[..., Awaitable[dict[str, Any]]]:
        # No functools.wraps: LangGraph inspects the signature to inject `runtime`.
        async def node(state: Any, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
            deps = runtime.context
            deps.ctx.check_cancelled()
            deps.ctx.budget.record_step()
            scope = node_scope(fn.__name__, state)
            fields = {"node": fn.__name__, **scope.fields()}
            await deps.ctx.emit(TraceEvent(type="node_started", agent=agent, payload=fields))
            started = time.perf_counter()
            with step_scope(scope), deps.tracer.observe(agent, as_type="agent", metadata=fields):
                update = await fn(state, deps)
            await deps.ctx.emit(TraceEvent(type="node_finished", agent=agent, payload={
                **fields, "duration_ms": round((time.perf_counter() - started) * 1000)}))
            return update

        node.__name__ = fn.__name__
        return node

    return decorate


def node_scope(fn_name: str, state: Any) -> StepScope:
    """The step scope a node runs under (T-126): which stage, plan question, revision and follow-up round it serves.

    A researcher's payload carries its sub-question; whole-report nodes read the revision and follow-up round from the
    graph state. Values that do not apply stay None and are left out of event payloads.
    """
    stage = fn_name.removesuffix("_node")
    data: Mapping[str, Any] = state if isinstance(state, Mapping) else {}
    sub_question = data.get("sub_question")
    question_id = sub_question.get("id") if isinstance(sub_question, Mapping) else None
    revision = data.get("revisions") if stage in {"write", "critique", "verify"} else None
    followup_round = data.get("followup_round") if data.get("followup_request") else None
    return StepScope(stage, question_id, revision, followup_round or None)


# --- nodes -------------------------------------------------------------------------

@agent_node("planner")
async def plan_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    plan = await create_plan(deps, state["topic"], state.get("intent"), state.get("audience"),
                             state.get("writer_note"))
    await deps.ctx.emit(TraceEvent(type="plan_created", agent="planner", payload={"plan": plan.model_dump()}))
    return {"plan": plan.model_dump(), "revisions": 0}


async def approval_node(state: ResearchState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    """Human-in-the-loop gate (FR-09, BR-06, ADR-008). Runs before any research spend.

    Approve never takes a plan from the person: research runs on the plan in state, which is the plan they were shown.
    Edits and notes go back to the planner (`revise` -> `replan_node`), which then pauses here again.
    """
    deps = runtime.context
    if not deps.config.require_plan_approval:
        return {"plan_approved": True, "plan_decision": None}
    # interrupt() pauses the graph; the run service resumes it with Command(resume=decision).
    raw = interrupt({"plan": state["plan"], "round": state.get("plan_rounds", 0)})
    decision = PlanDecision.model_validate(raw)
    if decision.action == "reject":
        return {"plan_approved": False, "outcome": "rejected", "plan_decision": decision.model_dump()}
    if decision.action == "revise":
        return {"plan_approved": False, "plan_decision": decision.model_dump()}
    await deps.ctx.emit(TraceEvent(type="plan_approved", agent="system", payload={
        "rounds": state.get("plan_rounds", 0), "plan": state["plan"]}))
    return {"plan_approved": True, "plan_decision": decision.model_dump()}


@agent_node("planner")
async def replan_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    """One planner round with the person's edits and note (already screened by the input gate at the API)."""
    decision = PlanDecision.model_validate(state["plan_decision"])
    current = ResearchPlan.model_validate(state["plan"])
    revised, changes = await revise_plan(deps, state["topic"], current, decision.edits, decision.feedback,
                                         state.get("intent"), state.get("audience"), state.get("writer_note"))
    rounds = state.get("plan_rounds", 0) + 1
    await deps.ctx.emit(TraceEvent(type="plan_revised", agent="planner", payload={
        "round": rounds, "added": changes.added, "reworded": changes.reworded, "updated": changes.updated,
        "dropped": changes.dropped, "outline_changed": changes.outline_changed,
        "edited": decision.edits is not None, "feedback": bool(decision.feedback),  # never the note's text
        "plan": revised.model_dump()}))
    return {"plan": revised.model_dump(), "plan_rounds": rounds, "plan_decision": None}


@agent_node("researcher")
async def research_node(task: ResearchTask, deps: AgentDeps) -> dict[str, Any]:
    sub_question = SubQuestion.model_validate(task["sub_question"])
    try:
        notes, sources = await research_sub_question(deps, task["topic"], sub_question)
    except (BudgetExceededError, RunCancelledError):
        raise
    except Exception as exc:  # failure isolation: one sub-question must not sink the run
        logger.exception("Researcher failed for %s", sub_question.id)
        await deps.ctx.emit(TraceEvent(type="agent_error", agent="researcher",
                                       payload={"sub_question": sub_question.id, "error": str(exc)[:500]}))
        notes, sources = ResearchNotes(summary="Research failed.", evidence=[], gaps=[sub_question.question]), []
    await deps.ctx.emit(TraceEvent(type="research_notes", agent="researcher", payload={
        "sub_question": sub_question.id, "sources": len(sources), "evidence": len(notes.evidence),
        "gaps": notes.gaps}))
    return {
        "notes": [{"sub_question_id": sub_question.id, **notes.model_dump()}],
        "sources": {s.id: s.model_dump() for s in sources},
    }


@agent_node("planner")
async def followup_plan_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    """The gap planner (ADR-009): only new questions, numbered after every gap question of earlier rounds."""
    request = FollowupRequest.model_validate(state["followup_request"])
    draft = DraftReport.model_validate(state["draft"])
    first_id = 1 + len({n["sub_question_id"] for n in state.get("notes", []) if n["sub_question_id"].startswith("g")})
    gap = await plan_followup(deps, state["topic"], ResearchPlan.model_validate(state["plan"]),
                              [s.heading for s in draft.sections], request, first_id)
    await deps.ctx.emit(TraceEvent(type="followup_planned", agent="planner", payload={
        "round": state.get("followup_round", 1), "followup_plan": gap.model_dump()}))
    return {"followup_plan": gap.model_dump(), "followup_decision": None}


async def approve_followup_node(state: ResearchState, runtime: Runtime[AgentDeps]) -> dict[str, Any]:
    """The person sees the gap plan and its estimate before any search (ADR-009, BR-06). Approve or reject only."""
    deps = runtime.context
    round_ = state.get("followup_round", 1)
    raw = interrupt({"kind": "followup", "followup_plan": state["followup_plan"], "round": round_})
    decision = FollowupDecision.model_validate(raw)
    await deps.ctx.emit(TraceEvent(
        type="followup_approved" if decision.action == "approve" else "followup_rejected", agent="system", payload={
        "round": round_, "followup_plan": state["followup_plan"]}))
    update: dict[str, Any] = {"followup_decision": decision.model_dump()}
    if decision.action == "approve":
        update["gap_questions"] = GapPlan.model_validate(state["followup_plan"]).model_dump()["sub_questions"]
    return update


@agent_node("writer")
async def write_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    sources = {sid: Source.model_validate(s) for sid, s in state.get("sources", {}).items()}
    if state.get("followup_request") and not state.get("followup_drafted"):
        return await _write_for_followup(state, deps, sources)
    notes = [ResearchNotes.model_validate(n) for n in state.get("notes", [])]
    previous = DraftReport.model_validate(state["draft"]) if state.get("draft") else None
    feedback = [ClaimVerdict.model_validate(v) for v in state.get("verdicts", []) if v["verdict"] != "supported"]
    plan = ResearchPlan.model_validate(state["plan"])
    draft = await write_report(deps, state["topic"], plan.report_outline, render_evidence(notes, sources),
                               previous=previous, feedback=feedback, questions=all_questions(state),
                               brief=_writer_brief(state))
    revisions = state.get("revisions", 0) + (1 if previous else 0)
    await deps.ctx.emit(TraceEvent(type="draft_written", agent="writer", payload={
        "revision": revisions, "claims": len(draft.all_claims()), "title": draft.title}))
    return {"draft": draft.model_dump(), "revisions": revisions, "verdicts": [], "assessment": None}


async def _write_for_followup(state: ResearchState, deps: AgentDeps, sources: dict[str, Source]) -> dict[str, Any]:
    """The first write of a follow-up round revises the finished draft with this round's evidence only. It is not a
    critic revision: the round's critic loop starts from zero."""
    gap = GapPlan.model_validate(state["followup_plan"])
    gap_ids = {sq.id for sq in gap.sub_questions}
    notes = [ResearchNotes.model_validate(n) for n in state.get("notes", []) if n["sub_question_id"] in gap_ids]
    draft = await write_followup(deps, state["topic"], DraftReport.model_validate(state["draft"]),
                                 render_evidence(notes, sources), gap,
                                 FollowupRequest.model_validate(state["followup_request"]), _writer_brief(state))
    await deps.ctx.emit(TraceEvent(type="draft_written", agent="writer", payload={
        "revision": 0, "followup_round": state.get("followup_round", 1), "claims": len(draft.all_claims()),
        "title": draft.title}))
    return {"draft": draft.model_dump(), "revisions": 0, "verdicts": [], "followup_drafted": True, "assessment": None}


@agent_node("critic")
async def critic_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    sources = {sid: Source.model_validate(s) for sid, s in state.get("sources", {}).items()}
    result = await critique(deps, DraftReport.model_validate(state["draft"]), sources)
    return {"verdicts": [v.model_dump() for v in result.verdicts], "followup_queries": result.followup_queries}


def _writer_brief(state: Mapping[str, Any]) -> str:
    return writer_brief(state.get("intent"), state.get("audience"), state.get("writer_note"))


def all_questions(state: Mapping[str, Any]) -> list[SubQuestion]:
    """The plan's questions, then every approved gap question of the follow-up rounds."""
    plan = ResearchPlan.model_validate(state["plan"]) if state.get("plan") else None
    gap = [SubQuestion.model_validate(q) for q in state.get("gap_questions", [])]
    return [*(plan.sub_questions if plan else []), *gap]


def code_check(state: Mapping[str, Any], quality: SourceQuality | None, today: date) -> Assessment:
    """The code part of the report check, from graph state (also used for a partial report the run kept)."""
    sources = {sid: Source.model_validate(s) for sid, s in state.get("sources", {}).items()}
    verdicts = {v["claim_id"]: ClaimVerdict.model_validate(v) for v in state.get("verdicts", [])}
    return build_assessment(all_questions(state), DraftReport.model_validate(state["draft"]), verdicts, sources,
                            state.get("notes", []), quality or default_source_quality(), today)


@agent_node("verifier")
async def verify_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    """The report check (ADR-009 part B): code first, then one cheap model call that can only lower a status.
    A failed or unaffordable call never blocks the report: it is published without relevance labels and says so."""
    assessment = code_check(state, deps.config.source_quality, deps.ctx.today)
    route = [f"{step.provider}:{step.model}" if step.model else step.provider for step in deps.config.verifier_route]
    judge = JudgeInfo(route=route)
    judgment: RelevanceJudgment | None = None
    try:
        verdicts = {v["claim_id"]: ClaimVerdict.model_validate(v) for v in state.get("verdicts", [])}
        judgment = await judge_relevance(deps, state["topic"], all_questions(state),
                                         DraftReport.model_validate(state["draft"]), verdicts,
                                         intent_brief(state.get("intent"), state.get("audience"),
                                                      state.get("writer_note")))
    except RunCancelledError:
        raise
    except BudgetExceededError:
        judge = judge.model_copy(update={"skipped_reason": "not enough budget was left for the AI relevance check"})
    except Exception:  # never blocks: the code check stands on its own
        logger.exception("Relevance check failed")
        judge = judge.model_copy(update={"skipped_reason": "the AI relevance check failed"})
    assessment = apply_judgment(assessment, judgment, judge)
    await deps.ctx.emit(TraceEvent(type="report_checked", agent="verifier", payload={
        "coverage": assessment.coverage.model_dump(),
        "flagged": sum(c.severity in ("unsupported", "weak") for c in assessment.claims),
        "moved_to_appendix": sum(s.moved_to_appendix for s in assessment.sections),
        "judge_ran": assessment.judge.ran, "skipped_reason": assessment.judge.skipped_reason}))
    return {"assessment": assessment.model_dump()}


@agent_node("system")
async def finalize_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    sources = {sid: Source.model_validate(s) for sid, s in state.get("sources", {}).items()}
    verdicts = {v["claim_id"]: ClaimVerdict.model_validate(v) for v in state.get("verdicts", [])}
    assessment = Assessment.model_validate(state["assessment"]) if state.get("assessment") else None
    rendered = render_report(DraftReport.model_validate(state["draft"]), verdicts, sources, deps.ctx.today,
                             assessment=assessment, intent=state.get("intent"))
    outcome = "completed" if rendered.all_supported else "completed_with_warnings"
    return {"report_markdown": rendered.markdown, "citations": rendered.citation_numbers, "outcome": outcome}


# --- routing (pure functions of state: unit-testable) --------------------------------

def route_start(state: ResearchState) -> str:
    """A new run plans; a finished run invoked again with a follow-up request plans only the gaps (ADR-009)."""
    return "followup_plan" if state.get("followup_request") else "plan"


def route_after_followup_approval(state: ResearchState) -> str | list[Send]:
    if (state.get("followup_decision") or {}).get("action") != "approve":
        return END  # rejected: the report stays as it was
    gap = GapPlan.model_validate(state["followup_plan"])
    if not gap.sub_questions:
        return "write"  # the request needs no new evidence (reorganise, reword): the writer revises straight away
    return [Send("research", ResearchTask(topic=state["topic"], sub_question=sq.model_dump()))
            for sq in gap.sub_questions]


def route_after_approval(state: ResearchState) -> str | list[Send]:
    if state.get("outcome") == "rejected":
        return END
    decision = state.get("plan_decision") or {}
    if decision.get("action") == "revise":
        # The service refuses a revise past the cap (409); this is the backstop: ask again, do not re-plan.
        max_rounds = state.get("plan_max_rounds", DEFAULT_PLAN_MAX_ROUNDS)
        return "replan" if state.get("plan_rounds", 0) < max_rounds else "approve_plan"
    plan = ResearchPlan.model_validate(state["plan"])
    return [Send("research", ResearchTask(topic=state["topic"], sub_question=sq.model_dump()))
            for sq in plan.sub_questions]


def route_after_critic(state: ResearchState) -> str | list[Send]:
    failing = [v for v in state.get("verdicts", []) if v["verdict"] != "supported"]
    revisions = state.get("revisions", 0)
    if not failing or revisions >= state["max_revisions"]:
        return "verify"  # BR-03: publish with warnings once the revision budget is spent (after the report check)
    needs_evidence = any(v["verdict"] == "insufficient_evidence" for v in failing)
    queries = state.get("followup_queries", [])
    if needs_evidence and queries:
        followup = SubQuestion(id=f"f{revisions + 1}", question="Follow-up evidence for unverified claims",
                               search_queries=queries[:2], rationale="Requested by the critic")
        return [Send("research", ResearchTask(topic=state["topic"], sub_question=followup.model_dump()))]
    return "write"


def build_graph(checkpointer: Checkpointer) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(ResearchState, context_schema=AgentDeps)
    graph.add_node("plan", plan_node)
    graph.add_node("approve_plan", approval_node)
    graph.add_node("replan", replan_node)
    graph.add_node("research", research_node)
    graph.add_node("write", write_node)
    graph.add_node("critique", critic_node)
    graph.add_node("verify", verify_node)
    graph.add_node("finalize", finalize_node)
    graph.add_node("followup_plan", followup_plan_node)
    graph.add_node("approve_followup", approve_followup_node)
    graph.add_conditional_edges(START, route_start, ["plan", "followup_plan"])
    graph.add_edge("followup_plan", "approve_followup")
    graph.add_conditional_edges("approve_followup", route_after_followup_approval, ["research", "write", END])
    graph.add_edge("plan", "approve_plan")
    graph.add_conditional_edges("approve_plan", route_after_approval, ["research", "replan", "approve_plan", END])
    graph.add_edge("replan", "approve_plan")
    graph.add_edge("research", "write")
    graph.add_edge("write", "critique")
    graph.add_conditional_edges("critique", route_after_critic, ["research", "write", "verify"])
    graph.add_edge("verify", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)
