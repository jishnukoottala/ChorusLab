"""T-77 spike (ADR-009): a finished run's LangGraph thread can be invoked again for a follow-up round.

The follow-up loop rests on four facts about LangGraph's checkpointers, proven here on every saver we ship:

1. Invoking a finished thread with a new dict input starts at START with the checkpointed state (draft, notes, sources).
2. A router at START can send that second pass somewhere other than the planner.
3. The reducers keep working across passes: `notes` (add) appends, `sources` (merge) merges, plain keys overwrite.
4. An interrupt inside the second pass pauses and resumes like the plan-review interrupt does.

The graph here is a small stand-in with the real `ResearchState` and the same shape (router, gate, parallel Send
fan-out, writer), so the test proves the mechanism without scripting every agent. The SQLite saver runs everywhere;
the Postgres saver runs when TEST_DATABASE_URL is set (CI's `postgres` job).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Checkpointer, Command, Send, interrupt

from research_team.graph.state import ResearchState, ResearchTask


def route_start(state: ResearchState) -> str:
    return "followup_plan" if state.get("followup_request") else "plan"


async def plan(state: ResearchState) -> dict[str, Any]:
    return {"plan": {"sub_questions": [{"id": "q1"}, {"id": "q2"}]}, "outcome": ""}


async def followup_plan(state: ResearchState) -> dict[str, Any]:
    request = state["followup_request"] or {}
    gaps = [{"id": f"g{i}"} for i, _ in enumerate(request.get("missing_questions", []), start=1)]
    return {"followup_plan": {"sub_questions": gaps}, "outcome": ""}


async def approve_followup(state: ResearchState) -> dict[str, Any]:
    decision = interrupt({"followup_plan": state["followup_plan"]})
    return {"followup_decision": decision}


def fan_out(state: ResearchState) -> list[Send]:
    return [Send("research", ResearchTask(topic=state["topic"], sub_question=sq))
            for sq in state["plan"]["sub_questions"]]


def fan_out_gaps(state: ResearchState) -> str | list[Send]:
    if (state.get("followup_decision") or {}).get("action") != "approve":
        return END
    return [Send("research", ResearchTask(topic=state["topic"], sub_question=sq))
            for sq in state["followup_plan"]["sub_questions"]]


async def research(task: ResearchTask) -> dict[str, Any]:
    qid = task["sub_question"]["id"]
    return {"notes": [{"sub_question_id": qid}], "sources": {f"s-{qid}": {"url": f"https://example.com/{qid}"}}}


async def write(state: ResearchState) -> dict[str, Any]:
    previous = state.get("draft") or {"claims": [], "version": 0}
    claims = [*previous["claims"], *(n["sub_question_id"] for n in state["notes"]
                                     if n["sub_question_id"] not in previous["claims"])]
    return {"draft": {"claims": claims, "version": previous["version"] + 1}, "outcome": "completed",
            "followup_request": None}


def build(checkpointer: Checkpointer) -> Any:
    graph = StateGraph(ResearchState)
    graph.add_node("plan", plan)
    graph.add_node("followup_plan", followup_plan)
    graph.add_node("approve_followup", approve_followup)
    graph.add_node("research", research)
    graph.add_node("write", write)
    graph.add_conditional_edges(START, route_start, ["plan", "followup_plan"])
    graph.add_conditional_edges("plan", fan_out, ["research"])
    graph.add_edge("followup_plan", "approve_followup")
    graph.add_conditional_edges("approve_followup", fan_out_gaps, ["research", END])
    graph.add_edge("research", "write")
    graph.add_edge("write", END)
    return graph.compile(checkpointer=checkpointer)


@asynccontextmanager
async def sqlite_saver(tmp_path: Path) -> AsyncIterator[Checkpointer]:
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "checkpoints.db")) as saver:
        yield saver


@asynccontextmanager
async def postgres_saver(_: Path) -> AsyncIterator[Checkpointer]:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set: the Postgres saver runs in CI's postgres job")
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    from research_team.config import Settings

    dsn = Settings(database_url=url).checkpoint_dsn
    async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
        await saver.setup()
        yield saver


@asynccontextmanager
async def memory_saver(_: Path) -> AsyncIterator[Checkpointer]:
    yield InMemorySaver()


SAVERS = {"memory": memory_saver, "sqlite": sqlite_saver, "postgres": postgres_saver}


@pytest.fixture(params=list(SAVERS))
async def graph(request: pytest.FixtureRequest, tmp_path: Path) -> AsyncIterator[Any]:
    async with SAVERS[request.param](tmp_path) as saver:
        yield build(saver)


def cfg(thread: str) -> Any:
    return {"configurable": {"thread_id": thread}}


async def finished_run(graph: Any) -> str:
    thread = str(uuid.uuid4())  # unique: the Postgres database is shared between test runs
    state = await graph.ainvoke({"topic": "t", "max_revisions": 1}, cfg(thread))
    assert state["outcome"] == "completed" and state["draft"] == {"claims": ["q1", "q2"], "version": 1}
    assert not (await graph.aget_state(cfg(thread))).next  # the thread has ended
    return thread


async def test_a_finished_thread_re_enters_through_the_start_router_and_keeps_its_state(graph: Any) -> None:
    thread = await finished_run(graph)
    request = {"missing_questions": ["what about cost?"]}
    paused = await graph.ainvoke({"followup_request": request}, cfg(thread))
    assert "__interrupt__" in paused
    assert paused["followup_plan"] == {"sub_questions": [{"id": "g1"}]}
    assert paused["plan"] == {"sub_questions": [{"id": "q1"}, {"id": "q2"}]}  # the planner did not run again
    assert paused["draft"]["version"] == 1  # the first report is still in state while the gap plan waits

    final = await graph.ainvoke(Command(resume={"action": "approve"}), cfg(thread))
    assert [n["sub_question_id"] for n in final["notes"]] == ["q1", "q2", "g1"]  # add: researched only the gap
    assert set(final["sources"]) == {"s-q1", "s-q2", "s-g1"}  # merge: old sources kept
    assert final["draft"] == {"claims": ["q1", "q2", "g1"], "version": 2}  # the writer saw the previous draft
    assert final["followup_request"] is None and not (await graph.aget_state(cfg(thread))).next


async def test_a_rejected_gap_plan_leaves_the_report_as_it_was(graph: Any) -> None:
    thread = await finished_run(graph)
    await graph.ainvoke({"followup_request": {"missing_questions": ["x"]}}, cfg(thread))
    final = await graph.ainvoke(Command(resume={"action": "reject"}), cfg(thread))
    assert final["draft"] == {"claims": ["q1", "q2"], "version": 1}
    assert [n["sub_question_id"] for n in final["notes"]] == ["q1", "q2"]


async def test_two_follow_up_rounds_accumulate(graph: Any) -> None:
    thread = await finished_run(graph)
    for question in ("a", "b"):
        await graph.ainvoke({"followup_request": {"missing_questions": [question]}}, cfg(thread))
        final = await graph.ainvoke(Command(resume={"action": "approve"}), cfg(thread))
    assert final["draft"]["version"] == 3
    # Gap ids restart at g1 each round in this stand-in, so the second round's note is a second g1 entry.
    assert [n["sub_question_id"] for n in final["notes"]] == ["q1", "q2", "g1", "g1"]
