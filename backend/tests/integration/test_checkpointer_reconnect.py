"""The Postgres checkpointer survives a database restart (2026-12-17 AdminShutdown outage).

Before the pool, open_checkpointer held one psycopg connection for the life of the API; once the server dropped
it (restart, deploy, compute suspend) every run failed until the API restarted. Here the server drops every
connection mid-life, and the same checkpointer must keep reading and writing.
"""

from __future__ import annotations

import os
import uuid
from typing import Any, TypedDict

import pytest
from langgraph.graph import END, START, StateGraph

from research_team.config import Settings
from research_team.container import open_checkpointer


class State(TypedDict):
    count: int


def build(checkpointer: Any) -> Any:
    graph = StateGraph(State)
    graph.add_node("bump", lambda state: {"count": state["count"] + 1})
    graph.add_edge(START, "bump")
    graph.add_edge("bump", END)
    return graph.compile(checkpointer=checkpointer)


async def drop_all_connections(dsn: str) -> int:
    """What a database restart does to the API's connections: the server ends them (AdminShutdown)."""
    import psycopg

    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as admin:
        cursor = await admin.execute(
            "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid()"
        )
        row = await cursor.fetchone()
        return int(row[0]) if row else 0


@pytest.fixture
def settings() -> Settings:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL not set: runs in CI's postgres job")
    return Settings(database_url=url)


async def test_checkpointer_keeps_working_after_the_server_drops_its_connections(settings: Settings) -> None:
    async with open_checkpointer(settings) as saver:
        graph = build(saver)
        before = {"configurable": {"thread_id": str(uuid.uuid4())}}
        assert (await graph.ainvoke({"count": 0}, before))["count"] == 1

        assert await drop_all_connections(settings.checkpoint_dsn) >= 1

        # Reads an existing thread and writes a new one, on the same checkpointer, with no API restart.
        assert (await graph.aget_state(before)).values == {"count": 1}
        after = {"configurable": {"thread_id": str(uuid.uuid4())}}
        assert (await graph.ainvoke({"count": 41}, after))["count"] == 42
