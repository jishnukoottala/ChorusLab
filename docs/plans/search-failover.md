# Plan: a backup search provider when Tavily fails

**Status: proposed 2026-12-14, waiting on the owner's answers in section 11. No code until approved.** Backlog rows are T-95 to T-103
in `docs/PROGRESS.md` section 5 (they replace T-23). Decision record: ADR-010 (proposed). Risk: R-21. Requirements: NFR-03, NFR-04
(extended to search), NFR-16.

---

## 1. How to resume (read this first)

1. Check the owner has answered section 11 (session log in `docs/PROGRESS.md`). If not, do not write code.
2. Build in this order: T-95 (interface and fields), T-96 (second adapter), T-97 (search gateway with failover), T-98 (pricing and
   budget), T-99 (trace, health, run page), then T-100 (live probe) and T-101 (eval). T-102 and T-103 are optional.
3. Orient: `git log --oneline -5`, `grep -n "T-9[5-9]\|T-10[0-3]" docs/PROGRESS.md`, then this file, then `tools/search.py`,
   `agents/researcher.py` (`gather_sources`), `llm/gateway.py` (the pattern to mirror) and `core/circuit_breaker.py`.

## 2. Why this exists

Tavily is the only search provider (R-21). If it is down, rate limited (HTTP 429), out of credit (HTTP 432 plan limit, 433
pay-as-you-go limit) or the key is wrong (401), every researcher finds nothing and the run ends with gaps or `failed`. Search is also
the biggest single cost line: 43% of a run (8.1 searches at $0.008, `docs/COST_MODEL.md`). The LLM side already survives a vendor
outage through `LLMGateway`; search has no equivalent.

## 3. Verified facts (code, 2026-12-14, `main` at `42e4922`)

- `tools/search.py`: a `SearchProvider` Protocol (`name`, `search(query, max_results, include_domains, exclude_domains)`) and one
  adapter, `TavilySearch`, over plain httpx. `SearchResult` has `url`, `title`, `snippet`, `score` (Tavily 0 to 1).
- Retries: 3 attempts on transport errors, 429 and 5xx (`retry_async`). 401, 432 and 433 fall into the generic `>= 400` branch: not
  retried, and nothing else happens. There is no circuit breaker and no second provider.
- `container.py` builds `TavilySearch` if `TAVILY_API_KEY` is set, otherwise `UnconfiguredSearch` (fails every call).
  `search_configured` feeds `/api/system/status` readiness and the eval CLI.
- `agents/researcher.py` `gather_sources`: for each of a sub-question's (up to 2) queries, calls the provider through
  `ToolInstrumentation.run` with the hard-coded tool name `tavily_search`, dedupes by URL keeping the higher `score`, then **sorts
  all hits by `score`** and keeps the top `MAX_SOURCES_PER_QUESTION` (4) after the domain-list check. So ranking depends on the
  score being comparable across hits.
- The tool name `tavily_search` is also the pricing key (`config/pricing.yaml` `tools.tavily_search: 0.008`) and the search line in
  `cost_estimate.py` (`SEARCH_TOOL`) and `scripts/cost_model.py`. `ToolInstrumentation` reserves the tool's price before the call and
  charges it even on failure.
- Domain lists (ADR-007): passed to Tavily as a hint, then **enforced in our code** before fetch and on the post-redirect URL. An
  empty allow-list result becomes a gap shown to the user. So a backup that cannot filter by domain is still safe, but with an
  allow-list it would return mostly refused hits, which means an empty result.
- Planned score funnel (T-65 to T-68): T-66 is an absolute floor on Tavily scores (0.5, from the 2026-12-07 probe). That number only
  means something for Tavily.

## 4. Options compared (prices checked 2026-12-14; verify before signing up)

Bing Web Search API was retired on 2025-08-11. Google's Custom Search JSON API is closed to new customers and shuts down on
2027-01-01; its replacement (Vertex AI Search, now Agent Search) searches your own sites, and full-web search has no public price.
Both are out.

| | Tavily (today) | **Exa** | **Brave Search API** | Firecrawl | Serper | SearXNG (self-hosted) |
|---|---|---|---|---|---|---|
| What it is | Search API built for agents | Own neural web index, built for agents | Own independent web index | Scraping platform with a search endpoint (index not disclosed) | Google results, scraped and resold | Meta-search over other engines |
| Price per 1,000 searches | $8 pay-as-you-go ($5 to $7.50 on plans) | $4 (`lite`), $7 (`auto`/`fast`); page text extra, $1 per 1,000 pages | $5 | 2 credits per search of up to 10 results: about $7.60 on Hobby ($19 for 5,000 credits), $2 on Standard ($99 for 100,000); page content +1 credit a page | $0.30 to $1.00 | Hosting only |
| Free allowance | 1,000 credits a month, no card | $10 a month (up to 2,500 `lite` searches), resets monthly, no card | $5 credit a month (about 1,000 searches) | 1,000 credits a month (about 500 searches), resets, no card; free accounts get HTTP 402 when used up | 2,500 searches once; paid credits expire in 6 months | n/a |
| Rate limit | 100/min free, 1,000/min paid | Not stated for free; 50/s on Growth | 50/s | **10 searches a minute and 2 concurrent on free**; 5 concurrent on Hobby | Not stated | Upstream engines block datacentre IPs |
| Native include/exclude domains | Yes (lists) | **Yes, up to 1,200 each, wildcards and paths** | Only `site:` operators in the query (experimental, no `-site:`) | Yes, `includeDomains` or `excludeDomains`, **not both in one call** (hostnames only) | `site:` operators in the query | Per-engine, unreliable |
| Relevance score in results | Yes, 0 to 1, calibrated by our probe | No (rank only) | No (rank only) | No (rank only) | No (position only) | No |
| Snippet | `content`, median 1,210 chars | `highlights` or `text` on request | `description` plus optional `extra_snippets` | `description`, plus highlights; can return the full page as Markdown (`scrapeOptions`) | `snippet`, short | Short |
| Published date | Rare (7 of 230) | `publishedDate` (estimated) | `page_age` / `age` | Not documented for web results (news only); `tbs` filters by date | `date` sometimes | Sometimes |
| Licence / terms risk | Commercial API | Commercial API | Commercial API, own index | Commercial API (open-source core is AGPL-3.0; the hosted API is what we would use) | Resells Google results: terms risk is the vendor's, but outages follow Google's anti-bot changes | AGPL-3.0 (fine as a separate service); the real risk is upstream blocking |
| Independent of Tavily's failure? | n/a | Yes | Yes | Yes | Yes | Yes |
| Fits our free Render backend? | Yes (HTTP) | Yes (HTTP) | Yes (HTTP) | Yes (HTTP) | Yes (HTTP) | No: needs its own always-on host |

Sources: Tavily credits and errors (docs.tavily.com, help.tavily.com), Exa pricing and search reference (exa.ai/docs), Brave pricing
and operators (api-dashboard.search.brave.com), Firecrawl billing, pricing and search reference (docs.firecrawl.dev, firecrawl.dev/pricing, checked 2026-12-15), Serper pricing (apiserpent.com summary of serper.dev, checked 2026-12-04), SearXNG
rate-limit behaviour (ssdnodes.com), Google and Bing status (firecrawl.dev, learn.microsoft.com). Unmeasured: result quality for our
topics. Section 9 says how to measure it before relying on any of them.

## 5. Recommendation

**Exa as the backup, Brave as an optional third provider.** Reasons, in order of weight:

1. **Domain lists work natively.** ADR-007 lets a run say "only these sites". Exa takes the same lists as Tavily (and more), so an
   allow-listed run still gets results after failover. Brave and Serper would need `site:` operators pasted into the query, which
   Brave calls experimental and which has no reliable block form. Our own check would still keep the run safe, but the run would
   mostly come back empty.
2. **The free tier covers a backup's job.** $10 a month resets, no card: up to 2,500 `lite` searches. A backup that only runs
   during a Tavily outage will rarely spend it. At about 8 searches a run, that is around 300 runs of cover a month.
3. **Cheaper than Tavily per search** ($4 to $7 against $8), so failover never costs more than the normal path.
4. **Published dates**, which the report check (ADR-009 part B, source age) can use. Tavily rarely sends them.
5. Brave is the better pick if the owner wants an **independent index with no AI-company dependency**, or if Exa's `lite` mode turns
   out to drop domain filters (open question Q-3). It is a small adapter, so it can be a third link in the chain later (T-102).

**Firecrawl (asked about 2026-12-15): a close second, and the better pick if page fetching is also to be fixed.** Its search has
native domain lists and a monthly free tier, so it would work as the backup. It loses to Exa for this job on three points: the free
tier is about 500 searches against Exa's up to 2,500; the free plan allows only 10 searches a minute and 2 at once, and one run
fires about 8 searches from up to 5 researchers in parallel, so a failover burst would hit HTTP 429; and allow and block lists
cannot go in the same call (we would send the allow-list and keep enforcing the block list in our code, which ADR-007 already
does). Its real strength is different: it can return each result's full page as clean Markdown (`scrapeOptions`, +1 credit a page),
which could replace our own fetcher where it fails. Failed fetches were about a third of attempts (search-control plan, D-7), a
bigger loss than search outages. That is a separate decision (open question Q-9), not part of the backup.

Not recommended: **Serper** (cheapest, but rank-only results, short snippets, credits expire, and it depends on scraping Google);
**SearXNG** (needs its own server, and Google and others block datacentre IPs, so it fails exactly when you need it);
**Google / Bing** (closed or retired).

## 6. Design

### 6.1 Provider interface (T-95)

Keep `SearchProvider` and `SearchResult` in `tools/search.py`, widen the result:

```python
@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str
    score: float | None = None   # provider relevance; None when the provider gives none (Exa, Brave)
    rank: int = 0                # 1-based position in this provider's answer to this query
    provider: str = ""           # "tavily", "exa", ...
    published: str | None = None # raw date text as the provider gave it
```

Adapters raise one error type with a **kind**, mirroring `ProviderErrorKind` in `llm/base.py`:

| Kind | Tavily | Exa / Brave (to confirm in T-100) | Failover? | Breaker effect |
|---|---|---|---|---|
| `transient` | transport error, 5xx | same | Yes, after own retries | counts as a failure |
| `rate_limited` | 429 | 429 | Yes, at once (no retry storm) | counts as a failure |
| `quota` | 432, 433 | 402 or 429 with quota text | Yes | opens for a long cooldown (`SEARCH_QUOTA_COOLDOWN_SECONDS`, default 3,600) |
| `auth` | 401 | 401, 403 | Yes | opens for the long cooldown; logged as a config error |
| `bad_request` | 400 (for example an invalid domain suffix) | 400 | **No**: the next provider would refuse the same input; shown to the user as today | none |

Each adapter maps its own field names to `SearchResult` and its own domain parameters. A provider that cannot filter by domain
says so (`supports_domain_filters = False`), and the gateway skips it for runs with an allow-list (section 6.2).

### 6.2 Search gateway with failover and breaker (T-97)

New `tools/search_gateway.py`, a small sibling of `LLMGateway` (search is not an LLM, so it stays out of `llm/`):

- Ordered chain from `SEARCH_PROVIDER_ORDER` (default `tavily,exa`). A provider with no key is not built, as with `LLM_PROVIDER_ORDER`.
- Per provider: `CircuitBreaker` (reuse `core/circuit_breaker.py`; threshold 3, cooldown 30 s, plus the long cooldown for quota and
  auth), and the existing bounded retry inside the adapter for `transient` only.
- For each call: skip providers whose breaker is open; skip providers without domain filters when the run has an allow-list; try the
  next on a failover kind; stop on `bad_request`.
- Emits a `search_failover` trace event (`from`, `to`, `error_kind`, `query` id, never the API key) like `llm_failover`.
- `health()` returns each provider's breaker state for `/api/system/status`. `search_configured` becomes "at least one provider built".
- **Sticky per sub-question (recommended):** once a sub-question has failed over, its remaining query uses the same provider, so the
  hits of one sub-question come from one provider and stay comparable (section 6.4). Breakers are process-wide, so after 3 failures
  every new call goes straight to the backup until the cooldown ends.
- Optional pin, like `llm_provider`: `SEARCH_PROVIDER_PIN` for eval A/B only, not on the API (YAGNI unless the owner wants it, Q-6).

The researcher calls `deps.search` exactly as now: the gateway implements `SearchProvider`, so `gather_sources` and single mode change
only where they read the score (section 6.4) and the tool name (section 6.5).

### 6.3 Proactive switch on low credit (optional, T-103)

Tavily has `GET /usage` (plan and pay-as-you-go usage and limits; 10 requests per 10 minutes). A background check every 10 minutes
could open Tavily's breaker before credit runs out (for example under 2% left) and feed the admin dashboard. Exa returns
`costDollars` per request. Only worth it if the owner sees credit exhaustion as the likely failure (Q-2).

### 6.4 Scores and fields across providers (affects T-65 to T-68)

The current ranking sorts by `score`. Exa and Brave give none, so mixing would put every backup hit last (score 0.0) or, worse,
compare Tavily's 0.8 with nothing. Rules:

1. **Within one provider's hits, keep the provider's own order.** For Tavily that is the score (unchanged behaviour); for rank-only
   providers it is `rank`.
2. **Merging the up to 2 queries of a sub-question:** if every hit has a score from the same provider, sort by score (today). Otherwise
   use reciprocal rank fusion, `sum(1 / (60 + rank))` over the queries a URL appears in. Sticky failover (6.2) makes the mixed case rare.
3. **The score floor (T-66) is per provider:** `SEARCH_MIN_SCORE` applies to Tavily only; providers without a score have no floor.
   A provider's floor is only added after a probe like T-60 gives it a clean gap. Until then, abstaining on thin evidence relies on
   the researcher and critic, as it did before T-66.
4. **T-65 records provider, rank, raw score (or null) and published date per hit**, so the funnel table can be split by provider.
   Without that split the score-versus-yield table would mix two scales. T-65 should land with or after T-95.
5. **Snippets differ in length** (Tavily about 1,200 characters, Brave about 300 unless `extra_snippets`). The researcher fetches the
   full page anyway, so snippets only matter for ranking and T-67's relevance step. Ask Exa for `highlights` (about 1,000 characters)
   so the inputs stay similar.
6. **Dates:** pass the provider's date into `Source.published` when the page itself has none (report check source age).

### 6.5 Pricing, budget and the tool name (T-98)

- Tool events become `tool="web_search"` with `provider` in the payload. Readers that count searches (`cost_estimate.py`,
  `scripts/cost_model.py`, the cost profile) accept both `web_search` and the old `tavily_search`, so stored runs still add up.
- `config/pricing.yaml` gets per-provider rows: `search.tavily: 0.008`, `search.exa: 0.007` (pessimistic: `auto` plus highlights; to
  confirm), `search.brave: 0.005`.
- Budget: reserve the **most expensive provider in the chain** before the call (same worst-case rule as the gateway), settle at the
  price of the providers actually called. A failed call to a paid provider is still charged, as today.

### 6.6 Config and env vars (T-95, T-97)

| Variable | Default | Notes |
|---|---|---|
| `TAVILY_API_KEY` | unset | unchanged |
| `EXA_API_KEY` | unset | new, secret; add to `render.yaml` as `sync: false` and `.env.example` as an empty line |
| `BRAVE_SEARCH_API_KEY` | unset | only with T-102 |
| `SEARCH_PROVIDER_ORDER` | `tavily,exa` | providers without a key are skipped |
| `SEARCH_BREAKER_THRESHOLD` / `SEARCH_BREAKER_COOLDOWN_SECONDS` | 3 / 30 | as `GatewayPolicy` |
| `SEARCH_QUOTA_COOLDOWN_SECONDS` | 3600 | after `quota` or `auth` |
| `SEARCH_MIN_SCORE` | from T-66 | Tavily only |

No secret values in the repo (it is public). `/api/system/status` shows provider names and breaker states only.

### 6.7 What the person sees (T-99)

- Trace: "Search: Tavily out of credit, switched to Exa for q2" (from `search_failover`), and the provider on each search line.
- Run page notice when any search in the run used the backup: "Some searches used the backup provider (Exa)."
- System status card: each search provider with its state (ok, cooling down, out of credit). This is also an input for the planned
  admin dashboard (search failover rate, searches per provider, cost per provider).

## 7. Tests (offline, no real search)

- Unit, adapters: each provider's JSON mapped to `SearchResult` (recorded fixtures, no keys); status code to kind table above; Exa
  domain parameters built from `DomainPolicy`.
- Unit, gateway: failover on each kind; no failover on `bad_request`; breaker opens after 3 and skips; long cooldown on quota and
  auth; half-open probe; allow-list skips a provider without domain filters; all providers failing gives one `ToolError` with every
  cause; sticky per sub-question.
- Unit, ranking: score sort unchanged for all-Tavily hits (regression guard on today's behaviour); reciprocal rank fusion for rank-only
  and mixed hits; floor not applied to score-less hits.
- Unit, cost: reservation uses the chain maximum; settle uses the real provider; old `tavily_search` events still counted.
- API: a run with Tavily scripted to return 432 completes with sources from the fake second provider, shows `search_failover` in the
  trace and the notice in the result; `/api/system/status` lists both providers.
- E2E: the fake stack (`tests/e2e_server.py`) gets a switch that makes the first search provider fail; one browser test checks the
  notice and an axe scan of it.
- Architecture test: vendor search code only in `tools/` adapters; nothing else imports them.
- Mutation-check the failover and breaker tests, as earlier work did.

## 8. Rollout

1. Merge with `SEARCH_PROVIDER_ORDER=tavily` (no behaviour change), then add `EXA_API_KEY` on Render and set `tavily,exa`.
2. Live check (T-100): invalidate the Tavily key on a local `.env` copy and run one topic; the run must finish with Exa sources.
   Cost: about 8 backup searches, inside Exa's free allowance.
3. Rollback: set `SEARCH_PROVIDER_ORDER=tavily`.

## 9. Evaluation impact

- The eval harness should record which provider served each search, so a score is never quietly measured on a mix.
- **Backup quality check (T-101):** run the 12 golden topics with search pinned to Exa (multi mode, one rep) and compare citation
  accuracy (independent judge), coverage and abstention with the last Tavily run. Pass if accuracy stays at or above 0.85 (NFR-11)
  and no topic loses more than one sub-question's sources. Cost: about 100 Exa searches (free allowance) plus the usual models,
  about $2 to $4. The owner decides when to spend it (live spend has been on hold).
- Until T-101 runs, say in the docs that backup quality is unmeasured.
- The planned search funnel work (T-65 to T-67) should be measured on Tavily only, then repeated per provider if a floor is wanted.

## 10. Risks and limits of this plan

- Prices and free tiers change; checked 2026-12-14 from vendor pages and one third-party summary (Serper).
- Exa `lite` is described as having a "restricted parameter set"; it is not confirmed that it keeps domain filters (Q-3). If not,
  use `auto` ($7) or switch the recommendation to Brave.
- Data: the topic's search queries go to a second vendor (R-10 privacy note needs one more name).
- Error codes for Exa and Brave quota exhaustion are not confirmed; T-100 records them.
- Result quality of any backup on our topics is unmeasured until T-101.

## 11. Open questions for the owner

| # | Question | Recommendation |
|---|---|---|
| Q-1 | Which backup: Exa, Brave, or both (Exa then Brave)? | Exa now; Brave later only if T-101 disappoints or you want an independent index |
| Q-2 | Which failure worries you most: Tavily outage, rate limit, or running out of credit? Are you on Tavily's free 1,000 credits or a paid plan? | Decides whether the low-credit check (T-103) is worth building |
| Q-3 | Exa mode: `lite` ($4, cheapest, domain filters unconfirmed) or `auto` ($7, full features)? | Probe both in T-100, then pick |
| Q-4 | Should a run with an allow-list fail over to a provider that cannot filter by domain? | No: skip it and show the gap, as ADR-007 already does |
| Q-5 | Show the run-page notice when the backup was used, or only in the trace? | Notice: it explains why sources may look different |
| Q-6 | Do you want to pin a run's search provider from the UI (like `llm_provider`), or only for evals? | Evals only for now |
| Q-7 | Are you happy to sign up for an Exa key (free, no card) and add it on Render yourself? | Yes; nothing in the repo holds it |
| Q-8 | Run the backup quality eval (T-101, about $2 to $4) now, or after the spend hold lifts? | After the build; your call on timing |
| Q-9 | Firecrawl as a page fetcher for pages our own fetch fails on (a separate plan), and then also as the search backup instead of Exa? | Measure fetch failures first (T-65 records them); decide after |
