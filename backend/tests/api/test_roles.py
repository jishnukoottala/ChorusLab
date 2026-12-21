"""Admin and user roles (ADR-011, T-109 to T-112): who is which, what a user may send, and what a user may see."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from research_team.api.user_views import _USER_EVENTS
from research_team.config import Settings
from tests.api.conftest import ApiFactory

PROXY_TOKEN = "proxy-test-token-789"
ADMIN, USER = "gh:1001", "gh:2002"
ROLES = {"proxy_tokens": [SecretStr(PROXY_TOKEN)], "admin_user_ids": [ADMIN]}
TOPIC = {"topic": "Compare vector databases for a startup"}
# Keys that name the run's machinery or money in USD: a user's JSON must contain none of them, at any depth.
ADMIN_KEYS = {"mode", "llm_provider", "require_plan_approval", "limits", "usage", "tokens_in", "tokens_out", "steps",
              "route", "provider", "model", "resolved_model"}


def _person(api: Any, user: str, login: str | None = None) -> httpx.AsyncClient:
    client: httpx.AsyncClient = api.client_for(PROXY_TOKEN)
    client.headers["x-choruslab-user"] = user
    if login:
        client.headers["x-choruslab-login"] = login
    return client


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def _assert_user_safe(body: Any) -> None:
    keys = _keys(body)
    assert not keys & ADMIN_KEYS, keys & ADMIN_KEYS
    assert not [k for k in keys if k.endswith("_usd")]


async def _wait(client: httpx.AsyncClient, run_id: str, *statuses: str) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + 10
    while True:
        response = await client.get(f"/api/runs/{run_id}")
        if response.status_code != 429:  # polling may hit the per-minute request limit: wait it out
            run: dict[str, Any] = response.json()
            if run["status"] in statuses:
                return run
        assert asyncio.get_running_loop().time() < deadline, f"{run_id} not {statuses}: {response.text[:300]}"
        await asyncio.sleep(0.1)


def _events(text: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ") and line != "data: {}"]


def test_admin_ids_must_be_github_ids() -> None:
    assert Settings(_env_file=None, admin_user_ids="gh:1, gh:22").admin_user_ids == ["gh:1", "gh:22"]  # type: ignore[call-arg]
    for bad in ("jishnu", "gh:", "gh:12a", "1001", "someone@example.com"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, admin_user_ids=bad)  # type: ignore[call-arg]


async def test_me_reports_the_role_the_server_decided(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    assert (await api.client.get("/api/system/me")).json() == {
        "role": "admin", "login": None, "user_id": None, "credits": None}
    assert (await _person(api, ADMIN, "owner").get("/api/system/me")).json()["role"] == "admin"
    me = (await _person(api, USER, "friend").get("/api/system/me")).json()
    assert {k: me[k] for k in ("role", "login", "user_id")} == {"role": "user", "login": "friend", "user_id": USER}
    assert me["credits"]["balance"] == 50.0
    forged = _person(api, USER)
    forged.headers["x-choruslab-role"] = "admin"  # nothing the browser sends decides the role
    assert (await forged.get("/api/system/me")).json()["role"] == "user"


async def test_system_status_is_admin_only(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    refused = await _person(api, USER).get("/api/system/status")
    assert refused.status_code == 403 and "only available to the admin" in refused.json()["detail"]
    assert (await _person(api, ADMIN).get("/api/system/status")).status_code == 200
    assert (await api.client.get("/api/system/status")).status_code == 200


@pytest.mark.parametrize("field", [
    {"mode": "multi"}, {"mode": "single"}, {"llm_provider": "openai"}, {"llm_provider": None},
    {"require_plan_approval": True}, {"require_plan_approval": False}, {"limits": {"max_cost_usd": 0.1}},
    {"limits": None},
])
async def test_a_user_who_sends_an_admin_field_gets_403_even_with_an_allowed_value(
    make_api: ApiFactory, field: dict[str, Any]
) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    refused = await user.post("/api/runs", json={**TOPIC, **field})
    assert refused.status_code == 403 and next(iter(field)) in refused.json()["detail"]
    assert (await user.get("/api/runs")).json()["total"] == 0, "nothing was started"
    assert (await _person(api, ADMIN).post("/api/runs", json={**TOPIC, **field})).status_code == 202


async def test_a_user_sees_their_run_in_credits_without_mode_provider_limits_or_usd(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    created = await user.post("/api/runs", json={**TOPIC, "intent": "learning", "block_domains": ["example.com"]})
    assert created.status_code == 202
    _assert_user_safe(created.json())
    run_id = created.json()["id"]
    paused = await _wait(user, run_id, "awaiting_approval")  # users always get plan review
    _assert_user_safe(paused)
    estimate = paused["review"]["estimate"]
    assert estimate["cap_credits"] == 30.0 and estimate["typical_credits"] > 0  # the default credit cap
    assert (await user.post(f"/api/runs/{run_id}/approve", json={"action": "approve"})).status_code == 202
    done = await _wait(user, run_id, "completed", "completed_with_warnings")
    _assert_user_safe(done)
    assert done["report_markdown"] and done["credits_used"] > 0 and done["followup"]["cap_credits"] == 15.0
    assert done["intent"] == "learning" and done["block_domains"] == ["example.com"]
    listing = (await user.get("/api/runs")).json()
    _assert_user_safe(listing)
    assert listing["items"][0]["credits_used"] == done["credits_used"]
    admin_view = (await api.client.get("/api/runs")).json()
    assert admin_view["total"] == 0, "the admin token does not see a person's runs (ownership is unchanged)"


async def test_a_user_gets_plain_words_not_the_raw_error(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    run_id = (await user.post("/api/runs", json=TOPIC)).json()["id"]
    await _wait(user, run_id, "awaiting_approval")
    await api.app.state.container.repository.update(
        run_id, status="failed", error="openai 500 from gpt-6-luna; cap $0.50")
    shown = (await user.get(f"/api/runs/{run_id}")).json()["error"]
    assert "openai" not in shown and "$" not in shown and "went wrong" in shown


async def test_a_users_live_trace_holds_progress_only(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user, admin = _person(api, USER), _person(api, ADMIN)
    user_run = (await user.post("/api/runs", json=TOPIC)).json()["id"]
    await _wait(user, user_run, "awaiting_approval")
    await user.post(f"/api/runs/{user_run}/approve", json={"action": "approve"})
    await _wait(user, user_run, "completed")
    seen = _events((await user.get(f"/api/runs/{user_run}/events")).text)
    assert {e["type"] for e in seen} >= {"run_started", "node_started", "awaiting_approval", "run_finished"}
    for event in seen:
        assert event["type"] in _USER_EVENTS
        assert set(event["payload"]) <= set(_USER_EVENTS[event["type"]])
        assert event["tokens_in"] == event["tokens_out"] == 0 and event["cost_usd"] == 0
    assert any(e["payload"].get("sub_question") for e in seen if e["type"] == "node_started"), "progress per question"
    admin_run = (await admin.post("/api/runs", json={**TOPIC, "require_plan_approval": False})).json()["id"]
    await _wait(admin, admin_run, "completed")
    admin_types = {e["type"] for e in _events((await admin.get(f"/api/runs/{admin_run}/events")).text)}
    assert {"llm_call", "tool_call"} <= admin_types, "the admin keeps the full trace"


async def test_a_user_is_not_told_usd_amounts_when_a_limit_is_reached(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES, max_user_daily_cost_usd=0.5)  # room for one run each (user 0.30, admin 0.50)
    user = _person(api, USER)
    assert (await user.post("/api/runs", json=TOPIC)).status_code == 202
    refused = await user.post("/api/runs", json=TOPIC)
    assert refused.status_code == 429 and refused.json()["code"] == "spend_ceiling"
    assert "$" not in refused.json()["detail"] and "today's research limit" in refused.json()["detail"]
    admin = _person(api, ADMIN)
    assert (await admin.post("/api/runs", json=TOPIC)).status_code == 202
    told = await admin.post("/api/runs", json=TOPIC)
    assert "$" in told.json()["detail"], "the admin keeps the detailed message"
