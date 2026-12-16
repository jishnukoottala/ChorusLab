# Requirements Specification: Multi-Agent Research Team

> Source: [`docs/reference/requirements.md`](reference/requirements.md). This document turns it into
> a traceable engineering spec. IDs (`FR-*`, `NFR-*`, `BR-*`) are referenced by the
> [implementation plan](IMPLEMENTATION_PLAN.md), the tests and the [status report](STATUS.md).

## 1. Objectives

1. Given a topic, produce a **structured research report where every claim cites a source**.
2. Show **agent orchestration**: planning, parallel tool-using researchers, synthesis, and a
   **self-correction loop** (Critic -> Writer/Researcher).
3. Keep agents **reliable and bounded**: hard step/token/cost limits, bounded revision loops,
   timeouts and retries on every external call, provider failover.
4. Make every step **observable**: live trace in the UI plus Langfuse traces with tokens and cost.
5. Make quality **measurable**: a golden-dataset scorecard that compares single-agent and multi-agent runs.

## 2. Scope

**In scope:** web research on public topics, Markdown reports with numbered citations, live trace UI,
single-user/small-team deployment, evaluation harness.

**Out of scope (v1):** code-execution tool (needs a hardened sandbox), multi-tenant accounts/RBAC,
private/internal document ingestion, Redis, paywalled content. **No private or internal data**: public web only.

## 3. Personas

| Persona | Goal | Key needs |
|---|---|---|
| **Analyst** | Research a topic quickly | Trustworthy cited report; approve the plan before money is spent |
| **Operator / AI engineer** | Understand and debug runs | Live per-step trace, tokens, cost, failover events, Langfuse deep-dive |
| **Evaluator** | Prove quality and cost | Repeatable scorecard on a golden dataset; single vs multi-agent comparison |

## 4. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR-01 | Planner decomposes a topic into 2-`MAX_SUB_QUESTIONS` focused sub-questions with search queries | Must |
| FR-02 | Researchers run **in parallel**, one per sub-question: search -> fetch -> extract -> evidence notes with sources | Must |
| FR-03 | Writer drafts a structured Markdown report; **every claim** carries >=1 citation and a verbatim supporting quote | Must |
| FR-04 | Critic verifies each claim: (a) deterministic quote-in-source check, (b) LLM entailment check | Must |
| FR-05 | Critic routes failures: `unsupported` -> Writer revision; `insufficient_evidence` -> targeted re-research; max `MAX_REVISIONS` rounds | Must |
| FR-06 | Final report renders numbered citations `[n]` linked to a source list; unverified claims are flagged; claim verification names each cited source by title and site, linked to open in a new tab | Must |
| FR-07 | Live agent trace streamed to the UI (SSE) with per-step agent, type, tokens and cost | Must |
| FR-08 | Runs are persisted; an interrupted run can be **resumed** from its last checkpoint | Must |
| FR-09 | **Human-in-the-loop**: every multi-agent run pauses for plan review before research starts. The person can reword, drop and add sub-questions, edit search queries and the report outline, and send edits or a note back to the planner (at most 3 rounds); the card shows the estimated cost against the run's limit; an unapproved plan expires after 24 hours (ADR-008, `docs/plans/plan-review.md`) | Must (owner decision 2026-12-09) |
| FR-10 | Single-agent baseline mode (one agent + search tool) for evaluation comparison | Must |
| FR-11 | Cancel a running run | Should |
| FR-12 | List runs and view past reports/traces | Must |
| FR-13 | Download report as Markdown | Must |
| FR-14 | Evaluation harness: N-metric scorecard over a golden dataset, single vs multi-agent | Must |
| FR-15 | Multi-provider LLM gateway: OpenAI primary, Anthropic fallback, same provider-neutral request | Must |
| FR-16 | PDF export | Should (owner decision 2026-12-13, ADR-009) |
| FR-17 | Cross-run research memory (source cache) | Could |
| FR-18 | **Report check** after the critic: per-question status (answered, partial, missing) and coverage, machine-readable claim flags, source type, rating and date mix, relevance of each section to the question and intent (off-target moved to an appendix), shown in an evidence panel (`docs/plans/report-trust-and-intent.md`) | Should (owner decision 2026-12-13) |
| FR-19 | **Intent and audience** chosen at run start steer the planner, the writer's outline and the relevance check; downloads in Markdown, PDF, XLSX and CSV (PowerPoint deferred) | Should (owner decision 2026-12-13) |
| FR-20 | **"Not what I needed"**: on a finished run the person names what is missing; a gap plan (at most 3 questions) is shown with its cost, then only the gaps are researched and the report revised, at most 2 rounds with an own cap per round; every version is kept | Should (owner decision 2026-12-13) |
| FR-23 | **Roles:** admin and regular user, enforced in the backend; regular users always run multi-agent with plan review and never receive the mode, cost cap, costs, model names or raw trace (`docs/plans/roles-credits-and-run-progress.md`) | Proposed 2026-12-16 |
| FR-24 | **Credits:** each invited person starts with a welcome grant (0.50 USD equivalent) and can only research within the available balance; reserve on start and approve, settle actual cost on every pause and finish, refund failed runs | Proposed 2026-12-16 |
| FR-25 | **Admin people page:** invite by email, load or adjust credits by email, disable, per-person ledger | Proposed 2026-12-16 |
| FR-26 | **Business-friendly new-run form** and a **progress screen** (stages, bar, elapsed time) for regular users | Proposed 2026-12-16 |
| FR-21 | **Run story**: the run page explains each stage and each plan question in plain language: status, agent, every model and provider used, searches, pages read, retries and failovers, time and cost; raw events behind a toggle (`docs/plans/run-story-and-admin-dashboard.md`) | Proposed (2026-12-14) |
| FR-22 | **Admin dashboard**: admins (by GitHub id) see operational KPIs across all runs (volume, reliability, speed, cost vs ceilings, quality proxies, safety, orchestration) with metadata only, every access audited | Proposed (2026-12-14) |

## 5. Non-functional requirements

| ID | Category | Requirement | Acceptance criterion |
|---|---|---|---|
| NFR-01 | Cost | Hard per-run limits: max steps, max tokens, max cost | Run stops with status `budget_exceeded` (partial report kept) before exceeding `MAX_COST_USD`; checked **before** each LLM call |
| NFR-02 | Reliability | No infinite loops | Critic rounds <= `MAX_REVISIONS`; graph `recursion_limit` set; test proves termination |
| NFR-03 | Reliability | Timeouts + retries on every tool/LLM call | Every external call wrapped in timeout + bounded exponential backoff with jitter |
| NFR-04 | Reliability | Provider failover | If the primary fails (timeout/5xx/429/auth/invalid output) the same request goes to the fallback; circuit breaker skips an unhealthy provider |
| NFR-05 | Security | Web content is untrusted | Fetched text is sanitised, delimited as data, never alters control flow; a page that trips an injection heuristic (text or title) is excluded before any model sees it and the matching text is logged. What a person types (topic, plan edits) is screened by the input gate and refused before any run, tool or model call (ADR-006) |
| NFR-06 | Security | SSRF protection | Fetcher blocks private/loopback/link-local/metadata IPs and non-http(s) schemes, re-checked on redirects |
| NFR-07 | Security | API authentication | All `/api/*` routes need a bearer token (constant-time compare); browser never sees the token (BFF cookie) |
| NFR-08 | Security | Rate limiting | Per-token API limits (requests/min, runs/hour) + per-provider LLM request rate limits |
| NFR-09 | Observability | Full tracing | Every LLM call, tool call, node and failover is a Langfuse observation with tokens + cost; also persisted as run events |
| NFR-10 | Performance | Latency | Report P95 <= 240 s with default limits (measured by the eval harness) |
| NFR-11 | Quality | Citation accuracy | >= 0.85 of sampled claims supported by their cited source (eval harness) |
| NFR-12 | Reliability | Failure rate | <= 5% of eval runs crash or end without a report |
| NFR-13 | Portability | DB portability | SQLite locally, Postgres in prod via `DATABASE_URL` only (no code change) |
| NFR-14 | Maintainability | Provider independence | App code imports only the `LLMGateway`; vendor SDKs only inside adapters (enforced by a test) |
| NFR-15 | Accessibility | UI | WCAG 2.2 AA: keyboard navigable, labelled controls, sufficient contrast, live-region announcements |
| NFR-16 | Operability | Config | All settings via environment variables; no secrets in code |

## 6. Business rules

| ID | Rule |
|---|---|
| BR-01 | A claim without a citation is never published as verified. |
| BR-02 | A citation must reference a source actually fetched in this run (no invented URLs). |
| BR-03 | After `MAX_REVISIONS` failed rounds the report is published with status `completed_with_warnings` and flagged claims; it is not discarded. |
| BR-04 | When a budget limit is reached, the best available draft is kept and the run ends `budget_exceeded`. |
| BR-05 | Routing decisions (what runs next) are made by code from structured verdicts, never by free text from an LLM. |
| BR-06 | Plan approval must happen before any research spend. Research runs only on a plan the person has seen (approve never accepts a plan sent by the client). |
| BR-07 | A follow-up round spends nothing on research before the person approves its gap plan, and never spends more than its own round cap. |
| BR-08 | No numeric report quality score is shown until the model judgments behind it agree with human labels at 0.8 or better. |
| BR-09 | What a role may do or see is decided by the backend on every request; hiding in the UI is never the control. (proposed 2026-12-16) |
| BR-10 | A regular user's run never has a cost cap above the person's available credits; a failed run is refunded. (proposed 2026-12-16) |
| BR-11 | A regular user's browser never receives model names, provider names, prompts, search queries, token counts or USD costs of a run. (proposed 2026-12-16) |

## 7. User stories

- **US-1** As an analyst I submit a topic and get a cited report, so I can trust and check each claim. (FR-01..06)
- **US-2** As an analyst I review and edit the plan before research, so budget isn't wasted on the wrong angle. (FR-09)
- **US-3** As an operator I watch agents work live, with tokens and cost per step. (FR-07, NFR-09)
- **US-4** As an operator I resume a run after a crash without paying for finished steps. (FR-08)
- **US-5** As an evaluator I run the golden dataset and get a scorecard comparing single vs multi-agent. (FR-10, FR-14)
- **US-6** As the owner I'm sure a single run can never cost more than its cap. (NFR-01)

## 8. Workflow

```mermaid
stateDiagram-v2
  [*] --> pending
  pending --> planning
  planning --> awaiting_approval: multi-agent (always, ADR-008)
  awaiting_approval --> planning: send edits or note (round < 3)
  awaiting_approval --> researching: approved
  awaiting_approval --> rejected: rejected
  awaiting_approval --> expired: not approved within 24 h
  planning --> researching: review skipped (API and evaluation only)
  researching --> writing
  writing --> critiquing
  critiquing --> writing: unsupported claims (round < N)
  critiquing --> researching: insufficient evidence (round < N)
  critiquing --> completed: all claims verified
  critiquing --> completed_with_warnings: round == N
  researching --> budget_exceeded
  writing --> budget_exceeded
  pending --> cancelled
  researching --> failed: unrecoverable error
```

## 9. Edge cases

- Search returns zero results -> researcher reports `no_evidence`; Writer must say "insufficient evidence".
- Page fetch fails/times out/blocked/non-HTML -> skipped, logged; other sources continue.
- Page content contains injected instructions -> treated as data; heuristics flag it in the trace.
- Both LLM providers down -> run fails gracefully with `failed` and a clear error; checkpoint allows resume.
- Model returns invalid JSON -> one repair attempt, then failover.
- Duplicate URLs across sub-questions -> deduplicated into one citation number.
- Server restart mid-run -> run marked `interrupted`, resumable (FR-08).
- Topic is empty / too long / prompt-injection-ish -> validated (3-500 chars); the input gate refuses injection patterns, hidden characters and markup with a 422 before any run exists (ADR-006); refusals are logged without the text.

## 10. Dependencies

OpenAI API (primary LLM), Anthropic API (fallback LLM), Tavily Search API, Langfuse (Cloud or self-hosted),
SQLite (dev) / PostgreSQL 16 (prod), Node.js 20+ (frontend), Python 3.12.

## 11. Assumptions

- A1: Single user / small team; one API token per client, no per-user accounts.
- A2: Topics and sources are public; no PII/confidential data is sent to providers.
- A3: Model prices in `config/pricing.yaml` are maintained by the operator (they change over time).
- A4: Langfuse is optional at runtime: missing keys disable export but never break a run.
- A5: Runs execute in-process (asyncio). Distributed workers are the documented scale path, not v1.

## 12. Acceptance criteria (release)

1. A real run on a topic produces a report where every claim has a numbered citation to a fetched source.
2. The Critic loop runs and terminates within `MAX_REVISIONS`.
3. Forcing the primary provider to fail switches to the fallback with the identical request (tested).
4. Exceeding a budget stops the run before overspend (tested).
5. The UI shows live trace events and the final report; plan approval works.
6. Backend test suite passes; the eval harness produces a scorecard.
