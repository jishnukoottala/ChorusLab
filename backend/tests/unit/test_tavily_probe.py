"""scripts/tavily_probe.py: what it records, that it never leaks the key, how it stops (against a fake Tavily)."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from types import ModuleType

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SECRET = "tvly-test-secret-do-not-leak"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("tavily_probe", REPO_ROOT / "scripts" / "tavily_probe.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # @dataclass resolves string annotations through sys.modules
    spec.loader.exec_module(module)
    return module


probe = _load_script()


def _fake_tavily(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    if "nonexistent_param" in body:
        return httpx.Response(400, json={"detail": {"error": "unknown parameter"}})
    if body.get("include_domains") == ["example.invalid"]:
        return httpx.Response(200, json={"query": body["query"], "results": []})
    results = [{"url": "https://www.arxiv.org/abs/1", "title": "a", "content": "x" * 50, "score": 0.91},
               {"url": "https://medium.com/p/2", "title": "b", "content": "y" * 20, "score": 0.55},
               {"url": "https://notmedium.com/p/3", "title": "c", "content": "z", "score": 0.20}]
    return httpx.Response(200, json={"query": body["query"], "results": results, "response_time": 0.5},
                          headers={"x-test": "1", "set-cookie": "session=abc"})


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", SECRET)


def _client(handler=_fake_tavily) -> httpx.Client:  # type: ignore[no-untyped-def]
    return httpx.Client(transport=httpx.MockTransport(handler))


def _eval_db(path: Path, queries: list[str]) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute("create table run_events (type text, payload json)")
        for query in queries:
            conn.execute("insert into run_events values ('tool_call', ?)",
                         (json.dumps({"tool": "tavily_search", "args": {"query": query}}),))
        conn.execute("insert into run_events values ('tool_call', ?)",
                     (json.dumps({"tool": "page_fetch", "args": {"url": "https://x.test"}}),))


def test_dry_run_sends_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError("a dry run must not call Tavily")

    assert probe.main(["--max-real-queries", "0"], client=_client(refuse)) == 0
    assert "Dry run" in capsys.readouterr().out


def test_real_queries_come_only_from_search_calls_and_are_reproducible(tmp_path: Path) -> None:
    db = tmp_path / "eval.db"
    _eval_db(db, [f"query {i}" for i in range(10)])
    first, second = probe.real_queries(db, 4), probe.real_queries(db, 4)
    assert first == second and len(first) == 4
    assert all(q.startswith("query ") for q in first)  # the page_fetch row never becomes a query
    assert probe.real_queries(tmp_path / "missing.db", 4) == []


def test_run_records_everything_and_never_the_key(tmp_path: Path) -> None:
    db, out = tmp_path / "eval.db", tmp_path / "out"
    _eval_db(db, ["alpha query", "beta query"])
    code = probe.main(["--run", "--db", str(db), "--out", str(out), "--delay", "0"], client=_client())
    assert code == 0
    records = [json.loads(line) for line in (out / "calls.jsonl").read_text().splitlines()]
    assert {r["group"] for r in records} == {"queries", "controls", "params"}
    assert all("set-cookie" not in r["headers"] for r in records)
    assert any(r["status"] == 400 for r in records)  # the unknown-parameter test is recorded, not fatal
    assert (out / "scores.csv").read_text().splitlines()[0].startswith("call,group,rank,score")
    for produced in out.iterdir():
        assert SECRET not in produced.read_text()


def test_summary_reports_filter_violations_and_empty_results(tmp_path: Path) -> None:
    out = tmp_path / "out"
    probe.main(["--run", "--max-real-queries", "0", "--out", str(out), "--delay", "0"], client=_client())
    summary = (out / "summary.md").read_text()
    # the fake ignores include_domains: 2 of 3 hosts (medium, notmedium) are outside [arxiv, wikipedia]
    assert "2 of 3 results OUTSIDE the list" in summary
    # exclude medium.com: only medium.com itself is inside; notmedium.com must NOT be treated as a subdomain
    assert "exclude_domains ['medium.com', 'reddit.com']: 1 of 3 results INSIDE" in summary
    assert "p_include_nothing_matches" in summary and "0 results" in summary
    assert "error body" in summary  # the 400 is shown with its body


@pytest.mark.parametrize("host, domain, expected", [
    ("www.example.com", "example.com", True), ("example.com", "example.com", True),
    ("notexample.com", "example.com", False), ("example.com.evil.io", "example.com", False),
    ("a.b.example.com", "EXAMPLE.com.", True),
])
def test_domain_matching_respects_label_boundaries(host: str, domain: str, expected: bool) -> None:
    assert probe.matches(host, domain) is expected


def test_a_rejected_key_stops_the_run_after_the_first_call(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    calls = []

    def deny(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(401, json={"detail": "bad key"})

    out = tmp_path / "out"
    code = probe.main(["--run", "--max-real-queries", "0", "--out", str(out), "--delay", "0"], client=_client(deny))
    assert code == 1 and len(calls) == 1
    assert "rejected the API key" in capsys.readouterr().err


def test_no_network_gives_an_actionable_message(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    code = probe.main(["--run", "--max-real-queries", "0", "--out", str(tmp_path / "o"), "--delay", "0"],
                      client=_client(unreachable))
    assert code == 1
    assert "VPN" in capsys.readouterr().err
