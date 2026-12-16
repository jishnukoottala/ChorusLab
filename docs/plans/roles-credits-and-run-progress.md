# Plan: roles, credits, a business-friendly run form and a run progress screen

**Status: DRAFT for owner review (2026-12-16). Nothing is built. No code until the owner answers section 12.**
Backlog rows are T-109 to T-124 in `docs/PROGRESS.md` section 5. Decision record: ADR-011 (proposed).
Requirements: FR-23 to FR-26, BR-09 to BR-11 (proposed).

Numbering note: open docs PRs #8 (search failover) and #9 (run story and admin dashboard) both claim ADR-010 and T-95 onwards.
This plan starts after both (ADR-011, T-109) so it cannot collide with either; whichever of #8 and #9 merges second renumbers.

---

## 1. How to resume (read this first)

1. Read section 12 (open questions). Each has a recommendation; the build follows it unless the owner chose otherwise.
   Record the answers there and flip ADR-011 to Accepted in the same commit.
2. Build in the order of section 10. Phase 1 (roles) is the base for everything else, including the admin dashboard of
   `docs/plans/run-story-and-admin-dashboard.md` (PR #9).
3. Orient: `git log --oneline -5`, `grep -n "T-109\|T-11[0-9]\|T-12[0-4]" docs/PROGRESS.md`, this file, then
   `api/security.py` (Caller, require_token), `core/spend.py`, `service.py` (`start`, `_ensure_within_*`, `_finish`),
   `persistence/repository.py` (`_mine`, `committed_cost`), `api/schemas.py` (`RunOut`), `api/routes_runs.py` (`create_run`,
   `stream_events`), frontend `components/new-run-form.tsx`, `run-view.tsx`, `trace-timeline.tsx`, `plan-budget.tsx`,
   `app/api/auth/github/callback/route.ts`, `lib/github/allowlist.ts`, `app/api/backend/[...path]/route.ts`.

## 2. Why this exists

The owner, 2026-12-16, before inviting more people:

1. **Credits.** Every invited guest starts with about 0.50 USD of credit and can only research within it. An admin can load
   credits per person, by email.
2. **Roles.** Two roles, admin and regular user. Admins see the run mode (multi-agent or single-agent baseline) and the per-run
   cost cap. Regular users always get multi-agent and never see the mode or the cap, only their credit balance.
3. **A friendlier new-run form.** The current form reads like an engineering console (mode, provider, cost cap, site lists).
   A business user needs plain-language fields and nothing technical.
4. **A real progress screen.** Nothing tells the person the research is moving. The full live trace becomes admin only; a
   regular user sees a simple current status (stage names, no internals, costs, prompts or model names).

## 3. What exists today (verified in the code, 2026-12-16, main at `eed7089`)

**Identity.** GitHub sign-in happens in the Next.js BFF (`callback/route.ts`). `isAllowed` checks the login or any verified
email against the Vercel env `ALLOWED_GITHUB_EMAILS`; an empty list admits nobody. The session cookie holds only
`gh:<numeric id>` and the login. The BFF calls the backend with a proxy token plus `X-ChorusLab-User` (the id) and
`X-ChorusLab-Login` (display only). **The backend never learns an email.** `require_token` returns a `Caller(owner, user_id,
login)`. Plain API tokens (`API_TOKENS`, used by the eval harness and token sign-in mode) give a `Caller` with no `user_id`.
There is **no role of any kind**; `REQUIREMENTS.md` lists "multi-tenant accounts/RBAC" as out of scope for v1.

**People and ownership.** `users` (id `gh:<id>`, login, created, last seen) is upserted when a run is created. Every run route is
owner-scoped through `_mine` (`persistence/repository.py`); someone else's run is a 404.

**Money controls, three layers, all in USD:**

| Layer | Where | Default (code / `render.yaml`) | Rule |
|---|---|---|---|
| Per-run cap | `RunLimits.max_cost_usd`, enforced by `BudgetGuard` (`core/budget.py`) with a worst-case reservation before every model and search call | `MAX_COST_USD` 0.50; a client may only lower it (`tighten`) | Run stops `budget_exceeded` and keeps its best draft (BR-04). Can overshoot by about one call's hidden reasoning tokens (known, ADR-009 notes) |
| Per-person 24 h ceiling | `service._ensure_within_user_ceiling`, `MAX_USER_DAILY_COST_USD` | unset in code; **2** on Render | `committed + this run's cap <= ceiling` |
| Aggregate ceilings | `core/spend.py`, `service._ensure_within_spend_ceilings` | daily 25, monthly 300 | Same rule over all runs |

"Committed" (`repository.committed_cost`) = actual cost of runs that are not `pending`/`running`, plus the **full cap of every
run that is `pending` or `running`**. `awaiting_approval` is not in `ACTIVE_STATUSES`, so a paused plan counts at what planning
actually cost. The checks run under one in-process `_start_lock` at: create (full cap), plan approve (remaining cap), resume
(remaining cap), follow-up request and approve (`FOLLOWUP_MAX_COST_USD` 0.15 on top of what was spent). `runs.cost_usd` is
written on every pause and at the end (`service._finish`), and includes search cost (the tool instrument reserves and settles
search calls in the same `BudgetGuard`). A refused start is HTTP 429 `spend_ceiling`.

This "in-flight runs count at their cap" rule **is already a reserve-and-settle model**. Credits reuse it (section 5).

**Measured cost per run** (multi): mean $0.131, median 123 s on the GPT-6 tiers (2026-12-10 eval); earlier P95 $0.226.
So 0.50 USD is about 3 typical multi-agent runs, or 2 expensive ones.

**What a signed-in person sees today** (all of it would leak to a regular user):

| Surface | Technical content |
|---|---|
| New-run form | Mode radio, provider dropdown, cost cap in USD, allowed and blocked sites |
| Dashboard | `SpendPanel` with the aggregate daily and monthly ceilings (`/api/system/status`, which also lists providers and default limits) |
| Run list | Mode column, cost column in USD |
| Run header | Mode, provider pin, run id |
| `RunOut` / `RunDetailOut` | `mode`, `llm_provider`, `limits` (cap, tokens, steps), `usage` (cost, tokens, steps) |
| Budget card (`UsagePanel`) | Cost, tokens and steps against their limits |
| Plan review (`PlanBudget`, ADR-008) and gap plan (ADR-009) | Estimate and limit in USD |
| Live trace (`TraceTimeline`, SSE `/runs/{id}/events`) | Every event: model and provider per call, tokens, cost, search queries, URLs, failovers, errors |

There is **no loader**: while a run works the report card says "The report appears here once the writer and critic are done",
and the trace is the only sign of life.

## 4. Roles (FR-23, BR-09)

### 4.1 Model

Two roles: `admin` and `user`. Everything a role may do is decided **in the backend** on every request; the frontend only
hides what the backend would refuse or not return.

| Who | Role |
|---|---|
| Signed-in person whose `gh:<id>` is in `ADMIN_USER_IDS` (backend env) | `admin` |
| Any other signed-in, invited, not disabled person | `user` |
| Plain API token (`API_TOKENS`: eval harness, offline runner, token sign-in mode) | `operator` (Q-3): full technical view of its own runs, never debited credits, cannot manage people |

**Where the role lives: computed per request from `ADMIN_USER_IDS`, not stored** (Q-1). Numeric GitHub ids never change;
emails and logins can. This is the same setting PR #9 proposes, so both plans share one definition. No `users.role` column in
v1: there is one admin, and an in-app "make admin" button is YAGNI. If more admins are ever needed, a later migration adds
`users.role` with the env list still winning (break-glass).

**Bootstrap of the first admin:** set `ADMIN_USER_IDS=gh:<your numeric id>` in Render (the value is not secret but stays out
of the repo, like every env value). Empty list means no admin (fail closed): everyone is a `user`.

### 4.2 Backend enforcement

- `Caller` gains `role`. `require_token` sets it; a new `require_admin` dependency guards a single `/api/admin` router
  (not per route). A test enumerates every `/api/admin/*` route and asserts 403 for a `user` and for an `operator`.
- `create_run` for a `user`: `mode` must be `multi`, `require_plan_approval` must be true, and `llm_provider`, `limits`,
  `allow_domains`, `block_domains` must be absent. Anything else is **refused with 403 and a plain message**, not silently
  dropped (Q-4), so a tampered client cannot quietly get a different run. The per-run cap for a user is set by the server
  (section 5.3).
- **Role-aware responses.** `RunOut.of(run, role)` drops `mode`, `llm_provider`, `limits` and `usage` for a `user` and adds
  `credits` (section 5.6). A schema test serialises a run for each role and asserts the forbidden keys are absent from the
  JSON, so a new field cannot leak by default (the user schema is an allow-list, not a deny-list).
- `/api/system/status` becomes admin and operator only. A user calls `GET /api/me` (role, login, credit balance, can start).
- **SSE for a user carries no raw events** (section 7.3). This is the main leak and is closed on the server.
- Report downloads, follow-ups and plan review stay available to users (they are their own content), with money shown as
  credits.
- Disabled people (section 6) get 403 on every route, checked in `require_token` against the `users` row (one indexed read per
  request; acceptable at this scale).

### 4.3 What each role sees

| | Admin | User |
|---|---|---|
| Mode choice on the form | Yes (multi or single) | No; always multi |
| Provider pin, cost cap, site lists | Yes, under "Advanced settings" | No (site lists: Q-6) |
| Per-run cost cap, tokens, steps | Yes (`UsagePanel`) | No |
| Run cost | USD | Credits used (Q-8) |
| Credit balance | Own balance, plus every person's on the admin page | Own balance in the header and on the form |
| Plan review budget | USD estimate and cap | Estimate in credits against the balance (section 9) |
| Live trace | Full trace (and later PR #9's run story with technical details) | Progress screen only (section 7) |
| Aggregate spend panel | Yes | No |
| Admin pages | Yes | No (403, link hidden) |

## 5. Credits (FR-24, BR-10)

### 5.1 Unit

**1 credit = 1 US cent of actual provider and search cost** (Q-2). Welcome grant 50 credits (= 0.50 USD,
`WELCOME_CREDITS_USD`). Regular users see whole credits with one decimal for run usage ("used 13.1 credits"); admins see both
credits and USD. Credits are not money: no purchase, no refunds to a card, no expiry in v1 (Q-10).

Stored as **integer micro-USD** (1 credit = 10,000 micro-USD) so the ledger never accumulates float error.

### 5.2 Ledger

New table `credit_ledger` (append-only, never updated):

| Column | Notes |
|---|---|
| `id` | UUID |
| `user_id` | FK `users.id` |
| `kind` | `welcome`, `admin_load`, `admin_adjust`, `run_debit`, `refund`, `write_off` |
| `amount_micro` | Signed BigInteger: grants positive, debits negative |
| `run_id` | Nullable FK `runs.id`, **ON DELETE SET NULL** so data retention (T-20) never deletes a debit and hands credit back |
| `actor_id` | Admin who made a manual entry; null for system entries |
| `note` | Admin's reason, at most 200 chars, never shown to the user unless Q-11 says so |
| `idempotency_key` | Unique; a double-clicked "load" or a retried settle writes once |
| `created_at` | |

`balance = sum(amount_micro)` for the person. `runs` gains `credits_settled_micro` (what has already been debited for that run),
so a run that pauses, resumes or gets follow-ups is debited only by the delta each time.

### 5.3 Reserve on approve, settle on finish, release the unused part

This keeps the accounting rule of `core/spend.py` and adds one window per person:

```
available = balance - reserved
reserved  = sum over the person's pending/running runs of (run cap - credits already settled for it)
```

- **Per-run cap for a user** = `min(USER_MAX_RUN_COST_USD, available)` at the moment of the check (Q-5: default 0.30, above the
  measured P95 of 0.226, so one runaway run cannot take the whole welcome grant). This becomes the run's
  `limits.max_cost_usd`, and the existing `BudgetGuard` enforces it: **a user can never spend more than the available balance,
  by construction**, without any new enforcement path inside the graph.
- **Create:** planning is cheap (about $0.004), so the run reserves its cap as today. Refuse with HTTP **402
  `insufficient_credits`** when `available < MIN_RUN_CREDITS_USD` (Q-7: default 0.10, below which a multi-agent run cannot
  finish a useful report).
- **Pause for plan review:** the run is no longer active, so its reservation is released; settle what planning cost.
- **Plan revise (ADR-008):** each planner round is a small reservation (as today it runs inside the run's cap) and is settled
  on the next pause.
- **Approve:** re-check `available >= remaining cap`, lowering the cap to `available` if needed (and saying so on the plan
  card), else 402. This is where the bulk of the reservation is taken: **reserve on approve**.
- **Finish (any terminal status) and every pause:** in the same transaction as `service._finish` writes `cost_usd`, write one
  `run_debit` of `-(cost_usd - credits_settled_micro)` and move `credits_settled_micro` up. The difference between cap and
  actual is never debited: **the unused part is released** simply because the run is no longer counted as reserved.
- **Follow-up (ADR-009):** request and approve check `available >= min(FOLLOWUP_MAX_COST_USD, available)` and the round's cap
  becomes `cost so far + that amount`. Settled like any pause or finish.
- **Resume** (interrupted or failed): same check as approve.
- **Overshoot:** `BudgetGuard` can exceed the cap by about one call's hidden reasoning tokens. The debit is the actual cost; if
  it would take the balance below zero, the balance stops at zero and the excess is written as a `write_off` entry (the house
  absorbs it, Q-9). The admin page totals write-offs so the leak is visible.

Concurrency: the credit check joins the existing `_start_lock` checks, so two tabs cannot both reserve the last credits. The
lock is per process; Render runs one instance (`MAX_CONCURRENT_RUNS` 2). If the backend ever scales out, the check needs a
row lock on the user (`SELECT ... FOR UPDATE` on Postgres); noted as a risk, not built.

### 5.4 Failed, cancelled and expired runs (Q-9)

| Outcome | Debit | Why |
|---|---|---|
| `completed`, `completed_with_warnings` | Actual cost | Normal |
| `budget_exceeded` | Actual cost (at most the cap) | The person got a partial report |
| `cancelled` by the person | Actual cost so far | They chose to stop; the money was spent |
| `expired` plan (never approved) | Actual planning cost (about 0.4 credit) | Tiny; keeps the rule simple |
| `rejected` plan | Actual planning cost | Same |
| `failed` (provider outage, our bug) | **Refunded in full** (`refund` entry) | The person should not pay for our failures |
| `interrupted` (server restart) | Settled as it stands; resume continues on the same run | Not the person's fault, but resume finishes it |

### 5.5 Relation to the other money controls

All existing controls stay and apply to everyone: the aggregate daily and monthly ceilings protect the owner's wallet; the
per-person 24 h ceiling (`MAX_USER_DAILY_COST_USD`, 2 on Render) still limits bursts for admins and users alike (Q-12: keep).
Credits are a lifetime allowance per person; the ceilings are rates. Error priority when several refuse: ceiling (429) is
checked first, then credits (402), so a user is not told to ask for credits when the service as a whole is paused.
Operators (API tokens) are not debited credits; their spend is still inside the ceilings and the eval harness keeps
`--max-cost`.

### 5.6 What the person sees

- Header chip on every page: "42.6 credits". Turns amber below 15, and shows "Out of credits" at the minimum.
- New-run form: balance, "A report typically uses 10 to 25 credits" (from `cost_profile.yaml` through the existing
  `CostEstimator`), and below the minimum the button is replaced by "You are out of credits. Ask the admin to add more."
  (Q-13: no in-app request button in v1.)
- Run list and run page: "Used 13.1 credits" once a run has settled; "Up to 30 credits reserved" while it runs.
- 402 messages in words: "This needs at least 10 credits and you have 4.2. Ask the admin to add more."

## 6. Admin: people and credits by email (FR-25)

### 6.1 The email gap and the invite list

Credits are loaded **by email**, but the backend has never seen an email and the allowlist lives in a Vercel env var that the
backend cannot read or change. Recommendation (Q-14): **move invitations into the database**, keep the env var only as a
bootstrap.

- New table `invites`: `email` (lower-cased, primary key), `starting_credits_micro`, `invited_by`, `invited_at`,
  `accepted_user_id` (null until first sign-in), `revoked_at`.
- `users` gains `email` (the verified email that matched, lower-cased, unique where not null) and `disabled_at`.
- Sign-in: after GitHub returns, the BFF calls a new backend route `POST /api/auth/admit` (proxy token only, never reachable
  from the browser proxy) with the numeric id, login and **verified** emails. The backend admits the person if a verified
  email matches a live invite **or** the id is in `ADMIN_USER_IDS` **or** (transition) the BFF reports an
  `ALLOWED_GITHUB_EMAILS` match. On the first admit it creates the user, links the invite, and writes the `welcome` entry
  once (idempotency key `welcome:<user id>`). It returns `{admitted, role}`. A disabled person is refused.
- The BFF keeps `isAllowed` as a fallback only for the transition, then `ALLOWED_GITHUB_EMAILS` can shrink to the admin.

Render's free tier sleeps: the admit call can take the cold-start time (about a minute). The callback page shows "Waking the
service up" and retries for up to 90 s instead of failing the sign-in (risk in section 11).

### 6.2 Admin page `/admin/people`

| Action | Rule |
|---|---|
| Invite | Email + starting credits (default 50). Validated email format; one invite per email |
| Load credits | By email: positive amount, at most `MAX_CREDIT_LOAD_USD` per entry (default 20, a typo guard), optional note. Works before the person has signed in: the amount is added to the invite's starting credits and granted on first sign-in |
| Adjust | Negative amount with a required note (correct a mistake); never below zero |
| Disable / re-enable | Immediate: every request from that person is 403 from the next call; in-flight runs are cancelled (Q-15) |
| View | Table: email, login, joined, last active, balance, reserved, used to date, runs, write-offs; per-person ledger |

Every admin action writes the ledger (or the invite row) with `actor_id`, and PR #9's `admin_audit` table if that lands first.
Admin API: `GET /api/admin/people`, `POST /api/admin/invites`, `POST /api/admin/people/{email}/credits`,
`POST /api/admin/people/{email}/disable`. The BFF proxy allow-list adds `me` and `admin/*`.

## 7. Run progress screen (FR-26, BR-11)

### 7.1 Stages a person sees

Derived from graph nodes the backend already emits (`node_started` with `plan`, `replan`, `approve_plan`, `research`, `write`,
`critique`, `verify`, `finalize`, `followup_plan`, `approve_followup`) and from run status. Plain names only:

| # | Stage shown | From | Extra line |
|---|---|---|---|
| 1 | Planning your research | `plan`, `replan` | "Breaking your topic into questions" |
| 2 | Waiting for your approval | `awaiting_approval` | The plan review card takes over |
| 3 | Researching | `research` | "3 of 5 questions done" (count of `research_notes` and `agent_error`) |
| 4 | Writing the report | `write` | "Draft 2" on a revision |
| 5 | Checking every claim against its source | `critique`, `verify` | none |
| 6 | Done | terminal status | Final message per status, in words |

A revision loops back from 5 to 4 ("Improving the draft"); the stepper shows it as the same steps again, not a new list.
Follow-up rounds reuse stages 1 to 5 with "Follow-up 1" above them.

### 7.2 The loader

- A stepper with the five stages: done (check), current (animated indicator), upcoming (muted).
- A **determinate bar** where it is honest: stage weights (plan 10%, research 50% split by questions, write 20%, check 20%),
  never moving backwards except on a revision, which is labelled.
- **Elapsed time** and a typical range: "Usually 1 to 3 minutes" (from the measured median and P95, a config value, not a
  promise).
- "You can leave this page. The report will be here when you come back." (runs already continue server-side.)
- Accessibility: one `aria-live="polite"` sentence on stage change only (not per event); `prefers-reduced-motion` stops the
  animation; the bar is a `progressbar` with `aria-valuenow`; axe scan in E2E.
- A run waiting long on a provider (no event for 30 s) shows "Still working: some sources are slow to respond", never an
  error unless the run failed.

### 7.3 Where the data comes from

A **pure backend projection** `progress(run, events) -> Progress` (`stage`, `stage_index`, `questions_done`,
`questions_total`, `revision`, `followup_round`, `started_at`, `typical_seconds`, `message`). It is the regular-user level of
PR #9's run story projection (`story.py`), so both share the node-to-stage mapping in one module.

- `GET /runs/{id}` includes `progress` for every role.
- `GET /runs/{id}/events` for a **user** emits only `progress` events (a new SSE event type, sent when the projection changes)
  and the `end` event. Raw events never leave the server for a user. Admins and operators keep the raw stream (and get
  `progress` too).
- Test: stream a scripted run as a user and assert every SSE payload's keys are within the `Progress` allow-list (no `model`,
  `provider`, `cost`, `tokens`, `args`, `query`, `url`, `error`).

### 7.4 Admin view

Admins keep `TraceTimeline` as today, under the progress stepper. PR #9's run story later replaces it, for admins only.

## 8. Business-friendly new-run form (FR-26)

### 8.1 What a user gets

```
What do you want to find out?
[ e.g. What are the main risks of moving our clinic's records to the cloud?      ]
  Try: Market size of ... | Compare ... vs ... | Rules for ... in the UK

What do you need it for?            (cards, one line each)
( ) A general overview   ( ) A presentation   ( ) Numbers and data
( ) Learning the topic   ( ) Making a decision

> Add details (optional)                         collapsed
    Who will read it?        [ e.g. our board ]
    Anything to include?     [ e.g. a section on costs ]

You have 42.6 credits. A report typically uses 10 to 25.
Next you will see the research plan and can change it before anything is searched.

[ Start research ]
```

- Same backend fields as today (`topic`, `intent`, `audience`, `writer_note`), relabelled in plain language. No new API.
- Gone for users: mode, provider, cost cap, site lists (Q-6), the multi-agent explanation.
- Example chips fill the topic box, they do not submit. Validation in words ("Please write at least a few words").
- Errors mapped: 402 credits, 422 input gate (existing readable text), 429 ceilings as "The service is busy right now. Please
  try again later." (the ceiling numbers are admin-only).
- Single page with progressive disclosure, not a wizard (Q-16): fewer clicks, the same fields.

### 8.2 What an admin gets

The same form, plus an "Advanced settings (admin)" disclosure with today's mode, provider, cost cap and site lists, so admin
testing keeps working.

## 9. Plan review and follow-ups for a user (reconciles ADR-008 and ADR-009)

ADR-008 decided "budget shown" on the plan review card. For a user the card shows the same estimate in credits against the
balance, never the cap or USD: "This plan will likely use 12 to 19 credits. You have 42.6." If the high estimate exceeds what
the run may use: "This plan may need more credits than you have. Remove a question, or the report will be finished with what
was found." The gap-plan card of a follow-up does the same with "This follow-up will likely use 3 to 6 credits." Admins keep the
USD view. ADR-008 and ADR-009 are not edited (house rule); ADR-011 records the change of what a user sees.

## 10. Delivery order

Gate for inviting more people: phases 1 to 3 done; phase 4 strongly preferred.

| Phase | Items | Why this order |
|---|---|---|
| **1. Roles and redaction** | T-109 `ADMIN_USER_IDS`, `Caller.role`, `require_admin`, `/api/me`; T-110 role-aware `RunOut`, system status admin-only, `create_run` refusals; T-111 SSE: users get no raw events (temporary: run status only, until T-120); T-112 frontend: hide technical UI by role, BFF proxy allow-list | Closes every leak first; small, no migration |
| **2. Credits** | T-113 migration (`credit_ledger`, `invites`, `users.email`, `users.disabled_at`, `runs.credits_settled_micro`) and backfill; T-114 ledger service (reserve, settle, refund, write-off) wired into create, approve, revise, resume, follow-up, finish; 402 errors; T-115 `POST /api/auth/admit` and invite matching, welcome grant | Money must be right before more people arrive |
| **3. Admin people page** | T-116 admin API (invite, load, adjust, disable, ledger); T-117 `/admin/people` UI | Lets the owner invite and top up without touching Vercel |
| **4. Friendly form and credits UI** | T-118 new-run form for users, admin "Advanced settings"; T-119 credits in header, run list, run page, plan review and gap plan cards | What a business user touches first |
| **5. Progress screen** | T-120 `progress` projection, `GET` field and user SSE stream; T-121 stepper, bar, timer, live sentence | Builds on phase 1's SSE split |
| **6. Proof** | T-122 E2E and axe for both roles; T-123 docs (ARCHITECTURE "Authentication" and "Money", REQUIREMENTS scope line, DEPLOYMENT_MODEL env list); T-124 Postgres CI for the ledger and migration | |

Shared with PR #9 (run story and admin dashboard): `ADMIN_USER_IDS` and `require_admin` (built here in T-109, reused by its
T-102), the `/admin` layout and nav (built here in T-117, its pages slot in), the node-to-stage mapping (built here in T-120,
its `story.py` extends it), and `admin_audit` (whichever plan builds first creates it). Answers this plan changes in PR #9:
**Q-7 becomes "no" for regular users** (no per-question cost or model names) and **Q-10 becomes "admins only"** (the raw
trace). Its Q-1 ("only you, by numeric id") is adopted here.

## 11. Risks

| Risk | Mitigation |
|---|---|
| A new response field leaks cost or model names to users | User schemas are allow-lists; a test serialises every response type for a user and checks forbidden keys |
| SSE leaks internals | Projection-only stream for users; payload-key allow-list test |
| Ledger and `runs.cost_usd` drift | Settle in the same transaction as `_finish`; a test sums debits per run against `cost_usd`; a nightly-free check on the admin page flags any run where they differ |
| Double grant or double debit | Idempotency keys (`welcome:<user>`, `settle:<run>:<seq>`, client key on admin loads) |
| Data retention deletes runs and refunds credit | `run_id` is `SET NULL`; balance comes from the ledger, not from runs |
| Two app instances race on the last credits | One instance today; documented upgrade to a row lock if scaled |
| Render cold start breaks sign-in once admit is in the path | Callback retries up to 90 s with a "waking up" page; env allowlist fallback during transition |
| Invited email differs from the GitHub verified email | Admin page shows "invited, not signed in yet"; any verified email on the account matches, as today |
| Overshoot past zero | `write_off` entry, balance floored at zero, totals on the admin page |
| Existing E2E runs in token mode | Token callers are `operator`, so existing specs keep their full view; new specs sign in as a test user (below) |

### Tests and E2E (done-when for phase 6)

- **Unit:** ledger arithmetic (reserve, settle by delta across pause, resume and follow-ups, refund on `failed`, write-off,
  rounding in micro-USD), cap = `min(USER_MAX_RUN_COST_USD, available)`, minimum-credit refusal, progress projection over
  recorded event fixtures (each stage, revision, follow-up, failure).
- **API (SQLite and CI Postgres):** user cannot send mode, provider, limits or site lists (403); user JSON has no forbidden keys;
  user SSE only `progress`; 402 at create, approve, resume and follow-up; two concurrent creates cannot overspend; admin routes
  403 for user and operator; invite then first sign-in grants once; load before and after sign-in; disable cancels and refuses;
  migration up and down.
- **E2E (Playwright + axe):** the offline E2E stack gains a test-only signed-in user switch (a signed session for a scripted
  `gh:` id, only in `e2e_server.py`). User journey: form has no mode or cap, balance shown, plan card in credits, stepper moves
  through stages, no trace, balance drops after. Admin journey: advanced settings, trace visible, loads credits by email, the
  user sees the new balance. Out-of-credits path. Axe scans of the form, stepper and admin page; reduced-motion check.

## 12. Open questions for the owner (please answer before any code)

| # | Question | Recommendation |
|---|---|---|
| Q-1 | Is the admin role defined only by `ADMIN_USER_IDS` (your GitHub numeric id), with no in-app "make admin"? | Yes. One admin today; add a stored role later if needed |
| Q-2 | Credit unit: 1 credit = 1 US cent (welcome 50 credits), or show "$0.50 credit" in dollars? | Credits, 1 = 1 cent. Users never see USD |
| Q-3 | Plain API tokens (eval harness, token sign-in mode): treat as an "operator" with the full view and no credits? | Yes; keeps the eval harness and existing E2E unchanged |
| Q-4 | If a user's request carries technical fields (mode, provider, cap, sites), refuse with 403 or silently ignore? | Refuse; nothing a user sends is quietly changed |
| Q-5 | Should one user run be able to use the whole balance, or cap user runs at 0.30 USD (30 credits)? | Cap at 30 credits (above the measured P95) |
| Q-6 | Keep "only use these websites / never use" for regular users (in plain words), or admin only? | Admin only in v1; revisit if a user asks |
| Q-7 | Minimum balance to start a run: 10 credits? | 10 credits; below it the form says to ask for more |
| Q-8 | Show users the credits each run used? | Yes, after it settles; it is how they understand the balance |
| Q-9 | Charging rules: refund `failed` runs in full; charge cancelled, expired and rejected at actual cost; house absorbs overshoot past zero? | Yes to all |
| Q-10 | Do credits expire, or reset monthly? | No expiry, no reset in v1 |
| Q-11 | Should a user see the admin's note on a credit load ("Top-up for the pilot")? | No; notes are for the admin |
| Q-12 | Keep the per-person 24 h ceiling (2 USD on Render) alongside credits? | Keep; it limits bursts, including yours |
| Q-13 | "Request more credits" button for users in v1? | No; "ask the admin" text only. Later: an email to you |
| Q-14 | Move invitations from the Vercel `ALLOWED_GITHUB_EMAILS` variable into the database, managed on the admin page? | Yes; keep the variable only as a bootstrap and transition fallback |
| Q-15 | Disabling a person: cancel their running runs immediately? | Yes |
| Q-16 | New-run form: single page with a collapsed "Add details", or a step-by-step wizard? | Single page |
| Q-17 | Existing invited people (already in the env list): give them the 50 welcome credits on their next sign-in, and is your own past spend excluded? | Yes; past runs are marked settled by the migration, nobody is charged retroactively |
| Q-18 | Should the admin see other people's topics and reports on the admin page? | No, metadata only (same as PR #9's Q-2) |
