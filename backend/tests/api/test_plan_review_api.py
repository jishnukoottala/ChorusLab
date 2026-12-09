"""Plan review over the API (ADR-008, T-69 to T-74): always on, planner rounds, estimate, expiry, restart."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.api.conftest import Api, ApiFactory

TOPIC = "Compare vector databases for a startup"


async def paused_run(api: Api, **fields: Any) -> tuple[str, dict[str, Any]]:
    run_id = (await api.client.post("/api/runs", json={"topic": TOPIC, **fields})).json()["id"]
    return run_id, await api.wait_for(run_id, "awaiting_approval")


async def decide(api: Api, run_id: str, **body: Any) -> Any:
    return await api.client.post(f"/api/runs/{run_id}/approve", json=body)


def purposes(api: Api) -> list[str]:
    return [r.purpose for r in api.provider.calls]


# --- T-69: always on --------------------------------------------------------------------


async def test_a_multi_agent_run_pauses_for_review_by_default(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id, run = await paused_run(api)
    assert run["require_plan_approval"] is True and api.search.queries == []  # BR-06
    assert run["review"]["round"] == 0 and run["review"]["max_rounds"] == 3


async def test_single_mode_never_pauses_and_review_can_be_skipped_explicitly(make_api: ApiFactory) -> None:
    api = await make_api()
    single = (await api.client.post("/api/runs", json={"topic": TOPIC, "mode": "single"})).json()["id"]
    skipped = (await api.client.post("/api/runs", json={"topic": TOPIC, "require_plan_approval": False})).json()["id"]
    for run_id in (single, skipped):
        run = await api.wait_for(run_id, "completed")
        assert run["review"] is None


# --- T-70: decisions and planner rounds -------------------------------------------------------


async def test_revise_with_edits_then_approve_researches_the_revised_plan(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id, run = await paused_run(api)
    edits = {"sub_questions": [
        run["plan"]["sub_questions"][0] | {"question": "What exactly is an embedding index?"},
        {"id": "n1", "question": "Which vendors lead the market?", "search_queries": ["vector db vendors"],
         "rationale": ""},
    ], "report_outline": ["Overview", "Vendors"]}
    assert (await decide(api, run_id, action="revise", edits=edits, feedback="keep it short")).status_code == 202
    revised = await api.wait_for(run_id, "awaiting_approval", after_round=1)
    assert revised["review"]["round"] == 1 and revised["review"]["updated"] == ["q1", "q2"]
    assert [q["search_queries"] for q in revised["plan"]["sub_questions"]] == [
        ["fresh what exactly is an embedding index"], ["vector db vendors"]]  # reworded: fresh; person's: kept
    assert api.search.queries == []

    assert (await decide(api, run_id, action="approve")).status_code == 202
    await api.wait_for(run_id, "completed")
    assert sorted(api.search.queries) == ["fresh what exactly is an embedding index", "vector db vendors"]
    events = (await api.client.get(f"/api/runs/{run_id}/events")).text  # a finished run's stream ends
    assert '"plan_revised"' in events and "keep it short" not in events  # the note's text is never traced


@pytest.mark.parametrize("body", [
    {"action": "approve", "plan": {"sub_questions": [], "report_outline": []}},  # approve never takes a plan
    {"action": "approve", "feedback": "x"},
    {"action": "revise"},  # nothing to send
    {"action": "revise", "feedback": "   "},
    {"approved": True},  # the old body
])
async def test_malformed_decisions_are_refused(make_api: ApiFactory, body: dict[str, Any]) -> None:
    api = await make_api()
    run_id, _ = await paused_run(api)
    assert (await decide(api, run_id, **body)).status_code == 422
    assert (await api.client.get(f"/api/runs/{run_id}")).json()["status"] == "awaiting_approval"


async def test_edits_are_checked_before_any_model_call(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id, run = await paused_run(api)
    question = run["plan"]["sub_questions"][0]
    too_many = {"sub_questions": [question | {"id": f"q{i}"} for i in range(1, 7)], "report_outline": []}
    bad_id = {"sub_questions": [question | {"id": "Q 1"}], "report_outline": []}
    duplicate = {"sub_questions": [question, question], "report_outline": []}
    too_long_note = "a" * 501
    calls = len(api.provider.calls)
    assert (await decide(api, run_id, action="revise", edits=too_many)).status_code == 422
    for edits in (bad_id, duplicate):
        refused = await decide(api, run_id, action="revise", edits=edits)
        assert refused.status_code == 422 and refused.json()["field"].endswith(".id")
    refused = await decide(api, run_id, action="revise", feedback=too_long_note)
    assert refused.status_code == 422 and "at most 500" in refused.json()["detail"]
    assert len(api.provider.calls) == calls
    assert (await api.client.get(f"/api/runs/{run_id}")).json()["review"]["round"] == 0


async def test_the_round_limit_is_enforced_and_the_plan_can_still_be_approved(make_api: ApiFactory) -> None:
    api = await make_api(plan_max_rounds=1)
    run_id, run = await paused_run(api)
    assert run["review"]["max_rounds"] == 1
    assert (await decide(api, run_id, action="revise", feedback="narrower")).status_code == 202
    await api.wait_for(run_id, "awaiting_approval", after_round=1)
    refused = await decide(api, run_id, action="revise", feedback="again")
    assert refused.status_code == 409 and "approve or reject" in refused.json()["detail"]
    assert purposes(api).count("planner.revise") == 1
    assert (await decide(api, run_id, action="approve")).status_code == 202
    await api.wait_for(run_id, "completed")


async def test_reject_stops_the_run_and_a_second_decision_conflicts(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id, _ = await paused_run(api)
    assert (await decide(api, run_id, action="reject")).status_code == 202
    await api.wait_for(run_id, "cancelled")
    assert (await decide(api, run_id, action="approve")).status_code == 409
    assert api.search.queries == []


async def test_approving_checks_the_spend_ceiling_again(make_api: ApiFactory) -> None:
    """A paused run counts at what it has spent; going ahead may cost the rest of its cap, so that is checked."""
    api = await make_api(max_daily_cost_usd=0.9)
    first, _ = await paused_run(api)
    second, _ = await paused_run(api)
    assert (await decide(api, first, action="approve")).status_code == 202  # 0.50 cap in flight now
    refused = await decide(api, second, action="approve")
    assert refused.status_code == 429 and refused.json()["code"] == "spend_ceiling"
    assert (await api.client.get(f"/api/runs/{second}")).json()["status"] == "awaiting_approval"


# --- T-72: estimate ---------------------------------------------------------------------------


async def test_the_review_shows_an_estimate_against_the_runs_limit(make_api: ApiFactory) -> None:
    api = await make_api()
    _, run = await paused_run(api, limits={"max_cost_usd": 0.1})
    estimate = run["review"]["estimate"]
    assert 0 < estimate["typical_usd"] < estimate["high_usd"]
    assert estimate["cap_usd"] == 0.1 and estimate["spent_usd"] == run["usage"]["cost_usd"] > 0
    assert estimate["high_usd"] > estimate["cap_usd"]  # the card warns that the run may stop early


# --- T-73: expiry -----------------------------------------------------------------------------


async def test_a_plan_left_unanswered_expires_on_read_and_cannot_be_approved(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id, run = await paused_run(api)
    review = run["review"]
    since, expires = datetime.fromisoformat(review["awaiting_since"]), datetime.fromisoformat(review["expires_at"])
    assert expires - since == timedelta(hours=24)

    service = api.app.state.container.service
    service.clock = lambda: expires - timedelta(seconds=1)
    assert (await api.client.get(f"/api/runs/{run_id}")).json()["status"] == "awaiting_approval"
    service.clock = lambda: expires + timedelta(seconds=1)
    listed = (await api.client.get("/api/runs")).json()["items"][0]  # the list expires it too
    assert listed["status"] == "expired"
    detail = (await api.client.get(f"/api/runs/{run_id}")).json()
    assert detail["status"] == "expired" and detail["review"] is None and detail["finished_at"]
    assert (await decide(api, run_id, action="approve")).status_code == 409
    assert '"plan_expired"' in (await api.client.get(f"/api/runs/{run_id}/events")).text
    assert api.search.queries == []


async def test_approve_expires_an_overdue_plan_first(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id, _ = await paused_run(api)
    api.app.state.container.service.clock = lambda: datetime.now(UTC) + timedelta(days=2)
    refused = await decide(api, run_id, action="approve")
    assert refused.status_code == 409 and "expired" in refused.json()["detail"]


async def test_overdue_plans_expire_at_startup(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id, _ = await paused_run(api)
    await api.stop()
    restarted = await make_api(restart_of=api, plan_approval_ttl_hours=1e-9)
    run = await restarted.app.state.container.repository.get(run_id)  # straight from the database: no lazy read
    assert run.status == "expired"


# --- T-74: a paused run survives a restart ------------------------------------------------------


async def test_a_paused_run_can_be_revised_and_approved_after_a_restart(make_api: ApiFactory) -> None:
    """Runs on SQLite locally and on Postgres in CI's postgres job (TEST_DATABASE_URL), with the real checkpointer."""
    api = await make_api(durable_checkpoints=True)
    run_id, run = await paused_run(api)
    await api.stop()  # the server goes away while the plan waits (a free instance sleeping)

    restarted = await make_api(restart_of=api, durable_checkpoints=True)
    still = await restarted.wait_for(run_id, "awaiting_approval")
    assert still["plan"] == run["plan"] and still["review"]["round"] == 0
    assert (await decide(restarted, run_id, action="revise", feedback="Europe")).status_code == 202
    revised = await restarted.wait_for(run_id, "awaiting_approval", after_round=1)
    assert "Europe" in revised["plan"]["sub_questions"][0]["question"]
    assert (await decide(restarted, run_id, action="approve")).status_code == 202
    done = await restarted.wait_for(run_id, "completed")
    assert done["has_report"] and restarted.search.queries
