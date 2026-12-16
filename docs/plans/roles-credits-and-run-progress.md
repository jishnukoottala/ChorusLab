# Plan: roles, credits, a business-friendly run form and a run progress screen

**Status: DRAFT for owner review (2026-12-16). Nothing is built. Owner answered Q-1 to Q-19 on 2026-12-16 (section 12,
folded into the text below) and asked for **observability before RBAC** (section 10.1). Q-12 (re-explained), Q-20 to Q-22
are still open. No code until those are answered.**
Backlog rows are T-109 to T-127 (T-125 to T-127: observability, built first) in `docs/PROGRESS.md` section 5. Decision record: ADR-011 (proposed).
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
| Plain API token (`API_TOKENS`: the key the eval harness, the offline runner, the E2E tests and token sign-in mode use) | `admin` (decided 2026-12-16, Q-3): only the owner holds these keys, so they act as the owner. Never debited credits. There is no third role |

**Where the role lives: computed per request from `ADMIN_USER_IDS`, not stored** (decided 2026-12-16, Q-1: one admin, one
GitHub id, no "make admin" feature). Numeric GitHub ids never change;
emails and logins can. This is the same setting PR #9 proposes, so both plans share one definition. No `users.role` column in
v1: there is one admin, and an in-app "make admin" button is YAGNI. If more admins are ever needed, a later migration adds
`users.role` with the env list still winning (break-glass).

**Bootstrap of the first admin:** set `ADMIN_USER_IDS=gh:<your numeric id>` in Render (the value is not secret but stays out
of the repo, like every env value). Empty list means no admin (fail closed): everyone is a `user`.

### 4.2 Backend enforcement

- `Caller` gains `role`. `require_token` sets it; a new `require_admin` dependency guards a single `/api/admin` router
  (not per route). A test enumerates every `/api/admin/*` route and asserts 403 for a `user`.
- `create_run` for a `user` (decided 2026-12-16, Q-4): the request **must not contain** `mode`, `llm_provider`,
  `require_plan_approval` or `limits` at all. Presence is checked, not value (`model_fields_set`), so even `"mode": "multi"`
  from a user is refused. Any of them is **HTTP 403** with a plain message ("This setting is not available on your account"),
  never silently dropped, so a tampered request is visible in the logs. The server fills in `mode=multi` and plan review on.
  A user **may** send `credit_cap` (their own per-run cap in whole credits, section 5.3) and `allow_domains` /
  `block_domains` (the Advanced tab, section 8). Role comes from the signed session the BFF forwards (`X-ChorusLab-User`,
  sent only with the proxy token), never from anything the browser sends, so a browser cannot claim to be admin.
- **Role-aware responses.** `RunOut.of(run, role)` drops `mode`, `llm_provider`, `limits` and `usage` for a `user` and adds
  `credits` (section 5.6). A schema test serialises a run for each role and asserts the forbidden keys are absent from the
  JSON, so a new field cannot leak by default (the user schema is an allow-list, not a deny-list).
- `/api/system/status` becomes admin only. A user calls `GET /api/me` (role, login, credit balance, can start).
- **SSE for a user carries no raw events** (section 7.3). This is the main leak and is closed on the server.
- Report downloads, follow-ups and plan review stay available to users (they are their own content), with money shown as
  credits.
- Disabled people (section 6) get 403 on every route, checked in `require_token` against the `users` row (one indexed read per
  request; acceptable at this scale).

### 4.3 What each role sees

| | Admin | User |
|---|---|---|
| Mode choice on the form | Yes (multi or single) | No; always multi |
| Provider pin, USD cost cap, tokens and steps limits | Yes, under "Advanced settings (admin)" | No |
| Own per-run budget | USD cap (as today) | **Yes: a credit cap per run**, 10 to 30 credits, never above the balance (Q-5, Q-7) |
| Allowed and blocked sites | Yes | **Yes**, in the Advanced tab, validated in the form and the backend (Q-6) |
| Server per-run cap, tokens, steps | Yes (`UsagePanel`) | No |
| Run cost | USD | Credits used (Q-8) |
| Credit balance | Own balance, plus every person's on the admin page | Own balance in the header and on the form |
| Plan review budget | USD estimate and cap | Estimate in credits against the balance (section 9) |
| Live trace | Full trace (and later PR #9's run story with technical details) | Progress screen only (section 7) |
| Aggregate spend panel | Yes | No |
| Admin pages | Yes | No (403, link hidden) |

## 5. Credits (FR-24, BR-10)

### 5.1 Unit

**1 credit = 1 US cent of actual provider and search cost** (decided 2026-12-16, Q-2; users never see USD). Welcome grant
50 credits (= 0.50 USD, `WELCOME_CREDITS_USD`). Regular users see credits with one decimal for run usage ("used 13.1
credits"); admins see both credits and USD. Credits are not money: no purchase, no refunds to a card, **no expiry and no
monthly reset in v1** (decided, Q-10).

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

- **Per-run cap for a user (decided 2026-12-16, Q-5 and Q-7; the user's own budget is a selling point):** the user picks
  `credit_cap` on the form. Rules, checked in the form **and** in the backend:
  - minimum `USER_MIN_RUN_CREDITS` (setting, default **10**);
  - maximum `min(USER_MAX_RUN_CREDITS, available)` (setting, default **30**, changeable in config without code);
  - default value in the form: `min(30, available)`.
  Below the minimum or above the maximum the backend answers 422 (402 `insufficient_credits` when the balance is the reason),
  and the form shows the message beside the field (section 8). The chosen cap becomes the run's `limits.max_cost_usd`
  (credits / 100) and the existing `BudgetGuard` enforces it: **a user can never spend more than they chose, nor more than the
  available balance, by construction**, without any new enforcement path inside the graph.
- **Create:** planning is cheap (about $0.004), so the run reserves its cap as today. Refuse with HTTP **402
  `insufficient_credits`** when `available` is below the 10-credit minimum.
- **Pause for plan review:** the run is no longer active, so its reservation is released; settle what planning cost.
- **Plan revise (ADR-008):** each planner round is a small reservation (as today it runs inside the run's cap) and is settled
  on the next pause.
- **Approve:** re-check `available >= remaining cap`. If the balance dropped meanwhile (another run settled), the cap is
  lowered to what is available and the plan card says so; if that is under the 10-credit minimum, 402. This is where the bulk of the reservation is taken: **reserve on approve**.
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
API-token callers (the owner's own keys, treated as admin) are not debited credits; their spend is still inside the ceilings
and the eval harness keeps `--max-cost`. A signed-in admin is not debited either (Q-19 if the owner wants their own usage
tracked as credits too).

### 5.6 What the person sees

- Header chip on every page: "42.6 credits". Turns amber below 15, and shows "Out of credits" at the minimum.
- New-run form: balance, "A typical run uses 15 to 25 credits" (owner's wording 2026-12-16; the numbers come from the
  existing `CostEstimator` over `config/cost_profile.yaml`, so they move when the measurements move; the measured mean is
  about 13 and P95 about 23), and below 10 credits the button is replaced by "You are out of credits. Ask the admin to add
  more." (Q-13: no in-app request button in v1.)
- Run list and run page: "Used 13.1 credits" once a run has settled; "Up to 30 credits reserved" while it runs.
- 402 messages in words: "This needs at least 10 credits and you have 4.2. Ask the admin to add more."

## 6. Admin: people and credits by email (FR-25)

### 6.1 The email gap and the invite list

Credits are loaded **by email**, but the backend has never seen an email and the allowlist lives in a Vercel env var that the
backend cannot read or change. **Decided 2026-12-16 (owner): the invite list moves into the database**; the admin adds, edits
and deletes people from the admin portal, and for the first MVP editing the database directly is acceptable. The env var
stays only as a bootstrap for the admin.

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

**MVP before the admin page exists:** people are added by inserting an `invites` row (email, starting credits) and credits
loaded by inserting a `credit_ledger` row (`kind=admin_load`). To keep that safe, T-116 ships a small command,
`scripts/people.py` (`invite`, `load`, `disable`, `list`), that writes the same rows through the same service code as the
API, so balances and idempotency rules cannot be bypassed by a hand-written SQL mistake. It reads the connection from the
environment like the backend; no connection details are written in the repo.

### 6.2 Admin page `/admin/people`

| Action | Rule |
|---|---|
| Add person (invite) | Email + starting credits (default 50). Validated email format; one invite per email |
| Edit person | Change the invited email before first sign-in; change starting credits before first sign-in |
| Delete person | See Q-20: recommended as "remove access" (disable, keep runs and ledger), with a hard delete only for a person who never signed in |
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
  and the `end` event. Raw events never leave the server for a user. Admins keep the raw stream (and get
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

Budget for this run     [ 30 ] credits        You have 42.6 credits
  A typical run uses 15 to 25 credits. The run stops at your budget and keeps what it found.
  (below 10:)  "Please allow at least 10 credits for a run."
  (above max:) "You can use at most 30 credits on one run."  or  "You have 22.4 credits; lower the budget to 22 or less."

> Add details (optional)                         collapsed
    Who will read it?        [ e.g. our board ]
    Anything to include?     [ e.g. a section on costs ]

> Advanced (optional)                            collapsed
    Only use these websites   [ e.g. gov.uk, who.int ]
    Never use these websites  [ e.g. example-blog.com ]
    (each entry is checked as you type: "This does not look like a website address")

Next you will see the research plan and can change it before anything is searched.

[ Start research ]
```

- Same backend fields as today (`topic`, `intent`, `audience`, `writer_note`, `allow_domains`, `block_domains`) plus
  `credit_cap`, relabelled in plain language.
- **Budget field** (decided Q-5, Q-7): number input in whole credits, min 10, max `min(30, balance)`; the Start button is
  disabled while it is out of range and the message sits next to the field (`aria-describedby`, `aria-invalid`). The backend
  repeats the check.
- **Advanced tab stays for users** (decided Q-6, a selling point): allowed and blocked sites, validated in the form with the
  same rules as the backend's `normalise_list` (bare domain, a known public suffix, at most 20, no overlap); a full URL is
  turned into its domain with a visible note. Whether "an actual site" also means the site must exist is Q-21.
- Gone for users: mode, provider, the USD cap, tokens and steps, the multi-agent explanation.
- Example chips fill the topic box, they do not submit. Validation in words ("Please write at least a few words").
- Errors mapped: 402 credits, 422 input gate (existing readable text), 429 ceilings as "The service is busy right now. Please
  try again later." (the ceiling numbers are admin-only).
- Single page with progressive disclosure, not a wizard (Q-16): fewer clicks, the same fields.

### 8.2 What an admin gets

The same form, plus an "Admin settings" disclosure with today's mode, provider and USD cost cap, so admin testing keeps
working.

## 9. Plan review and follow-ups for a user (reconciles ADR-008 and ADR-009)

ADR-008 decided "budget shown" on the plan review card. For a user the card shows the same estimate in credits against the
balance, never the cap or USD: "This plan will likely use 12 to 19 credits. You have 42.6." If the high estimate exceeds what
the run may use: "This plan may need more credits than you have. Remove a question, or the report will be finished with what
was found." The gap-plan card of a follow-up does the same with "This follow-up will likely use 3 to 6 credits." Admins keep the
USD view. ADR-008 and ADR-009 are not edited (house rule); ADR-011 records the change of what a user sees.

## 10. Delivery order

### 10.1 Observability first (owner, 2026-12-16)

The owner wants, before RBAC, an admin-only way to trace each request end to end with the complete trace.

**What exists (verified 2026-12-16):** Langfuse is already wired in code (`observability/tracing.py`, used by `service.py`,
`graph/builder.py`, `llm/gateway.py`, `tools/instrument.py`). With keys set, every run becomes a Langfuse session (session id =
run id) with a span per agent step, a `generation` per model call (prompt input, output up to 4,000 characters, model, provider,
tokens, cost, errors) and a `tool` observation per search and page fetch (query or URL, result). It is off in production
only because `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` are not set on Render (T-41, never verified live). The in-app
alternative is PR #9 (`docs/plans/run-story-and-admin-dashboard.md`): its part 0 instrumentation and run story are not built.

| Option | Pros | Cons |
|---|---|---|
| **A. Langfuse Cloud (turn on what is built)** | Complete per-request trace today with almost no code: prompts, outputs, models, tokens, cost, latency, errors, nested by agent. Admin-only by construction: only the owner has the Langfuse account (no RBAC needed first). Free Hobby plan: 50k units a month (one unit per trace, observation or score), 30 days of history, 2 seats (langfuse.com/pricing, checked 2026-12-16). A run is roughly 100 observations, so about 500 runs a month fit | Prompts carry the friends' topics and fetched page text to a third party (choose the EU or US region); 30-day history on the free plan; not inside the app |
| B. In-app admin trace viewer (PR #9 run story, admin level, for every user's run) | Data stays in our database; one place | Needs the admin check (RBAC) first, the instrumentation, a viewer UI and storage of prompts we do not keep today: weeks of work, duplicates Langfuse |
| C. Both, staged | Langfuse now for the deep trace; in-app later for the KPIs and the run story | Two places to look (mitigated by a deep link per run) |

**Recommendation: C, staged.** Phase 0 turns Langfuse on and makes its traces complete and attributable; the in-app admin
dashboard of PR #9 keeps the KPIs and links each run to its Langfuse session instead of re-building a trace viewer.

Phase 0 items:
- **T-125 Langfuse live (extends T-41).** Owner action: create a Langfuse Cloud project (Hobby) and add its keys to Render
  (values never in the repo). **Done by the owner 2026-12-16** (project created, `LANGFUSE_PUBLIC_KEY` and
  `LANGFUSE_SECRET_KEY` set on Render). The code also reads `LANGFUSE_HOST`, default `https://cloud.langfuse.com` (the EU
  region); a project in the US region needs `LANGFUSE_HOST=https://us.cloud.langfuse.com` on Render. Still to do: one
  verification run (its run id is the Langfuse session id). Code: tag every trace with `user_id` (`gh:<id>`, never an email or login), the run id,
  intent and `environment`; one verified live run with every agent, model call and tool call present; `docs/ARCHITECTURE.md`
  updated. If Q-22 chooses masking, prompts and page text are masked before export.
- **T-126 Complete and attributable trace (pulls forward PR #9 part 0: its step-scope attribution, retry events and
  model snapshot items).** Every model and tool call carries stage and sub-question; retries are visible; the resolved model
  snapshot is recorded. This improves Langfuse and the future in-app run story at once.
- **T-127 Admin deep link.** On the run page, an admin sees "Open trace in Langfuse" for any run (built with phase 1's admin
  check; until then it is the owner's own runs only).

### 10.2 Phases

Gate for inviting more people: phase 0, phases 1 and 2 done, plus `scripts/people.py` from T-116 (direct database edits are acceptable
for the MVP, owner 2026-12-16); the admin page (T-117) and phase 4 strongly preferred.

| Phase | Items | Why this order |
|---|---|---|
| **0. Observability** | T-125 Langfuse live, T-126 complete and attributable trace, T-127 admin deep link (after T-109) | Owner's order: see every request end to end before adding roles |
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
| Existing E2E runs in token mode | Token callers are admin, so existing specs keep their full view; new specs sign in as a test user (below) |

### Tests and E2E (done-when for phase 6)

- **Unit:** ledger arithmetic (reserve, settle by delta across pause, resume and follow-ups, refund on `failed`, write-off,
  rounding in micro-USD), cap = `min(USER_MAX_RUN_COST_USD, available)`, minimum-credit refusal, progress projection over
  recorded event fixtures (each stage, revision, follow-up, failure).
- **API (SQLite and CI Postgres):** user cannot send mode, provider, limits or site lists (403); user JSON has no forbidden keys;
  user SSE only `progress`; 402 at create, approve, resume and follow-up; two concurrent creates cannot overspend; admin routes
  403 for user; a user request carrying `mode`, `llm_provider`, `require_plan_approval` or `limits` is 403 even with allowed values; `credit_cap` below 10, above 30 or above the balance refused; invite then first sign-in grants once; load before and after sign-in; disable cancels and refuses;
  migration up and down.
- **E2E (Playwright + axe):** the offline E2E stack gains a test-only signed-in user switch (a signed session for a scripted
  `gh:` id, only in `e2e_server.py`). User journey: form has no mode or USD cap, budget field refuses 9 and 31 with the inline message, a bad site name shows its message, balance shown, plan card in credits, stepper moves
  through stages, no trace, balance drops after. Admin journey: advanced settings, trace visible, loads credits by email, the
  user sees the new balance. Out-of-credits path. Axe scans of the form, stepper and admin page; reduced-motion check.

## 12. Owner questions

### 12.1 Answered 2026-12-16 (owner's words summarised; folded into the sections above)

| # | Question | Decision |
|---|---|---|
| Q-1 | Admin role from `ADMIN_USER_IDS` only? | **Yes.** One admin, one GitHub id (the owner's), no "make admin" feature for now |
| Q-2 | Credit unit | **1 credit = 1 US cent.** Users never see USD. The form says "A typical run uses 15 to 25 credits" so people can plan |
| Q-3 | A third "operator" role for API tokens? | **No third role.** Only admin and user. In plain words: an API token is not a person, it is the key the evaluation harness, the automated tests and the token sign-in screen use instead of GitHub sign-in. Only the owner holds those keys, so a token is treated as the admin (full view, no credits). Closed unless the owner objects |
| Q-4 | Technical fields in a user's request | **403.** A user request must not contain `mode` (or the provider, plan-review flag or USD limits); a tampered request is refused by the backend, which knows the role from the signed session, not from the browser. Users do have their own budget field (`credit_cap`), a selling point |
| Q-5 | Hard cap per user run | **30 credits**, configurable in app config (`USER_MAX_RUN_CREDITS`) |
| Q-6 | Site lists for users | **Keep the Advanced tab for users** (a selling point), with form validation that each entry is a real website address |
| Q-7 | Minimum per run | **10 credits.** The form will not submit below 10 and shows the message beside the budget field |
| Q-8 | Show users their credits | **Yes:** balance everywhere, and the credits each run used |
| Q-9 | Charging rules | **Yes to all:** failed runs refunded; cancelled, expired and rejected charged at actual cost; overshoot past zero absorbed |
| Q-10 | Expiry | **No expiry or reset in v1** |
| Q-11 | User sees the admin's note on a credit load | **No** |
| Q-13 | "Request more credits" button or email | **No**, nothing: invitees are the owner's friends and the owner loads credits from the backend (`scripts/people.py` or the database); the admin page's load form is a later convenience |
| Q-14 | Invite list in the database | **Yes**; admin adds, edits and deletes people; direct database edits acceptable for the MVP |
| Q-15 | Admin can disable a person | **Yes.** Assumed with it: the person's running runs are cancelled at once (the recommendation); say if not |
| Q-16 | Form layout | **Single page** for v1 |
| Q-17 | Existing invitees get the welcome credits on next sign-in; past spend not charged | **Yes** |
| Q-18 | Admin sees other people's content on the admin page | **No: metadata only** (number of runs and cost accrued per person) |
| Q-19 | Admin's own runs counted in credits | **No.** The admin's runs do not use credits; the owner's GitHub id is the admin (he was the only user so far) |

Note on the typical-cost wording: the owner wrote both "20 to 30 cents" and "15 to 25 credits". The plan uses 15 to 25 credits
(the explicit form wording, and closer to the measured mean of 13 and P95 of 23); the form computes it from the cost
estimator, so it follows future measurements either way.

### 12.2 Still open (please answer before any code)

| # | Question | Recommendation |
|---|---|---|
| Q-12 | **Per-person daily spending limit (re-explained).** Render, where the backend runs, holds a setting `MAX_USER_DAILY_COST_USD` = 2. It means: no single signed-in person can spend more than 2 USD (200 credits) of AI and search cost in any rolling 24 hours, across all their runs; past it, new runs are refused until older spend rolls out of the window. It exists from before credits, as a brake on a runaway or misused account. With credits, a friend can only spend what you load, so for them it only matters if you load more than 200 credits and they use it all in one day. Since your admin runs no longer use credits, it is the only per-person brake on your own account (besides the service-wide 25 USD a day and 300 USD a month). Keep it, change it, or remove it? | Keep it at 2 USD for everyone, including you; raise it in Render if it ever gets in your way |
| Q-20 | What does "delete user" do? Hard delete removes their runs and ledger; "remove access" keeps them for history and blocks sign-in | "Remove access" by default; hard delete only for someone who never signed in |
| Q-21 | "Real website" check on allowed sites: format only (valid domain with a known ending such as .com or .gov.uk, checked instantly), or also check that the site exists online (a lookup from the server, adds about a second)? | Format check in the form plus a server lookup when the run is created; a site that does not resolve is refused with a clear message |
| Q-22 | Langfuse (section 10.1) receives the full prompts, which include your friends' topics and the text of web pages. The admin dashboard is metadata only (Q-18), but the Langfuse trace is complete. Is that acceptable, and which region (EU or US)? Or should topics and page text be masked in Langfuse (you then see models, timings, costs and errors but not the words)? | Full trace, EU region, tell friends their research is visible to you for debugging; revisit masking if anyone objects |
| Q-23 | Observability option A (Langfuse now), B (build an in-app trace viewer) or C (Langfuse now, in-app KPIs later, linked per run)? | C |
