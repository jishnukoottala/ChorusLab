# Plan: review and edit the research plan before research starts

**Status: approved by the owner 2026-12-09 and implemented the same day (T-69 to T-76, uncommitted on `feat/plan-review`).** Backlog rows are T-69 to T-76 in
`docs/PROGRESS.md` section 5. Decision record: ADR-008. Requirement: FR-09 (reworded), FR-06 (source links), NFR-15.

---

## 1. How to resume (read this first)

1. Check the owner has approved this plan (session log in `docs/PROGRESS.md`). If not, do not write code.
2. Build in this order: T-69 + T-70 + T-71 together (one change: the loop and its UI need each other), then T-72, T-73, T-74.
   T-75 and T-76 are independent and small; they can go first if a quick win is wanted.
3. Orient: `git log --oneline -5`, `grep -n "T-69\|T-7" docs/PROGRESS.md`, then this file, then `graph/builder.py` (`approval_node`)
   and `frontend/src/components/plan-review.tsx`.

## 2. Why this exists (found 2026-12-08 on the live deployment)

- The owner ran live runs and never saw the plan. Cause: the review gate exists (FR-09, `approval_node` + `interrupt()`) but is
  **opt-in**. The new-run form checkbox "Let me review the plan first" starts unticked and the API default is
  `require_plan_approval=False` (`api/schemas.py`). Nothing was broken.
- **Bug in the current editor:** rewording a sub-question keeps its old `search_queries` (`plan-review.tsx` sends them back
  unchanged), and the researcher searches those (`researcher.py`). The edit changes the report wording, not what is researched.
- The editor can only reword and drop. It cannot add a question, edit queries or the outline, or ask the planner to try again.
- A paused run waits forever. Render free sleeps after 15 minutes idle, so a paused run must survive a restart (the Postgres
  checkpointer has never been tested across a restart, T-42).
- Owner also asked (2026-12-09): what `cost_usd budget exceeded: used=0.1545 + requested=0.04849 > cap=0.2` means (section 6),
  and whether claim verification can show which sites a claim comes from and open them (section 7).

## 3. Decisions (owner, 2026-12-09)

| ID | Decision |
|---|---|
| D-1 | Plan review is **always on** for multi-agent runs. The checkbox goes away. Single-agent mode has no planner and is unchanged. The API field stays (default flips to `true`) so the evaluation harness and offline runner can still skip it explicitly. |
| D-2 | The person can **reword**, **drop**, **add** sub-questions (up to `MAX_SUB_QUESTIONS`, 5), **edit search queries** and **edit the report outline**. No reordering (researchers run in parallel; the outline sets the report order). |
| D-3 | **The planner stays in the loop.** Edits are not applied verbatim: they go back to the planner, which rewords questions, writes fresh search queries, and adjusts the outline to fit, then the revised plan is shown again. A reworded question always gets model-written queries (fixes the bug in section 2). |
| D-4 | **Re-plan with feedback:** a text box ("focus on Europe, skip pricing") sends a note to the planner. Edits and a note can go together in one round. |
| D-5 | **At most 3 planner rounds per run**, shown as "Plan review 1 of 3". Each "Send to planner" counts, whether it carries edits, a note or both. The first plan is round 0 and is free. |
| D-6 | **Budget is shown** on the review card: estimated cost of this plan, what planning has spent so far, and the run's cost cap, with a warning when the estimate could exceed the cap. Read-only (changing the cap at review time is out of scope). |
| D-7 | **A plan not approved within 24 hours expires.** The run moves to a new status `expired`, the card shows the time left while waiting, and the run list shows "Plan expired". |
| D-8 | Claim verification shows each cited source by **title and site**, as a link that opens in a new tab (T-75). |

Assumptions to confirm (section 9): "3 replans per turn" read as 3 per run; after the 3rd round the plan is locked
(approve or reject only).

## 4. User flow

```
New run (topic) -> Planner writes plan (round 0) -> run pauses: awaiting_approval
   Review card: questions, queries, outline, budget, "Plan review 0 of 3", "Expires in 23 h 58 m"
   |-- Approve and start research        -> research starts with exactly this plan
   |-- Reject and stop                   -> run ends "rejected"
   |-- Edit and/or write a note, then "Send to planner" (round < 3)
   |        -> planner revises -> card shows the new plan, "Plan review 1 of 3", what changed is highlighted
   |-- 24 h pass                         -> run ends "expired"
```

Rules on the card:
- While there are unsent edits, **Approve is disabled** and the main button is "Send changes to planner". A "Discard changes"
  link restores the last plan. This guarantees research only ever runs on a plan the person has seen.
- After round 3 the fields are read-only and the note box is hidden; Approve and Reject remain.
- Each sub-question shows its rationale; changed or new items are marked "Updated by planner" after a round.

## 5. Design

### 5.1 Backend: graph loop (T-70)

`approval_node` today interrupts once and resumes with `{approved, plan}`. New resume payload, validated by a Pydantic model:

```python
class PlanDecision(BaseModel):
    action: Literal["approve", "reject", "revise"]
    edits: ResearchPlan | None = None   # only with "revise"
    feedback: str | None = None          # only with "revise", max 500 chars
```

- `approve` uses the plan currently in state (no plan in the payload: what is approved is what was shown).
- `revise`: route to a new `replan_node` (or `plan_node` with a mode flag), then back to `approval_node`, which interrupts again.
  State gains `plan_rounds: int`; the router refuses `revise` when `plan_rounds >= PLAN_MAX_ROUNDS` (env, default 3).
- Topology stays a fixed graph (ADR-001): one bounded loop, owned by code, like the critic loop.
- Events: `plan_revised` (round, what changed: added, dropped, reworded ids, outline changed, feedback given yes or no, never the text).
- `approve_plan` in `service.py` and `POST /runs/{id}/approve` accept the new body. Keep accepting the old `{approved, plan}` for
  one release? No: the only client is our own frontend, deployed together. Replace it, and keep `/approve` as the route name.

### 5.2 Backend: planner revision (T-70)

- New prompt `agents/prompts/planner_revise.md`: inputs are the topic, the current plan, the person's edited plan and their note.
  Instructions: keep every question the person added or kept, drop what they dropped, reword for searchability without changing
  meaning, write 1-2 fresh queries for any new or reworded question, adjust the outline to match. Output: `ResearchPlan`.
- **Security (ADR-006):** every person-written string (edited plan, note) goes through `InputGate.screen_plan` / `_screen`
  before the planner sees it, and is wrapped with `wrap_user_input`. A refused edit returns 422 and does not use up a round.
- The result goes through `normalize_plan` (limits enforced in code). If the planner drops a question the person added, code
  puts it back (person wins); this is a test case.
- Cost: one `planner.plan` call is about $0.003 (COST_MODEL), so 3 rounds add about $0.01. Rounds are charged to the run's budget.

### 5.3 Frontend editor (T-71)

`plan-review.tsx` grows past the 600-line rule if done in one file, so split: `plan-review.tsx` (card, buttons, state),
`plan-question-editor.tsx` (one question: text, queries, drop), `plan-outline-editor.tsx`, `plan-budget.tsx` (T-72).
- Add question (button disabled at 5, with the reason shown), add or remove a query (1-2 per question), add, edit, remove outline items.
- Round counter "Plan review N of 3" and an expiry countdown, both from the run detail (server time, not the browser clock).
- Accessibility: every field labelled, the counter and "planner is revising" are announced (`aria-live="polite"`), focus moves
  to the card heading when a revised plan arrives. axe scan in E2E covers the new states.

### 5.4 Budget on the card (T-72)

- `GET /runs/{id}` adds, when `awaiting_approval`: `estimate: {typical_usd, high_usd, spent_usd, cap_usd}`.
- Estimate from `config/cost_profile.yaml` (already generated from the evaluation): fixed part (planner, writer, critic) plus a
  per-sub-question part (searches, extraction) times the number of questions. `high_usd` uses the P95 ratio (0.226 / 0.151).
  Kept in one function with unit tests; never calls a model.
- Card text: "Estimated cost $0.13 to $0.19. Spent on planning so far $0.004. This run's limit is $0.20." When `high_usd > cap_usd`:
  a warning that the run may stop early with a partial report, and that removing a question lowers the estimate.

### 5.5 Expiry (T-73)

- `PLAN_APPROVAL_TTL_HOURS` (default 24). `awaiting_since` taken from the run's `awaiting_approval` event time (no migration);
  if that proves awkward, add a nullable `runs.awaiting_since` column.
- Render free sleeps, so a timer is not reliable. Expire **lazily**: on run detail, run list, approve, and once at startup, a
  run awaiting approval past its deadline is set to `expired` (event `plan_expired`). Approving an expired run returns 409.
- `status` is `String(32)`, so the new value needs no migration. Frontend: `format.ts` badge "Plan expired", run page notice.
- The graph checkpoint of an expired run is left as is (data retention is T-20).

### 5.6 Resume after a restart (T-74)

A paused run must resume after the server restarts, on Postgres. Test: start a run, reach `awaiting_approval`, build a new
service and app on the same database, approve, run completes. Runs in the CI `postgres` job (T-42), and on SQLite locally.

## 6. The budget message (owner question 7, T-76)

`cost_usd budget exceeded: used=0.1545 + requested=0.04849 > cap=0.2` means the run had spent $0.15, the next model call was
estimated at $0.05, and that would pass the run's $0.20 cost limit, so the run stopped before making the call and published a
partial report (status `budget_exceeded`, `service.py`). The server default limit is $0.50 (`MAX_COST_USD`); $0.20 comes from
the "max cost" field on the new-run form (per-run limits can only lower the default), or from a `MAX_COST_USD` override in the
Render dashboard (worth checking). An average run costs $0.151 and 1 in 20 costs more than $0.226 (COST_MODEL), so a $0.20
cap stops a fair share of runs.

T-76: show it in words: "This run stopped at its $0.20 cost limit after spending $0.15. The report below is partial." The raw
text stays in the trace. The budget on the review card (T-72) warns before money is spent.

## 7. Showing and opening cited sites (owner question 8, T-75)

Today the report's "Sources" list already links every source (title, opens in a new tab), but the claim verification panel
only shows numbers like `[2]`, and the `[n]` in the report text are not links (T-14). `result.sources` already holds each
source's URL and title, so this is **frontend only and small (about half a day with tests)**:
- In each claim, list cited sources as "[2] Title, site.com", each a link with `target="_blank" rel="noopener noreferrer nofollow"`.
- Only `http` and `https` URLs become links (same rule as `report-view.tsx`).
- Fold in T-14: `[n]` in the report jumps to source n.
- E2E: the link has the right host and opens a new tab; axe scan.

## 8. Tests (done when)

- Graph: revise loop runs and stops at 3; reject; approve after revise uses the revised plan; no search before approval (BR-06);
  added question survives the planner; refused edit is 422 and costs no round; feedback reaches the planner wrapped as user input.
- API: new decision body; 409 on approve when not awaiting or expired; expiry on read and at startup; estimate fields.
- Evaluation harness and offline runner still pass `require_plan_approval=False` explicitly (D-1).
- E2E: always-on review; edit, add, drop, edit query and outline, send, see round 1 of 3; lock after round 3; expired run;
  budget warning; claim source links. Existing plan-approval specs updated (the checkbox is gone).
- All repo checks: backend pytest, ruff, mypy; frontend typecheck, lint; browser suite.

## 9. Open questions for the owner (resolved 2026-12-09)

1. "3 replans per turn": read as 3 per run. **Resolved: 3 planner rounds per run** (`PLAN_MAX_ROUNDS`, default 3).
2. After round 3: lock the plan (approve or reject only), or allow manual edits that are used verbatim without the planner?
   **Resolved: lock.** After the last round the fields are read-only and the note box is hidden; Approve and Reject remain,
   so the planner always sees what gets researched.

## 10. As built (2026-12-09)

- Backend: `PlanDecision` (`agents/schemas.py`), `replan_node` and the router in `graph/builder.py`, `revise_plan`,
  `keep_person_edits` and `describe_changes` in `agents/planner.py`, prompt `planner_revise.md`, `InputGate.screen_feedback`
  and id checks, `RunService.approve_plan / plan_review / expire_if_overdue / expire_overdue_plans`, `cost_estimate.py`,
  `review` on `GET /runs/{id}`. No migration: rounds and the deadline come from persisted events.
- Frontend: `plan-review.tsx`, `plan-question-editor.tsx`, `plan-outline-editor.tsx`, `plan-budget.tsx`, `cited-sources.tsx`,
  `lib/citations.ts` (T-14).
- Deviations: approve re-checks the spend ceilings (see ADR-008, implementation notes); the 24 hours restart with each
  revised plan; the budget stop (T-76) is worded on the server (`core/budget.describe_stop`) so API clients get it too,
  and the raw message is a `budget_stopped` trace event. The E2E check of expiry replays an expired API answer; the
  expiry itself is tested on the server with a moved clock.
