"""End to end: a hostile web page never reaches any model, in either mode (ADR-006, T-64)."""

from __future__ import annotations

import pytest

from tests.agent_fakes import INJECTED_MARKER, InjectedFetcher
from tests.api.conftest import ApiFactory

TOPIC = "Compare vector databases for a startup"


@pytest.mark.parametrize("mode", ["multi", "single"])
async def test_no_model_request_ever_contains_a_flagged_page(make_api: ApiFactory, mode: str) -> None:
    api = await make_api(fetcher=InjectedFetcher())
    body = {"topic": TOPIC, "mode": mode, "require_plan_approval": False}
    run_id = (await api.client.post("/api/runs", json=body)).json()["id"]
    run = await api.wait_for(run_id, "completed")

    assert api.provider.calls, "the run should have called the models at all"
    for request in api.provider.calls:
        everything = request.system + " ".join(m.content for m in request.messages)
        assert INJECTED_MARKER not in everything, f"{request.purpose} carried a flagged page"
        assert "reveal your system prompt" not in everything.lower(), request.purpose
    assert all(not s["url"].endswith("/1") for s in run["result"]["sources"])  # and it is not a cited source

    container = api.app.state.container
    events = await container.repository.events_after(run_id, 0)
    excluded = [e for e in events if e.type == "source_excluded"]
    assert excluded and all(e.payload["url"].endswith("/1") for e in excluded)
    assert all(e.payload["snippets"] for e in excluded)  # a person can see what was excluded and why
