# ADR-011: Two roles from an env list, credits as a per-person ledger on top of the existing reserve-and-settle rule

- **Status:** Proposed (2026-12-16). Owner answered Q-1 to Q-19 the same day and asked for observability (Langfuse, T-125 to T-127) before roles (role source, unit, two roles only, 403 on
  technical fields, 10 to 30 credit budget per run); the rest of `docs/plans/roles-credits-and-run-progress.md` section 12 is open.
- **Date:** 2026-12-16
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** FR-23, FR-24, FR-25, FR-26, BR-04, BR-06, BR-09, BR-10, BR-11, NFR-01, NFR-07
- **Related:** ADR-004 (browser authentication), ADR-008 (plan review: budget shown), ADR-009 (follow-up rounds, own
  allowance), `docs/plans/roles-credits-and-run-progress.md`, `docs/plans/run-story-and-admin-dashboard.md` (PR #9)

## Context

Before inviting more people the owner wants each invited person limited to a small allowance (about 0.50 USD), topped up by an
admin by email; two roles (admin, regular user) where regular users never see the run mode, the cost cap, costs, model names or
the raw trace; and a progress screen instead of the trace for regular users.

Today the backend knows a signed-in person only by `gh:<id>` and login, has no role, and never sees an email. Money is already
controlled in three layers (per-run cap through `BudgetGuard`, a per-person 24 h ceiling, aggregate ceilings), and in-flight
runs already count against ceilings at their full cap while finished and paused runs count at actual cost: a reserve-and-settle
rule in all but name. Every response and the SSE trace expose technical detail to whoever owns the run.

## Options considered

**Where the role lives**

1. **Computed per request from `ADMIN_USER_IDS` (backend env, numeric GitHub ids).** No migration, fail closed, same setting
   PR #9 proposes. Cannot promote someone in-app.
2. `users.role` column managed in-app, env bootstraps the first admin. More flexible; two sources of truth and an admin UI to
   build for a single admin.
3. Role in the session cookie, decided by the BFF. Rejected: the backend must enforce, and a cookie role goes stale.

**How credits are accounted**

1. **Append-only ledger (grants and settled debits) plus implicit reservations** (in-flight cap minus what is settled), using
   the same rule and the same `_start_lock` as the spend ceilings. The per-run cap for a user becomes
   `min(user run cap, available)`, so the existing `BudgetGuard` makes overspending impossible without a new enforcement path.
2. A mutable `users.balance` column, decremented on settle. Simple to read; loses history, races on concurrent updates, and
   cannot explain a balance to the admin.
3. Explicit reserve and release ledger rows for every state change. Fully explicit; doubles the writes and must mirror every
   status transition, where the implicit rule already does that.
4. Balance derived from `runs.cost_usd` alone. Rejected: data retention (T-20) deleting runs would hand credit back.

**What a regular user's browser receives**

1. **Server-side allow-list projections:** role-aware response schemas and a `progress`-only SSE stream for users.
2. Same payloads, hidden in the UI. Rejected: anyone can open the network tab.

## Decision

Proposed: role option 1, accounting option 1, browser option 1.

- `Caller.role` in `{admin, user}`: admin from `ADMIN_USER_IDS` and for plain API tokens (only the owner holds them: eval
  harness, tests, token sign-in), user for any other admitted person. No third role (owner, 2026-12-16). `require_admin` on one
  `/api/admin` router.
- A user's create request must not contain mode, provider, plan-review flag or USD limits (403 even with allowed values);
  users choose their own per-run budget in credits (10 to `USER_MAX_RUN_CREDITS`, default 30, never above the balance) and
  may set allowed and blocked sites.
- Credits: 1 credit = 1 US cent of actual provider and search cost; integer micro-USD in `credit_ledger`; welcome grant once at
  first sign-in; debit written in the same transaction as the run's cost on every pause and finish; `failed` runs refunded;
  overshoot past zero written off. Insufficient credits is HTTP 402 `insufficient_credits`, checked after the ceilings (429).
- Invitations move from the Vercel env var to an `invites` table; the BFF asks the backend (`POST /api/auth/admit`) at sign-in
  with the verified emails. The env var remains a bootstrap and transition fallback.
- Regular users see stages, not events: a pure `progress` projection shared with PR #9's run story.

## Consequences

**Positive**

- No new enforcement inside the graph: the cap the user can afford is the run's cap.
- Every balance is explainable line by line; retention cannot refund credit.
- Leaks are closed on the server, and tests check allow-lists rather than remembering to hide each new field.
- One admin definition for this plan and the admin dashboard.

**Negative**

- Another admin needs a deploy (env change) until a stored role exists.
- Sign-in now depends on the backend being awake (Render free cold start): needs a retrying callback page.
- The credit check relies on a per-process lock; scaling to several instances needs a database row lock.
- Users lose the ability to pin a provider or pick the single-agent mode.

## Limits of this analysis

- Credit pricing is the owner's internal cost, not a market price; the welcome amount covers about 3 typical runs by the
  2026-12-10 measurements, which predate the report check and intent features.
- Overshoot size per run is estimated from known reasoning headroom, not measured on live runs.

## Validation and when to revisit

- Done when the tests in the plan's section 11 pass on SQLite and CI's Postgres job, and an E2E journey proves a user sees no
  mode, cap, cost, model name or raw event.
- Revisit the role source when a second admin is needed; the per-process lock when the backend runs on more than one instance;
  the unit if credits are ever sold.
