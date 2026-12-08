"""Allowed and blocked sites (ADR-007, T-63): validation, matching, and the search request."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from research_team.agents.researcher import gather_sources
from research_team.agents.schemas import SubQuestion
from research_team.core.domains import (
    MAX_DOMAINS_PER_LIST,
    DomainError,
    DomainPolicy,
    host_of,
    normalise_domain,
    normalise_list,
)
from research_team.core.errors import ToolError
from research_team.tools.search import TAVILY_URL, TavilySearch
from tests.agent_fakes import FakeFetcher, make_deps
from tests.fakes import make_ctx

VALID = [
    ("example.com", "example.com"),
    ("  ARXIV.org ", "arxiv.org"),                      # surrounding space and case are tidied, nothing else
    ("docs.python.org", "docs.python.org"),
    ("bbc.co.uk", "bbc.co.uk"),
    ("nih.gov", "nih.gov"),
    ("a-b.example.org", "a-b.example.org"),
    ("bücher.de", "xn--bcher-kva.de"),                  # international names become punycode
    ("xn--bcher-kva.de", "xn--bcher-kva.de"),
    ("3m.com", "3m.com"),
]
INVALID = [
    "",
    "   ",
    "https://arxiv.org",              # a URL, not a domain
    "arxiv.org/abs/1234",             # a path
    "arxiv.org:443",                  # a port
    "user@arxiv.org",
    "*.arxiv.org",                    # wildcards are not supported (subdomains already match)
    "arxiv.org.",                     # trailing dot
    "arxiv .org",
    "arxiv.org,wikipedia.org",        # two in one entry
    "localhost",                      # one label
    "com",
    "example.invalid",                # reserved ending
    "intranet.corp",
    "printer.local",
    "service.internal",
    "foo.example",
    "router.home.arpa",
    "192.168.1.1",                    # an address, not a name
    "1.2.3.4",
    "-bad.example.com",
    "bad-.example.com",
    "exa_mple.com",
    "a" * 64 + ".com",               # a part over 63 characters
    ("a" * 60 + ".") * 5 + "com",    # over 253 characters
    "example.c",                      # one-letter ending
    "example.c0m",
    "\u202eexample.com",              # a hidden bidi character
]


@pytest.mark.parametrize(("given", "canonical"), VALID)
def test_valid_domains_are_accepted_and_canonicalised(given: str, canonical: str) -> None:
    assert normalise_domain(given) == canonical


@pytest.mark.parametrize("bad", INVALID, ids=[repr(b)[:30] for b in INVALID])
def test_anything_else_is_refused_with_a_message(bad: str) -> None:
    with pytest.raises(DomainError) as refused:
        normalise_domain(bad)
    assert str(refused.value)  # tells the person what to type instead


def test_a_url_is_refused_not_repaired() -> None:
    with pytest.raises(DomainError, match="bare domain"):
        normalise_domain("https://arxiv.org/abs/")


def test_lists_are_limited_and_duplicates_are_refused() -> None:
    assert normalise_list(["a.com", "b.com"], "allow_domains") == ["a.com", "b.com"]
    with pytest.raises(DomainError, match="allow_domains: at most 20"):
        normalise_list([f"site{i}.com" for i in range(MAX_DOMAINS_PER_LIST + 1)], "allow_domains")
    with pytest.raises(DomainError, match="listed twice"):
        normalise_list(["a.com", "A.com"], "block_domains")
    with pytest.raises(DomainError, match="block_domains: 'x' needs"):
        normalise_list(["x"], "block_domains")  # the operator's setting is named in the message
    with pytest.raises(DomainError) as unnamed:
        normalise_list(["x"])
    assert str(unnamed.value).startswith("'x' needs")  # the API names the field itself, so no prefix here


@pytest.mark.parametrize(("url", "host"), [
    ("https://Docs.Python.org/3/", "docs.python.org"),
    ("https://example.com:8443/a", "example.com"),
    ("https://user:pw@example.com/", "example.com"),
    ("https://example.com./x", "example.com"),
    ("https://bücher.de/x", "xn--bcher-kva.de"),
    ("not a url", None),
    ("mailto:someone@example.com", None),
])
def test_host_of_a_url(url: str, host: str | None) -> None:
    assert host_of(url) == host


ALLOW = DomainPolicy(allow=("python.org", "arxiv.org"))


@pytest.mark.parametrize(("url", "ok"), [
    ("https://python.org/", True),
    ("https://docs.python.org/3/", True),          # a subdomain of an allowed domain
    ("https://notpython.org/", False),             # a mere suffix is not a subdomain
    ("https://python.org.evil.example/", False),   # the allowed name inside another host
    ("https://evil.example/python.org", False),    # in the path, not the host
    ("https://evil.example/?u=https://python.org", False),
    ("https://user@python.org@evil.example/", False),
    ("not a url", False),
])
def test_an_allow_list_matches_on_label_boundaries_only(url: str, ok: bool) -> None:
    assert (ALLOW.refusal(url) is None) is ok


def test_block_beats_allow_and_the_operator_beats_both() -> None:
    policy = DomainPolicy(allow=("example.com",), block=("ads.example.com",), operator_block=("example.com",))
    assert policy.refusal("https://example.com/") == "blocked by the server"          # the operator wins over the allow
    mixed = DomainPolicy(allow=("example.com",), block=("ads.example.com",))
    assert mixed.refusal("https://www.example.com/") is None
    assert mixed.refusal("https://ads.example.com/") == "on your blocked sites"       # block wins over the allow
    assert mixed.refusal("https://other.org/") == "not on your allowed sites"


def test_an_empty_policy_permits_everything_and_is_not_restricted() -> None:
    open_policy = DomainPolicy()
    assert open_policy.refusal("https://anything.example.org/") is None and not open_policy.restricted
    assert DomainPolicy(allow=("a.com",)).restricted


def test_the_search_filters_combine_the_lists() -> None:
    policy = DomainPolicy(allow=("a.com", "ads.b.com"), block=("ads.b.com",), operator_block=("evil.org", "ads.b.com"))
    assert policy.include == ("a.com",)                          # a blocked site is never offered as an include
    assert policy.exclude == ("evil.org", "ads.b.com")           # no duplicates, operator first


# --- the search request ---------------------------------------------------------------------


@respx.mock
async def test_the_tavily_request_carries_the_lists_only_when_there_are_some() -> None:
    route = respx.post(TAVILY_URL).mock(return_value=httpx.Response(200, json={"results": []}))
    async with httpx.AsyncClient() as client:
        search = TavilySearch("k", client, timeout=2, attempts=1)
        await search.search("q", 5)
        await search.search("q", 5, include_domains=("arxiv.org",), exclude_domains=("medium.com", "reddit.com"))
    plain, filtered = (json.loads(c.request.content) for c in route.calls)
    assert "include_domains" not in plain and "exclude_domains" not in plain
    assert filtered["include_domains"] == ["arxiv.org"] and filtered["exclude_domains"] == ["medium.com", "reddit.com"]
    assert filtered["max_results"] == 5 and filtered["search_depth"] == "basic"


@respx.mock
async def test_a_tavily_400_on_the_site_filter_says_so_instead_of_looking_like_no_results() -> None:
    respx.post(TAVILY_URL).mock(return_value=httpx.Response(400, text="All domains in include_domains are invalid"))
    async with httpx.AsyncClient() as client:
        with pytest.raises(ToolError, match="rejected the site filter") as refused:
            await TavilySearch("k", client, timeout=2, attempts=3).search("q", 5, include_domains=("x.zz",))
    assert refused.value.retryable is False


# --- enforcement in the researcher ------------------------------------------------------------


async def test_gather_sources_applies_the_policy_before_fetching_and_after_redirects() -> None:
    class RecordingFetcher(FakeFetcher):
        def __init__(self) -> None:
            self.urls: list[str] = []

        async def fetch(self, url: str):  # type: ignore[no-untyped-def]
            self.urls.append(url)
            page = await super().fetch(url)
            if url.endswith("/0"):  # pretend this one redirected to another site
                return type(page)("https://elsewhere.org/final", page.title, page.text, page.content_hash, (), False)
            return page

    ctx, emitter = make_ctx()
    ctx.domains = DomainPolicy(allow=("example.com",))
    deps, _, search = make_deps(ctx, respond=lambda r: "{}")
    deps.fetcher = recorder = RecordingFetcher()
    sub = SubQuestion(id="q1", question="Q?", search_queries=["heat pumps"], rationale="why")
    sources = await gather_sources(deps, sub)

    assert search.filters == [(("example.com",), ())]  # the provider was asked, too
    assert [s.url for s in sources] == ["https://example.com/heat-pumps/1"]  # the redirected-away page is dropped
    assert all(u.startswith("https://example.com/") for u in recorder.urls)
    [event] = emitter.of_type("domain_filtered")
    assert event.payload["reasons"] == ["not on your allowed sites"] and event.payload["urls"] == ["https://elsewhere.org/final"]


async def test_results_outside_the_allowed_sites_are_never_fetched() -> None:
    class Recording(FakeFetcher):
        urls: list[str] = []

        async def fetch(self, url: str):  # type: ignore[no-untyped-def]
            Recording.urls.append(url)
            return await super().fetch(url)

    ctx, emitter = make_ctx()
    ctx.domains = DomainPolicy(allow=("nowhere-in-the-results.org",))  # nothing the fake search returns matches
    deps, _, _ = make_deps(ctx, respond=lambda r: "{}")
    deps.fetcher = Recording()
    Recording.urls = []
    assert await gather_sources(deps, SubQuestion(id="q1", question="Q?", search_queries=["x"], rationale="r")) == []
    assert Recording.urls == []  # no request went to a site the person did not allow
    assert emitter.of_type("domain_filtered")[0].payload["count"] == 2
