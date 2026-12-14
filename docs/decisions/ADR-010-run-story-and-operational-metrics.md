# ADR-010: Run story from attributed events; operational metrics in our own database; admin by user id

- **Status:** Proposed on 2026-12-14. Waits on the owner's answers in `docs/plans/run-story-and-admin-dashboard.md` section 11.
- **Date:** 2026-12-14
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** FR-07 (live trace), FR-21, FR-22 (proposed), NFR-09 (tracing), BR-08 (no quality score until calibrated)
- **Related:** ADR-002 (providers and failover), ADR-004 (browser authentication), ADR-009 (report check),
  `docs/plans/run-story-and-admin-dashboard.md`

## Context

The run page lists raw trace events. A person cannot tell which plan question is being researched, by which model, or why a
step happened. Model calls cannot even be tied to a question today: `llm_call` and `llm_failover` events carry no sub-question,
and parallel researchers interleave. Retries are not recorded. There is no admin role and no place that aggregates runs into
operational numbers; input-gate refusals, ceiling refusals and rate limits exist only as log lines.

## Options considered

1. **Story rendering:** keep the event list with better wording; project events into a per-stage, per-question story in the
   frontend; or project in the backend and render in the frontend.
2. **Metrics store:** query `run_events` JSON on demand; add narrow `call_log` and `run_metrics` tables; use the Langfuse Metrics
   API; send usage to an external analytics product.
3. **Admin identity:** a GitHub login or email list; numeric GitHub ids; a role column in `users`.

## Decision (proposed)

1. A context variable "step scope" (stage, sub-question, round, revision) set by each graph node and stamped by the gateway and
   tool instrument on every call event; retries become `llm_retry` events; the resolved model snapshot is recorded (T-39).
2. A pure backend projection turns a run's events into a story document (`GET /api/runs/{id}/story`); the frontend renders it.
   The raw trace stays behind a "Technical details" toggle.
3. Metrics live in our database: `call_log` (one row per model or tool attempt) and `run_metrics` (one row per finished run).
   Neither holds user text, so they can outlive content retention (T-20). Dashboard queries run on demand.
4. Admins are listed by numeric GitHub id in `ADMIN_USER_IDS`; the backend enforces it with `require_admin` on `/api/admin/*`,
   records every admin request in `admin_audit`, and returns metadata only, never topics or reports.

## Consequences

**Positive:** "which question, which model" becomes answerable for every call; one projection serves the live view, replays and
stage-latency KPIs; metrics are portable SQL on SQLite and Postgres; privacy holds by construction (metrics tables have no text);
Langfuse stays optional.

**Negative:** two more tables and a migration; every new event field must be written in two places (event and `call_log`);
a Python projection where the owner prefers TypeScript; a second identity list to keep in step between Vercel and Render.

## Limits of this analysis

No measured query times: tens of runs a day is assumed. Langfuse's Metrics API was not tried (no keys, T-41).

## Validation and when to revisit

An architecture test fails if an `llm_call` in the offline E2E run lacks stage or sub-question. A test asserts 403 on every
`/api/admin/*` route for a non-admin. Revisit if runs exceed about 1,000 a day (move aggregates to a rollup job), if more than
one role is needed (real RBAC), or if Langfuse becomes the team's primary tool.
