"""End to end: allowed and blocked sites (ADR-007, T-63): validation, storage, enforcement, the operator's list."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from research_team.config import Settings
from tests.api.conftest import Api, ApiFactory

TOPIC = "Compare vector databases for a startup"
DONE = ("completed", "completed_with_warnings", "failed")


async def _run(api: Api, **fields: Any) -> dict[str, Any]:
    response = await api.client.post("/api/runs", json={"topic": TOPIC, "require_plan_approval": False, **fields})
    assert response.status_code == 202, response.text
    return await api.wait_for(response.json()["id"], *DONE)


async def _events(api: Api, run_id: str, kind: str) -> list[Any]:
    events = await api.app.state.container.repository.events_after(run_id, 0)
    return [e for e in events if e.type == kind]


async def test_a_run_with_no_lists_searches_the_open_web_as_before(make_api: ApiFactory) -> None:
    api = await make_api()
    run = await _run(api)
    assert run["allow_domains"] == [] and run["block_domains"] == []
    assert set(api.search.filters) == {((), ())}
    assert await _events(api, run["id"], "domain_filtered") == []


async def test_the_lists_are_canonicalised_stored_and_returned(make_api: ApiFactory) -> None:
    api = await make_api()
    created = (await api.client.post("/api/runs", json={
        "topic": TOPIC, "allow_domains": [" EXAMPLE.com "], "block_domains": ["Ads.Example.org", "bücher.de"],
    })).json()
    assert created["allow_domains"] == ["example.com"]
    assert created["block_domains"] == ["ads.example.org", "xn--bcher-kva.de"]
    again = (await api.client.get(f"/api/runs/{created['id']}")).json()
    assert (again["allow_domains"], again["block_domains"]) == (created["allow_domains"], created["block_domains"])


@pytest.mark.parametrize("field", ["allow_domains", "block_domains"])
@pytest.mark.parametrize("entry", [
    "https://arxiv.org", "arxiv.org/abs/1", "*.arxiv.org", "arxiv.org.", "localhost", "foo.invalid", "192.168.0.1", "",
    "a b.com", "intranet.corp",
])
async def test_a_bad_entry_is_refused_before_any_run_exists(make_api: ApiFactory, field: str, entry: str) -> None:
    api = await make_api()
    response = await api.client.post("/api/runs", json={"topic": TOPIC, field: ["example.com", entry]})
    assert response.status_code == 422
    assert field in response.text  # the message names the list the person has to fix
    assert (await api.client.get("/api/runs")).json()["items"] == []
    assert api.provider.calls == [] and api.search.queries == []


@pytest.mark.parametrize(("fields", "message"), [
    ({"allow_domains": ["a.com"], "block_domains": ["A.com"]}, "both the allowed and the blocked"),
    ({"allow_domains": [f"site{i}.com" for i in range(21)]}, "at most 20"),
    ({"block_domains": ["a.com", "a.com"]}, "listed twice"),
    ({"allow_domains": "example.com"}, "list"),  # a bare string is not a list
])
async def test_other_list_mistakes_are_refused(make_api: ApiFactory, fields: dict[str, Any], message: str) -> None:
    api = await make_api()
    response = await api.client.post("/api/runs", json={"topic": TOPIC, "require_plan_approval": False, **fields})
    assert response.status_code == 422 and message in response.text


async def test_an_allow_list_restricts_the_search_and_every_source(make_api: ApiFactory) -> None:
    api = await make_api()
    run = await _run(api, allow_domains=["example.com"])
    assert run["status"] in ("completed", "completed_with_warnings")
    assert {f[0] for f in api.search.filters} == {("example.com",)}  # the provider was asked to restrict
    urls = [s["url"] for s in run["result"]["sources"]]
    assert urls and all(u.startswith("https://example.com/") for u in urls)


async def test_an_allow_list_nothing_matches_ends_the_run_with_a_clear_gap_and_no_fallback(
    make_api: ApiFactory,
) -> None:
    api = await make_api()
    run = await _run(api, allow_domains=["only-this-site.org"])
    assert run["result"] is None or run["result"]["sources"] == []  # no silent fall-back to the open web
    notes = await _events(api, run["id"], "research_notes")
    assert notes and all(n.payload["sources"] == 0 for n in notes)
    assert all("allowed sites" in gap for n in notes for gap in n.payload["gaps"])
    filtered = await _events(api, run["id"], "domain_filtered")
    assert filtered and all(e.payload["reasons"] == ["not on your allowed sites"] for e in filtered)


async def test_a_block_list_removes_those_sites_and_says_so(make_api: ApiFactory) -> None:
    api = await make_api()
    run = await _run(api, block_domains=["example.com"])
    assert all(f[1] == ("example.com",) for f in api.search.filters)
    assert run["result"] is None or run["result"]["sources"] == []
    filtered = await _events(api, run["id"], "domain_filtered")
    assert filtered and all(e.payload["reasons"] == ["on your blocked sites"] for e in filtered)


async def test_the_operators_list_applies_to_every_run_and_cannot_be_allowed(make_api: ApiFactory) -> None:
    api = await make_api(blocked_domains=["Example.com"])
    run = await _run(api)
    assert all("example.com" in f[1] for f in api.search.filters)
    assert run["result"] is None or run["result"]["sources"] == []
    filtered = await _events(api, run["id"], "domain_filtered")
    assert filtered and all(e.payload["reasons"] == ["blocked by the server"] for e in filtered)

    refused = await api.client.post("/api/runs", json={"topic": TOPIC, "allow_domains": ["docs.example.com"]})
    assert refused.status_code == 422 and "this server blocks it" in refused.text


def test_the_operators_list_is_validated_at_startup() -> None:
    settings = Settings(_env_file=None, blocked_domains="a.com, B.org")  # type: ignore[call-arg]
    assert settings.blocked_domains == ["a.com", "b.org"]  # comma-separated, as in an environment variable
    with pytest.raises(ValidationError, match="BLOCKED_DOMAINS"):
        Settings(_env_file=None, blocked_domains=["https://a.com"])  # type: ignore[call-arg]
