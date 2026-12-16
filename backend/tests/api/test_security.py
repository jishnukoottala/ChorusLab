"""API security hardening: failed-auth throttle (T-17), owner scoping (T-44), production surface (T-16)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import SecretStr

from tests.api.conftest import TOKEN, ApiFactory

# Unattended runs: these tests are not about plan review (ADR-008 makes review the API default).
TOPIC = {"topic": "Compare vector databases for a startup", "require_plan_approval": False}
OTHER_TOKEN = "another-test-token-456"
TWO_TOKENS = {"api_tokens": [SecretStr(TOKEN), SecretStr(OTHER_TOKEN)]}


# --- T-17: failed authentication is throttled per client address --------------------------


async def test_wrong_tokens_from_one_address_are_cut_off(make_api: ApiFactory) -> None:
    api = await make_api(auth_failures_per_minute=3)
    attacker = api.client_for("guess", address="203.0.113.7")
    assert [(await attacker.get("/api/runs")).status_code for _ in range(3)] == [401, 401, 401]
    cut_off = await attacker.get("/api/runs")
    assert cut_off.status_code == 429 and int(cut_off.headers["retry-after"]) >= 1
    assert "failed-authentication" in cut_off.json()["detail"]


async def test_a_locked_out_address_cannot_use_a_valid_token_either(make_api: ApiFactory) -> None:
    """Otherwise 200-versus-429 would tell the attacker which guess was right."""
    api = await make_api(auth_failures_per_minute=2)
    attacker = api.client_for("guess", address="203.0.113.7")
    for _ in range(2):
        await attacker.get("/api/runs")
    lucky = api.client_for(TOKEN, address="203.0.113.7")
    assert (await lucky.get("/api/runs")).status_code == 429


async def test_other_addresses_are_unaffected_by_someone_elses_failures(make_api: ApiFactory) -> None:
    api = await make_api(auth_failures_per_minute=2)
    attacker = api.client_for("guess", address="203.0.113.7")
    for _ in range(3):
        await attacker.get("/api/runs")
    assert (await api.client_for(TOKEN, address="198.51.100.9").get("/api/runs")).status_code == 200
    assert (await api.client_for("guess", address="198.51.100.9").get("/api/runs")).status_code == 401


async def test_only_wrong_tokens_spend_the_allowance(make_api: ApiFactory) -> None:
    api = await make_api(auth_failures_per_minute=2)
    anonymous = api.client_for(None, address="203.0.113.7")
    for _ in range(6):
        assert (await anonymous.get("/api/runs")).status_code == 401  # no header: not a guess
    valid = api.client_for(TOKEN, address="203.0.113.7")
    for _ in range(6):
        assert (await valid.get("/api/runs")).status_code == 200  # successes are free
    assert (await api.client_for("guess", address="203.0.113.7").get("/api/runs")).status_code == 401


async def test_forwarded_for_is_ignored_unless_the_proxy_is_trusted(make_api: ApiFactory) -> None:
    """An attacker rotating X-Forwarded-For must not be able to dodge the throttle by default."""
    api = await make_api(auth_failures_per_minute=2)
    attacker = api.client_for("guess", address="203.0.113.7")
    codes = [(await attacker.get("/api/runs", headers={"X-Forwarded-For": f"10.0.0.{i}"})).status_code
             for i in range(4)]
    assert codes == [401, 401, 429, 429]


async def test_behind_a_trusted_proxy_the_rightmost_forwarded_address_identifies_the_client(
    make_api: ApiFactory,
) -> None:
    api = await make_api(auth_failures_per_minute=2, trust_forwarded_for=True)
    proxy = api.client_for("guess", address="10.1.1.1")  # every request arrives from the proxy
    forged_left = "1.1.1.1, 203.0.113.7"  # the client invented the left entry; the proxy appended the right
    for _ in range(2):
        await proxy.get("/api/runs", headers={"X-Forwarded-For": forged_left})
    locked = await proxy.get("/api/runs", headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.7"})
    assert locked.status_code == 429, "changing the forgeable left entries must not change the client's identity"
    other = await proxy.get("/api/runs", headers={"X-Forwarded-For": "203.0.113.7, 198.51.100.9"})
    assert other.status_code == 401, "a different real client behind the same proxy has its own allowance"


# --- T-44: runs belong to the token that created them ------------------------------------


async def test_a_token_cannot_see_or_touch_another_tokens_run(make_api: ApiFactory) -> None:
    api = await make_api(**TWO_TOKENS)
    mine, theirs = api.client_for(TOKEN), api.client_for(OTHER_TOKEN)
    run_id = (await mine.post("/api/runs", json={**TOPIC, "require_plan_approval": True})).json()["id"]
    await api.wait_for(run_id, "awaiting_approval")

    for method, path in [("get", ""), ("get", "/report.md"), ("get", "/report.pdf"), ("get", "/report.xlsx"),
                         ("get", "/claims.csv"), ("get", "/events"), ("post", "/cancel"),
                         ("post", "/resume"), ("post", "/approve")]:
        body = {"json": {"action": "reject"}} if path == "/approve" else {}
        response = await getattr(theirs, method)(f"/api/runs/{run_id}{path}", **body)
        assert response.status_code == 404, f"{method.upper()} {path or '/'} leaked a run to another token"
    assert (await mine.get(f"/api/runs/{run_id}")).status_code == 200
    still_waiting = (await mine.get(f"/api/runs/{run_id}")).json()
    assert still_waiting["status"] == "awaiting_approval", "the other token's cancel must not have taken effect"


async def test_another_tokens_run_looks_exactly_like_a_missing_run(make_api: ApiFactory) -> None:
    api = await make_api(**TWO_TOKENS)
    run_id = (await api.client_for(TOKEN).post("/api/runs", json=TOPIC)).json()["id"]
    theirs = api.client_for(OTHER_TOKEN)
    missing_id = "00000000-0000-0000-0000-000000000000"
    foreign = await theirs.get(f"/api/runs/{run_id}")
    missing = await theirs.get(f"/api/runs/{missing_id}")
    assert foreign.status_code == missing.status_code == 404
    # The message echoes the id the caller sent; apart from that the two answers must be identical.
    assert foreign.json() | {"detail": foreign.json()["detail"].replace(run_id, "<id>")} == (
        missing.json() | {"detail": missing.json()["detail"].replace(missing_id, "<id>")}
    )


async def test_the_run_list_and_its_total_only_cover_the_callers_runs(make_api: ApiFactory) -> None:
    api = await make_api(**TWO_TOKENS)
    mine, theirs = api.client_for(TOKEN), api.client_for(OTHER_TOKEN)
    mine_ids = {(await mine.post("/api/runs", json=TOPIC)).json()["id"] for _ in range(2)}
    their_id = (await theirs.post("/api/runs", json=TOPIC)).json()["id"]
    my_list, their_list = (await mine.get("/api/runs")).json(), (await theirs.get("/api/runs")).json()
    assert {r["id"] for r in my_list["items"]} == mine_ids and my_list["total"] == 2
    assert [r["id"] for r in their_list["items"]] == [their_id] and their_list["total"] == 1


# --- T-16: production surface -------------------------------------------------------------


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
async def test_interactive_docs_and_schema_are_hidden_in_production(make_api: ApiFactory, path: str) -> None:
    production = await make_api(app_env="production")
    assert (await production.client_for().get(path)).status_code == 404
    local = await make_api()
    assert (await local.client_for().get(path)).status_code == 200


async def test_cors_is_off_by_default_and_opt_in_per_origin(make_api: ApiFactory) -> None:
    preflight = {"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"}
    default = await make_api()
    assert "access-control-allow-origin" not in (await default.client.options("/api/runs", headers=preflight)).headers
    opted_in = await make_api(cors_origins=["http://localhost:3000"])
    allowed = await opted_in.client.options("/api/runs", headers=preflight)
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:3000"


# --- Signed-in people behind the Next.js server (GitHub sign-in) ------------------------------

PROXY_TOKEN = "proxy-test-token-789"
# These people are admins so their runs may skip plan review; ownership does not depend on the role.
PROXY = {"proxy_tokens": [SecretStr(PROXY_TOKEN)], "admin_user_ids": ["gh:1001", "gh:2002"]}


def _as_user(api: Any, user: str | None) -> Any:
    client = api.client_for(PROXY_TOKEN)
    if user is not None:
        client.headers["x-choruslab-user"] = user
    return client


async def test_a_proxy_token_must_name_the_signed_in_person(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    assert (await _as_user(api, None).get("/api/runs")).status_code == 401
    for forged in ("", "alice", "gh:12x", "gh:" + "1" * 21, "gh:1,gh:2"):
        assert (await _as_user(api, forged).get("/api/runs")).status_code == 401, forged
    assert (await _as_user(api, "gh:1001").get("/api/runs")).status_code == 200


async def test_a_direct_token_cannot_claim_to_be_someone(make_api: ApiFactory) -> None:
    """Only the sign-in server may vouch for a person: with an ordinary token the header is ignored."""
    api = await make_api(**PROXY)
    alice = _as_user(api, "gh:1001")
    run_id = (await alice.post("/api/runs", json=TOPIC)).json()["id"]
    pretender = api.client_for(TOKEN)
    pretender.headers["x-choruslab-user"] = "gh:1001"
    assert (await pretender.get(f"/api/runs/{run_id}")).status_code == 404
    assert (await pretender.get("/api/runs")).json()["total"] == 0


async def test_signed_in_people_see_only_their_own_runs(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY)
    alice, bob = _as_user(api, "gh:1001"), _as_user(api, "gh:2002")
    run_id = (await alice.post("/api/runs", json=TOPIC)).json()["id"]
    deadline = asyncio.get_running_loop().time() + 10  # api.wait_for polls as the default token, which is not the owner
    while (await alice.get(f"/api/runs/{run_id}")).json()["status"] != "completed":
        assert asyncio.get_running_loop().time() < deadline, "run did not complete in 10 s"
        await asyncio.sleep(0.02)
    assert (await alice.get(f"/api/runs/{run_id}")).status_code == 200
    assert (await bob.get(f"/api/runs/{run_id}")).status_code == 404
    assert (await bob.get("/api/runs")).json()["total"] == 0
    assert (await alice.get("/api/runs")).json()["total"] == 1


async def test_the_personal_daily_limit_applies_per_person(make_api: ApiFactory) -> None:
    api = await make_api(**PROXY, max_user_daily_cost_usd=0.8)  # room for one default-cap run (0.50) each
    api.provider.delay = 0.3
    alice, bob = _as_user(api, "gh:1001"), _as_user(api, "gh:2002")
    assert (await alice.post("/api/runs", json=TOPIC)).status_code == 202
    refused = await alice.post("/api/runs", json=TOPIC)
    assert refused.status_code == 429 and refused.json()["code"] == "spend_ceiling"
    assert "personal 24-hour spend limit" in refused.json()["detail"]
    assert (await bob.post("/api/runs", json=TOPIC)).status_code == 202, "one person's spend never blocks another"
