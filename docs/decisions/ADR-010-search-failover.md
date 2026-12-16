# ADR-010: A search gateway with ordered failover from Tavily to a second provider

- **Status:** Proposed on 2026-12-14. Waiting on the owner's answers in `docs/plans/search-failover.md` section 11.
- **Date:** 2026-12-14
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** NFR-03, NFR-04 (extended from models to search), NFR-16
- **Related:** ADR-002 (LLM gateway, the pattern mirrored here), ADR-007 (domain lists and the Tavily score floor), R-21,
  `docs/plans/search-failover.md`

## Context

Tavily is the only search provider. An outage, a rate limit, an exhausted credit balance (HTTP 432 or 433) or a bad key leaves every
researcher with nothing, and the run ends with gaps or fails (R-21). Models already fail over through `LLMGateway`; search does not.
Ranking and the planned score floor (T-66) depend on Tavily's 0 to 1 score, which other providers do not return.

## Options considered

1. **Degrade only:** keep Tavily alone, show a clear "search unavailable" message and let the run be resumed later. No new vendor.
   Rejected as the only answer: a credit-exhausted month means no runs at all.
2. **Search gateway with ordered failover** (Tavily, then a second provider), a breaker per provider, error kinds decided per
   adapter, the same trace shape. Mirrors ADR-002.
3. **Query two providers on every search and merge.** Best recall, but doubles the biggest cost line (search is 43% of a run).
   Rejected.
4. **Replace Tavily.** Not justified: Tavily works and its score is calibrated by our own probe (ADR-007).

Backup candidates and their trade-offs are compared in the plan, section 4. Google's Custom Search JSON API (closed to new customers,
ends 2027-01-01) and Bing's Search API (retired 2025-08-11) are not available.

## Decision (proposed)

Option 2 with **Exa** as the second provider: native include and exclude domain lists (so ADR-007 allow-lists keep working after
failover), a free monthly allowance that resets, and a lower price per search than Tavily. Brave Search API is the documented
alternative and an optional third link. Firecrawl also fits (native domain lists, monthly free tier) but its free tier is
smaller and limited to 10 searches a minute; its page-scraping strength is a separate decision. Failover on transport, 5xx, 429, quota and auth errors; never on a 400 (the next provider
would refuse the same input). Quota and auth open the breaker for a long cooldown. A provider that cannot filter by domain is skipped
for allow-listed runs. Results carry `provider`, `rank` and an optional `score`; ranking keeps the provider's order and merges
mixed providers by reciprocal rank fusion; the score floor applies only to Tavily.

## Consequences

- Positive: a Tavily outage or empty credit no longer stops runs; failover is visible in the trace and on the run page; the breaker
  state is visible in system status (and later the admin dashboard).
- Negative: a second vendor key to manage; search queries go to one more third party (update the R-10 privacy note); backup results
  may rank differently, so a report built on them may differ in sources.
- Tool events change from `tavily_search` to `web_search` with a provider field; cost readers accept both names.

## Limits of this analysis

Backup result quality on our topics is unmeasured. Prices were read from vendor pages on 2026-12-14 (Serper's from a third-party
summary). Exa's quota error codes and whether its `lite` mode keeps domain filters are unconfirmed.

## Validation and when to revisit

- T-100 live check: a run with an invalid Tavily key completes with backup sources.
- T-101: 12 golden topics on the backup alone keep citation accuracy at or above 0.85.
- Revisit if the backup fails T-101, if failover fires on more than 5% of searches in a month, or if the backup's free tier changes.
