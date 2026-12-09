from __future__ import annotations

from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import ValidationError

from research_team.agents.schemas import ResearchPlan, SubQuestion
from research_team.agents.single_agent import run_single_agent
from research_team.core.errors import BudgetExceededError
from research_team.graph.builder import build_graph
from research_team.llm.types import LLMRequest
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


async def pause(deps: Any, graph: Any, thread: str = "t1") -> dict[str, Any]:
    return dict(await graph.ainvoke({"topic": TOPIC, "max_revisions": 2, "plan_max_rounds": 3}, config(thread),
                                    context=deps))


async def decide(graph: Any, deps: Any, decision: dict[str, Any], thread: str = "t1") -> dict[str, Any]:
    return dict(await graph.ainvoke(Command(resume=decision), config(thread), context=deps))


async def test_plan_approval_interrupts_then_approve_runs_the_plan_in_state() -> None:
    ctx, emitter = make_ctx()
    deps, _, search = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    first = await pause(deps, graph)
    assert "__interrupt__" in first and search.queries == []  # BR-06: no research spend before approval
    final = await decide(graph, deps, {"action": "approve"})
    assert final["outcome"] == "completed"
    assert sorted(search.queries) == ["vector db basics", "vector db tradeoffs"]
    assert emitter.of_type("plan_approved")[0].payload["rounds"] == 0


async def test_approve_cannot_smuggle_in_a_plan() -> None:
    ctx, _ = make_ctx()
    deps, _, search = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    await pause(deps, graph)
    other = {"sub_questions": [{"id": "q1", "question": "x", "search_queries": ["x"], "rationale": "r"}],
             "report_outline": []}
    with pytest.raises(ValidationError, match="plan"):  # refused, never used (the API refuses it first, with a 422)
        await decide(graph, deps, {"action": "approve", "plan": other})
    assert search.queries == []


async def test_plan_rejection_ends_run_without_research() -> None:
    ctx, _ = make_ctx()
    deps, _, search = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    await pause(deps, graph)
    final = await decide(graph, deps, {"action": "reject"})
    assert final["outcome"] == "rejected" and search.queries == []


async def test_revise_re_plans_with_the_edits_then_pauses_again_and_approve_uses_the_revised_plan() -> None:
    ctx, emitter = make_ctx()
    deps, provider, search = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    first = await pause(deps, graph)
    edits = {"sub_questions": [
        first["plan"]["sub_questions"][0] | {"question": "What exactly is an embedding index?"},  # reworded only
        {"id": "n1", "question": "Which vendors lead the market?", "search_queries": [], "rationale": ""},  # added
    ], "report_outline": ["Overview", "Vendors"]}  # q2 dropped
    second = await decide(graph, deps, {"action": "revise", "edits": edits})
    assert "__interrupt__" in second and search.queries == []  # still paused, still no research
    plan = second["plan"]
    assert [q["question"] for q in plan["sub_questions"]] == [
        "What exactly is an embedding index?", "Which vendors lead the market?"]
    assert plan["sub_questions"][0]["search_queries"] == ["fresh what exactly is an embedding index"]  # not stale
    assert plan["report_outline"] == ["Overview", "Vendors"] and second["plan_rounds"] == 1
    revised = emitter.of_type("plan_revised")[0].payload
    assert revised["round"] == 1 and revised["added"] == ["q2"] and revised["reworded"] == ["q1"]
    assert revised["dropped"] == 1 and revised["edited"] is True and revised["feedback"] is False

    final = await decide(graph, deps, {"action": "approve"})
    assert final["outcome"] == "completed"
    assert sorted(search.queries) == ["fresh what exactly is an embedding index", "fresh which vendors lead the market"]
    assert "planner.revise" in purposes(provider)


async def test_a_note_reaches_the_planner_wrapped_as_user_input() -> None:
    ctx, emitter = make_ctx()
    deps, provider, _ = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    await pause(deps, graph)
    state = await decide(graph, deps, {"action": "revise", "feedback": "focus on Europe"})
    request = next(r for r in provider.calls if r.purpose == "planner.revise")
    assert "<note>focus on Europe</note>" in request.messages[0].content
    assert "<plan_edit>" not in request.messages[0].content
    assert "SECURITY RULES FOR USER INPUT" in request.system and "<note>" in request.system
    assert "focus on Europe" in state["plan"]["sub_questions"][0]["question"]
    payload = emitter.of_type("plan_revised")[0].payload
    assert payload["feedback"] is True and "focus on Europe" not in str({k: v for k, v in payload.items()
                                                                          if k != "plan"})  # never the note text


async def test_a_question_the_person_added_survives_a_planner_that_drops_it() -> None:
    def forgetful(request: LLMRequest) -> str:
        if request.purpose == "planner.revise":  # ignores the person's added question
            return ResearchPlan(sub_questions=[SubQuestion(id="q1", question="What are vector databases?",
                                                           search_queries=["vector db"], rationale="r")],
                                report_outline=["Overview"]).model_dump_json()
        return research_llm()(request)

    ctx, _ = make_ctx()
    deps, _, _ = make_deps(ctx, forgetful, require_approval=True)
    graph = build_graph(InMemorySaver())
    first = await pause(deps, graph)
    added = {"id": "n1", "question": "Which vendors lead the market?", "search_queries": ["vector db vendors"],
             "rationale": ""}
    edits = {"sub_questions": [*first["plan"]["sub_questions"], added], "report_outline": ["Overview"]}
    state = await decide(graph, deps, {"action": "revise", "edits": edits})
    questions = [q["question"] for q in state["plan"]["sub_questions"]]
    assert "Which vendors lead the market?" in questions  # code put it back: the person wins


async def test_the_revision_loop_stops_at_the_round_limit_without_calling_the_planner() -> None:
    ctx, emitter = make_ctx()
    deps, provider, search = make_deps(ctx, research_llm(), require_approval=True)
    graph = build_graph(InMemorySaver())
    await pause(deps, graph)
    for _ in range(3):
        state = await decide(graph, deps, {"action": "revise", "feedback": "narrower"})
    assert state["plan_rounds"] == 3 and purposes(provider).count("planner.revise") == 3
    state = await decide(graph, deps, {"action": "revise", "feedback": "one more"})  # the service would refuse
    assert "__interrupt__" in state and state["plan_rounds"] == 3
    assert purposes(provider).count("planner.revise") == 3 and len(emitter.of_type("plan_revised")) == 3
    final = await decide(graph, deps, {"action": "approve"})
    assert final["outcome"] == "completed" and search.queries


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
