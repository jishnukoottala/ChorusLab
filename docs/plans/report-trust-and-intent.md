# Plan: report trust, intent and the "not what I needed" loop

**Status: approved by the owner 2026-12-13 ("go": all six questions in section 10 resolved to the recommendations). Part A built 2026-12-13; part B built and tested offline 2026-12-13 (T-87 calibration waits on owner labels); part C built and tested offline 2026-12-13 (intent eval waits on live spend; PowerPoint T-93 deferred).** Backlog rows are T-77 to T-94 in
`docs/PROGRESS.md` section 5. Decision record: ADR-009. Requirements: FR-18, FR-19, FR-20 (new), FR-16 (promoted),
BR-07, BR-08 (new).

---

## 1. How to resume (read this first)

1. Approved 2026-12-13 and section 10 is resolved. Build from the backlog rows.
2. Build in the owner's priority order: **A. follow-up loop** (T-77 to T-81), then **B. report check** (T-82 to T-88), then
   **C. intent and output formats** (T-89 to T-93). T-77 (spike) goes first because the loop's design depends on it.
3. Orient: `git log --oneline -5`, `grep -n "T-7[7-9]\|T-8\|T-9[0-4]" docs/PROGRESS.md`, this file, then `graph/builder.py`,
   `agents/critic.py`, `agents/report.py`, `service.py` (`_result_from_state`).

## 2. Why this exists

An experienced AI product manager reviewed ChorusLab (2026-12-12). The owner agreed that three items add value to the MVP:

1. **Report validity.** A person cannot tell at a glance whether the report answered their question, how strong the sources are,
   or which claims are weak.
2. **Intent and output format.** The same topic needs a different report for a presentation, a data analysis, learning, or a
   decision. Today there is one report shape and one download (Markdown).
3. **"Not what I needed."** When the report misses something, the only option today is a brand new run, which repeats all the
   research and the cost.

Suggested priority (owner agreed): 3, then 1, then 2.

## 3. What already exists (verified in the code, 2026-12-12)

| Need | What the code does today | Gap |
|---|---|---|
| Citation check per claim | **Already done, for every claim.** `agents/critic.py`: deterministic quote-in-source check (`verification.ground_claim`, zero tokens), then an LLM entailment check on every claim that passed it (`critic.verify`, strong tier, `CRITIC_ROUTE` Anthropic first). Verdicts: `supported`, `unsupported`, `insufficient_evidence`. Bounded revision loop with follow-up searches (`route_after_critic`). | The verdict has only a free-text `reason`: no machine-readable cause (no citation vs quote not found vs not entailed). |
| Linked claim sources | **Done** (T-75, T-14): claim verification lists each cited source by title and site, linked; `[n]` jumps to the source. | None. |
| Flagged claims | `agents/report.py` marks any non-supported claim `*(unverified)*` and lists them under "Verification": "N of M claims were verified". | One flag for every cause; no "weak but supported" flag (for example one low-quality source). |
| Which question a claim answers | **Not recorded.** `Claim` has `id, text, citations, quote`. `Source.sub_question_id` exists, and notes carry `sub_question_id` and `gaps`. | Claim to question mapping must be added. Note: `sources` merge by URL id, so a page found by two questions keeps only the last question id. |
| Source quality and date | **Not recorded.** `Source` has `url, title, text`. Tavily is called with `search_depth: basic` and no `topic`; its `published_date` is only returned for `topic: news` (Tavily docs). `tools/fetch.py` already calls `trafilatura.extract_metadata`, which also returns a page date, but only the title is kept. | Domain type rating and page date must be added (both free: code only). |
| Relevance to the question | Nothing checks it. The writer follows the plan's outline. | New. |
| Intent / audience | Not captured. `CreateRunIn` has topic, mode, provider, limits, site lists. | New. |
| Downloads | Markdown only (`GET /runs/{id}/report.md`, FR-13). PDF is FR-16 "Could", not built. | PDF, XLSX, CSV. |
| Rerun on part of a report | Not possible. The graph ends at `finalize -> END`; runs keep one report (`runs.report_markdown`, `runs.result`). | New: follow-up rounds and report versions. |
| Money | Per-run cap (`BudgetGuard`, reserve before each call), aggregate daily/monthly ceilings, optional per-person daily cap. Live runs use a $0.20 cap and some hit it (P95 run $0.226 in the cost profile). | A follow-up must not push the original run over its cap. |

**Consequence for item 1:** the PM's "cheap text-overlap first pass, LLM judge only on unclear claims" describes what the critic
already does, except that today every grounded claim goes to the LLM. The report check therefore **reuses the critic's final
verdicts** and adds no second citation judge, so it adds almost no cost. Skipping the LLM for very high-overlap quotes would cut
critic cost, but it changes ADR-005's accuracy trade-off; it is kept as an optional, eval-gated item (T-94).

## 4. Requirements

### A. "Not what I needed" loop (FR-20, BR-07)

- A-1. On a finished multi-agent run (`completed`, `completed_with_warnings`, `budget_exceeded`) the report shows a
  **"Not what I needed"** button.
- A-2. The form asks what is missing, in four optional parts (at least one required): **missing questions** (up to 3, 300 chars
  each), **missing or wanted sections** (up to 3 headings), **a different angle** (300 chars), **a note** (500 chars). Once part B
  exists, questions marked partial or missing are offered as ticks.
- A-3. All person text goes through the input gate (`InputGate`, ADR-006) and is wrapped as user input in every prompt. A refused
  request is a 422 and uses no round.
- A-4. A **gap planner** call (cheap planner route) turns the request into at most 3 new sub-questions with search queries, and
  says which existing sections to change. It never re-researches the original questions.
- A-5. **The gap plan is shown with its estimated cost before any search** (recommended, section 10 Q2), with Approve and Cancel.
  No revise rounds on a gap plan: to change it, cancel and ask again (that uses no round).
- A-6. On approval: research only the gap questions, then the writer revises the existing draft with the new evidence and the
  request (keep supported claims unless off-target, add new sections or claims), then the critic (at most 1 revision), the report
  check, and a new report version.
- A-7. **Bounded:** at most `FOLLOWUP_MAX_ROUNDS` (recommended 2) approved rounds per run, shown as "Follow-up 1 of 2".
- A-8. **Own budget per round:** each round has its own cap `FOLLOWUP_MAX_COST_USD` (recommended $0.15), reserved before calls
  like every other cap; the aggregate and per-person ceilings are re-checked on approval (same rule as plan approval). A round that
  hits its cap keeps the best draft (BR-04) and the previous version stays available.
- A-9. **Report versions:** every version is kept; the run page shows the latest, with "Version 2 of 2" and a link to earlier
  ones. New and changed claims are marked in the new version.
- A-10. Single-agent mode: no follow-up (it has no critic; out of scope).

### B. Report check: is this report valid? (FR-18, BR-08)

Runs after the critic, inside `finalize`, for multi-agent runs. Code first, one cheap LLM call at most.

- B-1. **Claim to question mapping.** The writer tags each claim with the sub-question id(s) it answers (`Claim.answers`). Code
  validates the ids against the plan; a claim with no valid tag falls back to its cited sources' `sub_question_id`.
- B-2. **Per-question status**, shown first: `answered`, `partial`, `missing`, with one line of reason.
  - Rule in code (the floor): `missing` = no supported claim maps to it; `partial` = at least one supported claim, but the
    researcher recorded a gap for it, or all its support comes from a single low-quality source; `answered` = otherwise.
  - The relevance call (B-5) also says whether the claims actually answer the question. **The lower of the two statuses wins**, so
    the model can only make a status worse, never better.
- B-3. **Coverage** = answered / total, shown as words: "3 of 5 questions answered, 1 partial, 1 missing". Partial is not counted
  as answered.
- B-4. **Claim flags** (machine-readable, from the critic and code; a claim can have several):

  | Flag | Source | Severity |
  |---|---|---|
  | `no_citation` | cites no source fetched in this run | unsupported |
  | `quote_not_found` | quote not in the cited page (deterministic check) | unsupported |
  | `not_supported` | critic LLM: page does not support the claim | unsupported |
  | `insufficient_evidence` | critic LLM | unsupported |
  | `single_low_quality_source` | supported, but by one source rated low | weak |
  | `old_source` | every cited source is older than 3 years | informational |
  | `undated_source` | no cited source has a date | informational (not shown as a warning) |

  To get the first four, the critic's verdict gains a `code` next to its `reason` (the deterministic checks already know which
  case they hit).
- B-5. **Relevance to the question and intent.** One LLM call on the cheap tier, on a different vendor from the writer
  (`VERIFIER_ROUTE`, recommended default `anthropic:claude-haiku-5-5,gemini:gemini-3.1-flash-lite`). Input: topic, intent, audience,
  plan questions, section headings and claim texts (no page text, so it is small and not exposed to web content). Output per
  section: `core`, `useful` or `off_target` with a reason; per question: does the evidence answer it (`yes`, `partly`, `no`).
  - `off_target` sections move to an **"Appendix: related findings"** at the end of the report, not deleted (recommended, Q6).
  - If the call fails or the budget is short, the report is published without relevance labels and says so (never blocks).
- B-6. **Source quality and recency mix.** For every cited source: domain, **type** from `config/source_quality.yaml` (government,
  academic or journal, standards or official body, established news, reference, company or vendor, blog or forum, unknown), a
  **rating** (high, medium, low; unknown is not low), and **page date** from trafilatura metadata (Tavily for news only). Summary:
  "7 sources: 3 high, 3 medium, 1 low. 4 from the last year, 2 older than 3 years, 1 undated."
- B-7. **Evidence panel** on the run page: questions with status first, then flagged claims grouped by severity, then the source
  mix. Each item links to the claim or source. The Markdown and PDF reports get the same "Report check" section.
- B-8. **No numeric score yet.** A single score (for example 0 to 100) is shown only after the relevance and status judgments are
  calibrated against human labels (T-87, extending T-36) with agreement of at least 0.8. Until then the UI shows statuses and counts
  only, and labels the model judgments "checked by AI".

### C. Intent and output format (FR-19, FR-16)

- C-1. **Intent** is chosen on the new-run form (owner decision 2026-12-13, Q1): `general` (default), `presentation`,
  `data_analysis`, `learning`, `decision_brief`. Optional **audience** text (200 chars, input gate). Shown and editable on the
  plan review card? No: fixed once the run starts (keeps the plan and the output consistent); a follow-up can change the angle.
- C-2. **Intent steers the planner:** one prompt snippet per intent (for example a decision brief asks for options, trade-offs and
  risks; data analysis asks for figures and their dates; learning asks for basics first).
- C-3. **Intent steers the writer** through an outline template and claim style per intent. Every sentence is still a cited claim:
  no unsourced recommendation text in the MVP (a decision brief orders the evidence as "Answer, Options, Evidence, Risks, Open
  questions"; a synthesis paragraph without citations is deferred because the critic cannot check it).
- C-4. **Intent feeds the report check** (B-5): relevance is judged against the question and the intent.
- C-5. **Outputs:** Markdown (exists), **PDF** for every run (FR-16 promoted to Should), **XLSX** with three sheets (questions and
  status, claims with flags and sources, sources with type, rating and date) and **CSV** of the claims sheet. For `data_analysis`
  the spreadsheet is the first download offered. **PowerPoint is deferred** (T-93).

## 5. Design

### 5.1 Data model

| Change | Where | Migration |
|---|---|---|
| `runs.intent` String(24), not null, default `general`; `runs.audience` Text, nullable | `persistence/models.py` | Yes (one Alembic revision, batch mode) |
| New table `report_versions`: `id`, `run_id` (FK, cascade), `version` int, `trigger` (`initial` or `followup`), `request` JSON (the screened follow-up request, null for initial), `report_markdown` Text, `result` JSON, `cost_usd` float (run spend when saved), `created_at`; unique (`run_id`, `version`) | `persistence/models.py` | Same revision |
| `runs.report_markdown` and `runs.result` keep holding the latest version (API and list unchanged) | | No |
| `result.assessment` (JSON): `questions[{id, question, status, rule_status, judge_status, reason, claim_ids}]`, `coverage{answered, partial, missing, total}`, `claims[{claim_id, answers, flags, severity}]`, `sections[{heading, relevance, reason, moved_to_appendix}]`, `sources[{id, domain, type, rating, published, age}]`, `mix{by_rating, by_age}`, `judge{route, model, calibrated: false, skipped_reason}` | inside `runs.result` and `report_versions.result` | No |
| `Claim.answers: list[str] = []`; `ClaimVerdict.code: str | None = None`; `Source.published: str | None = None` | `agents/schemas.py`, `agents/deps.py` | No (defaults keep old checkpoints and eval records loading) |
| Graph state: `intent`, `audience`, `followup_request`, `followup_rounds`, `assessment` | `graph/state.py` | No |

Follow-up rounds and their deadlines come from persisted events (`followup_requested`, `followup_approved`, `followup_completed`),
as plan review does.

### 5.2 API

| Endpoint | Change |
|---|---|
| `POST /api/runs` | adds `intent` (enum, default `general`) and `audience` (optional, max 200 chars, gated) |
| `GET /api/runs/{id}` | `result.assessment`; `intent`, `audience`; `followup: {round, max_rounds, can_request, cap_usd, pending_plan?, estimate?}`; `versions: [{version, trigger, created_at}]` |
| `POST /api/runs/{id}/followup` (new) | body `{missing_questions[], missing_sections[], angle?, note?}`. 202 and the run moves to `awaiting_approval` with a gap plan; 409 if the run is not finished, is running, or has used its rounds; 422 from the input gate; 429 `spend_ceiling` |
| `POST /api/runs/{id}/approve` | also answers a gap plan: `approve` or `reject` only (`revise` is a 422 for a gap plan) |
| `GET /api/runs/{id}/versions/{n}/report.md` (new) | an earlier version |
| `GET /api/runs/{id}/report.pdf`, `/report.xlsx`, `/claims.csv` (new) | generated from the latest stored version on request, never by a model; all owner-scoped like every `/runs/{id}` route |

### 5.3 Graph (ADR-009)

- The graph stays fixed (ADR-001). New nodes: `followup_plan`, `approve_followup` (reuses the interrupt pattern), `verify`
  (the report check, between `critique` and `finalize`).
- **Re-entering a finished run:** invoking the run's thread again with `{followup_request: ...}` starts at `START` with the
  checkpointed state; a router at `START` sends it to `followup_plan` instead of `plan`. `notes` (add) and `sources` (merge) already
  accumulate. **This must be proven first** on both checkpointers (T-77 spike). Fallback if it does not hold: copy the needed state
  into a new thread id stored on the run.
- Follow-up research sends only the gap questions (ids `g1`, `g2`, ...). The writer gets the previous draft, the new evidence only
  (not all evidence again, to keep the prompt small) and the request. `max_revisions` for a round is 1.
- Per-round cap: on approval the service raises the run's `BudgetGuard` cap to `spent + FOLLOWUP_MAX_COST_USD` for that round.
- PDF: rendered from the stored draft and assessment with a pure-Python library (candidate `fpdf2` with a bundled Unicode font, so
  the Render image needs no system packages; confirm at build time). XLSX with `openpyxl`. Both server-side, tested offline.

### 5.4 Frontend

- New-run form: intent radio group with one-line help each; audience field.
- Run page: evidence panel (`evidence-panel.tsx`, `question-status.tsx`, `source-mix.tsx`), flags shown inline on claims, appendix
  rendered under a heading. Download menu: Markdown, PDF, Excel, CSV.
- Follow-up: button, form (`followup-form.tsx`), gap plan card reusing `plan-budget.tsx`, round counter, version switcher, new
  claims marked. Every state gets an axe scan (NFR-15). Files stay under about 600 lines.

## 6. Cost impact

Base: measured average multi run $0.131 with GPT-6 terra and luna (2026-12-10 eval); live cap $0.20. Prices for Haiku 5.5 and luna
come from third-party lists (see `config/pricing.yaml` notes), so the small LLM figures below are estimates.

| Item | Extra per run | How |
|---|---|---|
| Per-question status, coverage, flags, source rating and date | $0 | code only, reuses critic verdicts |
| Writer tags `answers` on each claim | about $0.001 | a few output tokens per claim |
| Relevance and "answers the question" call | about $0.001 on Haiku 5.5 (about 4k in, 600 out); about $0.015 if a strong model is needed | one call, no page text |
| Intent snippets in planner and writer prompts | under $0.001 | about 150 prompt tokens |
| PDF, XLSX, CSV | $0 | code only |
| **Report check and intent, total** | **about $0.002 (1-2%)** | does not make the $0.20 cap worse |
| One follow-up round (3 gap questions) | **about $0.10 typical, up to $0.15** (own cap) | gap planner $0.001, 6 searches $0.048, 3 extractions about $0.01, writer revise about $0.025, critic about $0.02 to $0.03, check $0.001 |

Monthly effect at 50 runs a day: the check adds about $3. If 30% of runs take one follow-up round, that adds about $45 against
the $300 ceiling; the existing aggregate ceilings and the per-round cap bound it. `docs/COST_MODEL.md` gets the follow-up row when
built (it is generated: re-extract `config/cost_profile.yaml` after the next eval).

## 7. Evaluation and acceptance

| Area | Done when |
|---|---|
| Follow-up loop (offline) | Graph tests: request to gap plan to approval to research only gap questions to new version; reject keeps the old report; round cap 409; cap per round enforced; refused text 422 uses no round; earlier version still downloadable; old claims kept unless off-target. Spike test (T-77) green on SQLite and in CI's Postgres job. |
| Follow-up loop (live, about $1) | 5 scripted follow-ups on golden topics: at least 4 of 5 requested gaps answered or reported missing in plain words; at least 95% of previously supported claims kept; no round over its cap. |
| Report check (offline) | Unit tests per status rule, per flag, per domain type, date parsing, min-of-two status rule, judge failure path, appendix move. |
| Report check (calibration, owner labels) | Owner labels about 60 question statuses and about 40 section relevance labels on the 12 golden topics (T-87). Agreement with the final status at least 0.8; precision of `off_target` at least 0.9 (moving core content away is the costly error). Below that, labels stay "checked by AI" and the route or prompt changes before any score is shown. |
| No regression | Citation accuracy at least 0.85 (current 0.95 with terra); mean run cost up by no more than $0.005; median duration up by no more than 5 s. |
| Intent | Deterministic structure tests per intent (expected outline order); one eval of 4 topics x 4 intents with the judge rating fit to intent; owner spot check of 4 reports. |
| Exports | PDF, XLSX and CSV open in a reader in tests (parsed back), contain every claim, flag and source; owner-scoped (other caller 404). |
| UI | E2E and axe for the evidence panel, flags, intent field, follow-up form, gap card, version switch, downloads. |

## 8. Risks

| Risk | Effect | Mitigation |
|---|---|---|
| **LLM judge accuracy** (relevance and "answers the question") | A wrong "answered" badge makes a weak report look trustworthy; a wrong "off-target" hides useful content | Code rule is the floor and the model can only lower a status; off-target goes to an appendix, never deleted; judge on a different vendor from the writer; no score until calibrated (B-8); labels say "checked by AI"; T-87 measures agreement. Note the existing critic also missed every "partial" claim the judge flagged in the 2026-12-09 comparison: the check inherits critic errors for the citation flags. |
| Domain rating list is subjective or goes stale | Unfair low ratings | Editable YAML with tests; unknown is not low; only "single low-quality source" raises a flag, and it is "weak", not "unsupported" |
| Page dates wrong or missing | Misleading recency | Show "date unknown"; undated never raises a warning |
| Follow-up cost | Spend beyond what the person expected | Gap plan shows its estimate before any search; own per-round cap; ceilings re-checked on approval; round limit |
| Re-entering a finished LangGraph thread behaves differently on Postgres | Lost or duplicated state | Spike first (T-77) on both savers; fallback to a new thread id |
| Person text in follow-ups is a new injection path | Planner or writer steered by hostile text | Input gate and user-input wrapping, same as plan notes |
| Report versions grow storage | More data per run | Covered by data retention (T-20): deleting a run cascades to versions |
| Intent templates make reports read alike or force sections with no evidence | Empty or padded sections | Writer may drop a template section with no evidence; the report check marks the question missing instead of padding |
| Claim mapping wrong (writer tags the wrong question) | Wrong per-question status | Code validates ids; fallback to source mapping; the judge's "answers the question" check lowers wrong "answered" |

## 9. Out of scope for this plan

PowerPoint export (T-93); a numeric report score before calibration (T-88); follow-ups in single-agent mode; changing the intent
after the run starts; unsourced synthesis or recommendation text; skipping the critic LLM for high-overlap quotes (T-94, eval first).

## 10. Owner questions (resolved 2026-12-13: all to the recommendations)

1. **Where is intent captured?** Recommended: **on the new-run form, optional, default "general"**, because it also steers the
   planner and is then visible on the plan review card. Alternative: a separate step after plan review (the plan would not reflect
   it). **Resolved: new-run form, optional.**
2. **Does a follow-up show its gap plan and cost before research?** Recommended: yes, one Approve click, no revise rounds (keeps
   BR-06's "no research spend on a plan the person has not seen"). Alternative: start research straight away.
3. **Follow-up budget:** recommended an own cap per round, $0.15 (`FOLLOWUP_MAX_COST_USD`). Alternative: inside the run's original
   cap (live runs already reach $0.20, so most follow-ups would stop at once).
4. **Rounds:** recommended 2 follow-up rounds per run (about $0.10 each). Plan review allows 3; say if you want 3 here too.
5. **Off-target sections:** recommended move to an appendix. Alternative: delete them.
6. **PDF route:** recommended server-side generation (same file everywhere, works for API callers). Alternative: the browser's
   print to PDF (no new dependency, but layout varies by browser).
