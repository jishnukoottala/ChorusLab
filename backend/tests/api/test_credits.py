"""Credits for regular users (ADR-011, T-113, T-114): welcome grant, per-run credit cap, reserve, settle, refund."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from research_team.llm.base import ProviderError, ProviderErrorKind
from research_team.persistence.models import RunRecord
from research_team.persistence.repository import to_micro
from tests.api.conftest import ApiFactory

PROXY_TOKEN = "proxy-test-token-789"
ADMIN, USER = "gh:1001", "gh:2002"
ROLES = {"proxy_tokens": [SecretStr(PROXY_TOKEN)], "admin_user_ids": [ADMIN]}
TOPIC = {"topic": "Compare vector databases for a startup"}
CREDIT = 10_000  # micro-USD


def _person(api: Any, user: str) -> httpx.AsyncClient:
    client: httpx.AsyncClient = api.client_for(PROXY_TOKEN)
    client.headers["x-choruslab-user"] = user
    return client


async def _wait(client: httpx.AsyncClient, run_id: str, *statuses: str) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + 10
    while True:
        response = await client.get(f"/api/runs/{run_id}")
        if response.status_code != 429:
            run: dict[str, Any] = response.json()
            if run["status"] in statuses and not response.is_error:
                return run
        assert asyncio.get_running_loop().time() < deadline, f"{run_id} not {statuses}: {response.text[:300]}"
        await asyncio.sleep(0.1)


async def _settled(api: Any, run_id: str) -> None:
    """Wait until the run's task has ended (its settle happens just before)."""
    deadline = asyncio.get_running_loop().time() + 10
    while api.app.state.container.service.is_active(run_id):
        assert asyncio.get_running_loop().time() < deadline
        await asyncio.sleep(0.02)


async def _credits(client: httpx.AsyncClient) -> dict[str, Any]:
    return (await client.get("/api/system/me")).json()["credits"]  # type: ignore[no-any-return]


async def _spend_down(api: Any, user: str, to_credits: float) -> None:
    """Leave the person with `to_credits` (an admin adjustment, as scripts/people.py writes it)."""
    repo = api.app.state.container.repository
    balance = await repo.credit_balance(user)
    await repo.add_credit(user, "admin_adjust", round(to_credits * CREDIT) - balance, f"test:{to_credits}")


async def test_the_welcome_credits_are_granted_once(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    first = await _credits(user)
    assert first == {"balance": 50.0, "reserved": 0.0, "available": 50.0, "min_run": 10, "max_run": 30,
                     "typical_run": first["typical_run"]}
    assert (await _credits(user))["balance"] == 50.0
    entries = await api.app.state.container.repository.credit_entries(USER)
    assert [e.kind for e in entries] == ["welcome"]


async def test_a_users_run_is_debited_what_it_spent_and_admin_runs_are_free(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user, admin = _person(api, USER), _person(api, ADMIN)
    run_id = (await user.post("/api/runs", json={**TOPIC, "credit_cap": 20})).json()["id"]
    paused = await _wait(user, run_id, "awaiting_approval")
    assert paused["credit_cap"] == 20.0
    await _settled(api, run_id)
    repo = api.app.state.container.repository
    planning = (await repo.get(run_id)).cost_usd
    assert planning > 0 and (await repo.get(run_id)).credits_settled_micro == to_micro(planning)  # settled at the pause
    assert (await user.post(f"/api/runs/{run_id}/approve", json={"action": "approve"})).status_code == 202
    await _wait(user, run_id, "completed", "completed_with_warnings")
    await _settled(api, run_id)
    run = await repo.get(run_id)
    assert await repo.credit_balance(USER) == 50 * CREDIT - to_micro(run.cost_usd)
    assert sorted(e.kind for e in await repo.credit_entries(USER)) == ["run_debit", "run_debit", "welcome"]
    assert (await _credits(user))["reserved"] == 0.0

    admin_run = (await admin.post("/api/runs", json={**TOPIC, "require_plan_approval": False})).json()["id"]
    await _wait(admin, admin_run, "completed", "completed_with_warnings")
    assert (await repo.get(admin_run)).credits_settled_micro is None
    assert await repo.credit_entries(ADMIN) == []


@pytest.mark.parametrize("cap", [9, 31])
async def test_a_credit_cap_outside_the_range_is_refused(make_api: ApiFactory, cap: int) -> None:
    api = await make_api(**ROLES)
    refused = await _person(api, USER).post("/api/runs", json={**TOPIC, "credit_cap": cap})
    assert refused.status_code == 422 and "between 10 and 30 credits" in refused.json()["detail"]


async def test_the_admin_sets_usd_limits_not_a_credit_cap(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    assert (await api.client.post("/api/runs", json={**TOPIC, "credit_cap": 20})).status_code == 422


async def test_a_user_short_of_credits_gets_402_in_words(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    await _credits(user)
    await _spend_down(api, USER, 15)
    short = await user.post("/api/runs", json={**TOPIC, "credit_cap": 20})
    assert short.status_code == 402 and short.json()["code"] == "insufficient_credits"
    assert short.json()["detail"] == "This needs at least 20 credits and you have 15. Ask the admin to add more."
    fits = await user.post("/api/runs", json=TOPIC)  # no cap chosen: the most available, here 15
    assert fits.status_code == 202 and fits.json()["credit_cap"] == 15.0
    await _wait(user, fits.json()["id"], "awaiting_approval")  # paused: no longer reserved
    await _settled(api, fits.json()["id"])
    await _spend_down(api, USER, 4.2)
    out = await user.post("/api/runs", json=TOPIC)
    assert out.status_code == 402 and "at least 10 credits and you have 4.2" in out.json()["detail"]


async def test_a_running_run_reserves_its_cap(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    api.provider.delay = 0.3
    user = _person(api, USER)
    assert (await user.post("/api/runs", json={**TOPIC, "credit_cap": 30})).status_code == 202
    held = await _credits(user)
    assert held["reserved"] == 30.0 and held["available"] == 20.0
    refused = await user.post("/api/runs", json={**TOPIC, "credit_cap": 25})
    assert refused.status_code == 402 and "you have 20" in refused.json()["detail"]
    assert (await user.post("/api/runs", json={**TOPIC, "credit_cap": 20})).status_code == 202


async def test_approve_lowers_the_cap_to_what_is_available_or_refuses(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    run_id = (await user.post("/api/runs", json={**TOPIC, "credit_cap": 30})).json()["id"]
    await _wait(user, run_id, "awaiting_approval")
    await _settled(api, run_id)
    repo = api.app.state.container.repository
    await _spend_down(api, USER, 5)
    refused = await user.post(f"/api/runs/{run_id}/approve", json={"action": "approve"})
    assert refused.status_code == 402 and (await repo.get(run_id)).status == "awaiting_approval"
    await _spend_down(api, USER, 12)
    assert (await user.post(f"/api/runs/{run_id}/approve", json={"action": "approve"})).status_code == 202
    run = await repo.get(run_id)
    assert run.limits["max_cost_usd"] == pytest.approx(run.cost_usd + 0.12, abs=1e-6)


async def test_a_failed_run_is_refunded_in_full(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    run_id = (await user.post("/api/runs", json=TOPIC)).json()["id"]
    await _wait(user, run_id, "awaiting_approval")
    await _settled(api, run_id)
    api.provider.default = ProviderError("openai", ProviderErrorKind.SERVER, "outage", status=503)
    await user.post(f"/api/runs/{run_id}/approve", json={"action": "approve"})
    await _wait(user, run_id, "failed")
    await _settled(api, run_id)
    repo = api.app.state.container.repository
    assert await repo.credit_balance(USER) == 50 * CREDIT
    assert "refund" in [e.kind for e in await repo.credit_entries(USER)]


async def test_settling_is_by_delta_and_an_overshoot_past_zero_is_written_off(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    repo = api.app.state.container.repository
    await api.app.state.container.credits.account(USER)  # 50 credits
    run = RunRecord(id="00000000-0000-0000-0000-000000000001", topic="t", mode="multi", status="running",
                    owner="o", user_id=USER, limits={"max_cost_usd": 0.6}, cost_usd=0.2, credits_settled_micro=0)
    await repo.create(run)
    await repo.settle_run_credits(run.id, refund=False)
    await repo.settle_run_credits(run.id, refund=False)  # nothing new spent: nothing new debited
    assert await repo.credit_balance(USER) == 30 * CREDIT
    await repo.update(run.id, cost_usd=0.6)  # 40 more credits than... the 30 left
    await repo.settle_run_credits(run.id, refund=False)
    assert await repo.credit_balance(USER) == 0
    kinds = [e.kind for e in await repo.credit_entries(USER)]
    assert kinds.count("run_debit") == 2 and kinds.count("write_off") == 1
    await repo.settle_run_credits(run.id, refund=True)  # what the person actually paid (50) comes back
    assert await repo.credit_balance(USER) == 50 * CREDIT


async def test_a_follow_up_round_is_paid_too(make_api: ApiFactory) -> None:
    api = await make_api(**ROLES)
    user = _person(api, USER)
    run_id = (await user.post("/api/runs", json=TOPIC)).json()["id"]
    await _wait(user, run_id, "awaiting_approval")
    await user.post(f"/api/runs/{run_id}/approve", json={"action": "approve"})
    await _wait(user, run_id, "completed", "completed_with_warnings")
    await _settled(api, run_id)
    await _spend_down(api, USER, 3)
    refused = await user.post(f"/api/runs/{run_id}/followup", json={"note": "Add a section on pricing"})
    assert refused.status_code == 402 and "at least 10 credits" in refused.json()["detail"]
    await _spend_down(api, USER, 12)  # under the 15-credit allowance of a round: the round gets 12
    assert (await user.post(f"/api/runs/{run_id}/followup", json={"note": "Add a section on pricing"})).status_code \
        == 202
    run = await api.app.state.container.repository.get(run_id)
    assert run.limits["max_cost_usd"] == pytest.approx(run.cost_usd + 0.12, abs=1e-6)
