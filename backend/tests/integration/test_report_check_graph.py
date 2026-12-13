"""The report check through the real graph (ADR-009 part B, T-85): after the critic, on every round, never blocking."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from research_team.graph.builder import build_graph
from research_team.llm.types import LLMRequest
from tests.agent_fakes import check_like_a_verifier, make_deps, research_llm
from tests.fakes import make_ctx
from tests.integration.test_followup_graph import CFG, TOPIC, request_input


def with_verifier(respond: Any, answer: Any) -> Any:
    def wrapped(request: LLMRequest) -> str:
        return answer(request) if request.purpose == "verifier.relevance" else respond(request)
    return wrapped


async def test_a_finished_run_carries_the_check_and_the_report_shows_it() -> None:
    ctx, emitter = make_ctx()
    deps, provider, _ = make_deps(ctx, research_llm())
    state = await build_graph(InMemorySaver()).ainvoke({"topic": TOPIC, "max_revisions": 2}, CFG, context=deps)
    purposes = [r.purpose for r in provider.calls]
    assert purposes.count("verifier.relevance") == 1 and purposes.index("verifier.relevance") > purposes.index(
        "critic.verify")  # once, after the critic's last verdict
    check = state["assessment"]
    assert [q["id"] for q in check["questions"]] == ["q1", "q2"]
    assert check["coverage"] == {"answered": 2, "partial": 0, "missing": 0, "total": 2}
    assert check["judge"]["ran"] and check["judge"]["calibrated"] is False
    assert "## Report check" in state["report_markdown"] and "2 of 2 questions answered." in state["report_markdown"]
    verifier = next(r for r in provider.calls if r.purpose == "verifier.relevance")
    assert "untrusted_source" not in verifier.messages[-1].content  # no page text goes to the check
    assert emitter.of_type("report_checked")[0].payload["judge_ran"] is True


async def test_a_failed_relevance_call_never_blocks_the_report() -> None:
    def broken(_: LLMRequest) -> str:
        return "not json"

    ctx, _ = make_ctx()
    deps, _, _ = make_deps(ctx, with_verifier(research_llm(), broken))
    state = await build_graph(InMemorySaver()).ainvoke({"topic": TOPIC, "max_revisions": 2}, CFG, context=deps)
    assert state["outcome"] == "completed"
    assert state["assessment"]["judge"] == {**state["assessment"]["judge"], "ran": False,
                                            "skipped_reason": "the AI relevance check failed"}
    assert state["assessment"]["coverage"]["answered"] == 2  # the code check stands on its own
    assert "code check only" in state["report_markdown"]


async def test_the_model_saying_no_lowers_the_status() -> None:
    ctx, _ = make_ctx()
    deps, _, _ = make_deps(ctx, with_verifier(
        research_llm(), lambda r: check_like_a_verifier(r.messages[-1].content, answers="no")))
    state = await build_graph(InMemorySaver()).ainvoke({"topic": TOPIC, "max_revisions": 2}, CFG, context=deps)
    statuses = {q["id"]: (q["rule_status"], q["status"]) for q in state["assessment"]["questions"]}
    assert statuses == {"q1": ("answered", "missing"), "q2": ("answered", "missing")}


async def test_a_follow_up_round_ends_with_a_new_check_that_includes_the_gap_questions() -> None:
    ctx, _ = make_ctx()
    deps, provider, _ = make_deps(ctx, research_llm())
    graph = build_graph(InMemorySaver())
    first = await graph.ainvoke({"topic": TOPIC, "max_revisions": 2}, CFG, context=deps)
    await graph.ainvoke(request_input(missing_questions=["What does it cost?"]), CFG, context=deps)
    final = await graph.ainvoke(Command(resume={"action": "approve"}), CFG, context=deps)
    assert [q["id"] for q in final["assessment"]["questions"]] == ["q1", "q2", "g1"]
    assert final["assessment"] != first["assessment"]
    assert final["assessment"]["questions"][2]["question"] == "What does it cost?"
    assert [r.purpose for r in provider.calls].count("verifier.relevance") == 2  # one per round
    writer = next(r for r in provider.calls if r.purpose == "writer.draft")
    assert "<questions>q1: " in writer.messages[-1].content  # the writer is asked to tag claims


async def test_a_rejected_gap_plan_keeps_the_previous_check() -> None:
    ctx, _ = make_ctx()
    deps, _, _ = make_deps(ctx, research_llm())
    graph = build_graph(InMemorySaver())
    first = await graph.ainvoke({"topic": TOPIC, "max_revisions": 2}, CFG, context=deps)
    await graph.ainvoke(request_input(missing_questions=["What does it cost?"]), CFG, context=deps)
    final = await graph.ainvoke(Command(resume={"action": "reject"}), CFG, context=deps)
    assert final["assessment"] == first["assessment"] and final.get("gap_questions", []) == []
