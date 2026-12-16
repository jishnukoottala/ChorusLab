from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import create_async_engine

from research_team.llm.base import ProviderError, ProviderErrorKind
from tests.agent_fakes import research_llm
from tests.api.conftest import TOKEN, ApiFactory

# Unattended runs: these tests are not about plan review (ADR-008 makes review the API default).
TOPIC = {"topic": "Compare vector databases for a startup", "require_plan_approval": False}


def sse_events(body: str) -> list[dict[str, object]]:
    return [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: {\"")]


async def test_health_and_readiness(make_api: ApiFactory) -> None:
    api = await make_api()
    anonymous = httpx.AsyncClient(transport=api.client._transport, base_url="http://test")
    assert (await anonymous.get("/healthz")).json() == {"status": "ok"}
    ready = (await anonymous.get("/readyz")).json()
    assert ready["ready"] is True and ready["checks"]["llm_providers"] == ["openai"]
    assert ready["checks"]["database_backend"] in {"sqlite", "postgres"}


async def test_a_deployment_with_only_proxy_tokens_is_ready(make_api: ApiFactory) -> None:
    """Hosted with GitHub sign-in, API_TOKENS may be empty: the sign-in server's proxy token is enough."""
    api = await make_api(api_tokens=[], proxy_tokens=[SecretStr("proxy-only-token")])
    ready = (await api.client_for().get("/readyz")).json()
    assert ready["ready"] is True and ready["checks"]["api_tokens_configured"] is True


async def test_auth_is_required_and_fails_closed(make_api: ApiFactory) -> None:
    api = await make_api()
    transport = api.client._transport
    no_token = httpx.AsyncClient(transport=transport, base_url="http://test")
    wrong = httpx.AsyncClient(transport=transport, base_url="http://test", headers={"Authorization": "Bearer nope"})
    assert (await no_token.get("/api/runs")).status_code == 401
    assert (await wrong.post("/api/runs", json=TOPIC)).status_code == 401
    assert (await api.client.get("/api/auth/check")).status_code == 204
    assert TOKEN not in (await api.client.get("/api/runs")).text


async def test_input_validation(make_api: ApiFactory) -> None:
    api = await make_api()
    assert (await api.client.post("/api/runs", json={"topic": "  \x00 "})).status_code == 422
    assert (await api.client.post("/api/runs", json={"topic": "x" * 501})).status_code == 422
    assert (await api.client.post("/api/runs", json={**TOPIC, "admin": True})).status_code == 422
    assert (await api.client.get("/api/runs/does-not-exist")).status_code == 404


async def test_clients_can_tighten_but_not_loosen_limits(make_api: ApiFactory) -> None:
    api = await make_api(max_cost_usd=0.5)
    loose = (await api.client.post("/api/runs", json={**TOPIC, "limits": {"max_cost_usd": 100}})).json()
    tight = (await api.client.post("/api/runs", json={**TOPIC, "limits": {"max_cost_usd": 0.1}})).json()
    assert loose["limits"]["max_cost_usd"] == 0.5 and tight["limits"]["max_cost_usd"] == 0.1
    await api.wait_for(loose["id"], "completed")
    await api.wait_for(tight["id"], "completed")


async def test_full_run_lifecycle_with_report_and_sse_trace(make_api: ApiFactory) -> None:
    api = await make_api()
    created = await api.client.post("/api/runs", json=TOPIC)
    assert created.status_code == 202 and created.json()["status"] == "pending"
    run = await api.wait_for(created.json()["id"], "completed")
    assert run["usage"]["cost_usd"] > 0 and run["has_report"]
    assert "## Sources" in run["report_markdown"]
    assert [s["citation"] for s in run["result"]["sources"]][:2] == [1, 2]

    download = await api.client.get(f"/api/runs/{run['id']}/report.md")
    assert download.headers["content-type"].startswith("text/markdown") and "[1]" in download.text

    stream = await api.client.get(f"/api/runs/{run['id']}/events")
    events = sse_events(stream.text)
    types = [e["type"] for e in events]
    assert types[0] == "run_started" and types[-1] == "run_finished" and "event: end" in stream.text
    assert {"plan_created", "tool_call", "llm_call", "critic_verdicts"} <= set(types)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))  # gap-free

    replay = await api.client.get(f"/api/runs/{run['id']}/events", headers={"Last-Event-ID": "5"})
    assert sse_events(replay.text)[0]["seq"] == 6

    listing = (await api.client.get("/api/runs?limit=5")).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == run["id"]


async def test_cancel_while_awaiting_approval(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id = (await api.client.post("/api/runs", json={**TOPIC, "require_plan_approval": True})).json()["id"]
    await api.wait_for(run_id, "awaiting_approval")
    assert (await api.client.post(f"/api/runs/{run_id}/cancel")).status_code == 202
    await api.wait_for(run_id, "cancelled")
    assert (await api.client.post(f"/api/runs/{run_id}/cancel")).status_code == 409


async def test_cancel_running_run(make_api: ApiFactory) -> None:
    api = await make_api()
    api.provider.delay = 0.2
    run_id = (await api.client.post("/api/runs", json=TOPIC)).json()["id"]
    await api.wait_for(run_id, "running")
    await api.client.post(f"/api/runs/{run_id}/cancel")
    run = await api.wait_for(run_id, "cancelled")
    assert run["finished_at"] is not None


async def test_cancel_lands_while_the_run_is_saving_its_end(make_api: ApiFactory) -> None:
    """A cancel that reached the task while it saved its final status used to abort the save: the run stayed
    'running' and never ended (test_cancel_running_run on CI, 2026-12-10). A slow save holds that moment open."""
    api = await make_api()
    service = api.app.state.container.service
    repo = service._repo
    original, saving = repo.update, asyncio.Event()

    async def slow_update(run_id: str, **fields: Any) -> None:
        if fields.get("status") in ("completed", "completed_with_warnings"):
            saving.set()
            await asyncio.sleep(0.5)
        await original(run_id, **fields)

    repo.update = slow_update
    run_id = (await api.client.post("/api/runs", json=TOPIC)).json()["id"]
    await asyncio.wait_for(saving.wait(), 5)
    assert (await api.client.post(f"/api/runs/{run_id}/cancel")).status_code < 300
    run = await api.wait_for(run_id, "cancelled")
    assert run["finished_at"] is not None and not service.is_active(run_id)


async def test_run_creation_rate_limit(make_api: ApiFactory) -> None:
    api = await make_api(rate_limit_runs_per_hour=1)
    assert (await api.client.post("/api/runs", json=TOPIC)).status_code == 202
    limited = await api.client.post("/api/runs", json=TOPIC)
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) > 0


async def test_concurrent_run_capacity(make_api: ApiFactory) -> None:
    api = await make_api(max_concurrent_runs=1)
    api.provider.delay = 0.2
    first = await api.client.post("/api/runs", json=TOPIC)
    second = await api.client.post("/api/runs", json=TOPIC)
    assert first.status_code == 202 and second.status_code == 429
    await api.wait_for(first.json()["id"], "completed")


async def test_budget_exhaustion_keeps_partial_state(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id = (await api.client.post("/api/runs", json={**TOPIC, "limits": {"max_cost_usd": 0.006}})).json()["id"]
    run = await api.wait_for(run_id, "budget_exceeded")
    assert run["usage"]["cost_usd"] <= 0.006
    assert run["plan"] is not None  # planning finished before the cap hit
    # T-76: said in words for the person; the raw message stays in the trace.
    spent = run["usage"]["cost_usd"]
    assert run["error"] == (f"This run stopped at its $0.0060 cost limit after spending ${spent:.4f}."
                            " It stopped before a report was written.")
    trace = (await api.client.get(f"/api/runs/{run_id}/events")).text
    assert "cost_usd budget exceeded: used=" in trace and '"budget_stopped"' in trace


async def test_single_agent_mode(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id = (await api.client.post("/api/runs", json={**TOPIC, "mode": "single"})).json()["id"]
    run = await api.wait_for(run_id, "completed")
    assert run["mode"] == "single" and "[1]" in run["report_markdown"]


async def test_failed_run_can_be_resumed_after_providers_recover(make_api: ApiFactory) -> None:
    api = await make_api()
    api.provider.default = ProviderError("openai", ProviderErrorKind.SERVER, "outage", status=503)
    run_id = (await api.client.post("/api/runs", json=TOPIC)).json()["id"]
    failed = await api.wait_for(run_id, "failed")
    assert "All LLM providers failed" in failed["error"]
    api.provider.default = research_llm()  # providers are back
    assert (await api.client.post(f"/api/runs/{run_id}/resume")).status_code == 202
    await api.wait_for(run_id, "completed")


async def test_migrations_match_models(make_api: ApiFactory) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from research_team.persistence.models import Base

    api = await make_api()
    engine = create_async_engine(api.database_url)  # SQLite here, PostgreSQL in CI's postgres job
    async with engine.connect() as connection:
        diff = await connection.run_sync(lambda sync: compare_metadata(MigrationContext.configure(sync), Base.metadata))
    await engine.dispose()
    assert diff == [], f"models and migrations drifted: {diff}"


async def test_run_can_be_pinned_to_a_configured_provider(make_api: ApiFactory) -> None:
    api = await make_api()
    created = await api.client.post("/api/runs", json={**TOPIC, "llm_provider": "openai"})
    assert created.status_code == 202 and created.json()["llm_provider"] == "openai"
    run = await api.wait_for(created.json()["id"], "completed")
    assert run["llm_provider"] == "openai"
    default = (await api.client.post("/api/runs", json=TOPIC)).json()
    assert default["llm_provider"] is None, "no choice means the automatic failover chain"


async def test_pinning_an_unconfigured_or_unknown_provider_is_rejected(make_api: ApiFactory) -> None:
    api = await make_api()
    not_configured = await api.client.post("/api/runs", json={**TOPIC, "llm_provider": "gemini"})
    assert not_configured.status_code == 422 and "not configured" in not_configured.json()["detail"]
    assert (await api.client.post("/api/runs", json={**TOPIC, "llm_provider": "bogus"})).status_code == 422
    assert (await api.client.get("/api/runs")).json()["total"] == 0, "rejected requests must not create runs"


async def test_in_flight_runs_reserve_their_cap_and_release_it_when_done(make_api: ApiFactory) -> None:
    api = await make_api(max_daily_cost_usd=0.8)  # room for one default-cap run (0.50), not two
    api.provider.delay = 0.3  # keep the first run in flight long enough to observe the reservation
    first = await api.client.post("/api/runs", json=TOPIC)
    assert first.status_code == 202

    refused = await api.client.post("/api/runs", json=TOPIC)
    assert refused.status_code == 429 and refused.json()["code"] == "spend_ceiling"
    assert "24-hour spend ceiling" in refused.json()["detail"] and "$0.80" in refused.json()["detail"]
    assert (await api.client.get("/api/runs")).json()["total"] == 1, "a refused request must not create a run"

    await api.wait_for(first.json()["id"], "completed")
    again = await api.client.post("/api/runs", json=TOPIC)
    assert again.status_code == 202, "finished runs count only their real cost"


async def test_a_run_is_judged_by_its_own_cap(make_api: ApiFactory) -> None:
    api = await make_api(max_monthly_cost_usd=0.3)
    too_big = await api.client.post("/api/runs", json=TOPIC)  # default cap 0.50 can never fit under 0.30
    assert too_big.status_code == 429 and "30-day spend ceiling" in too_big.json()["detail"]
    small = await api.client.post("/api/runs", json={**TOPIC, "limits": {"max_cost_usd": 0.2}})
    assert small.status_code == 202, "lowering the run's own cap is the documented way through"


async def test_concurrent_starts_cannot_both_slip_past_the_ceiling(make_api: ApiFactory) -> None:
    api = await make_api(max_daily_cost_usd=0.8)
    api.provider.delay = 0.3
    responses = await asyncio.gather(*(api.client.post("/api/runs", json=TOPIC) for _ in range(4)))
    assert sorted(r.status_code for r in responses) == [202, 429, 429, 429]


async def test_system_status_reports_spend_against_the_ceilings(make_api: ApiFactory) -> None:
    api = await make_api(max_daily_cost_usd=5.0, max_monthly_cost_usd=50.0)
    before = (await api.client.get("/api/system/status")).json()["spend"]
    assert before["daily"] == {"committed_usd": 0.0, "ceiling_usd": 5.0, "remaining_usd": 5.0}
    run_id = (await api.client.post("/api/runs", json=TOPIC)).json()["id"]
    done = await api.wait_for(run_id, "completed")
    after = (await api.client.get("/api/system/status")).json()["spend"]
    assert after["daily"]["committed_usd"] == after["monthly"]["committed_usd"] == done["usage"]["cost_usd"] > 0
    assert after["monthly"]["remaining_usd"] == 50.0 - after["monthly"]["committed_usd"]
