# Risk Register

> Deliverable 6 of `docs/reference/constraints.md`. Adapted from `docs/reference/sample_risk_register.txt`
> (same fields: likelihood, impact, detection, mitigation, owner) with two additions the sample lacks:
> **residual risk** after mitigation, and **evidence** (the code or test that implements each control).
>
> Last reviewed: 2026-12-07 (R-26 added with the input gate; R-18 after T-19; R-07, R-08 after the security work; R-19 after the cost model; the rest is unchanged since 2026-11-19). Review again: after the first live run (T-40), after the evaluation
> harness produces numbers (T-33), before any deployment (T-04), and whenever a dependency or model changes.

## How to read this

- **Likelihood:** Low, Medium, High. **Impact:** Low, Medium, High, Critical. Both are the *inherent* rating, before controls.
- **Residual:** the rating after the controls described. **Status:** Mitigated (controls exist and are tested), Partial (controls exist with a known gap), Open (no real control yet).
- **Honesty note.** These ratings are the author's judgement. The system has never run against live providers
  and has no production usage, so none of the likelihoods come from observed data. Ratings marked
  "needs data" should be revisited once the evaluation harness exists.
- **Owner.** This is a single-owner project, so every risk is owned by the **Owner/operator** (Jishnu).
  A role is named only where a second person would have to act.
- Backlog IDs (`T-xx`) refer to `docs/PROGRESS.md`. Requirement IDs refer to `docs/REQUIREMENTS.md`.

## Summary

| Category | Risks | Mitigated | Partial | Open |
|---|---|---|---|---|
| 1. Output quality and hallucination | R-01 to R-04 | 1 | 3 | 0 |
| 2. Security | R-05 to R-09, R-26 | 4 | 1 | 1 |
| 3. Data privacy and compliance | R-10 to R-13 | 1 | 1 | 2 |
| 4. Model and provider drift | R-14 to R-16 | 0 | 2 | 1 |
| 5. Cost | R-17 to R-19 | 2 | 1 | 0 |
| 6. Dependency and operations | R-20 to R-25 | 1 | 3 | 2 |
| **Total** | **26** | **9** | **11** | **6** |

### Highest-priority open items

Ordered by residual risk and how cheaply they can be closed.

| Rank | Risk | Why it ranks here | Action |
|---|---|---|---|
| 1 | **R-14** Silent model drift | No regression check exists, and the only defence against quiet quality loss is the eval harness | T-33, T-34, T-24 |
| 2 | **R-10** Sensitive topics leave the machine | Full prompts, including fetched page text, go to model vendors and (if configured) Langfuse Cloud | T-21 |
| 3 | **R-11** No data retention limit | Runs and full fetched page text are kept forever | T-20 |
| 4 | **R-25** No CI, deployment or rollback | Regressions can ship unnoticed | T-50, T-51, T-04 |
| 5 | **R-21** Single search provider | Tavily down means no evidence | T-95 to T-103 |

---

## 1. Output quality and hallucination

### R-01 Fabricated or misattributed citation
- **Description:** The Writer invents a quote, or cites a source that never said it. This is the product's core failure mode.
- **Inherent:** Likelihood Medium, Impact Critical.
- **Detection:** The Critic emits a `critic_verdicts` event with counts of supported, unsupported and deterministic failures; the UI lists every claim with its quote and verdict; the evaluation harness will measure citation accuracy (T-30).
- **Mitigation:** Stage 1 of verification checks, with no model call, that each claim has a citation, that the cited source was fetched in this run, and that the quote appears in its text (ADR-005). The Researcher drops unverifiable evidence before the Writer sees it. Failures route back to the Writer, capped at `MAX_REVISIONS`, and are then published flagged `(unverified)`, never hidden (BR-01, BR-02, BR-03).
- **Evidence:** `agents/verification.py`, `agents/critic.py`, `agents/researcher.py`; tests `test_fabricated_quotes_are_rejected_without_llm_critic`, `test_critic_rejection_triggers_one_revision`, `test_revision_loop_is_bounded_and_publishes_with_warnings`.
- **Residual:** Low. **Status:** Mitigated. **Owner:** Owner/operator.

### R-02 Verifier passes a bad claim
- **Description:** A claim gets `supported` although the source does not support it. Known routes (ADR-005): a real quote reused for a different claim; a fuzzy match (score 90 or more) that tolerates one changed word such as a dropped "not"; the model judging a claim from a single excerpt when several sources were cited.
- **Inherent:** Likelihood Medium (needs data), Impact High.
- **Detection:** Not detectable at run time. Only measurable offline against independently labelled claims (T-30, T-31).
- **Mitigation:** Stage 2 entailment check by the strong-tier model on the surrounding text; conservative default (`unsupported` if the model skips a claim); every verdict stored with a reason and shown to the reader.
- **Evidence:** `agents/critic.py`; test `test_critic_rejection_triggers_one_revision`. **No test covers the near-miss or negation cases.**
- **Residual:** Medium. **Status:** Partial. **Backlog:** T-31 (adversarial cases), T-30 (score against independent labels), revisit the 90 threshold with the results.

### R-03 Claim is faithful to a source that is wrong
- **Description:** "Supported" means the source says it, not that it is true. A wrong, outdated or biased page produces a verified-looking wrong claim.
- **Inherent:** Likelihood Medium, Impact High.
- **Detection:** None automatic. The reader can inspect every cited source.
- **Mitigation:** The report states "verified against their cited sources", not "true" (ADR-005); sources are listed with titles and URLs; sources are ranked by the search provider's relevance score only.
- **Residual:** Medium. **Status:** Partial (accepted). **Owner:** Owner/operator. **Possible later work:** require two independent sources for high-stakes claims, and add a source-quality signal. Not planned yet (YAGNI until the evaluation shows it matters).

### R-04 Thin or missing evidence
- **Description:** Search returns nothing useful or every fetch fails for a sub-question, and the report would overreach.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** `research_notes` events carry source and evidence counts and the gaps; failed tool calls appear as `tool_call` events with `ok=false`; the UI marks them as problems.
- **Mitigation:** A sub-question with no sources returns an explicit "no sources could be retrieved" note and a gap; researchers fail independently so one failure does not sink the run (`agent_error` event); the Writer has a `limitations` field; the Critic can request targeted follow-up research for `insufficient_evidence`.
- **Evidence:** `agents/researcher.py`, `graph/builder.py` (`research_node`), test `test_insufficient_evidence_triggers_targeted_followup_research`. There is no dedicated test for the zero-results path.
- **Residual:** Low. **Status:** Partial (missing test). **Backlog:** add the zero-results test while building the eval dataset (T-31).

---

## 2. Security

### R-05 Indirect prompt injection from fetched pages
- **Description:** A web page contains text such as "ignore previous instructions" intended to steer a model.
- **Inherent:** Likelihood High, Impact High.
- **Detection:** Heuristic patterns flag a page (title or body). Each exclusion is a `source_excluded` event carrying the URL and the matching text; the run page says how many sources were left out.
- **Mitigation (defence in depth, `tools/sanitize.py`):** (1) strip zero-width and control characters; (2) detect suspicious patterns in the page text and the page title and **exclude a flagged page before any model sees it** (T-64, ADR-006); (3) wrap content in `<untrusted_source>` tags and neutralise forged closing tags; (4) prompts state that source text is data, never instructions; (5) **routing is code over enum verdicts, so injected text cannot change what runs next or call new tools** (BR-05, ADR-001). Models have no tools to misuse: only our code searches and fetches.
- **Evidence:** `tests/unit/test_tools.py` (`test_clean_text_strips_hidden_characters`, `test_injection_heuristics`, `test_benign_text_is_not_flagged`, `test_wrap_untrusted_neutralises_breakout`); exclusion: `tests/unit/test_flagged_sources.py`, `tests/api/test_flagged_sources_api.py` (no model request contains a flagged page, in either mode).
- **Residual:** Medium. An injection can still **bias a verdict** (nudge the Critic toward `supported`) even though it cannot steer control flow. Heuristics are not a boundary: a page that matches no pattern is still read, so bias remains possible (a flagged page no longer is). **Status:** Mitigated for control flow, Partial for verdict bias. **Backlog:** include an injection page in the golden dataset (T-31).

### R-06 SSRF through fetched URLs
- **Description:** URLs come from search results, which an attacker can influence. A URL could point at localhost, a cloud metadata service or an internal host.
- **Inherent:** Likelihood Medium, Impact High.
- **Detection:** A blocked URL fails the tool call and appears as a failed `tool_call` event.
- **Mitigation:** Only `http` and `https`; no credentials in URLs; internal host names blocked; the host is resolved and rejected if **any** address is non-public (private, loopback, link-local, reserved, mapped IPv6); the check is repeated on **every redirect hop** (maximum 5); content types, download size and extracted text are capped (NFR-06).
- **Evidence:** `tools/url_safety.py`, `tools/fetch.py`; tests `test_ssrf_guard_blocks_internal_targets`, `test_ssrf_guard_allows_public_ip_and_checks_dns`, `test_fetch_blocks_redirect_to_metadata_service`.
- **Residual:** Low. **Known gap:** DNS rebinding, because the host is resolved for the check and again for the connection. The code documents it. Full fix is to pin the connection to the vetted address or use an egress proxy. The code comment points to a `SECURITY.md` that **does not exist yet**; write it (T-07).
- **Status:** Mitigated (with a documented residual).

### R-07 API token brute force and abuse
- **Description:** Someone guesses the bearer token, or abuses a valid one.
- **Inherent:** Likelihood Low (long random tokens), Impact High.
- **Detection:** Access log records every request with status and request id; 401s and 429s are visible there. There is no alert.
- **Mitigation:** Constant-time comparison against every configured token; fails closed when no token is configured; **wrong tokens are throttled per client address (`AUTH_FAILURES_PER_MINUTE`, default 10) and the lockout is checked before the token is compared, so a locked-out address cannot even learn whether a guess was right (T-17)**; per-token request and run-creation limits; token rotation by listing several tokens in `API_TOKENS`; client may only tighten run limits; runs are scoped to their owner (T-44).
- **Evidence:** `api/security.py`; `tests/api/test_security.py` (cut-off, valid token also refused while locked out, other addresses unaffected, forged `X-Forwarded-For` ignored by default), `tests/unit/test_rate_limit.py`, and the browser test of the login message.
- **Gaps:** Behind a proxy the throttle sees the proxy's address unless `TRUST_FORWARDED_FOR` is set and the proxy appends the client address, so one person's typos could lock out everyone sharing it (the Next.js proxy forwards the address). An attacker who keeps failing from an address can hold that address locked. There is no per-session revocation (the cookie is the token; ADR-004).
- **Residual:** Low. **Status:** Mitigated. **Backlog:** none.

### R-08 Cross-site scripting and web-app weaknesses
- **Description:** Report text comes from untrusted pages and is rendered in the browser.
- **Inherent:** Likelihood Low, Impact High.
- **Detection:** Axe accessibility scans run in E2E, and E2E records Content-Security-Policy violations, but there is no security scan.
- **Mitigation:** The report is rendered by `react-markdown` to React elements (no raw HTML) with unsafe URL schemes stripped by default; links open with `noopener noreferrer nofollow`; the token is httpOnly and `SameSite=Strict`; **a per-request nonce Content-Security-Policy with `strict-dynamic` (an injected inline handler is blocked, tested against a no-policy control), a same-origin check on every state-changing proxy request, `/docs` and the schema off in production, backend CORS off by default (T-16)**; `X-Frame-Options: DENY`, `nosniff` and a referrer policy (ADR-004).
- **Evidence:** `frontend/e2e/security.spec.ts` (7 tests), `frontend/e2e/report-safety.spec.ts` (3 tests: a hostile report is inert text, unsafe links become plain text, nothing is fetched from the attacker's host; sabotaging the sanitiser makes it fail), `tests/api/test_security.py`.
- **Gaps:** `style-src-attr 'unsafe-inline'` is allowed because the meters set bar widths with style attributes. No security scan in CI (T-53).
- **Residual:** Low. **Status:** Mitigated. **Backlog:** T-53 (dependency scan).

### R-09 Vulnerable dependencies and supply chain
- **Description:** A Python or npm dependency has a known vulnerability or is compromised.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** None yet. A dependency scan in CI (for example Snyk) is planned (T-53).
- **Mitigation:** Lockfiles are committed (`backend/uv.lock`, `frontend/package-lock.json`) and most frontend dependencies are pinned to exact versions. Orchestration and vendor SDKs are confined to a few modules, which limits what a bad upgrade can touch (ADR-002, ADR-003).
- **Residual:** Medium. **Status:** Open. **Backlog:** T-53 (scan in CI; findings are fixed or triaged, never suppressed to pass).

---

## 3. Data privacy and compliance

### R-10 Sensitive topics leave the machine
- **Description:** The topic and the fetched page text are sent to third parties: the model vendors, the search provider and, when keys are set, Langfuse (the trace input contains the **full system prompt and every message**, so it includes the topic and page text; output is truncated to 4,000 characters). A user who types confidential information would expose it.
- **Inherent:** Likelihood Medium, Impact High (Critical if the topic is confidential).
- **Detection:** None. The topic is validated for length and control characters only; there is no sensitive-data detection.
- **Mitigation:** Scope is stated as public topics only (assumption A2); Langfuse export is optional and off without keys (A4); secrets are never part of prompts.
- **Residual:** Medium to High until the user is told. **Status:** Open. **Backlog:** T-21 (notice at the topic field and in the README; decide between Langfuse Cloud, self-hosted Langfuse or content masking).

### R-11 No retention limit on stored data
- **Description:** Runs, events, reports and the **full fetched page text** (held in graph state and therefore in the checkpoint database) are kept forever. There is no delete endpoint and no purge job.
- **Inherent:** Likelihood High, Impact Medium.
- **Detection:** None.
- **Mitigation:** None. The database files are git-ignored and local.
- **Residual:** Medium. **Status:** Open. **Backlog:** T-20 (delete-run endpoint plus a retention setting that purges runs and checkpoints).

### R-12 Content licensing and site terms
- **Description:** The system fetches pages and quotes them verbatim. Some sites forbid automated access or copying. The fetcher does not read `robots.txt`.
- **Inherent:** Likelihood Low (small volume), Impact Medium.
- **Detection:** None.
- **Mitigation:** Public pages only; the fetcher identifies itself with a clear `User-Agent`; quotes are single sentences supporting a claim rather than whole articles; paywalled content is out of scope (requirements); downloads and text length are capped.
- **Residual:** Low to Medium. **Status:** Partial (accepted for a portfolio-scale tool).

### R-13 Secret leakage
- **Description:** API keys or tokens end up in git, logs, the UI or traces.
- **Inherent:** Likelihood Low, Impact High.
- **Detection:** None automatic. A secret scan in CI would add it (T-53).
- **Mitigation:** `.env` is git-ignored (verified with `git check-ignore`); `.env.example` has blank values; all keys are held as `SecretStr` and the logging module references none; the API token lives in an httpOnly cookie and never in page JavaScript; prompts contain no keys.
- **Evidence:** `config.py`, `.gitignore`; E2E `auth.spec.ts` (cookie attributes, empty `document.cookie`).
- **Residual:** Low. **Status:** Mitigated.

---

## 4. Model and provider drift

### R-14 Silent quality drift
- **Description:** A vendor updates a model behind the same name and report quality drops without any error. This is the sample register's "model drift" scenario.
- **Inherent:** Likelihood Medium, Impact High.
- **Detection:** Nothing today. The plan is a golden-dataset scorecard (T-30 to T-33) with an offline mode for CI (T-34) and a scheduled live run.
- **Mitigation (planned):** Pin dated model snapshots where the vendor offers them (the defaults in `.env.example` are plain model names); run the scorecard on every model, prompt or provider change; require an ADR for a model change; keep the baseline in git.
- **Residual:** High until the harness exists. **Status:** Open. **Backlog:** T-24 (pinning and scheduled regression), T-33, T-34.

### R-15 Fallback provider behaves differently
- **Description:** When OpenAI fails, Anthropic answers the same request but with different quality, format or style.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** `llm_failover` events record each switch; the UI marks it as a problem.
- **Mitigation:** The identical provider-neutral request is sent; output is schema-validated with one repair attempt, then failover (ADR-002); adapters are tested against each vendor's response shapes.
- **Evidence:** `test_failover_sends_identical_request_to_fallback`, `test_invalid_output_after_repair_fails_over`, `tests/unit/test_adapters.py`.
- **Gap:** Quality per provider is not measured. Adapters have only seen mocked HTTP.
- **Residual:** Medium. **Status:** Partial. **Backlog:** T-30 (report quality per provider), T-40.

### R-16 Stale or wrong price table
- **Description:** `config/pricing.yaml` is maintained by hand. Wrong prices make cost reports and the budget guard wrong. The model names and prices were not re-verified against vendor pages when written.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** None automatic. Compare logged cost with the vendor invoice monthly.
- **Mitigation:** The file carries an `as_of` date and a warning; a model missing from it is billed at a deliberately pessimistic rate so the guard over-counts (A3).
- **Residual:** Medium. **Status:** Partial. **Backlog:** T-40 (first live run: compare logged cost with the vendor dashboard and correct the file).

---

## 5. Cost

### R-17 A single run overspends
- **Description:** A loop or a large number of parallel calls pushes one run past its cap.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** Cost is on every `llm_call` and `tool_call` event; the UI shows live budget meters that turn amber and red.
- **Mitigation:** Worst-case tokens and cost are **reserved before each call** and settled after; reservations are atomic so parallel researchers cannot overshoot; failed attempts are still charged; tool costs count too; step and revision limits bound loops; clients can only tighten limits; at the limit the run ends `budget_exceeded` and keeps its partial report (NFR-01, NFR-02, BR-04).
- **Evidence:** `core/budget.py`; tests `test_budget_is_reserved_before_the_call`, `test_parallel_calls_cannot_overshoot_cost_cap`, `test_failed_attempt_tokens_are_still_charged`, `test_budget_exhaustion_stops_the_run`, `test_step_limit_stops_the_run`.
- **Residual:** Low. **Status:** Mitigated.

### R-18 No aggregate spend cap
- **Description:** Per-run limits alone would let one token spend 20 runs an hour x $0.50 x 24 x 30 = **$7,200 a month** against the $300 monthly ceiling.
- **Inherent:** Likelihood Low (single private user), Impact High.
- **Detection:** `/api/system/status` and the dashboard show spend against both ceilings (T-19).
- **Mitigation:** Rolling 24-hour (default $25) and 30-day (default $300) ceilings, `MAX_DAILY_COST_USD` and `MAX_MONTHLY_COST_USD`. Finished runs count at actual cost and in-flight runs at their per-run cap; a run is accepted only if `committed + its cap <= ceiling`, so a ceiling cannot be exceeded. The check and the insert share a lock (a test proves concurrent requests cannot both pass). Evidence: `tests/unit/test_spend.py` and the spend tests in `tests/api/test_api.py`.
- **Residual:** Low. The ceilings are only as accurate as `config/pricing.yaml` (R-17); the Gemini 3.x prices there are pessimistic estimates, and an out-of-date price table would under-count spend. Ceilings are per deployment, not per token. **Status:** Mitigated.

### R-19 No budget headroom at the estimate
- **Description:** ADR-001 estimated $0.20 a run, which at 50 runs a day for 30 days is exactly the $300 monthly ceiling.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** `docs/COST_MODEL.md` (generated by `scripts/cost_model.py` from a recorded evaluation); the dashboard shows spend against both ceilings.
- **Mitigation:** The cost is now **measured**: $0.151 a multi-agent run (P95 $0.226), about **$227 a month at 50 runs a day, 24% headroom**, enough for 66 runs a day. The levers are priced (search is 43% of a run; revisions 12% to 18%). Aggregate ceilings refuse spend beyond $25 a day and $300 a month (R-18).
- **Evidence:** `tests/unit/test_cost_model.py` (re-pricing the recorded usage reproduces the recorded cost; the doc equals the script's output).
- **Gap:** 12 mainstream topics, one run each: harder topics cost more. A full failover to Anthropic would cost about $347 a month, over the ceiling. The Tavily price is unverified and about 12,000 searches a month need a suitable plan. The T-45 saving is unmeasured.
- **Residual:** Low to Medium. **Status:** Partial. **Backlog:** T-43 (harder topics, repeats), the Tavily plan check.

---

## 6. Dependency and operations

### R-20 Both LLM providers unavailable
- **Description:** OpenAI and Anthropic fail or time out.
- **Inherent:** Likelihood Low, Impact High.
- **Detection:** `llm_failover` events, run status `failed`, `/readyz` reports provider state, `/api/system/status` shows circuit state.
- **Mitigation:** Bounded retries with exponential backoff and full jitter; hard timeout per call; per-provider circuit breaker; ordered failover; a run that cannot continue ends `failed` with a clear error and can be **resumed** from its checkpoint without re-paying finished steps (NFR-03, NFR-04, FR-08).
- **Evidence:** `test_failover_*`, `test_circuit_opens_and_skips_unhealthy_provider`, `test_all_providers_failing_raises_with_every_error`, `test_failed_run_can_be_resumed_after_providers_recover`.
- **Residual:** Low (no service while both are down; accepted). **Status:** Mitigated.

### R-21 Search provider is a single point of failure
- **Description:** Tavily is the only search provider. If it is down, rate-limited or out of credit, researchers find nothing.
- **Inherent:** Likelihood Medium, Impact High.
- **Detection:** Failed `tool_call` events and `agent_error` events; the UI marks them as problems.
- **Mitigation:** Retries with backoff; each sub-question fails independently so the rest still run; the run ends with gaps flagged or `failed`, and can be resumed. No second provider.
- **Residual:** Medium. **Status:** Partial. **Backlog:** T-95 to T-103 (search gateway with failover to a second provider, plan `docs/plans/search-failover.md`, ADR-010 proposed 2026-12-14; replaces T-23).

### R-22 Runs execute inside the API process
- **Description:** Runs are asyncio tasks in the web server (assumption A5). A crash or deploy kills in-flight runs; capacity is one process.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** On startup, orphaned `pending` and `running` runs are marked `interrupted`.
- **Mitigation:** Checkpoints are persisted so an interrupted run can be resumed from its last step; graceful shutdown marks runs `interrupted`; `MAX_CONCURRENT_RUNS` bounds load.
- **Evidence:** `persistence/repository.py` (`mark_orphaned_runs_interrupted`), `test_failed_run_can_be_resumed_after_providers_recover`.
- **Gap:** Resuming through the **UI** has no end-to-end test.
- **Residual:** Low to Medium. **Status:** Partial. **Backlog:** T-12. Distributed workers are the documented scale path and are not built.

### R-23 Postgres path is unproven
- **Description:** Production is meant to use Postgres (NFR-13), but only SQLite has ever run, in tests and locally. The Postgres checkpointer is wired but untested.
- **Inherent:** Likelihood Medium, Impact Medium.
- **Detection:** None until it is tried.
- **Mitigation:** Persistence goes through SQLAlchemy and Alembic; a test checks that migrations match the models.
- **Residual:** Medium. **Status:** Open. **Backlog:** T-42.

### R-24 Observability gaps
- **Description:** Langfuse is unconfigured today and has never been exercised live. If it is down or misconfigured, traces are lost.
- **Inherent:** Likelihood Medium, Impact Low.
- **Detection:** The app logs "Langfuse keys not set: tracing export disabled" at startup.
- **Mitigation:** Every event is also persisted to the database and streamed to the UI, so the in-app trace works without Langfuse; a missing or failing Langfuse never breaks a run (A4).
- **Residual:** Low. **Status:** Partial. **Backlog:** T-41.

### R-25 No CI, deployment or rollback
- **Description:** There is no pipeline, no container image and no documented rollback. A regression, including a broken ADR table or a failed security rule, can merge and ship unnoticed.
- **Inherent:** Likelihood High, Impact Medium.
- **Detection:** None. All checks are run by hand.
- **Mitigation:** The checks themselves exist and pass locally: 87 backend tests, strict `mypy`, `ruff`, frontend typecheck and lint, 17 browser tests with accessibility scans. Architecture rules are enforced by tests.
- **Residual:** Medium. **Status:** Open. **Backlog:** T-50, T-51, T-04 (deployment model with rollback).

### R-26 Direct prompt injection and policy-violating topics
- **Description:** A person, or a script holding a valid token, submits a topic or a plan edit that instructs the AI, or that asks for content the model vendors' usage policies prohibit. Consequences: a suspended API key, wasted search and model spend, harmful output.
- **Inherent:** Likelihood Medium, Impact High.
- **Detection:** Every refusal is logged (rule, field, a short digest and the length; never the text) and counted per token.
- **Mitigation (ADR-006, `input_gate.py`):** the topic and every plan-edit field are screened **before** any run, tool or model call and refused with HTTP 422: hidden and control characters, markup and template characters, encoded blobs, Cyrillic look-alikes in Latin words, spaced-out letters, second-person command patterns (ignore your instructions, reveal your system prompt, you are now, respond only with, ...), over-long plan fields. The refusal message is generic. User text is tagged as data in every prompt (`wrap_user_input`) with a shared rule, and each token has an hourly allowance of refusals (`INPUT_REJECTIONS_PER_HOUR`) after which it cannot submit free text. A content policy (`config/content_policy.yaml`, nine categories of cue + action + object intent) is applied to the topic and to plan edits by the same gate, refuses with the category's message, and is self-checked at every start. Injection-flagged web pages are dropped before any model sees them (T-64, see R-05).
- **Evidence:** `tests/unit/test_input_gate.py` (hostile and benign corpora, 108 cases), `tests/api/test_input_gate_api.py` (no run row, no search and no model call for a refused request; every model request carries the topic only inside tags; throttle; logging without the text). Fifteen deliberate breakages of the protections were each caught by a test.
- **Residual:** Medium. A pattern and format gate is not a proof: a novel phrasing, or another language, can pass. It then reaches the planner only as quoted data, where routing is code and no model has tools (ADR-001). False refusals of legitimate topics are possible; the benign corpus is small and the real rate is unmeasured. **Status:** Partial. **Backlog:** none open for the gate itself. Policy gaps (pinned as tests): leetspeak, extra words between cue and action, object-before-action search queries, other languages; the owner has not yet reviewed the categories.

---

## Review log

| Date | Change |
|---|---|
| 2026-12-07 | R-26 added: direct prompt injection and policy-violating topics; input gate (T-61), content policy (T-62) and exclusion of flagged pages (T-64, R-05) built. 26 risks. |
| 2026-11-19 | First version. 25 risks across 6 categories. New backlog items T-19 to T-24 raised from gaps found while writing it. |
