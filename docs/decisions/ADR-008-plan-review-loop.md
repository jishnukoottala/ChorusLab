# ADR-008: Plan review is always on, with a bounded planner revision loop

- **Status:** Accepted on 2026-12-09 (owner: "the plan looks good, lets build it"). Implemented 2026-12-09 (T-69 to T-76).
- **Date:** 2026-12-09
- **Deciders:** Jishnu (owner), with the engineering assistant
- **Requirements:** FR-09, BR-06, NFR-05
- **Related:** ADR-001 (fixed graph, code owns routing), ADR-006 (input gate), `docs/plans/plan-review.md`

## Context

FR-09 made plan approval optional and the UI left it off by default, so on the live deployment the owner never saw the plan
before money was spent. The existing editor applies a person's edits verbatim: a reworded question keeps its old search queries,
so research does not follow the edit. The owner wants every multi-agent run to stop for review, wants to add questions and edit
queries and the outline, and wants the planner to rework the plan after edits or a note, a bounded number of times.

## Options considered

1. **Keep opt-in, fix the editor only.** Smallest change. Rejected: the owner's live test is the evidence that opt-in gets skipped.
2. **Always on, edits applied verbatim.** Simple, no extra model calls. Rejected: the person has to write good search queries
   themselves, and a plan can be internally inconsistent (outline no longer matches the questions).
3. **Always on, edits and notes go back to the planner, revised plan shown again, at most 3 rounds.** One extra cheap model call
   per round (about $0.003). A bounded loop like the critic loop, so it fits ADR-001.

## Decision

Option 3. Multi-agent runs always pause after planning (`require_plan_approval` defaults to `true`; the evaluation harness sets
it to `false` explicitly). The resume payload becomes `{action: approve | reject | revise, edits?, feedback?}`. `revise` runs the
planner again with the person's edits and note (screened by the input gate and wrapped as user input first) and pauses again.
Code caps rounds at `PLAN_MAX_ROUNDS` (3) and keeps any question the person added if the planner drops it. Approve always uses the
plan in state, never a plan sent by the client, so research runs only on a plan the person has seen. A paused run expires after
`PLAN_APPROVAL_TTL_HOURS` (24), checked lazily because the free Render instance sleeps.

## Consequences

- Every multi-agent run now needs a person: no unattended multi-agent runs from the UI. The API can still skip review.
- Up to 3 extra planner calls per run (about $0.01), charged to the run's budget.
- A new run status `expired`. No migration (status is a string column).
- More person-written text reaches a model (the note). Mitigated by the existing input gate; the note is capped at 500 chars.

## Implementation notes (2026-12-09)

- Rounds are per run; after the last round the plan is locked (approve or reject only). Owner questions in
  `docs/plans/plan-review.md` section 9, resolved to the recommendations.
- The 24 hours count from the latest pause, so each revised plan gets a fresh 24 hours (at most 4 pauses per run).
- Added during implementation, not in the plan: approving re-checks the aggregate and per-person spend ceilings for the
  rest of the run's cap. A paused run counts at what it has spent, so without this check many paused runs approved at
  once could pass a ceiling (HTTP 429 `spend_ceiling`, the run stays paused).
- Question ids sent by the person must look like `q1` or `n1` and be unique: they reach the planner too.

## Revisit when

- Owners or users ask for unattended runs (scheduled research): add a per-user "skip review" setting.
- Round limits are hit often (from `plan_revised` events): reconsider the cap or the planner prompt.
