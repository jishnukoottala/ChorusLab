# ADR-007: Search control: domain lists enforced in our code, an absolute relevance floor on Tavily scores, and an empty result shown to the user

- **Status:** Accepted on 2026-12-07 (the score floor's number is **provisional**, to be confirmed by T-66). **Domain lists implemented 2026-12-07 (T-63)**; the score floor (T-66) is pending.
- **Date:** 2026-12-07
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** NFR-05, NFR-06, NFR-11; FR-02
- **Related:** ADR-005 (grounding), ADR-006 (the input gate), `docs/plans/search-control-and-input-hardening.md`, `eval/results/tavily-probe/20261207-174738/` (git-ignored)

## Context

The researcher calls Tavily with only `{query, max_results, search_depth: "basic"}`, sorts by Tavily's `score`, and fetches the top 4 pages per sub-question.
There is no cutoff, no way for a user to include or exclude sites, and no relevance check. Scores were not recorded, so a cutoff could not be chosen from data.
A live probe (33 calls, 2026-12-07) measured what Tavily actually does:

| Finding | Evidence |
|---|---|
| `score` runs from 0 to 1 and separates "has an answer" from "does not" | 200 hits from 20 on-topic queries: lowest 0.610, median 0.798. 30 hits from 3 queries with no real answer (a fictional town, a hedgehog and moon question, nonsense): highest 0.335. **No score between 0.335 and 0.610.** |
| A cutoff relative to the top score does almost nothing | Within a query the spread is small: keeping hits at 0.8 times the top drops 0 of 200; at 0.9 drops 11%. |
| An absolute floor separates the groups | Any floor from 0.40 to 0.60 keeps 100% of the on-topic hits and 0 of the 30 junk hits; 0.70 starts losing good hits (8%). |
| The real thin-evidence topic is detected | The fictional-town query scored 0.102 at best; today we would fetch 4 irrelevant "Nebraska Crossing" pages. |
| `include_domains` and `exclude_domains` are honoured | 0 violations in 20 results. With the same domain in both lists, the result honoured the exclusion (block beats allow). |
| Tavily is lenient about domain format | A URL (`https://arxiv.org/abs/`) was accepted and normalised to the host. Our own validation must therefore be strict; it cannot lean on Tavily. |
| Tavily rejects a domain with no valid suffix | `example.invalid` returned HTTP 400 ("domains must have a valid suffix"), not an empty list. Today `gather_sources` swallows a failed search, so this would look like "no results". |
| An unknown parameter is silently ignored | HTTP 200. A typo in a parameter name is a silent no-op. |
| Other | `max_results=20` works; `topic` and `time_range` are accepted; `published_date` is present on only 7 of 230 results; no rate-limit headers; median latency 1.97 s per basic search (range 0.26 to 4.5 s); `answer`, `images` and `raw_content` are empty. |

## Options considered

**Relevance**

| Option | Verdict |
|---|---|
| Relative cutoff (fraction of the top score) | Rejected: drops almost nothing in the data. |
| **Absolute floor on `score`** | **Chosen.** Cheap, no new model call, and it makes thin-evidence topics abstain. |
| Reranker or fast-model page grader | Deferred (T-67): build only if measurements show irrelevant pages are a real loss; failed fetches (33%) and head truncation look bigger. |

**Domain control**

| Option | Verdict |
|---|---|
| Pass the lists to Tavily only | Rejected: not a guarantee (redirects, a parameter silently ignored, a conflicting list). |
| **Pass to Tavily for efficiency and enforce with one matcher in our code, on results and on the final URL** | **Chosen.** |

**Empty result under a site restriction**

| Option | Verdict |
|---|---|
| Silently search the whole web | Rejected: breaks the user's restriction and may cite excluded sites. |
| Pause the run and ask | Deferred: more to build. |
| **Show it and ask the user to widen the list or remove the allowed sites** | **Chosen for the MVP** (assumed to mean: the run finishes with a clear message and the user starts a new run; to be confirmed). |

## Decision

1. **Score floor:** drop any hit whose Tavily `score` is below `SEARCH_MIN_SCORE` (env, validated 0 to 1). Starting value **0.5**, inside the empty band between the groups.
   There is **no minimum-pages guarantee**: if every hit for a sub-question is below the floor, that sub-question reports a gap (no relevant sources), which is the
   abstain behaviour we want. The value is confirmed or changed by an A/B run on the evaluation harness (T-66). Per-hit scores are recorded in the events (T-65) so
   drift in Tavily's scoring is visible.
2. **Domain lists:** per-run `allow_domains` and `block_domains` (UI: a collapsible "Advanced settings" section) plus an operator env blocklist that always wins.
   Strict validation that rejects instead of fixing: bare hostnames, no scheme, path, port, credentials, wildcards or IPs, no internal names, a valid public suffix, at
   most 20 per list, no entry in both lists. Block beats allow. The matcher is a label-boundary suffix match. Domains never enter a prompt.
3. **A Tavily 400 is not "no results".** It is surfaced to the user as a message about the domain list (and the form already rejects what Tavily would reject).
4. **Empty result:** the affected parts are listed as gaps with the reason, and the run page and report say: no sources were found on the allowed sites for these parts;
   widen the list or remove the allowed sites and start a new run.

## Consequences

**Positive**
- Thin-evidence topics are detected at retrieval time instead of padded later; fewer wasted fetches and extraction tokens.
- Users get a real guarantee about where sources come from, enforced in our code.
- Tavily's behaviour is now recorded fact, not assumption.

**Negative / costs we accept**
- The floor can wrongly remove a relevant but low-scored page (for example the topically adjacent hedgehog pages scored 0.13 to 0.25, all dropped).
- A second matcher implementation exists alongside Tavily's own filter and must stay consistent with it.
- A new setting and a new control to monitor.

## Limits of this analysis

- **Small sample:** 20 real queries from one evaluation (about 12 topics) and 3 controls; only 3 queries with no real answer. The clean gap between 0.335 and 0.610
  may not hold on harder or odd queries. Hence the number is provisional.
- Only `search_depth=basic` was measured; `advanced` may use a different scale and cost.
- Tavily's score is a black box that can change without notice.
- Not yet measured (round 2 of the probe): a valid domain with no matching content, whether `include_domains` matches subdomains, wildcard and trailing-dot forms, list-size
  limits. Credit cost per search is unknown (the dashboard difference was not provided).

## Validation and when to revisit

- T-66 must show on the evaluation harness no loss of accuracy or coverage versus no floor, and that the thin-evidence topic abstains.
- Revisit if the recorded score distribution shifts (T-65), if the floor causes false abstentions in the evaluation, if `advanced` depth is adopted, or if irrelevant pages
  turn out to matter (T-67).

## Related

- Code (planned): `agents/researcher.py` (`gather_sources`), `tools/search.py`, `api/schemas.py`, `config.py`, a domain-policy module, the new-run form.
- Evidence: `eval/results/tavily-probe/20261207-174738/{summary.md,scores.csv,calls.jsonl}` (local, git-ignored).

## Implementation notes (T-63, 2026-12-07)

Built as decided, with these refinements:

- **Validation is structural, not a public-suffix lookup.** No public-suffix library is installed, and adding one (licence, bundled-list upkeep) for a form field was not
  worth it. `core/domains.py` refuses non-bare names (scheme, path, port, credentials, wildcard, space, trailing dot), IP addresses, one-label names, bad label syntax and
  reserved or internal endings (`.invalid`, `.test`, `.example`, `.localhost`, `.local`, `.internal`, `.corp`, `.home.arpa` and similar). A well-formed name under an
  ending nobody has registered passes our check and is rejected by Tavily with an HTTP 400, which the researcher reports as "Tavily rejected the site filter" (decision 3)
  instead of treating it as no results. Revisit if that 400 ever shows up in real use.
- **Enforcement is in our code, twice.** `gather_sources` drops results outside the policy before fetching (so no request goes to a site the person did not allow) and
  checks the final URL again after redirects. The Tavily include and exclude parameters are only an efficiency hint. Every drop is a `domain_filtered` event.
- **The operator's list** is `BLOCKED_DOMAINS` (validated at startup). A person cannot allow a site the server blocks (422 at submit).
- **Empty result (decision 4):** each affected part becomes a gap that names the allowed sites; the run page shows how many parts found nothing and links to the form for a
  new run. Single-agent runs have no per-part notes, so they do not show that banner. There is no fall back to the open web and no mid-run pause.
- Lists are stored on the run (migration `c4a8d2e61f33`) and rebuilt into the policy on every start and resume.
