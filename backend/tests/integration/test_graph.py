from __future__ import annotations

from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from research_team.agents.single_agent import run_single_agent
from research_team.core.errors import BudgetExceededError
from research_team.graph.builder import build_graph
from tests.agent_fakes import make_deps, research_llm
from tests.fakes import make_ctx

TOPIC = "Compare vector databases for a startup"


def config(thread: str = "t1") -> dict[str, Any]:
    return {"configurable": {"thread_id": thread}, "recursion_limit": 60}


def purposes(provider: Any) -> list[str]:
    return [r.purpose for r in provider.calls]


async def run(deps: Any, max_revisions: int = 2, thread: str = "t1") -> dict[str, Any]:
    graph = build_graph(InMemorySaver())
    return await graph.ainvoke({"topic": TOPIC, "max_revisions": max_revisions}, config(thread), context=deps)


async def test_happy_path_produces_cited_verified_report() -> None:
    ctx, emitter = make_ctx()
    deps, provider, search = make_deps(ctx, research_llm())
    state = await run(deps)
    assert state["outcome"] == "completed" and state["revisions"] == 0
    report = state["report_markdown"]
    assert "[1]" in report and "## Sources" in report and "(unverified)" not in report
    assert sorted(search.queries) == ["vector db basics", "vector db tradeoffs"]
    assert purposes(provider).count("researcher.extract") == 2  # one per sub-question, in parallel
    assert len(emitter.of_type("research_notes")) == 2
    assert ctx.budget.spent.cost_usd > 0 and ctx.budget.spent.steps >= 5


async def test_critic_rejection_triggers_one_revision() -> None:
    ctx, _ = make_ctx()
    deps, provider, _ = make_deps(ctx, research_llm(["unsupported", "supported"]))
    state = await run(deps)
    assert state["outcome"] == "completed" and state["revisions"] == 1
    revise = next(r for r in provider.calls if r.purpose == "writer.revise")
    assert "Revision feedback" in revise.messages[-1].content


async def test_revision_loop_is_bounded_and_publishes_with_warnings() -> None:
    ctx, _ = make_ctx()
    deps, provider, _ = make_deps(ctx, research_llm(["unsupported"]))  # never satisfied
    state = await run(deps, max_revisions=2)
    assert state["outcome"] == "completed_with_warnings" and state["revisions"] == 2
    assert purposes(provider).count("critic.verify") == 3  # draft + 2 revisions
    assert "(unverified)" in state["report_markdown"]


async def test_insufficient_evidence_triggers_targeted_followup_research() -> None:
    ctx, _ = make_ctx()
    deps, _, search = make_deps(ctx, research_llm(["insufficient_evidence", "supported"]))
    state = await run(deps)
    assert "more evidence" in search.queries
    assert any(n["sub_question_id"] == "f1" for n in state["notes"])
    assert state["outcome"] == "completed"


async def test_fabricated_quotes_are_rejected_without_llm_critic() -> None:
    ctx, _ = make_ctx()
    deps, provider, _ = make_deps(ctx, research_llm(fabricate_quote=True))
    state = await run(deps, max_revisions=1)
    assert "critic.verify" not in purposes(provider)  # deterministic check caught every claim
    assert state["outcome"] == "completed_with_warnings"
    assert all(v["verdict"] == "unsupported" for v in state["verdicts"])


async def test_plan_approval_interrupts_then_resumes() -> None:
    ctx, emitter = make_ctx()
    deps, _, search = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    first = await graph.ainvoke({"topic": TOPIC, "max_revisions": 2}, config(), context=deps)
    assert "__interrupt__" in first and search.queries == []  # no research spend before approval
    edited = first["plan"] | {"sub_questions": first["plan"]["sub_questions"][:1]}
    final = await graph.ainvoke(Command(resume={"approved": True, "plan": edited}), config(), context=deps)
    assert final["outcome"] == "completed" and search.queries == ["vector db basics"]
    assert emitter.of_type("plan_approved")[0].payload["edited"] is True


async def test_plan_rejection_ends_run_without_research() -> None:
    ctx, _ = make_ctx()
    deps, _, search = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    await graph.ainvoke({"topic": TOPIC, "max_revisions": 2}, config(), context=deps)
    final = await graph.ainvoke(Command(resume={"approved": False}), config(), context=deps)
    assert final["outcome"] == "rejected" and search.queries == []


async def test_budget_exhaustion_stops_the_run() -> None:
    ctx, _ = make_ctx(max_cost=0.006)  # enough to plan, not enough to finish
    deps, _, _ = make_deps(ctx, research_llm())
    with pytest.raises(BudgetExceededError):
        await run(deps)
    assert ctx.budget.spent.cost_usd <= 0.006


async def test_step_limit_stops_the_run() -> None:
    ctx, _ = make_ctx(max_steps=2)
    deps, _, _ = make_deps(ctx, research_llm())
    with pytest.raises(BudgetExceededError, match="steps"):
        await run(deps)


async def test_single_agent_baseline() -> None:
    ctx, _ = make_ctx()
    deps, provider, search = make_deps(ctx, research_llm())
    draft, sources, verdicts = await run_single_agent(deps, TOPIC)
    assert search.queries == ["vector databases"] and sources
    assert draft.all_claims() and all(v.verdict == "supported" for v in verdicts.values())
    assert "critic.verify" not in purposes(provider)
