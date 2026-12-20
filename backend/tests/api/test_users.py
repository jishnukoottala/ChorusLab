"""Runs belong to the signed-in person (users table, runs.user_id), and nobody else can reach them on any route."""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any

import httpx
from alembic import command
from pydantic import SecretStr

from research_team.api.security import token_fingerprint
from research_team.persistence.migrations import alembic_config
from tests.api.conftest import TOKEN, ApiFactory

# Unattended runs: these tests are not about plan review (ADR-008 makes review the API default).
TOPIC = {"topic": "Compare vector databases for a startup", "require_plan_approval": False}
PROXY_TOKEN = "proxy-test-token-789"
# These people are admins so their runs may skip plan review; ownership does not depend on the role.
PROXY = {"proxy_tokens": [SecretStr(PROXY_TOKEN)], "admin_user_ids": ["gh:1001", "gh:2002"]}
ALICE, BOB = "gh:1001", "gh:2002"


def _signed_in(api: Any, user: str, login: str | None = None) -> httpx.AsyncClient:
    client: httpx.AsyncClient = api.client_for(PROXY_TOKEN)
    client.headers["x-choruslab-user"] = user
    if login is not None:
        client.headers["x-choruslab-login"] = login
    return client


async def _wait(client: httpx.AsyncClient, run_id: str, *statuses: str) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + 10
    while (run := (await client.get(f"/api/runs/{run_id}")).json())["status"] not in statuses:
        assert asyncio.get_running_loop().time() < deadline, f"run stuck in {run['status']}"
        await asyncio.sleep(0.02)
    return run  # type: ignore[no-any-return]


async def _assert_hidden(client: httpx.AsyncClient, run_id: str) -> None:
    """Every run route answers 404 (not 403), so the run's existence is not revealed either."""
    base = f"/api/runs/{run_id}"
    responses = {
        "detail": await client.get(base),
        "events": await client.get(f"{base}/events"),
        "report": await client.get(f"{base}/report.md"),
        "approve": await client.post(f"{base}/approve", json={"approved": True}),
        "cancel": await client.post(f"{base}/cancel"),
        "resume": await client.post(f"{base}/resume"),
    }
    assert {name: r.status_code for name, r in responses.items()} == dict.fromkeys(responses, 404)
    assert (await client.get("/api/runs")).json()["total"] == 0


async def test_a_signed_in_persons_runs_are_hidden_from_everyone_else_on_every_route(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    alice, bob = _signed_in(api, ALICE, "alice"), _signed_in(api, BOB, "bob")
    run_id = (await alice.post("/api/runs", json=TOPIC)).json()["id"]
    await _wait(alice, run_id, "completed")
    assert (await alice.get(f"/api/runs/{run_id}/report.md")).status_code == 200
    assert (await alice.get(f"/api/runs/{run_id}/events")).status_code == 200
    await _assert_hidden(bob, run_id)
    await _assert_hidden(api.client, run_id)  # an ordinary API token sees no signed-in person's runs


async def test_a_signed_in_person_cannot_see_token_runs(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    run_id = (await api.client.post("/api/runs", json=TOPIC)).json()["id"]
    await api.wait_for(run_id, "completed")
    await _assert_hidden(_signed_in(api, ALICE), run_id)
    assert (await api.client.get("/api/runs")).json()["total"] == 1


async def test_runs_are_filed_under_the_user_and_the_user_row_keeps_the_login(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    repo = api.app.state.container.repository
    run_id = (await _signed_in(api, ALICE, "alice-old").post("/api/runs", json=TOPIC)).json()["id"]
    assert (await repo.get(run_id)).user_id == ALICE
    first = await repo.get_user(ALICE)
    assert first.login == "alice-old"

    await _signed_in(api, ALICE, "alice-new").post("/api/runs", json=TOPIC)  # a GitHub rename keeps the same account
    renamed = await repo.get_user(ALICE)
    assert renamed.login == "alice-new" and renamed.created_at == first.created_at
    assert renamed.last_seen_at >= first.last_seen_at
    assert (await _signed_in(api, ALICE).get("/api/runs")).json()["total"] == 2


async def test_reading_does_not_create_a_user_row(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    assert (await _signed_in(api, ALICE, "alice").get("/api/runs")).status_code == 200
    assert await api.app.state.container.repository.get_user(ALICE) is None


async def test_a_malformed_login_is_dropped_not_stored(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    created = await _signed_in(api, ALICE, "<script>").post("/api/runs", json=TOPIC)
    assert created.status_code == 202
    assert (await api.app.state.container.repository.get_user(ALICE)).login is None


async def test_a_direct_token_creates_no_user_even_if_it_names_one(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    pretender = api.client_for(TOKEN)
    pretender.headers.update({"x-choruslab-user": ALICE, "x-choruslab-login": "alice"})
    run_id = (await pretender.post("/api/runs", json=TOPIC)).json()["id"]
    repo = api.app.state.container.repository
    assert (await repo.get(run_id)).user_id is None
    assert await repo.get_user(ALICE) is None


async def test_runs_from_before_the_users_table_stay_visible_to_their_owner_only(make_api: ApiFactory) -> None:
    """Rows written before the migration have user_id NULL and the person's fingerprint as owner."""
    api = await make_api(**PROXY)
    alice = _signed_in(api, ALICE)
    run_id = (await alice.post("/api/runs", json=TOPIC)).json()["id"]
    await _wait(alice, run_id, "completed")
    repo = api.app.state.container.repository
    await repo.update(run_id, user_id=None)
    assert (await repo.get(run_id)).owner == token_fingerprint(f"user:{ALICE}")
    assert (await alice.get(f"/api/runs/{run_id}")).status_code == 200
    assert (await alice.get("/api/runs")).json()["total"] == 1
    await _assert_hidden(_signed_in(api, BOB), run_id)
    await _assert_hidden(api.client, run_id)


async def test_the_personal_daily_limit_counts_the_persons_runs(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY, max_user_daily_cost_usd=0.8)  # room for one default-cap run (0.50)
    api.provider.delay = 0.3
    alice = _signed_in(api, ALICE)
    assert (await alice.post("/api/runs", json=TOPIC)).status_code == 202
    refused = await alice.post("/api/runs", json=TOPIC)
    assert refused.status_code == 429 and refused.json()["code"] == "spend_ceiling"
    assert (await api.client.post("/api/runs", json=TOPIC)).status_code == 202, "a token's spend is separate"


def _columns(path: str, table: str) -> set[str]:
    with sqlite3.connect(path) as conn:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def test_the_users_migration_upgrades_and_downgrades(tmp_path: Any) -> None:
    path = f"{tmp_path}/migrate.db"
    config = alembic_config(f"sqlite+aiosqlite:///{path}")

    command.upgrade(config, "head")
    assert {"id", "login", "created_at", "last_seen_at"} <= _columns(path, "users")
    assert "user_id" in _columns(path, "runs")

    command.downgrade(config, "c4a8d2e61f33")  # also undoes the later Postgres-only JSONB retype (a no-op here)
    assert _columns(path, "users") == set()
    assert "user_id" not in _columns(path, "runs")
    assert "allow_domains" in _columns(path, "runs")  # the previous migration's work is intact

    command.upgrade(config, "head")
    assert "user_id" in _columns(path, "runs")
