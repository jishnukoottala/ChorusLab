"""LangGraph orchestration: Planner -> [review <-> re-plan] -> parallel Researchers -> Writer <-> Critic.

Routing is code, decided from schema-validated verdicts and decisions (BR-05). Loops are bounded by
`max_revisions` (NFR-02), `plan_max_rounds` (ADR-008), the run's step budget, and LangGraph's recursion_limit.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Checkpointer, Send, interrupt

from research_team.agents.critic import critique
from research_team.agents.deps import DEFAULT_PLAN_MAX_ROUNDS, AgentDeps, Source
from research_team.agents.planner import create_plan, revise_plan
from research_team.agents.report import render_report
from research_team.agents.researcher import research_sub_question
from research_team.agents.schemas import (
    ClaimVerdict,
    DraftReport,
    PlanDecision,
    ResearchNotes,
    ResearchPlan,
    SubQuestion,
)
from research_team.agents.writer import render_evidence, write_report
from research_team.core.context import TraceEvent
from research_team.core.errors import BudgetExceededError, RunCancelledError
from research_team.graph.state import ResearchState, ResearchTask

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
            await deps.ctx.emit(TraceEvent(type="node_started", agent=agent, payload={"node": fn.__name__}))
            with deps.tracer.observe(agent, as_type="agent", metadata={"node": fn.__name__}):
                update = await fn(state, deps)
            await deps.ctx.emit(TraceEvent(type="node_finished", agent=agent, payload={"node": fn.__name__}))
            return update

        node.__name__ = fn.__name__
        return node

    return decorate


# --- nodes -------------------------------------------------------------------------

@agent_node("planner")
async def plan_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    plan = await create_plan(deps, state["topic"])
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
    revised, changes = await revise_plan(deps, state["topic"], current, decision.edits, decision.feedback)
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


@agent_node("writer")
async def write_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    sources = {sid: Source.model_validate(s) for sid, s in state.get("sources", {}).items()}
    notes = [ResearchNotes.model_validate(n) for n in state.get("notes", [])]
    previous = DraftReport.model_validate(state["draft"]) if state.get("draft") else None
    feedback = [ClaimVerdict.model_validate(v) for v in state.get("verdicts", []) if v["verdict"] != "supported"]
    plan = ResearchPlan.model_validate(state["plan"])
    draft = await write_report(deps, state["topic"], plan.report_outline, render_evidence(notes, sources),
                               previous=previous, feedback=feedback)
    revisions = state.get("revisions", 0) + (1 if previous else 0)
    await deps.ctx.emit(TraceEvent(type="draft_written", agent="writer", payload={
        "revision": revisions, "claims": len(draft.all_claims()), "title": draft.title}))
    return {"draft": draft.model_dump(), "revisions": revisions, "verdicts": []}


@agent_node("critic")
async def critic_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    sources = {sid: Source.model_validate(s) for sid, s in state.get("sources", {}).items()}
    result = await critique(deps, DraftReport.model_validate(state["draft"]), sources)
    return {"verdicts": [v.model_dump() for v in result.verdicts], "followup_queries": result.followup_queries}


@agent_node("system")
async def finalize_node(state: ResearchState, deps: AgentDeps) -> dict[str, Any]:
    sources = {sid: Source.model_validate(s) for sid, s in state.get("sources", {}).items()}
    verdicts = {v["claim_id"]: ClaimVerdict.model_validate(v) for v in state.get("verdicts", [])}
    rendered = render_report(DraftReport.model_validate(state["draft"]), verdicts, sources, deps.ctx.today)
    outcome = "completed" if rendered.all_supported else "completed_with_warnings"
    return {"report_markdown": rendered.markdown, "citations": rendered.citation_numbers, "outcome": outcome}


# --- routing (pure functions of state: unit-testable) --------------------------------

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
        return "finalize"  # BR-03: publish with warnings once the revision budget is spent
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
    graph.add_node("finalize", finalize_node)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "approve_plan")
    graph.add_conditional_edges("approve_plan", route_after_approval, ["research", "replan", "approve_plan", END])
    graph.add_edge("replan", "approve_plan")
    graph.add_edge("research", "write")
    graph.add_edge("write", "critique")
    graph.add_conditional_edges("critique", route_after_critic, ["research", "write", "finalize"])
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)
