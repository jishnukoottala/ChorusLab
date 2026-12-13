"""Follow-up rounds through the real graph (ADR-009, FR-20, T-80): gap plan, approval, gap-only research, revision."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from research_team.agents.schemas import DraftReport, FollowupRequest
from research_team.graph.builder import build_graph
from tests.agent_fakes import make_deps, research_llm
from tests.fakes import make_ctx

TOPIC = "Compare vector databases for a startup"
CFG: Any = {"configurable": {"thread_id": "t1"}, "recursion_limit": 60}
ORIGINAL_QUERIES = ["vector db basics", "vector db tradeoffs"]


def request_input(round_: int = 1, **parts: Any) -> dict[str, Any]:
    """What the run service sends to re-enter a finished thread."""
    return {"followup_request": FollowupRequest(**parts).model_dump(), "followup_round": round_,
            "followup_drafted": False, "followup_plan": None, "followup_decision": None, "max_revisions": 1,
            "outcome": ""}


async def finished(critic_labels: list[str] | None = None) -> tuple[Any, Any, Any, Any, Any, dict[str, Any]]:
    ctx, emitter = make_ctx()
    deps, provider, search = make_deps(ctx, research_llm(critic_labels))
    graph = build_graph(InMemorySaver())
    state = await graph.ainvoke({"topic": TOPIC, "max_revisions": 2}, CFG, context=deps)
    assert state["outcome"] == "completed"
    return graph, deps, provider, search, emitter, state


def claims(state: dict[str, Any]) -> list[str]:
    return [c.text for c in DraftReport.model_validate(state["draft"]).all_claims()]


async def test_a_follow_up_plans_only_the_gaps_and_waits_for_approval_before_any_search() -> None:
    graph, deps, provider, search, emitter, first = await finished()
    paused = await graph.ainvoke(request_input(missing_questions=["What does it cost?"]), CFG, context=deps)
    assert paused["__interrupt__"][0].value["kind"] == "followup"
    gap = paused["followup_plan"]
    assert [sq["id"] for sq in gap["sub_questions"]] == ["g1"]
    assert sorted(search.queries) == ORIGINAL_QUERIES  # BR-06: no research spend on a plan the person has not seen
    assert paused["plan"] == first["plan"] and "planner.plan" in [r.purpose for r in provider.calls]
    assert [r.purpose for r in provider.calls].count("planner.plan") == 1  # the original plan is not redone
    planner = next(r for r in provider.calls if r.purpose == "planner.followup")
    assert "<followup_request>Missing question: What does it cost?</followup_request>" in planner.messages[-1].content
    assert emitter.of_type("followup_planned")[0].payload["round"] == 1


async def test_approval_researches_only_the_gaps_and_the_writer_keeps_every_earlier_claim() -> None:
    graph, deps, provider, search, emitter, first = await finished()
    await graph.ainvoke(request_input(missing_questions=["What does it cost?"]), CFG, context=deps)
    final = await graph.ainvoke(Command(resume={"action": "approve"}), CFG, context=deps)
    assert sorted(search.queries) == sorted([*ORIGINAL_QUERIES, "gap what does it cost"])  # gap questions only
    assert claims(final)[: len(claims(first))] == claims(first)  # earlier supported claims kept
    assert len(claims(final)) > len(claims(first))
    writer = next(r for r in provider.calls if r.purpose == "writer.followup")
    new_evidence = writer.messages[-1].content.split("New evidence:\n", 1)[1]
    assert "gap-what-does-it-cost" in new_evidence and "vector-db-basics" not in new_evidence  # new evidence only
    assert final["outcome"] == "completed" and final["revisions"] == 0
    assert {n["sub_question_id"] for n in final["notes"]} >= {"q1", "q2", "g1"}
    assert emitter.of_type("followup_approved")[0].payload["round"] == 1


async def test_a_rejected_gap_plan_changes_nothing() -> None:
    graph, deps, _, search, emitter, first = await finished()
    await graph.ainvoke(request_input(missing_questions=["What does it cost?"]), CFG, context=deps)
    final = await graph.ainvoke(Command(resume={"action": "reject"}), CFG, context=deps)
    assert final["draft"] == first["draft"] and final["report_markdown"] == first["report_markdown"]
    assert sorted(search.queries) == ORIGINAL_QUERIES
    assert emitter.of_type("followup_rejected") and not emitter.of_type("followup_approved")


async def test_a_request_that_needs_no_new_evidence_goes_straight_to_the_writer() -> None:
    graph, deps, provider, search, _, _ = await finished()
    paused = await graph.ainvoke(request_input(angle="Focus on self-hosting"), CFG, context=deps)
    assert paused["followup_plan"]["sub_questions"] == []
    final = await graph.ainvoke(Command(resume={"action": "approve"}), CFG, context=deps)
    assert sorted(search.queries) == ORIGINAL_QUERIES
    assert "writer.followup" in [r.purpose for r in provider.calls] and final["outcome"] == "completed"


async def test_the_second_round_numbers_its_gap_questions_after_the_first() -> None:
    graph, deps, _, _, _, _ = await finished()
    await graph.ainvoke(request_input(missing_questions=["What does it cost?"]), CFG, context=deps)
    await graph.ainvoke(Command(resume={"action": "approve"}), CFG, context=deps)
    paused = await graph.ainvoke(request_input(2, missing_questions=["Who supports it?"]), CFG, context=deps)
    assert [sq["id"] for sq in paused["followup_plan"]["sub_questions"]] == ["g2"]


async def test_a_round_allows_one_critic_revision_then_publishes_with_warnings() -> None:
    # Supported in the first run (one critic call), then never satisfied during the follow-up.
    graph, deps, provider, _, _, _ = await finished(["supported", "unsupported"])
    before = [r.purpose for r in provider.calls].count("critic.verify")
    await graph.ainvoke(request_input(missing_questions=["What does it cost?"]), CFG, context=deps)
    final = await graph.ainvoke(Command(resume={"action": "approve"}), CFG, context=deps)
    assert [r.purpose for r in provider.calls].count("critic.verify") - before == 2  # the round's draft + 1 revision
    assert final["outcome"] == "completed_with_warnings" and final["revisions"] == 1
