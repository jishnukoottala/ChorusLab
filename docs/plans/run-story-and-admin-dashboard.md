# Plan: a readable run story and an admin dashboard with operational KPIs

**Status: DRAFT for owner review (2026-12-14). Nothing is built. No code until the owner answers section 11.**
Backlog rows are T-128 to T-141 in `docs/PROGRESS.md` section 5. Decision record: ADR-012 (proposed).
Requirements: FR-21, FR-22 (proposed).

---

## 1. How to resume (read this first)

1. Read section 11 (open questions). Each has a recommendation; the build follows the recommendation unless the owner
   chose otherwise. Record the answers in section 11 and flip ADR-012 to Accepted in the same commit.
2. Build in the order of section 9. Part 0 (instrumentation) goes first: both the run story and the dashboard read it.
3. Orient: `git log --oneline -5`, `grep -n "T-9[5-9]\|T-10[0-8]" docs/PROGRESS.md`, this file, then
   `core/context.py` (TraceEvent), `llm/gateway.py` (llm_call, llm_failover), `tools/instrument.py` (tool_call),
   `graph/builder.py` (node events), `frontend/src/components/trace-timeline.tsx`, `frontend/src/lib/format.ts`.

## 2. Why this exists

The owner, 2026-12-14: the run page shows the raw trace, and a normal user gets no meaning from reading it. The trace should
say, in detail, which question is being researched by which model, and every step should be explained. The owner also wants
an admin dashboard with operational metrics and defined KPIs.

Two audiences, two views:

| View | Who | Question it answers |
|---|---|---|
| **Run story** (replaces the "Live trace" card) | Whoever owns the run | "What is my research team doing right now, for which question, with which model, and what did it cost?" |
| **Admin dashboard** (new `/admin` page) | Admins only | "Is the system healthy, fast, affordable and producing trustworthy reports, across all runs?" |

The learning goal of this project is agent orchestration, so both views make the orchestration visible: fan-out, per-agent
models, failover, the critic loop and human-in-the-loop gates.

## 3. What exists today (verified in the code, 2026-12-14)

**Events.** Every step is a `TraceEvent` (`core/context.py`), persisted to `run_events` (seq, type, agent, JSON payload,
tokens, cost, created_at) and streamed over SSE. 27 event types. The useful ones:

| Event | Emitted by | Payload today | Gap for this plan |
|---|---|---|---|
| `node_started` / `node_finished` | `graph/builder.py` `agent_node` | `node` | No sub-question, no duration; hidden in the UI |
| `llm_call` | `llm/gateway.py` | `purpose` (e.g. `researcher.extract`), `provider`, `model` (alias), `latency_ms`, tokens, cost | **No sub-question**: parallel researchers interleave, so a call cannot be tied to its question. Model is the alias, not the snapshot (T-39) |
| `llm_failover` | `llm/gateway.py` | `purpose`, `from`, `to`, `error_kind`, `error` | No sub-question |
| (retries) | `core/retry.py` via gateway | **not emitted** | Retries are invisible today |
| `tool_call` | `tools/instrument.py` | `tool` (`tavily_search`, `page_fetch`), `args` (query or URL **and `sub_question`**), `ok`, `error`, `latency_ms`, results or chars | Good: already attributed |
| `research_notes` | `builder.py` researcher node | `sub_question`, `sources`, `evidence`, `gaps` | Good |
| `evidence_filtered`, `domain_filtered`, `source_excluded` | researcher | `sub_question`, counts | Good |
| `agent_error` | researcher node | `sub_question`, `error` | Good |
| `draft_written` | writer | `revision`, `claims`, `title`, `followup_round` | Good |
| `critic_verdicts` | critic | `total`, `supported`, `unsupported`, `insufficient_evidence`, `deterministic_failures`, `followup_queries` | Good |
| `report_checked` | verifier | coverage, `flagged`, `moved_to_appendix`, judge status | Good |
| `plan_*`, `followup_*`, `awaiting_approval` | service, planner | round, kind | Good |
| `budget_stopped`, `run_finished`, `run_paused` | `service.py` | status, cost, tokens, steps, error | Good |

**Tables.** `users` (id `gh:<numeric id>`, login, created, last seen), `runs` (status, mode, intent, provider pin, owner,
user_id, limits, plan, report, result, cost, tokens, steps, created/finished), `run_events`, `report_versions`.

**Not recorded anywhere a dashboard can read:** input-gate refusals (logged as `input_rejected` log lines only, no table),
rate-limit 429s, retries, spend-ceiling refusals at run creation, sign-in attempts and denials (frontend only), Tavily plan
credits.

**Langfuse** (`observability/tracing.py`) is wired but never run with real keys (T-41). Langfuse has a Metrics API, but this plan
does not depend on it: the dashboard reads our own database, Langfuse stays the deep-debugging tool (decision D-3 below).

**Tavily** offers `GET /usage` (key usage and plan limit), so credits remaining can be shown without scraping.

**UI.** `trace-timeline.tsx` (44 lines) lists events with `describeEvent` (`lib/format.ts`), hiding only node start/finish.
No charting library is installed.

**Access.** Sign-in is GitHub OAuth in the Next.js BFF with the `ALLOWED_GITHUB_EMAILS` allowlist (`lib/github/allowlist.ts`).
The backend trusts the person only through the proxy token plus the user header (`api/security.py`, `Caller.user_id`).
There is no role of any kind. `REQUIREMENTS.md` lists multi-tenant accounts and RBAC as out of scope for v1: a single admin
flag is not RBAC, but the owner should confirm (Q-1).

## 4. Part A: the run story (user-facing)

### 4.1 What the person sees

**Role rule (owner answers to Q-7 and Q-10, via the roles plan, ADR-011 and BR-11):** a regular user sees the story in plain language with stage names, questions, status, searches in words and times, but **no model or provider names, no costs, no tokens and no raw trace**. An admin sees everything below, including the "Technical details" toggle. The server builds a role-specific story document (the user version never contains the forbidden keys, same rule as `RunOut`); hiding fields in the browser is not enough.

The run page gets a **story** in place of the event list, ordered by stage. Each stage is a card that is live while running and
collapses to one line when done. Raw events stay available to admins under a "Technical details" toggle (for the owner's learning); regular users never receive them.
The sketch below is the **admin** view and is illustrative (topics, models and numbers are made up); a regular user sees the same cards without the model, provider, cost and token parts.

```
1. Plan                done   12 s   $0.004   planner on gpt-4.1-mini (OpenAI)
   5 questions planned. You approved it in round 2 of 3 (you added 1 question).
2. Research            4 of 5 done, 1 running                     $0.061
   Q1  What do heat pumps cost to install in the UK?        done   18 s  $0.014
       Model: gpt-4.1-mini (OpenAI). Searched 2 queries, 9 results, read 5 pages, kept 7 quotes.
       > Searched "heat pump installation cost UK 2026" (5 results)
       > Read ofgem.gov.uk, which.co.uk, ... (1 page skipped: flagged as possible prompt injection)
   Q3  ...                                                   running  9 s
       OpenAI did not answer (rate limited). Retried twice, then switched to Anthropic claude-sonnet-5.
   Q5  ...                                                   no sources found on your allowed sites
3. Write               done   draft 1: 24 claims, 3 sections     writer on gpt-4.1 (OpenAI)
4. Check               critic on claude-sonnet-5 (Anthropic): 22 of 24 claims supported, 2 sent back for revision
5. Revise (1 of 2)     ...
6. Report check        4 of 5 questions answered, 1 partial. 1 section moved to the appendix as off-topic.
Total  2 min 41 s   $0.142 of your $0.20 cap   38 model calls   11 searches   23 pages read
```

Rules for the copy: plain sentences, no internal names (`researcher.extract`, `node_started`) outside "Technical details", the
provider name next to every model name (admin only), times in the person's local time zone, money to the cent with the cap beside it (admin only; users see their credit balance, ADR-011).

### 4.2 Per-question detail (the owner's main ask)

For every plan question: the question text, status (queued, searching, reading, extracting, done, failed, no sources), the
agent and, for admins, **every model that worked on it** (with provider, attempts and failovers), each search query with its result count,
each page read (domain, title, kept or dropped and why), evidence kept, gaps the researcher reported, time, tokens and cost.
Follow-up rounds add their gap questions as new rows marked "added in follow-up 1".

For the writer, critic and verifier (which work on the whole report, not one question): the model, the revision number, and
what came out (claims, verdict counts, questions answered).

### 4.3 How it is built

A **projection**: a pure function from a run's events (plus the run row) to a story document. Same input, same output; replay
of a finished run and the live view use the same code. Two options (Q-3):

| Option | Pros | Cons |
|---|---|---|
| **Backend projection** (`story.py`, `GET /api/runs/{id}/story`, the SSE stream sends a "story changed" hint) | One implementation shared with the dashboard's per-stage latency; tested with the existing pytest fixtures; the browser downloads one small document, not hundreds of events | Python, not TypeScript; one more endpoint |
| Frontend projection (`lib/story.ts` over the events the page already streams) | TypeScript (owner's main language); no backend change for the view | Logic duplicated for the dashboard; long runs stream many events to the browser |

**Recommendation: backend projection**, because the admin KPIs for stage latency and per-question outcome need the exact same
grouping, and duplicating it in two languages invites drift. The rendering (cards, copy, toggles) is all TypeScript.

### 4.4 What must be recorded that is not today (part 0 of the build)

1. **Attribution scope.** A `contextvars.ContextVar` "step scope" holding `{stage, sub_question, round, revision}`, set by the
   researcher, writer, critic and planner nodes (one `with step_scope(...)` per node). The gateway and the tool instrument read it
   and stamp every `llm_call`, `llm_failover` and `tool_call` payload. Context variables are copied into each asyncio task, so
   parallel researchers keep their own scope. This is the one change that makes "which question, which model" answerable.
2. **Retry events.** `llm_retry` (purpose, provider, attempt, error kind, wait) from the gateway's retry callback.
3. **Resolved model snapshot** in `llm_call` (T-39, already in the backlog; pulled forward).
4. **Durations.** `node_finished` gains `duration_ms`; `llm_call` already has `latency_ms`.
5. **Page titles** in `page_fetch` summaries (domain is derivable from the URL already in `args`).

All additive: old events still render (missing fields show as "not recorded for this run").

## 5. Part B: the admin dashboard

### 5.1 Pages

| Page | Content |
|---|---|
| **Overview** | KPI tiles for the selected window (24 h, 7 d, 30 d): runs, success rate, P50/P95 run time, spend vs daily and monthly ceilings, cost per successful run, unsupported-claim rate, provider error rate, Tavily credits left. Each tile shows the previous window for comparison |
| **Runs** | Table of all runs: time, user (login), mode, intent, status, duration, cost, questions, claims supported/total, failovers, retries. **No topic or report text by default** (section 7). Filters by status, user, provider, date |
| **Reliability** | Status breakdown over time, failure reasons, provider error and failover rates by provider and purpose, retries, search and fetch error rates, interrupted and resumed runs |
| **Cost** | Spend per day vs ceilings, cost split by agent (planner, researcher, writer, critic, verifier) and by provider, search share of cost, cost per run distribution, runs stopped by the cap |
| **Quality** | Citation accuracy proxy, unsupported-claim rate, revision loop rate, questions answered/partial/missing, sources per question, injection-flagged pages, follow-up rate |
| **Users** | Per user: runs, spend, last active, cap hits, refusals. Login only, never content |

### 5.2 KPI definitions

Every KPI is computed over a time window, from runs **created** in that window unless noted. "Today" columns say where it can be
computed from now; "New data" says what part 0 or part B must add.

**Volume and adoption**

| KPI | Definition | Source today | New data |
|---|---|---|---|
| Runs per day | count(runs) by day, split by mode and intent | `runs.created_at` | none |
| Active users | distinct `user_id` with at least one run in the window | `runs.user_id` | none |
| Plan approval rate | runs that left plan review approved / runs that entered review | `plan_approved`, `plan_expired`, `awaiting_approval` events | none |
| Mean review rounds | average plan rounds before approval | `plan_revised` events | none |
| Follow-up usage | runs with at least one follow-up / finished runs; rounds per run | `report_versions.trigger` | none |
| Downloads | downloads per format | none | download counter (T-137) |

**Reliability**

| KPI | Definition | Source today | New data |
|---|---|---|---|
| Run success rate | `completed` / (all terminal runs); also failed, budget_exceeded, cancelled, interrupted rates | `runs.status` | none |
| Top failure reasons | failed runs grouped by error class | `runs.error` (free text) | an `error_kind` column (T-131) |
| Researcher failure rate | `agent_error` events / questions researched | events | none |
| Empty-question rate | questions with 0 sources / questions researched | `research_notes.sources == 0` | none |
| LLM error rate per provider | failed attempts / attempts, per provider and model | `llm_failover` only (final failures) | `llm_retry` and per-call rows (T-128, T-129) |
| Failover rate | runs with at least one `llm_failover` / runs; failovers per 100 calls | events | none |
| Search error rate | `tool_call` with `ok=false` / searches, per tool | events | none |
| Resume success | resumed runs that completed / resumed runs | none | `run_resumed` event (T-131) |

**Speed** (P50 and P95)

| KPI | Definition | Source today | New data |
|---|---|---|---|
| Run time | `finished_at - created_at`, excluding time waiting for the person's approval | runs, approval events | approval wait recorded (T-131) |
| Time to first plan | `plan_created.ts - run_started.ts` | events | none |
| Stage time | per stage: plan, research (fan-out wall time), per question, write, critic, revision, report check | `node_started`/`node_finished` pairs (ambiguous for parallel nodes) | `duration_ms` and scope (T-128) |
| Model latency | `llm_call.latency_ms` by provider, model, purpose | events | none |
| Search and fetch latency | `tool_call.latency_ms` by tool | events | none |

**Cost and budget**

| KPI | Definition | Source today | New data |
|---|---|---|---|
| Spend vs ceilings | sum(cost) per rolling 24 h and 30 d against `MAX_DAILY_COST_USD` and the monthly ceiling | `runs.cost_usd`, `core/spend.py` | none |
| Cost per successful run | sum(cost of all runs) / completed runs (failed runs count against it) | runs | none |
| Cost split | by agent, provider, and LLM vs search | event cost by `agent`, `tool_call.cost` | none |
| Cap hit rate | `budget_exceeded` runs / runs | `runs.status` | none |
| Ceiling refusals | run creations refused by a spend ceiling | none | counter row (T-131) |
| Per-user spend | sum(cost) by user vs `MAX_USER_DAILY_COST_USD` | runs | none |
| Tavily credits left | plan limit minus usage | none | `GET /usage` on Tavily, cached 1 h (T-136) |

**Quality and trust** (proxies, not truth: BR-08 still holds, no single quality score)

| KPI | Definition | Source today | New data |
|---|---|---|---|
| Supported-claim rate | supported / total claims, final critic pass | last `critic_verdicts` per run | none |
| Unsupported-claim rate | (unsupported + insufficient) / total, final pass | same | none |
| Deterministic quote failures | quote-check failures / claims | `critic_verdicts.deterministic_failures` | none |
| Revision loop rate | runs needing at least one revision; mean revisions | `draft_written.revision` | none |
| Question coverage | answered / partial / missing share | `report_checked.coverage` | none |
| Off-topic sections | sections moved to the appendix per run | `report_checked` | none |
| Sources per question | mean pages read and kept | `research_notes` | none |

Citation accuracy as measured in `docs/EVALUATION.md` (independent judge) is an **eval** number, not a production one. The
dashboard links the latest scorecard instead of mixing the two.

**Safety and input**

| KPI | Definition | Source today | New data |
|---|---|---|---|
| Input refusals | input-gate 422s by rule (never the text) | log lines only | `gate_refusals` rows (T-131) |
| Injection-flagged pages | pages dropped by the injection check | `source_excluded` | none |
| Domain-filtered results | results refused by the site lists | `domain_filtered` | none |
| Rate-limit hits | 429s by limiter | none | counter (T-131) |

**Orchestration (the learning goal)**

| KPI | Definition | Source today | New data |
|---|---|---|---|
| Fan-out width | questions researched in parallel per run | `research_notes` count | none |
| Parallel speed-up | sum of per-question times / research wall time | none | scoped durations (T-128) |
| Multi vs single | the KPIs above split by mode, side by side | `runs.mode` | none |
| Calls per run | model calls by agent per run | events | none |

### 5.3 Where the numbers live (D-2)

| Option | Pros | Cons |
|---|---|---|
| Query `run_events` JSON on demand | Nothing new to write | JSON extraction differs between SQLite and Postgres; slow as events grow; dies with T-20 retention |
| **Narrow `call_log` table + a `run_metrics` row per run** | Plain columns, portable SQL, fast; contains **no content** so it can outlive report deletion (T-20) | Two writers to keep in step with events; a migration |
| Langfuse Metrics API | Already built for this | Unverified (T-41), external dependency, no runs/users/ceilings data |
| External product analytics (PostHog etc.) | Rich charts | Sends usage data to a third party; another account |

**Recommendation:** `call_log` (one row per model or tool attempt: run_id, ts, kind, provider, model, purpose, stage,
sub_question, attempt, ok, error_kind, latency_ms, tokens, cost) and `run_metrics` (one row per finished run: durations per stage,
claim counts, coverage, revisions, failovers, retries, error_kind). Both written next to the event emit, in the same
transaction where possible. Backfill from existing `run_events` with a one-off script. Dashboard queries run on demand: at this
scale (tens of runs a day) there is no need for a cron, which Render free does not offer anyway.

## 6. Admin access control

**Overlap (2026-12-16):** the open roles and credits plan (PR 13, ADR-011, T-109 to T-112) also introduces `ADMIN_USER_IDS`, `Caller.role` and a role-aware admin API. Build roles there first; T-135 then only adds the admin-only `/api/admin/*` metrics routes and `admin_audit` on top of it, and this section's rules are the requirements to check that work against. Settled 2026-12-16: T-128, T-129 and T-39 are built first, as phase 0 of that plan (its T-126, observability before roles at the owner's request); part 0 here then continues with T-130.

- **Who is admin:** a backend setting `ADMIN_USER_IDS` (comma-separated `gh:<numeric id>`, the id the backend already receives).
  Numeric ids never change; logins and emails can. The frontend reads the same list (Vercel env) **only to show or hide the
  link**; the backend decides.
- **Enforcement:** a `require_admin` FastAPI dependency on every `/api/admin/*` route: requires a signed-in caller (proxy token
  plus user header) whose id is in the list. A plain API token is never admin. Fail closed: empty list means no admin.
- **Audit:** every admin request appends `(ts, admin_id, route, run_id or null)` to `admin_audit` so access is reviewable.
- **Rate limit:** the existing request limiter applies.

## 7. Privacy

- Admin views show **metadata only**: status, times, cost, mode, intent, providers, models, counts, verdict counts, domains of
  sources. **Not** the topic, plan questions, writer note, report, search query text or quotes.
- Users see their own run story (owner-scoped by `_mine`) in the redacted form of section 4.1: no models, costs, tokens or raw events.
- If the owner wants topics visible to admins (Q-2), make it a setting `ADMIN_CAN_VIEW_CONTENT` (default off), and log every
  content view in `admin_audit` with a reason.
- `call_log` and `run_metrics` hold no user text, so they can be kept longer than content (Q-4). Per-user rows key on `user_id`;
  deleting a user (later) deletes or anonymises them.
- Sign-in attempts by people not on the allowlist are not recorded in the backend (they never reach it). If wanted, the BFF
  logs a count, never the email.

## 8. Alerts (optional, Q-5)

v1: none, the dashboard is pull-only. The overview shows red tiles past thresholds: spend above 80% of a ceiling, success rate
below 90% (7 d), any provider error rate above 10% (24 h), Tavily credits below 20%. A later item can email the owner
(Resend or similar) from a scheduled GitHub Action that calls `/api/admin/health`.

## 9. Build order

| Part | Items | Why this order |
|---|---|---|
| **0. Instrumentation** | T-128 scope and attribution, T-129 retry events, T-39 snapshot, T-130 `call_log` + `run_metrics` + backfill, T-131 counters (refusals, ceilings, rate limits, resumes, error_kind, approval wait) | Both views read this data |
| **A. Run story** | T-132 projection + endpoint, T-133 story UI with per-question cards, T-134 E2E and axe scan | Owner's immediate pain: users cannot read the trace |
| **B. Admin** | T-135 `require_admin`, audit, admin API; T-136 overview and KPI queries (+ Tavily usage); T-137 runs, reliability, cost, quality, users pages; T-138 download counter | Needs part 0 data to be meaningful |
| **C. Later** | T-139 alerts, T-140 content view with audit (only if Q-2 says yes), T-141 Langfuse deep links per run | Optional |

Each item: tests first, offline suite stays free, files under about 600 lines, new UI passes the axe WCAG scan.

## 10. Risks

| Risk | Mitigation |
|---|---|
| A missed `step_scope` leaves calls unattributed | An architecture test fails if any `llm_call` in the offline E2E run lacks `sub_question` or `stage` |
| Story copy drifts from event payloads | The projection is pure and tested on recorded event fixtures from real runs |
| Admin route exposed by mistake | `require_admin` on the router, not per route; a test enumerates `/api/admin/*` routes and asserts 403 for a non-admin |
| Metrics and events disagree | `run_metrics` totals checked against `runs.cost_usd` in tests |
| Dashboard queries slow down on Neon free | Indexes on `call_log(ts)`, `call_log(run_id)`, `run_metrics(created_at)`; windows capped at 90 days |

## 11. Open questions for the owner (please answer before any code)

| # | Question | Recommendation |
|---|---|---|
| Q-1 | Who is admin? Only you, identified by your GitHub numeric id in `ADMIN_USER_IDS`? Is one admin flag acceptable given RBAC is listed out of scope? | Only you; yes, a flag is not RBAC |
| Q-2 | May an admin see other users' topics or reports? | No by default; metadata only. Revisit if you need to debug someone's run |
| Q-3 | Run story projection in the backend (Python) or the frontend (TypeScript)? | Backend projection, TypeScript rendering (section 4.3) |
| Q-4 | How long to keep metrics vs content? Ties into T-20 data retention | Content 90 days, metrics 13 months |
| Q-5 | Alerts in v1, or dashboard only? Where would an alert go (email, Slack)? | Dashboard only in v1 |
| Q-6 | Charts: add a small library (Recharts) or hand-built SVG/CSS bars? | Recharts for time series; plain bars for tiles |
| Q-7 | Should normal users see per-question cost and the model names? | **Answered (roles plan): no.** Only admins see models, providers, costs and tokens |
| Q-8 | Time zone for "per day" and display | Store UTC; display and day boundaries in the viewer's browser time zone |
| Q-9 | Which KPIs matter most to you? The overview shows 8 tiles; pick or change them | The 8 in section 5.1 |
| Q-10 | Should the "Technical details" raw trace stay visible to normal users, or admins only? | **Answered (roles plan): admins only.** Users never receive raw events |
