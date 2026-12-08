# Progress Tracker

> **Resuming a session? Read this file first, top to bottom (5 minutes).** It is the single
> source of truth for what is done, what is not, and what to do next.
> Update it in the same commit as the work it describes.
> Statuses: **DONE**, **PARTIAL**, **TODO**, **BLOCKED** (waiting on something outside the code).

**Last updated:** 2026-12-08 | **Branch:** `main` | **Overall:** backend and frontend are functionally complete and tested offline (627 backend tests plus 4 xfail, 40 browser tests). The first **full evaluation has been run live** (12 topics, both modes, independent Anthropic judge): citation accuracy 0.96 for both modes (passes the 0.85 bar), but the single agent matches the graph at 42% of the cost, so ADR-001's revisit trigger is met (decision not yet changed, see T-43). Failover to Anthropic is verified end to end. Gemini is a third provider and runs can be pinned to one provider. Aggregate daily and monthly spend ceilings are enforced (T-19) and ellipsis-stitched quotes are accepted under strict rules (T-45, saving not yet measured). Security hardening (T-16, T-17, T-18, T-44) and the cost model (T-05) are done. Next: data retention (T-20), adversarial cases (T-35), repeat runs (T-43), human labels (T-36), cost model (T-05), CI and deployment.

---

## 1. Quick state check (run these to verify this file is still true)

| What | Command (from repo root) | Last known result |
|---|---|---|
| Backend tests | `cd backend && uv run pytest -q` | 208 passed, 1 xfailed (a documented known gap) |
| Backend lint / types | `cd backend && uv run ruff check . && uv run mypy src` | clean |
| Frontend types / lint | `cd frontend && npm run typecheck && npm run lint` | clean |
| Frontend build | `cd frontend && npm run build` | passes |
| Browser E2E + WCAG scan | `cd frontend && PLAYWRIGHT_CHANNEL=chrome npm run test:e2e` | 40 passed on 2026-12-08 (about 1 min after the build) |

If any of these differ, fix it or record why before starting new work.

### Run it locally
```bash
# backend (needs .env, see .env.example; API_TOKENS must hold at least one token)
cd backend && uv run alembic upgrade head && uv run uvicorn research_team.api.app:create_app --factory --port 8000
# frontend (BACKEND_URL defaults to http://127.0.0.1:8000)
cd frontend && npm run dev          # http://localhost:3000, sign in with a value from API_TOKENS
# fully offline demo stack (scripted fake LLM, no keys, no cost): used by the E2E tests
cd backend && uv run python -m tests.e2e_server --port 8765     # token: e2e-token
```

---

## 2. The six deliverables required by `docs/reference/constraints.md`

| # | Deliverable | Status | Evidence / what is missing |
|---|---|---|---|
| 1 | Architecture choice: scored decision matrix + ADR | DONE | Matrix: `config/decision_matrix.yaml` + `scripts/decision_matrix.py` (gating constraints, weights from the workload profile). ADRs in `docs/decisions/`: 001 agent pattern, 002 LLM provider strategy, 003 orchestration framework, 004 browser auth, 005 claim verification. ADR-001/003 tables are generated and a test fails if they drift from the YAML. Caveat: scores are one person's judgement and cost/latency are estimates until the eval harness replaces them (T-33). |
| 2 | Agent strategy: implemented orchestration + tool dispatch | DONE | `backend/src/research_team/graph/builder.py` (LangGraph, bounded revision loop, HITL), `agents/`, `tools/`. Tests in `tests/integration/test_graph.py`. |
| 3 | Evaluation strategy: N-metric scorecard on a golden dataset | PARTIAL | Harness built, full run done (`docs/EVALUATION.md` section 6). Missing: human labels (T-36), crafted adversarial cases (T-35), repeat runs (T-43). |
| 4 | Cost model: monthly projection + optimisation levers | DONE | `docs/COST_MODEL.md` + `scripts/cost_model.py` + `config/cost_profile.yaml`. Measured $0.151 per multi-agent run, about $227 a month at 50 runs a day against $300 (24% headroom). Web search is 43% of the cost. Tables are generated and a test keeps the doc identical to the script. Open: harder topics and a different Tavily plan would change the numbers |
| 5 | Deployment model: CI/CD plan + rollback procedure | TODO | Sample to adapt: `docs/reference/sample_deployment_model.txt`. `.github/workflows/` is empty, no Dockerfile or compose file. |
| 6 | Risk mitigation plan: register across 6 categories | DONE | `docs/RISK_REGISTER.md`: 25 risks in 6 categories (quality, security, privacy, model drift, cost, operations), each with likelihood, impact, detection, mitigation, evidence, residual risk, status and owner. 6 mitigated, 11 partial, 8 open. Caveat: ratings are judgement, not observed data. |

---

## 3. Milestones (from `docs/reference/prompt.md` section 5)

| Milestone | Status | Notes |
|---|---|---|
| M1 Foundation and project setup | DONE | Monorepo, manifests, `.env.example`, `.gitignore`, decision matrix |
| M2 Core architecture | DONE | LLM gateway (failover, breaker, rate limit, budget reservations), config, container |
| M3 Data layer | DONE | SQLAlchemy models, repository, Alembic migration (SQLite; Postgres untested, see T-42) |
| M4 Backend / API | DONE | FastAPI, bearer auth, rate limits, SSE trace, approve/cancel/resume, report download |
| M5 Frontend | DONE | Next.js UI, BFF session proxy, live trace, plan review, report + claim verification. Gap: the Resume flow has no E2E test yet (T-12). |
| M6 Business logic and integrations | DONE | Planner, researchers, writer, critic (deterministic quote check + LLM entailment), single-agent baseline, Tavily, Langfuse tracing. Gap: never run with live keys (T-40, T-41). |
| M7 Testing and QA | PARTIAL | Unit/integration/API (87) and browser E2E + axe (17) done. Missing: eval harness, coverage gate, CI. |
| M8 Deployment and production readiness | TODO | No CI, Docker, compose, runbook, or rollback procedure |

---

## 4. Requirement traceability (IDs from `docs/REQUIREMENTS.md`)

| ID | Requirement (short) | Status | Evidence |
|---|---|---|---|
| FR-01 | Planner decomposes topic | DONE | `agents/planner.py`, `test_happy_path_produces_cited_verified_report` |
| FR-02 | Parallel researchers | DONE | `agents/researcher.py`, `graph/builder.py` fan-out |
| FR-03 | Writer: cited claims + verbatim quotes | DONE | `agents/writer.py`, `schemas.Claim` |
| FR-04 | Critic: deterministic + LLM check (quotes may be ellipsis-stitched under strict rules, T-45) | DONE | `agents/verification.py`, `test_fabricated_quotes_are_rejected_without_llm_critic` |
| FR-05 | Critic routing, max revisions | DONE | `test_critic_rejection_triggers_one_revision`, `test_revision_loop_is_bounded_and_publishes_with_warnings`, `test_insufficient_evidence_triggers_targeted_followup_research` |
| FR-06 | Numbered citations, flagged claims | DONE | `agents/report.py`; UI shows it (E2E `runs.spec.ts`) |
| FR-07 | Live SSE trace | DONE | `routes_runs.stream_events`; UI `trace-timeline.tsx`; E2E proves it is not buffered by the proxy |
| FR-08 | Persist + resume | PARTIAL | Backend done and tested (`test_failed_run_can_be_resumed_after_providers_recover`). UI has a Resume button, no E2E (T-12) |
| FR-09 | Plan approval / edit (HITL) | DONE | Backend tests + UI + E2E (edit, drop, approve, reject) |
| FR-10 | Single-agent baseline | DONE | `agents/single_agent.py`; UI mode toggle; E2E |
| FR-11 | Cancel | DONE | Backend tests + UI + E2E |
| FR-12 | List runs, view past reports/traces | DONE | Dashboard list; the run page replays stored events |
| FR-13 | Download Markdown | DONE | `report.md` endpoint + UI link |
| FR-14 | Eval harness, scorecard | PARTIAL | Built; one full run recorded. Adversarial cases and repeats pending (T-35, T-43) |
| FR-15 | Multi-provider gateway | DONE | `llm/`, `tests/unit/test_gateway.py`, `test_adapters.py` |
| FR-16 | PDF export (Could) | TODO | Deferred |
| FR-17 | Source cache (Could) | TODO | Deferred |
| NFR-01 | Hard cost / token / step limits, pre-call check; aggregate daily and monthly ceilings (T-19) | DONE | `core/budget.py`; `test_budget_is_reserved_before_the_call`, `test_parallel_calls_cannot_overshoot_cost_cap` |
| NFR-02 | No infinite loops | DONE | `test_revision_loop_is_bounded...`, `test_step_limit_stops_the_run` |
| NFR-03 | Timeouts + retries everywhere | DONE | `core/retry.py`, `test_timeout_is_enforced_and_fails_over`, tool retry tests |
| NFR-04 | Provider failover + breaker | DONE | `test_failover_*`, `test_circuit_*` |
| NFR-05 | Web content untrusted | DONE | `tools/sanitize.py`, injection tests; flagged pages are excluded before any model sees them (T-64); the run page counts the sources left out |
| NFR-06 | SSRF protection | DONE | `tools/url_safety.py`, `test_ssrf_guard_*`, `test_fetch_blocks_redirect_to_metadata_service` |
| NFR-07 | Bearer auth; browser never sees token | DONE | Backend tests + E2E asserts an httpOnly, SameSite=Strict cookie and empty `document.cookie` |
| NFR-08 | Rate limiting | DONE | `test_run_creation_rate_limit`, `core/rate_limit.py` |
| NFR-09 | Full tracing (Langfuse) | PARTIAL | `observability/tracing.py` implemented; never verified against a live Langfuse project (T-41) |
| NFR-10 | Report P95 <= 240 s | TODO | Needs eval harness |
| NFR-11 | Citation accuracy >= 0.85 | TODO | Needs eval harness |
| NFR-12 | Failure rate <= 5% | TODO | Needs eval harness |
| NFR-13 | SQLite local, Postgres prod | PARTIAL | Only SQLite exercised; no Postgres available locally (T-42) |
| NFR-14 | Provider independence | DONE | `tests/unit/test_architecture.py` enforces it |
| NFR-15 | WCAG 2.2 AA | PARTIAL | axe-core scans (login, dashboard, plan review, finished report) + skip-link test pass. Manual screen-reader pass not done (T-13) |
| NFR-16 | All config via env | DONE | `config.py`, `.env.example` |

---

## 5. Backlog (next actions, in priority order)

Priority: **P1** blocks a required deliverable or closes the top open risk, **P2** should do, **P3** nice to have.
"Deps" lists task IDs that must finish first.

### Documentation and decisions (deliverables 1, 4, 5, 6 and the Phase 3 doc set)
| ID | Task | Pri | Deps | Done when |
|---|---|---|---|---|
| T-01 | **DONE** `ADR-001` (agent pattern), generated tables, drift test `test_adr_matrix.py` | P1 | none | Done: see `docs/decisions/` |
| T-02 | **DONE** `ADR-003` (LangGraph), plus ADR-002 (LLM gateway), ADR-004 (browser auth), ADR-005 (claim verification). New fitness test confines LangGraph to `graph/`, `container.py`, `service.py` | P1 | none | Done: see `docs/decisions/README.md` |
| T-03 | **DONE** `docs/RISK_REGISTER.md` (25 risks, 6 categories). Re-review after T-40, T-33 and before deployment | P1 | none | Done: every cited test and path verified to exist by script |
| T-04 | `docs/DEPLOYMENT_MODEL.md`: CI/CD stages, environments, rollback procedure, adapted from `sample_deployment_model.txt` | P1 | T-50, T-51 | Rollback steps are concrete (migration downgrade, image tag revert) |
| T-05 | **DONE** `docs/COST_MODEL.md` + `scripts/cost_model.py` (`extract` snapshots usage from a recorded evaluation into `config/cost_profile.yaml`; `project` prints the tables). Prices from `config/pricing.yaml`, volume and budget from `config/decision_matrix.yaml`. Re-pricing the recorded usage reproduces the recorded cost (0.0% gap). Findings: Tavily search is 43% of a run ($0.065 of $0.151); full failover to Anthropic would cost $347 a month (over the ceiling); halving wasted revisions would save about 9% (the T-45 saving, unmeasured); page size is a minor lever (2%) | P1 | T-33 | 14 tests in `tests/unit/test_cost_model.py` (arithmetic, each lever, the extraction SQL on a throwaway database, the committed profile still re-prices to the recorded cost, the doc equals the script output). **Follow-ups:** confirm the Tavily plan covers about 12,000 searches a month; test fewer searches in an evaluation run |
| T-06 | **DONE** `README.md`. The no-keys path was run literally as written (fake-backed API + dev frontend, login, run, report). The live-keys path is untested (T-40). Update the Build and deployment section when T-50/T-51 land | P1 | none | Done |
| T-07 | **PARTIAL** `docs/ARCHITECTURE.md` (verified against the code) and `docs/EVALUATION.md` are DONE. Still open: `TECHNICAL_DESIGN.md`, `API_SPECIFICATION.md` (schemas.py already points at it), `DATA_MODEL.md`, `TESTING_STRATEGY.md`, `SECURITY.md`, `IMPLEMENTATION_PLAN.md` | P2 | none | Each matches the code. Generate the API spec from FastAPI's OpenAPI where possible (DRY) |

### Frontend gaps
| ID | Task | Pri | Deps | Done when |
|---|---|---|---|---|
| T-12 | E2E test for the Resume flow (needs a way to make the fake provider fail once, e.g. a fail-next hook in `tests/e2e_server.py`) | P2 | none | A failed run shows Resume, and clicking it completes the run |
| T-13 | Manual screen-reader pass (VoiceOver) on the run page; check the trace scroller (`tabIndex=0`) and `<details>` behave | P2 | none | Notes added here |
| T-14 | Link inline citations `[n]` in the report to the source list entries | P3 | none | Clicking `[2]` jumps to source 2, keyboard accessible |
| T-15 | Eval results page in the UI (only if the harness is done and this adds value) | P3 | T-33 | Decide first; YAGNI otherwise |

### Security hardening (gaps recorded in ADR-004)
| ID | Task | Pri | Deps | Done when |
|---|---|---|---|---|
| T-16 | **DONE** Surface hardening. Frontend: a per-request nonce Content-Security-Policy (`src/proxy.ts`, `lib/csp.ts`; `strict-dynamic`, no `unsafe-inline` for scripts, `object-src 'none'`, `frame-ancestors 'none'`; the root layout renders per request because a nonce cannot be applied to a prerendered page); a same-origin check (`Origin`, else Fetch-Metadata) on every state-changing proxy route and on login and logout (`lib/request-guards.ts`). Backend: `CORS_ORIGINS` now defaults to empty (the browser never calls the API directly); `/docs`, `/redoc` and `/openapi.json` are off when `APP_ENV=production` | P2 | none | 7 browser tests (`e2e/security.spec.ts`: strict policy and a fresh nonce per request, no violations from login through a finished run, an inline-handler XSS payload blocked with a no-policy control, cross-origin POST/login/logout refused) and backend tests for production docs and CORS |
| T-17 | **DONE** Failed-login throttle: `AUTH_FAILURES_PER_MINUTE` (default 10) wrong tokens per client address, then that address gets HTTP 429 with `Retry-After`, **even for a valid token** (otherwise 200 versus 429 would reveal a correct guess). Only wrong tokens spend the allowance (a missing header or a success does not). The address comes from the socket, or from the right-most `X-Forwarded-For` entry only when `TRUST_FORWARDED_FOR=true`; the Next.js proxy forwards the caller's address. The limiter's memory is bounded (10,000 addresses, full buckets forgotten first) | P2 | none | 6 API tests (cut-off, valid token also refused, other addresses unaffected, only wrong tokens count, header forgery ignored by default, trusted-proxy identity) + 5 limiter unit tests + 1 browser test; each rule mutation-checked |
| T-18 | **DONE** Hostile-report test. `e2e/report-safety.spec.ts` feeds the renderer a hostile report by rewriting the run-detail response (`<script>`, `<img onerror>`, `<iframe>`, `javascript:`, `data:` and `vbscript:` links, a styled overlay, a tracking-pixel image) and asserts: no script, frame or handler elements; nothing runs; every remaining link is http(s) with `noopener noreferrer`; the browser never contacts the attacker's host. **It found a defect, now fixed:** an unsafe link kept an empty `href`, a dead link that would open our own page in a new tab; such links now render as plain text | P2 | none | 3 browser tests; sabotaging the URL sanitiser makes it fail |

### Risk-driven hardening (from `docs/RISK_REGISTER.md`)
| ID | Task | Risk | Pri | Deps | Done when |
|---|---|---|---|---|---|
| T-19 | **DONE** Aggregate spend ceilings: `MAX_DAILY_COST_USD` (default 25) and `MAX_MONTHLY_COST_USD` (default 300) over rolling 24 h and 30 day windows. Finished runs count at actual cost and in-flight runs at their per-run cap; a run is accepted only if `committed + its own cap <= ceiling`, so a ceiling is never exceeded. The check and the insert happen under one lock. Refusal is HTTP 429 with code `spend_ceiling`; `/api/system/status` and the dashboard show spend against both ceilings (`core/spend.py`, `RunService.start`, `RunRepository.committed_cost`) | R-18 | P1 | none | Done: `tests/unit/test_spend.py`, 4 API tests (the concurrency one is mutation-checked: without the lock 4 of 4 requests got through), 1 browser test |
| T-20 | **Data retention.** Delete-run endpoint plus a retention setting that purges runs, events and checkpoint state (checkpoints hold full fetched page text) | R-11 | P2 | none | Test: purge removes the run and its checkpoint rows; documented default |
| T-21 | **Privacy notice and Langfuse decision.** Show a public-topics-only notice at the topic field; decide between Langfuse Cloud, self-hosted, or masking prompt content before export (the trace input carries the full prompts) | R-10 | P2 | none | Notice visible and covered by an E2E check; decision recorded as an ADR |
| T-22 | Remove or wire up the `outbound_proxy` setting. It is declared in `config.py` but used nowhere (dead config; httpx may still honour proxy environment variables, which is unverified) | n/a | P3 | none | No unused setting, or the setting is applied and tested |
| T-23 | Second search provider behind the same interface, or a documented degrade path when search is down | R-21 | P3 | none | Failing search no longer fails the run when the second provider works |
| T-24 | Pin dated model snapshots where the vendor offers them; scheduled regression run of the scorecard; require an ADR for model changes | R-14 | P2 | T-33, T-34 | Pinned names in `.env.example`; a scheduled job reports score deltas |

### Evaluation harness (deliverable 3, FR-14, NFR-10..12)
| ID | Task | Pri | Deps | Done when |
|---|---|---|---|---|
| T-30 | **DONE** Scorecard defined: metrics, formulas, thresholds (read from the decision matrix), three-valued verdicts | P1 | none | `docs/EVALUATION.md` |
| T-31 | **PARTIAL** Golden dataset v1: 12 topics incl. one thin-evidence topic (`eval/golden/topics.yaml`). The adversarial cases (prompt-injection page, fabricated quote, changed meaning, dropped negation) are tracked as T-35 | P1 | T-30 | Versioned file validated by tests |
| T-32 | **DONE** Runner through the real `RunService` in both modes, sequential, hard `--max-cost` ceiling | P1 | T-30, T-31 | `python -m research_team.evaluation run` |
| T-33 | **DONE** Full golden-dataset run recorded (cost $4.26 of which judging $1.69; 32 minutes). Raw output in `eval/results/full-1/` (git-ignored) | P1 | T-32 | `docs/EVALUATION.md` section 6 |
| T-34 | **DONE** Offline end-to-end test of the whole harness with scripted fakes (`tests/integration/test_eval_harness.py`, about 4 s, runs with the normal suite) | P2 | T-32 | Passing |
| T-35 | Crafted adversarial cases with known labels (hand-built source + claim pairs): fabricated quote, real quote with changed meaning, dropped negation, prompt-injection page, thin evidence. Run them through the judge (validates the judge with independent ground truth) and the critic (measures ADR-005's known gap). **Known gap already pinned by a strict xfail** (`test_known_gap_a_plain_quote_that_drops_a_negation...` in `tests/unit/test_verification.py`): the older fuzzy fallback (score >= 90) accepts a plain quote that drops a negation; only the LLM critic catches it | P1 | T-32 | Judge and critic accuracy on known-label cases reported in the scorecard |
| T-36 | Label about 40 rows of `claims.csv` by hand (`human_label` column) and compute judge-versus-human agreement. This is the only real validation of citation accuracy | P1 | T-33 | Agreement figure in `docs/EVALUATION.md` |
| T-37 | **DONE** Anthropic credit loaded; the judge is now an independent vendor (scorecard says so) and failover was tested for real | P1 | none | Verified 2026-11-19 |
| T-38 | Reduce wasted fetches (about 4 per run: 49 pages with no readable content, 42 HTTP 403, 9 PDFs): skip hosts that never yield text (YouTube, Facebook) and consider PDF extraction | P3 | none | Fewer failed fetches in the next scorecard; no accuracy loss |
| T-39 | Record the **resolved** model snapshot per call (the response's model, e.g. `gpt-4.1-2025-04-14`), not just the requested alias; events currently store the alias. Needed for reproducible scorecards and for T-24 | P2 | none | Run events and scorecard show dated snapshots |
| T-45 | **PARTIAL** Implemented in `agents/verification.py`: a quote may be stitched with `...`, `[...]` or the ellipsis character. Accepted only if every fragment is present, in source order, within one context window (600 chars) of the previous one; the skipped source text contains no negation (so `do ... work` cannot hide `do not work`); every fragment has at least 10 characters, and fragments under 25 must match exactly. It is monotone: the whole-quote match runs first, so nothing accepted before is rejected. Replayed the 3 recorded multi-mode ellipsis quotes against their stored source text: 3 of 3 still ground (this caught a real regression in my first version). In the first evaluation 21 of 334 claims had an ellipsis; 15 were single-mode claims the old matcher rejected and the independent judge rated supported. 25 tests in `tests/unit/test_verification.py`, every rule mutation-checked. **Still open:** re-run the evaluation live to measure revisions and cost saved (needs real keys, about $4) | P2 | none | Revisions per run and cost fall with accuracy unchanged |
| T-43 | Settle ADR-001: (a) investigate why single mode returned 3 and 2 claims on two topics; (b) 3 repetitions of every topic for variance; (c) add harder and adversarial topics; (d) compare again. Decide whether the graph's extra cost (2.4 times) is worth its measured advantages (consistent coverage, verbatim quotes, abstaining on thin evidence) | P1 | T-35 | ADR-001 evidence log updated with a decision |
| T-44 | **DONE** Runs belong to the token that created them. One FastAPI dependency (`owned_run`) guards every `/runs/{id}` route (read, report, events, approve, cancel, resume) and the list and its total are filtered by owner. Another token's run and a missing run both answer 404 with the same body, so ids cannot be probed. Spend ceilings stay global on purpose. **Consequence:** the owner is a fingerprint of the token, so replacing a token (rather than adding the new one beside the old) hides its old runs | P2 | none | 3 API tests (a token cannot see or touch another's run, with the run provably unaffected; identical 404; scoped list and total); each rule mutation-checked |

### Search control and input hardening (PLANNED 2026-12-07, nothing built yet; full plan, decisions D-1 to D-8 and design in `docs/plans/search-control-and-input-hardening.md`)
| ID | Task | Pri | Deps | Done when |
|---|---|---|---|---|
| T-60 | **DONE 2026-12-07.** Tavily probe run by the owner (`eval/results/tavily-probe/20261207-174738/`, git-ignored). Findings: score 0 to 1; all 200 on-topic hits scored 0.610 or more, all 30 no-answer hits 0.335 or less (clean gap); a relative cutoff is useless (drops 0 of 200 at 0.8 times the top); domain include and exclude honoured, block beats allow; Tavily accepts a URL as a domain but returns HTTP 400 for an invalid suffix and silently ignores unknown parameters. Written up in ADR-007 and plan section 9. Open: credit cost per search (dashboard difference not given), optional round 2 | P1 | none | Facts recorded (done) |
| T-61 | **DONE 2026-12-07** (ADR-006). `input_gate.py` `InputGate`: refuses hidden and control characters, markup (`< { } ` backtick, backslash), encoded blobs, Cyrillic look-alikes, spaced-out letters, eight families of second-person command patterns, over-long plan fields; HTTP 422 with a generic message and the field, before any run exists; `screened()` logs rule, field, digest and length (never the text) and spends a per-token hourly allowance (`INPUT_REJECTIONS_PER_HOUR`, default 10; the lockout is checked first); every prompt that sees user text tags it (`wrap_user_input`) and carries the shared `USER_INPUT_RULES`; `normalize_plan` truncates model-written plans to the same limits. 118 new tests (108 corpus cases, API: no run row, no search, no model call), 15 mutations all caught. Known limits: pattern gate, English only, `>` is allowed. Original scope: deterministic block (HTTP 422, no run created) for topic, plan edits and domain fields; one helper wraps user text in every prompt (today only the planner wraps the topic); cap plan-edit string lengths. No LLM is used to block, by owner rule: no bad prompt may reach any LLM | P1 | none | Hostile corpus rejected with zero LLM calls; recording fake provider proves no hostile string reaches any LLM request; benign corpus passes; mutation-checked |
| T-62 | **DONE 2026-12-07** (ADR-006). `content_policy.py` + `config/content_policy.yaml` (`CONTENT_POLICY_FILE`): 9 categories, each a cue + action + object intent (never a bare word), strictly validated on load (unknown keys, bad patterns, duplicate ids rejected); **the file's own examples are run at every start and a policy that does not behave as written stops the server** (so a bad edit cannot ship silently); applied by the input gate after the injection checks to the topic and to plan edits (a stricter cue-free keyword mode for search queries a person types); a refusal shows the category's own message (self-harm points to help). Checked on 122 real planner queries and 12 topics: 0 false refusals. 173 tests (every example is a test case; shared benign corpus of 70+ topics; loader failures; 3 known gaps pinned as strict xfails: leetspeak, extra words between cue and action, object-before-action query), 12 mutations all caught. No library fits (plan section 6). **Owner action: review the 9 categories and their messages in `config/content_policy.yaml`** | P1 | T-61 | Done; owner review of categories still open |
| T-63 | **DONE 2026-12-07** (ADR-007, implementation notes there). `core/domains.py` (strict `normalise_domain`/`normalise_list`, `DomainPolicy`, one label-boundary matcher; validation is structural because no public-suffix list is bundled, and Tavily's 400 is shown rather than swallowed); `allow_domains`/`block_domains` on `POST /api/runs` (422 with what to type, at most 20, no overlap, none the server blocks), stored on the run (migration `c4a8d2e61f33`), rebuilt on start and resume; operator `BLOCKED_DOMAINS` (validated at startup); `gather_sources` passes the lists to Tavily and enforces them before fetching and on the post-redirect URL (`domain_filtered` event); an empty allow-list result becomes a gap naming the sites, with a run-page notice and no fall-back; new-run form "Advanced" section (native disclosure, accessible), sites shown in the run header, shared `Notice` component. Tests: 61 unit and 31 API; 5 new browser tests (40 pass, accessibility scans with the section open and with the notice); 20 mutations caught. Original scope: **Allow and block domains.** Per-run fields, collapsible "Advanced settings" UI, strict validation (reject, never auto-fix, valid public suffix), run columns plus migration, one matcher module, Tavily parameters, enforcement on results and on the final URL, operator env blocklist that always wins, empty-result message asking the user to widen the list or remove the allowed sites (no fallback to the open web), and a Tavily 400 shown as a domain-list message instead of being swallowed as "no results" (D-10). ADR-007 | P1 | none | Plan section 5.3 tests; axe scan of the new section; a restricted run cites only the allowed domain |
| T-64 | **DONE 2026-12-07** (ADR-006, R-05). `find_injections` returns each match with a snippet; the fetcher screens the page title as well as the body; `gather_sources` drops every flagged page (`exclude_flagged_page`) and emits a `source_excluded` event (url, sub-question, matched rules, snippets); the run page says "N sources were left out ..." from those events (no result-schema change; the trace labels each one); single mode shares the path. Tests: unit (snippets, real fetcher on a hostile title and body, no model call when every page is flagged) and API in both modes (no model request ever contains a flagged page); a hostile fetcher now runs in the browser suite (35 E2E tests pass, accessibility scans include the banner). 8 mutations caught after tightening two. `Source.injection_flags` is kept (always empty now) so older runs and evaluation records still load. Original scope: **Drop flagged pages.** Injection detection also on titles; flagged pages never reach any LLM; matched snippet recorded; UI shows "N sources excluded" (data: 1 of about 205 fetches flagged, probably a false positive) | P1 | none | Recording fake proves a flagged page is in no LLM request |
| T-65 | Record the retrieval funnel: per-hit Tavily score and rank, evidence count per source (scores are not stored today) | P2 | none | One eval run gives a score-versus-yield table |
| T-66 | **Absolute score floor** `SEARCH_MIN_SCORE`, starting 0.5, chosen from the probe (inside the empty band 0.335 to 0.610), with **no minimum-pages guarantee** (all hits below it means a gap, which is the abstain behaviour). A/B on the eval harness; the thin-evidence topic must abstain; applies to single mode too. ADR-007 | P2 | T-65 | Number confirmed or changed from data; no loss of accuracy or coverage |
| T-67 | Relevance method (BM25 chunk selection first, fast-model grader second), **only if T-65 shows real waste** (failed fetches, 33%, and head truncation look like the bigger losses) | P3 | T-65 | ADR with measured evidence |
| T-68 | Cap search and fetch concurrency in one place (`tools/instrument.py`) and delete the unused `researcher_concurrency` setting (`config.py`, never read; nothing limits search or fetch today). Optional: run a sub-question's up to 2 searches together (about 2 s each today, one after another) | P2 | none | Setting removed; test caps tool calls in flight |

### Quality, CI and deployment (deliverable 5, M7, M8)
| ID | Task | Pri | Deps | Done when |
|---|---|---|---|---|
| T-50 | GitHub Actions: backend (ruff, mypy, pytest), frontend (typecheck, lint, build), E2E (Playwright + axe) | P1 | none | All three jobs green on push |
| T-51 | `backend/Dockerfile`, `frontend/Dockerfile` (uses `output: standalone`), `docker-compose.yml` with Postgres. Docker is **not installed locally**, so verify in CI | P2 | none | `docker compose up` serves the app; healthchecks wired to `/healthz` and `/readyz` |
| T-52 | Coverage report + threshold for the backend | P3 | T-50 | Gate in CI |
| T-53 | Dependency/security scan in CI (for example Snyk; never suppress findings to pass) | P2 | T-50 | Scan runs, findings triaged |

### Verification debts (implemented but never proven against the real world)
| ID | Task | Pri | Deps | Done when |
|---|---|---|---|---|
| T-40 | **PARTIAL** Live verification. Done: OpenAI, Anthropic and Tavily work with real keys; a full evaluation ran through the service layer; failover proven (OpenAI key made invalid, a full run completed on Anthropic with 9 failover events). Not done: a run through the UI and real browser; Langfuse keys missing (T-41) | P1 | none | A run through the UI recorded here |
| T-41 | Check traces appear in Langfuse (NFR-09). **BLOCKED:** needs `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` (currently unset, tracing export is disabled) | P2 | T-40 | A run's observations are visible with tokens and cost |
| T-42 | Run the API test suite and migrations against Postgres (NFR-13), e.g. in a CI service container | P2 | T-50 | Green on Postgres |

**Critical path:** T-40 and T-32 lead to T-33 (real cost and quality numbers), which feeds T-05 (cost model) and the eval-based NFRs (10, 11, 12). T-50 leads to T-51, which leads to T-04. The ADRs, risk register and README (T-01, T-02, T-03, T-06) are independent and can run in parallel.

---

## 6. Decisions, gotchas and facts worth remembering

- **Auth design (NFR-07):** the browser never holds the API token. `POST /api/session` validates it against the backend (`/api/auth/check`) and stores it in an httpOnly, SameSite=Strict cookie. `/api/backend/[...path]` (a Next route handler) adds the bearer header and streams responses, so a plain `EventSource` works for SSE. The proxy only allows `runs/*` and `system/*` with strict segment validation. Responses carry `Cache-Control: no-cache, no-transform` so compression cannot buffer the event stream.
- **Live usage:** the run row only receives its totals at the end, so the UI sums tokens and cost from trace events while the run is active, then switches to the stored totals. "Steps" means graph nodes started (single-agent: LLM calls), matching how the backend's `BudgetGuard` counts.
- **Planner ids:** the backend renormalises sub-question ids to `q1`, `q2`, ... whatever the model returned. Tests must not assume the model's ids.
- **E2E stack:** `backend/tests/e2e_server.py` is a real FastAPI app + real SQLite + migrations with scripted fake LLM/search/fetch (0.4 s LLM delay so runs are observable). Test-only; never imported by production code.
- **Playwright browsers:** if downloads are blocked on your network, use installed Chrome with `PLAYWRIGHT_CHANNEL=chrome`. In CI, use `npx playwright install chromium` and leave the variable unset.
- **First start:** run `uv run alembic upgrade head` BEFORE starting the API, otherwise startup crashes with `no such table: runs`. The API boots in about 5 s. With no provider keys it still starts (auth fails closed with 401) but `/readyz` returns 503.
- **Package installs:** Python via `uv` from public PyPI; npm from the public registry (both lockfiles resolve there).
- **Environment facts:** Python 3.12.5, uv 0.10.4, Node 24. No Docker, Postgres or Redis locally.
- **Style rules:** keep files under about 600 lines; DRY/YAGNI; conventional commits; commit often; never commit `.env`. No emojis in files (an emoji filter strips them).
- **Open questions from Phase 1** (LLM provider, search API, orchestrator, DB, observability, HITL, auth) were all resolved in code: OpenAI primary + Anthropic fallback, Tavily, LangGraph, SQLite then Postgres, Langfuse, HITL implemented, bearer token + BFF cookie. They still need to be written down as ADRs (T-01, T-02).

---

- **Provider facts (measured 2026-11-19):** OpenAI and Anthropic aliases resolve to dated snapshots (`gpt-4.1` to `gpt-4.1-2025-04-14`), so pinning is possible (T-24, T-39); run events record the alias, not the snapshot. Failover works: with OpenAI invalid, every call went to Anthropic and the circuit opened after 3 failures. Anthropic as the *only* generator cost about 1.5 times more than OpenAI on the same topic.
- **The single-agent baseline has no critic**, so its "supported" verdicts are only the deterministic quote check. The critic's own verdicts must never be compared across modes or used as accuracy: use the judge (ADR-005, `docs/EVALUATION.md`).
- **Measured cost (12 topics, one run each, indicative):** multi mean $0.151 (P95 $0.226, 54 s median, 121 s P95); single mean $0.064. At 50 runs a day the multi-agent mean is about $227 a month against the $300 ceiling (about $73 headroom); at P95 every run it would be about $339, so the ceiling holds on average but not in a bad month. Judging adds about $0.14 per topic and is for evaluation only. Feeds T-05.
- **Evaluation findings (see `docs/EVALUATION.md` section 6):** accuracy 0.96 both modes; the graph won on consistency and on abstaining with thin evidence, not on accuracy; the judge flagged 7 small overstatements the critic had approved; the quote matcher rejects `...`-stitched quotes (T-45).
- **Local ports:** an orphaned backend holds 8000, so local dev uses API 8001 and UI 3001 (`BACKEND_URL=http://127.0.0.1:8001 npm run dev -- --port 3001`).
- **Gemini facts:** Gemini 3 models think before answering; thinking tokens count against `maxOutputTokens` and are billed as output (the adapter adds 2,048 headroom). Model availability varies by key and by day: probe with a real call before choosing defaults.
- Strict YAML typing matters: an unquoted `23.5` in the golden dataset parsed as a number; the dataset schema caught it. Quote numeric-looking keywords.

## 7. Session log (newest first, keep entries short)

| Date | What happened | Commit(s) |
|---|---|---|
| 2026-12-08 | **Per-person runs: `users` table and `runs.user_id`.** Migration `d7e3a91b5c42` adds `users` (id `gh:<id>`, login, created and last-seen times) and a nullable `runs.user_id` (foreign key, index on user_id and created_at; downgrade included). `require_token` now returns a `Caller`; the sign-in proxy also sends `X-ChorusLab-Login` (validated, display only). Creating a run upserts the user; list, every run route (detail, events, report, approve, cancel, resume) and the per-person daily cap use one rule (`_mine`). Older rows keep user_id NULL and stay visible to their owner. Token mode unchanged. Also: dropped the code walkthrough test (owner decision, the page is not kept) and fixed a security test that polled as the wrong caller. 9 new tests; backend 627 passed + 4 xfail; browser suite 40 passed. | uncommitted |
| 2026-12-07 | **Probe results analysed; ADR-006 and ADR-007 written (no product code yet).** The owner ran `scripts/tavily_probe.py` off the VPN (33 calls). Key finding: scores separate cleanly (on-topic hits all 0.610 or more, no-answer hits all 0.335 or less), so the cutoff is an **absolute floor** (start 0.5), not a relative one, and without a minimum-pages guarantee; the real thin-evidence topic scored 0.102 at best. Also: Tavily is lenient about domain format, returns HTTP 400 for an invalid suffix (our code would have swallowed it as "no results"), ignores unknown parameters silently. New decisions D-9 and D-10 in the plan. ADR-006 (input screening) and ADR-007 (search control) added to `docs/decisions/`; the old ADRs are untouched (policy: supersede, never edit). | docs commit |
| 2026-12-07 | **Planning session (no product code changed).** Reviewed search control end to end against the code and the recorded evaluation: Tavily is called with only query, count and depth; there is no score cutoff, no domain control, no relevance check; scores are not stored; one researcher runs per sub-question; `researcher_concurrency` is dead config; the topic is wrapped as data only in the planner; plan-edit strings are uncapped; injection-flagged pages still reach the LLM. Owner decisions recorded as D-1 to D-8 in `docs/plans/search-control-and-input-hardening.md`: block injection-looking topics, content policy required (keyword matcher), allow and block domains in a collapsible Advanced settings section with strict validation, empty allowed-site results shown to the user, drop flagged pages. Built and tested `scripts/tavily_probe.py` (11 tests) for the owner to run off the VPN (Tavily is unreachable from the VPN). Drafted and self-checked the content policy YAML (it exposed and fixed 4 false positives). Library check: none fits. New backlog T-60 to T-68. Backend now 208 passed + 1 xfail. | `d9585ef`, plan commit |
| 2026-12-06 | **Housekeeping and local-dev fixes.** Debugged a failed local login: the token was fine, but the git-ignored `frontend/.env.local` pointed `BACKEND_URL` at port 8001 while the API ran on 8000, so login reported the API as unreachable (recorded in CLAUDE.md gotchas, with the debug order). Added a cheap session-start protocol and a topic-to-doc index to CLAUDE.md so a session does not scan the repo. Committed the work that had accumulated uncommitted: frontend restyle (self-hosted fontsource fonts, updated styles across the components), a dashboard test for an API that predates spend ceilings, the offline single-run debug runner and `.vscode/` configs, a generated code walkthrough page (kept in sync by a test; regenerate with `python docs/code_walkthrough/build.py`), a Langfuse setup guide and `scripts/check_langfuse.py` (T-41 stays BLOCKED on keys). Backend 197 passed + 1 xfail, ruff, mypy, tsc and eslint clean; the browser suite was not re-run. | housekeeping commits |
| 2026-11-20 | **T-18 and T-05.** Hostile-report browser tests (found and fixed a dead-link defect; sabotage-checked). Cost model: `scripts/cost_model.py` + `docs/COST_MODEL.md`, generated tables kept identical to the script by a test. **Finding that corrected my own earlier advice:** web search is 43% of a run's cost, and page size barely matters because the page-reading stage runs on the cheap model. Deliverable 4 done (4 of 6). 14 new backend tests (194 total + 1 xfail), 3 new browser tests (31). | cost model + report tests |
| 2026-11-20 | **Security hardening (T-16, T-17, T-44).** Nonce CSP, same-origin checks on the proxy, production docs off, CORS off by default; failed-login throttle per client address (lockout checked before the token is compared, so there is no 200-versus-429 oracle); runs scoped by owner with identical 404s. Mutation-checking found an equivalent mutant (FastAPI ignores `docs_url` when `openapi_url` is None) and two test mistakes of mine (a `strict-dynamic` payload that was not a real attack, an assertion on an echoed id). E2E ports are now configurable (`E2E_API_PORT`, `E2E_WEB_PORT`) because Playwright silently reuses a stale server. 18 new backend tests (180 total + 1 xfail), 7 new browser tests (28). | security commits |
| 2026-11-20 | **T-19 and T-45.** Aggregate spend ceilings (daily $25, monthly $300 by default; in-flight runs reserve their cap; lock-protected; 429 `spend_ceiling`; spend meters on the dashboard). Ellipsis-stitched quotes accepted under strict rules (ordered, close together, no hidden negation, minimum fragment sizes), monotone with the old behaviour; a replay of recorded runs caught and fixed a regression before it shipped. Moved `Meter` into `ui.tsx` for reuse. Found and pinned (strict xfail) a pre-existing gap: the fuzzy fallback accepts a dropped negation. 37 new backend tests (162 total + 1 xfail) and 1 browser test (21). The T-45 saving is not yet measured. | spend + quote commits |
| 2026-11-20 | **Gemini added as a third provider + per-run provider dropdown.** New `GeminiProvider` (plain httpx, thinking tokens billed as output, key in a header), `GOOGLE_GEMINI_API_KEY`, default order `openai,anthropic,gemini`. A run can be pinned to one provider (`llm_provider` in the API, `runs.llm_provider` column + migration `9b1f4c2a7d10`, dropdown in the UI that lists only configured providers and remembers the choice); a pinned run never fails over. 19 new backend tests and 3 new browser tests. **Live check:** a full multi-agent run pinned to Gemini completed with no failover. Gemini quality is unmeasured (not run through the eval harness). Defaults chosen by measurement: `gemini-3.8-flash` took ~55 s per trivial call, flash-lite 2.3 s, 3.1-pro hit a free-tier quota, 2.5 models return 404 for new keys. Gemini 3.x prices are unverified estimates. Local dev servers use ports 8001 (API) and 3001 (UI) because an orphaned process holds 8000. | gemini commit |
| 2026-11-19 | Anthropic credit loaded and verified; failover tested end to end. Full evaluation run (24 runs, $4.26, independent judge): accuracy 0.96 both modes, ADR-001 revisit trigger met, findings recorded in ADR-001 and `docs/EVALUATION.md`. Documented API-token authentication in `docs/ARCHITECTURE.md`. Fixed CLI output buffering. New backlog T-43 to T-45. | docs commit |
| 2026-11-19 | Verified provider keys (OpenAI and Tavily work; Anthropic has no credit). Built the evaluation harness (dataset, runner, independent judge with hidden control claims, scorecard with interval-based verdicts, CLI) and tested it offline. Ran it live once. Wrote `docs/EVALUATION.md` and `docs/ARCHITECTURE.md`. | `02450f1` and the docs commit |
| 2026-11-19 | Risk register (25 risks, 6 categories) and README. Verified the register's claims by script and the README's no-keys path by running it. Findings added to the backlog (T-19 to T-24): no aggregate spend cap, no data retention, dead `outbound_proxy` setting, `/docs` unauthenticated. | risk register + README commit |
| 2026-11-19 | ADRs: wrote ADR-001..005 and the ADR index. Added `test_adr_matrix.py` (generated tables must match the YAML, mutation-checked) and an architecture test confining LangGraph. Review of my own work found a real gap: failed auth attempts are not rate limited (T-17). | ADR commit |
| 2026-11-19 | Status audit. Fixed 5 ruff issues in the migration. Built the whole frontend (login, dashboard, run page, plan review, report, claim verification, usage meters, live trace), the BFF proxy, the offline E2E stack, and 17 Playwright specs including axe WCAG 2.2 AA scans. Created this tracker. | `dbee8c2`, `002f6af`, tracker commit |
| 2026-11-19 | Backend built over 6 commits: foundation + matrix, LLM gateway, tools, agents + graph, API + persistence, env + smoke test. | `01fca30` to `cae3dd5` |
