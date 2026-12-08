"""Probe Tavily's search API from a machine that can reach it, and record everything for later analysis.

    uv run --project backend python scripts/tavily_probe.py        # DRY RUN: lists calls and credits, sends nothing
    uv run --project backend python scripts/tavily_probe.py --run  # sends them and records the responses

What it answers (plan item P-1): what a response really looks like, how `score` is distributed (so a cutoff can be
chosen from data), whether `include_domains` / `exclude_domains` / `topic` / `time_range` are accepted and honoured,
what an empty or invalid request returns, and how many results Tavily will give.

Queries: up to N real queries that the system itself sent in the recorded evaluation (eval/results/full-1), plus three
controls (broad, obscure, nonsense), plus about ten parameter tests on one fixed query.

Everything lands in eval/results/tavily-probe/<timestamp>/ (git-ignored):
    calls.jsonl   one JSON line per call: request, HTTP status, latency, response headers, FULL response body
    scores.csv    one row per returned result: call, rank, score, domain, url, snippet length
    summary.md    the digest to read first and to share
The API key is read from .env exactly as the backend does, is never printed, and is checked never to be in any output.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sqlite3
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from research_team.config import REPO_ROOT, Settings
from research_team.tools.search import TAVILY_URL

DEFAULT_DB = REPO_ROOT / "eval" / "results" / "full-1" / "eval.db"
OUT_ROOT = REPO_ROOT / "eval" / "results" / "tavily-probe"
PARAM_QUERY = "how do vector databases index embeddings HNSW"
CONTROLS = {
    "broad": "artificial intelligence",
    "obscure": "effect of lunar phase on hedgehog hibernation in Estonia",
    "nonsense": "zxqv blorptangle quux 8841",
}
BASE = {"max_results": 10, "search_depth": "basic"}
CREDITS = {"basic": 1, "advanced": 2}  # ASSUMED prices: compare your Tavily dashboard usage before and after
DROPPED_HEADERS = {"set-cookie", "authorization"}


class ProbeStop(Exception):
    """Something that makes continuing pointless (bad key, rate limit, no network)."""


@dataclass(frozen=True)
class Call:
    name: str
    group: str  # queries | controls | params
    body: dict[str, Any]


def real_queries(db: Path, limit: int, seed: int = 7) -> list[str]:
    """A reproducible sample of the queries the system really sent to Tavily."""
    if limit <= 0 or not db.exists():
        return []
    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "select json_extract(payload, '$.args.query') from run_events "
            "where type = 'tool_call' and json_extract(payload, '$.tool') = 'tavily_search'"
        ).fetchall()
    queries = sorted({query for (query,) in rows if query})
    random.Random(seed).shuffle(queries)  # noqa: S311 (a reproducible sample, not security)
    return queries[:limit]


def build_calls(queries: list[str], with_advanced: bool) -> list[Call]:
    calls = [Call(f"q{i:02d}", "queries", {**BASE, "query": q}) for i, q in enumerate(queries, start=1)]
    calls += [Call(f"c_{name}", "controls", {**BASE, "query": q}) for name, q in CONTROLS.items()]
    variants: dict[str, dict[str, Any]] = {
        "p_baseline": {},
        "p_max20": {"max_results": 20},
        "p_include": {"include_domains": ["arxiv.org", "wikipedia.org"]},
        "p_exclude": {"exclude_domains": ["medium.com", "reddit.com"]},
        "p_include_and_exclude_same": {"include_domains": ["github.com", "wikipedia.org"],
                                       "exclude_domains": ["wikipedia.org"]},
        "p_include_nothing_matches": {"include_domains": ["example.invalid"]},
        "p_include_url_not_host": {"include_domains": ["https://arxiv.org/abs/"]},
        "p_topic_news": {"topic": "news"},
        "p_time_range_year": {"time_range": "year"},
        "p_unknown_param": {"nonexistent_param": 1},
    }
    if with_advanced:
        variants["p_advanced_depth"] = {"search_depth": "advanced"}
    calls += [Call(name, "params", {**BASE, "query": PARAM_QUERY, **extra}) for name, extra in variants.items()]
    return calls


def estimate_credits(calls: list[Call]) -> int:
    return sum(CREDITS.get(c.body.get("search_depth", "basic"), 1) for c in calls)


def run_probe(
    calls: list[Call], client: httpx.Client, api_key: str, out_dir: Path, delay: float
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    with (out_dir / "calls.jsonl").open("w", encoding="utf-8") as sink:
        for index, call in enumerate(calls, start=1):
            started = time.perf_counter()
            try:
                response = client.post(TAVILY_URL, json=call.body, headers={"Authorization": f"Bearer {api_key}"})
            except httpx.TransportError as exc:
                raise ProbeStop(
                    f"Could not reach api.tavily.com ({type(exc).__name__}). A VPN or proxy may be "
                    "blocking it: use a network that allows it and run again."
                ) from exc
            try:
                body: Any = response.json()
            except ValueError:
                body = {"_non_json_text": response.text[:2_000]}
            record = {
                "name": call.name, "group": call.group, "request": call.body, "status": response.status_code,
                "elapsed_ms": round((time.perf_counter() - started) * 1000),
                "headers": {k: v for k, v in response.headers.items() if k.lower() not in DROPPED_HEADERS},
                "response": body,
            }
            line = json.dumps(record, ensure_ascii=False)
            if api_key in line:
                raise ProbeStop("The API key appeared in a response; refusing to record it.")
            sink.write(line + "\n")
            sink.flush()  # an interrupted run keeps what it already recorded
            records.append(record)
            print(f"[{index}/{len(calls)}] {call.name:<28} HTTP {response.status_code}  {record['elapsed_ms']} ms")
            if response.status_code in (401, 403):
                raise ProbeStop("Tavily rejected the API key (401/403). Check TAVILY_API_KEY in .env.")
            if response.status_code == 429:
                raise ProbeStop("Tavily rate limit or plan limit reached (429). What was recorded so far is kept.")
            time.sleep(delay)
    return records


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def matches(host: str, domain: str) -> bool:
    """Label-boundary suffix match: example.com matches www.example.com but not notexample.com."""
    domain = domain.lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


def results_of(record: dict[str, Any]) -> list[dict[str, Any]]:
    body = record["response"]
    items = body.get("results") if isinstance(body, dict) else None
    return items if isinstance(items, list) else []


def scores_of(record: dict[str, Any]) -> list[float]:
    return [float(r["score"]) for r in results_of(record) if isinstance(r.get("score"), (int, float))]


def write_scores_csv(records: list[dict[str, Any]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["call", "group", "rank", "score", "domain", "url", "snippet_chars"])
        for record in records:
            for rank, item in enumerate(results_of(record), start=1):
                url = item.get("url", "")
                writer.writerow([record["name"], record["group"], rank, item.get("score"), host_of(url), url,
                                 len(item.get("content") or "")])


def adherence_lines(record: dict[str, Any]) -> list[str]:
    request, items = record["request"], results_of(record)
    hosts = [host_of(item.get("url", "")) for item in items]
    lines = []
    if request.get("include_domains"):
        outside = [h for h in hosts if not any(matches(h, d) for d in request["include_domains"])]
        names = f" -> {', '.join(sorted(set(outside)))}" if outside else ""
        lines.append(f"include_domains {request['include_domains']}: {len(outside)} of {len(hosts)} results "
                     f"OUTSIDE the list{names}")
    if request.get("exclude_domains"):
        inside = [h for h in hosts if any(matches(h, d) for d in request["exclude_domains"])]
        names = f" -> {', '.join(sorted(set(inside)))}" if inside else ""
        lines.append(f"exclude_domains {request['exclude_domains']}: {len(inside)} of {len(hosts)} results "
                     f"INSIDE the list{names}")
    return lines


def summarize(records: list[dict[str, Any]], started: datetime) -> str:
    ok = [r for r in records if r["status"] == 200]
    top_keys = sorted({k for r in ok if isinstance(r["response"], dict) for k in r["response"]})
    item_keys = sorted({k for r in ok for item in results_of(r) for k in item})
    lines = [f"# Tavily probe {started:%Y-%m-%d %H:%M}", "",
             f"{len(records)} calls, {len(ok)} answered HTTP 200. Median latency "
             f"{statistics.median(r['elapsed_ms'] for r in records):.0f} ms.", "",
             "## Response shape", f"- top-level keys: {top_keys}", f"- keys of each result: {item_keys}",
             f"- response headers seen: {sorted({k for r in records for k in r['headers']})}", "",
             "## Score distribution (queries and controls, basic depth, 10 results each)", "",
             "| call | kind | query | n | top | median | lowest | top minus lowest |",
             "|---|---|---|---|---|---|---|---|"]
    scored = [r for r in ok if r["group"] in ("queries", "controls")]
    for r in scored:
        s = scores_of(r)
        if s:
            lines.append(f"| {r['name']} | {r['group']} | {r['request']['query'][:48]} | {len(s)} | {max(s):.3f} | "
                         f"{statistics.median(s):.3f} | {min(s):.3f} | {max(s) - min(s):.3f} |")
    every = [x for r in scored for x in scores_of(r)]
    if len(every) >= 2:
        cuts = statistics.quantiles(every, n=10)
        quartiles = statistics.quantiles(every, n=4)
        lines += ["", f"All {len(every)} scores: min {min(every):.3f}, p10 {cuts[0]:.3f}, p25 {quartiles[0]:.3f}, "
                      f"median {statistics.median(every):.3f}, p75 {quartiles[2]:.3f}, "
                      f"p90 {cuts[8]:.3f}, max {max(every):.3f}"]
    by_rank: dict[int, list[float]] = {}
    for r in scored:
        for rank, score in enumerate(scores_of(r), start=1):
            by_rank.setdefault(rank, []).append(score)
    medians = ", ".join(f"#{k}={statistics.median(v):.3f}" for k, v in sorted(by_rank.items()))
    lines += ["", f"Median score by rank: {medians}", "", "## Parameter tests (one fixed query)", "",
              f"Query: `{PARAM_QUERY}`", ""]
    for r in (r for r in records if r["group"] == "params"):
        extra = {k: v for k, v in r["request"].items() if k not in BASE and k != "query"} or "(baseline)"
        n = len(results_of(r))
        detail = "" if r["status"] == 200 else f"  error body: {json.dumps(r['response'])[:300]}"
        lines.append(f"- **{r['name']}** {extra} -> HTTP {r['status']}, {n} results{detail}")
        lines += [f"  - {line}" for line in adherence_lines(r)]
    failed = [r for r in records if r["status"] != 200 and r["group"] != "params"]
    if failed:
        lines += ["", "## Unexpected failures"]
        lines += [f"- {r['name']}: HTTP {r['status']} {json.dumps(r['response'])[:300]}" for r in failed]
    lines += ["", "Share this file and `calls.jsonl` (full bodies) to continue the analysis."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="actually send the calls (spends Tavily credits)")
    parser.add_argument("--max-real-queries", type=int, default=20, help="recorded evaluation queries to replay")
    parser.add_argument("--with-advanced", action="store_true", help="also test search_depth=advanced (~2 credits)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="evaluation database to take real queries from")
    parser.add_argument("--out", type=Path, default=None, help="output directory (default: a timestamped folder)")
    parser.add_argument("--delay", type=float, default=0.4, help="seconds between calls")
    args = parser.parse_args(argv)

    key = Settings().tavily_api_key
    if key is None:
        print("TAVILY_API_KEY is not set in .env", file=sys.stderr)
        return 2
    queries = real_queries(args.db, args.max_real_queries)
    calls = build_calls(queries, args.with_advanced)
    groups = {g: sum(c.group == g for c in calls) for g in ("queries", "controls", "params")}
    print(f"Planned: {groups['queries']} real queries (from {args.db.name if queries else 'none found'}), "
          f"{groups['controls']} controls, {groups['params']} parameter tests = {len(calls)} calls, "
          f"about {estimate_credits(calls)} credits (assumed 1 per basic search).")
    if not args.run:
        print("Dry run: nothing was sent. Add --run to send them.")
        return 0

    started = datetime.now()
    out_dir = args.out or OUT_ROOT / started.strftime("%Y%m%d-%H%M%S")
    http = client or httpx.Client(timeout=30)
    records: list[dict[str, Any]] = []
    try:
        records = run_probe(calls, http, key.get_secret_value(), out_dir, args.delay)
    except ProbeStop as stop:
        print(f"\nSTOPPED: {stop}", file=sys.stderr)
        records = [json.loads(line) for line in (out_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()] \
            if (out_dir / "calls.jsonl").exists() else []
        if not records:
            return 1
    finally:
        if client is None:
            http.close()
    write_scores_csv(records, out_dir / "scores.csv")
    (out_dir / "summary.md").write_text(summarize(records, started), encoding="utf-8")
    print(f"\nRecorded {len(records)} calls in {out_dir}\nRead first: {out_dir / 'summary.md'}")
    return 0 if len(records) == len(calls) else 1


if __name__ == "__main__":
    sys.exit(main())
