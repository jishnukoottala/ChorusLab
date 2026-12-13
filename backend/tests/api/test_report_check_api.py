"""The report check over the API (ADR-009 part B): in every finished run, every version and a kept partial report."""

from __future__ import annotations

from tests.api.conftest import ApiFactory

TOPIC = "Compare vector databases for a startup"


async def test_a_finished_run_and_each_version_carry_the_report_check(make_api: ApiFactory) -> None:
    api = await make_api()
    run_id = (await api.client.post("/api/runs", json={"topic": TOPIC, "require_plan_approval": False})).json()["id"]
    run = await api.wait_for(run_id, "completed")
    check = run["result"]["assessment"]
    assert check["coverage"]["total"] == 2 and check["judge"]["ran"] is True
    assert {s["id"] for s in check["sources"]} <= {s["id"] for s in run["result"]["sources"]}
    assert {c["severity"] for c in check["claims"]} == {"info"}  # fake pages carry no date: informational only
    assert all(c["flags"] == ["undated_source"] for c in check["claims"])
    await api.client.post(f"/api/runs/{run_id}/followup", json={"missing_questions": ["What does it cost?"]})
    await api.wait_for(run_id, "awaiting_approval")
    await api.client.post(f"/api/runs/{run_id}/approve", json={"action": "approve"})
    run = await api.wait_for(run_id, "completed")
    assert [q["id"] for q in run["result"]["assessment"]["questions"]] == ["q1", "q2", "g1"]
    saved = await api.app.state.container.repository.get_version(run_id, 1)
    assert [q["id"] for q in saved.result["assessment"]["questions"]] == ["q1", "q2"]  # version 1 keeps its own


async def test_a_run_stopped_by_a_limit_keeps_its_draft_with_the_code_check(make_api: ApiFactory) -> None:
    api = await make_api()
    body = {"topic": TOPIC, "require_plan_approval": False, "limits": {"max_steps": 5}}
    run_id = (await api.client.post("/api/runs", json=body)).json()["id"]
    run = await api.wait_for(run_id, "budget_exceeded")
    check = run["result"]["assessment"]
    assert check["judge"] == {**check["judge"], "ran": False,
                              "skipped_reason": "the run stopped before the AI relevance check"}
    assert "## Report check" in run["report_markdown"]
    assert "verifier.relevance" not in [r.purpose for r in api.provider.calls]
