# CLAUDE.md

Guide for any AI agent (or human) picking up this repo. Read this first, then `docs/PROGRESS.md`.

## What this project is

A **multi-agent research team**: give it a topic and it plans sub-questions, researches the web in parallel,
writes a report where every claim carries a verbatim quote and a numbered citation, and a critic verifies each
claim against its cited source. A single-agent baseline exists for comparison, and an evaluation harness measures
both. Python/FastAPI backend, Next.js frontend, SQLite (Postgres planned), LangGraph orchestration.

## Session start (cheap by default)

Do NOT scan the repo or read whole docs to orient. Development spans many sessions, so:

- **Status or "what's next" question:** this file's "Where the project stands" and "Next steps" are enough.
  Need task detail? `grep -n "T-43" docs/PROGRESS.md`, then read just that row. Never read all of `PROGRESS.md` (about 8.5k tokens).
- **Verify, don't trust:** `git log --oneline -5` and `git status --short` show whether this file is stale.
- **"How does X work?"**: open the one doc in the table below, by heading (`grep -n "^#"`), not by repo-wide search.

| Topic | Go to |
|---|---|
| API token, login, cookie, proxy | `docs/ARCHITECTURE.md` "Authentication", `docs/decisions/ADR-004-browser-authentication.md` |
| Run locally, ports, env vars | `docs/PROGRESS.md` section 1, `.env.example`, `frontend/.env.example` |
| Hosting, CI, deploy, rollback | `docs/DEPLOYMENT_MODEL.md`, `render.yaml`, `.github/workflows/ci.yml`, `backend/Dockerfile` |
| Why LangGraph / graph vs single agent | ADR-001, ADR-003 |
| LLM providers, failover, budgets | ADR-002, `docs/ARCHITECTURE.md` |
| Quote / claim verification | ADR-005, `docs/EVALUATION.md` |
| Cost and monthly projection | `docs/COST_MODEL.md` |
| Risks | `docs/RISK_REGISTER.md` |
| Task status (T-nn) or requirement (FR/NFR) | `grep -n "T-nn" docs/PROGRESS.md` (section 5 backlog, section 4 requirements) |
| Plan review, approval, re-plan, expiry (T-69 to T-76) | `docs/plans/plan-review.md`, ADR-008 |
| Report check, intent, exports, "not what I needed" follow-ups (T-77 to T-94; follow-ups T-77 to T-81, report check T-82 to T-86 and intent/exports T-89 to T-92 built; T-87 waits on owner labels, T-93 PowerPoint deferred) | `docs/plans/report-trust-and-intent.md`, ADR-009 |
| Search control, Tavily, domain lists, content policy, prompt-injection gate (T-60 to T-68) | `docs/plans/search-control-and-input-hardening.md`, `config/content_policy.yaml`, ADR-006, ADR-007 |
| Roles (admin, user), credits, invites, friendly run form, progress screen (T-109 to T-127; phase 0 trace tagging, phase 1 roles and phase 2 credits built; admit, admin page and progress screen planned) | `docs/plans/roles-credits-and-run-progress.md`, ADR-011 |
| Run story (readable trace), admin dashboard, KPIs (T-128 to T-141, draft awaiting owner answers) | `docs/plans/run-story-and-admin-dashboard.md`, ADR-012 (proposed) |
| Backup search provider, search failover (T-95 to T-103, proposed) | `docs/plans/search-failover.md`, ADR-010 |

Refresh "Where the project stands" below whenever a session changes the state (same commit as `PROGRESS.md`).

## Read in this order (only when doing deep work)

1. `docs/PROGRESS.md`: **source of truth** for done / not done / next. Update it in the same commit as the work.
2. `docs/ARCHITECTURE.md`: how the code fits together (verified against the code).
3. `docs/decisions/` (ADR-001..005): why the big choices were made, with revisit triggers.
4. `docs/EVALUATION.md`: how quality is measured and what the first full run found.
5. `docs/RISK_REGISTER.md`, `docs/REQUIREMENTS.md`: risks and FR/NFR ids that tests and docs refer to.

## Commands (run from the repo root)

| Task | Command |
|---|---|
| Backend tests | `cd backend && uv run pytest -q` (859 pass + 4 xfail, about 45 s, no network, no cost) |
| Backend lint + types | `cd backend && uv run ruff check . && uv run mypy src` (both must be clean) |
| Frontend checks | `cd frontend && npm run typecheck && npm run lint` |
| Browser E2E + WCAG scan | `cd frontend && PLAYWRIGHT_CHANNEL=chrome npm run test:e2e` (65 pass, about 6 min here) |
| Migrate DB | `cd backend && uv run alembic upgrade head` (**before** first start, or startup fails with `no such table`) |
| Run API | `cd backend && uv run uvicorn research_team.api.app:create_app --factory --port 8001` |
| Run UI | `cd frontend && BACKEND_URL=http://127.0.0.1:8001 npm run dev -- --port 3001` |
| Offline demo stack (no keys, no cost) | `cd backend && uv run python -m tests.e2e_server --port 8765` (token `e2e-token`) |
| Evaluation (costs real money) | `cd backend && uv run python -m research_team.evaluation run --max-cost 10 [--topics id --modes multi,single --reps N --judge-provider openai\|anthropic\|gemini]` |
| Eval report | `... report <results.json>` |
| API tests on Postgres (opt-in) | `cd backend && uv sync --extra postgres && TEST_DATABASE_URL=postgresql+asyncpg://... uv run pytest -q tests/api` (wipes that database) |
| Deploy | Merge to `main`: Render and Vercel auto-deploy. Setup, secrets and rollback: `docs/DEPLOYMENT_MODEL.md` |

Ports: an orphaned process holds 8000 on the owner's machine, so local dev uses **8001 (API) and 3001 (UI)**.
The README still says 8000/3000, which is the default if nothing is in the way.

Before you finish any change: backend tests + ruff + mypy, frontend typecheck + lint, and E2E if the UI or API
contract changed. Do not report "done" without having run them.

## Repo map

```
backend/src/research_team/
  api/          FastAPI app, routes (runs, system), bearer auth, request/response schemas
  agents/       planner, researcher, writer, critic, verification (deterministic quote check), single_agent, prompts/
  graph/        LangGraph wiring (the ONLY place besides container.py/service.py that may import langgraph)
  llm/          gateway.py (failover, breaker, rate limit, budget, retries), factory.py (provider registry),
                adapters/ (openai, anthropic, gemini), pricing.py, schema.py
  tools/        search (Tavily), fetch, SSRF guard (url_safety), content sanitizer (prompt-injection defence)
  core/         budget guard, circuit breaker, rate limiter, retry, RunContext, errors
  persistence/  SQLAlchemy models, repository, migrations helper;  migrations in backend/migrations/versions
  evaluation/   golden dataset, runner, independent judge, metrics, scorecard, CLI
  service.py    RunService: start / approve / resume / cancel, drives the graph, persists events
  container.py  dependency wiring; config.py all settings (env driven)
backend/tests/  unit/, integration/, api/, plus fakes.py, agent_fakes.py, e2e_server.py (scripted fake stack)
frontend/src/   app/ (pages + BFF proxy routes), components/, lib/ (api client, types, providers)
frontend/e2e/   Playwright specs (auth, runs, a11y with axe)
config/         decision_matrix.yaml (drives ADR tables), pricing.yaml (single source of model prices)
eval/golden/    topics.yaml (12 topics);  eval/results/ is git-ignored
docs/           see "Read in this order"
```

## Architecture in five lines

- Run = planner -> parallel researchers -> writer -> critic, with a bounded revision loop and optional human plan approval.
- Every model call goes through **`LLMGateway`**: ordered provider failover, per-provider circuit breaker, rate limit
  and concurrency cap, bounded retries, hard timeout, worst-case budget **reservation before** the call, one trace shape.
- Providers: `openai`, `anthropic`, `gemini` (default failover order in that sequence). A run may be **pinned** to one
  provider (`llm_provider` on `POST /api/runs`, stored in `runs.llm_provider`): it then uses only that provider and never fails over.
- The browser never holds the API token: Next route handlers (`/api/session`, `/api/backend/[...path]`) keep it in an
  httpOnly SameSite=Strict cookie and add the bearer header (ADR-004). SSE trace streams through that proxy unbuffered.
- Critic = deterministic verbatim-quote check + LLM entailment check (ADR-005). Web content is untrusted (sanitised, SSRF-guarded).
  The quote check accepts `...`-stitched quotes only under strict rules (ordered, close together, no hidden negation).
- Money: per-run caps (`BudgetGuard`) plus aggregate rolling ceilings (`core/spend.py`: `MAX_DAILY_COST_USD` 25, `MAX_MONTHLY_COST_USD` 300).
  In-flight runs count at their cap, and a run starts only if `committed + its cap <= ceiling` (HTTP 429 `spend_ceiling`).

## Rules of the house

- **Python:** 3.12, typed, mypy `strict`, ruff (line length 120). Install with `uv` only.
- **Design:** DRY, YAGNI, SOLID, Zen of Python. Keep files under about 600 lines (split only if cohesion allows).
- **Layering is enforced by tests** (`tests/unit/test_architecture.py`): vendor SDKs (`openai`, `anthropic`) only inside
  `llm/adapters/`; agents never import adapters; LangGraph only in `graph/`, `container.py`, `service.py`.
  Adding a provider = one adapter + one entry in `PROVIDER_BUILDERS` in `llm/factory.py` + pricing rows. Nothing else.
- **Prices** live only in `config/pricing.yaml`. A model missing there is billed at a pessimistic rate on purpose.
- **ADR tables are generated** from `config/decision_matrix.yaml`; a test fails if they drift. To change a score, edit the
  YAML, run `uv run --project backend python scripts/decision_matrix.py`, and paste the printed tables into the ADRs.
- **Schema changes need an Alembic migration** (`backend/migrations/versions`, batch mode for SQLite). Never edit an applied one.
- **Tests:** every behaviour change gets a test. Use the fakes in `backend/tests/fakes.py` (scripted provider) so tests
  stay offline and free. Do not call real LLMs from the normal suite.
- **Git:** `main`, conventional commits, commit often, one concern per commit. Never commit `.env`. Update
  `docs/PROGRESS.md` in the same commit.
- **No emojis in files** (an output filter strips them).
- **Secrets:** `.env` is git-ignored and holds real keys (OpenAI, Anthropic, Gemini, Tavily, API tokens). Never print,
  log, echo or commit them. When you need a key in a shell, `source .env` and use the variable without echoing it.
- **Do not suppress Snyk findings** (`.snyk`, `snyk ignore`, scan exclusions) to make a scan pass.
- Be honest in docs: say what is measured versus estimated versus untested. The tracker uses DONE / PARTIAL / TODO / BLOCKED.

## Gotchas that have already bitten someone

- **"Can't log in" is usually the port, not the token.** `frontend/.env.local` (git-ignored) overrides `BACKEND_URL`; if it
  names a port the backend is not on, login says the API is unreachable and never checks the token. Debug in order:
  `lsof -nP -iTCP:8000,8001 -sTCP:LISTEN`, then `curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:<port>/api/auth/check`
  (204 = token fine, 401 = token wrong), then the same token POSTed to `http://localhost:3000/api/session`.
  Wrong-token spam from one address is throttled (HTTP 429), so stop retrying and wait a minute.
- Run `alembic upgrade head` before the API starts. Any new column needs a migration (the latest is `a6c3e9d1f2b7`: `credit_ledger` plus `runs.credits_settled_micro`; before it `ce040e722414`: `runs.writer_note`; before it `f4a9c2d71e38`: `report_versions` plus `runs.intent`/`audience`; before it `e2b6f0c9a417`, JSONB for the domain lists on Postgres).
- The critic has its own provider order, `CRITIC_ROUTE` (`provider[:model],...`, default `anthropic,gemini:gemini-4-hydrogen`, chosen by the 2026-12-10 eval); a pinned run ignores it.
  `claude-sonnet-4-5` was retired 2026-11-30: strong tier is `claude-sonnet-5` (`claude-sonnet-5-5` rejects the adapter's forced tool_choice).
  On 2026-12-09 the Gemini key hit its quota after about 7 eval topics: Gemini-first critic mostly ran on Anthropic.
- The planner has its own route too, `PLANNER_ROUTE` (default `openai:gpt-6-luna,anthropic:claude-haiku-5-5,gemini:gemini-3.1-flash-lite`,
  the newest cheap model of each provider, each probed live 2026-12-10). Test stacks set it blank because their fake provider is named `openai`.
- Agents get today's date from the server (`RunContext.today`, UTC) through the `{{DATE_RULES}}` prompt snippet; an agent prompt
  rendered without `today=` fails fast. Without it the models used their training year ("... 2024") in searches. Reports start with
  "Published <date>".
- OpenAI tiers are GPT-6 since 2026-12-10: `gpt-6.1-terra` (strong: writer) and `gpt-6-luna` (fast: researchers), chosen by a
  12-topic eval against `gpt-4.1` and `gpt-6.2-sol` (`eval/results/openai-*`). GPT-6 models reason and the reasoning counts
  against `max_completion_tokens`, so the OpenAI adapter adds `REASONING_HEADROOM_TOKENS` (2,048); without it luna cut off
  about 1 researcher answer in 5. `config/cost_profile.yaml` still holds the gpt-4.1 usage: re-extract it from a multi+single eval.
- `.env` sets `LLM_PROVIDER_ORDER` explicitly. A provider missing from that list is never built, even if its key is set.
- Planner ids are renormalised to `q1`, `q2`, ... so tests must not assume the model's ids.
- The single-agent baseline has **no critic**. Never compare critic verdicts across modes or treat them as accuracy; use the
  independent judge (`docs/EVALUATION.md`).
- Strict YAML typing: an unquoted `23.5` in the golden dataset parsed as a number. Quote numeric-looking strings.
- Playwright cannot download browsers here: use `PLAYWRIGHT_CHANNEL=chrome`. In CI use `npx playwright install chromium`.
- `npm run build` (which the E2E run does) writes `.next/`, which a running `next dev` also uses. Restart the dev server
  (and `rm -rf frontend/.next`) after an E2E run.
- Gemini 3 models "think": thinking tokens count against `maxOutputTokens` and are billed as output. The adapter adds
  2,048 headroom and counts them in `tokens_out`. Model availability varies by key: probe with a real call before changing defaults.
  The Gemini 3.x prices in `pricing.yaml` are unverified estimates.
- No Docker, Postgres or Redis on the dev machine. Postgres is exercised only by CI's `postgres` job (T-42).
- `DATABASE_URL` may be any Postgres spelling (`postgres://`, `postgresql://`, with libpq `sslmode`): `config.py` turns it into the
  asyncpg URL (`ssl=`, no `channel_binding`) and `settings.checkpoint_dsn` gives psycopg its form. Use Neon's direct host, not `-pooler`.
  `DATABASE_URL_UNPOOLED` (written by `neon init`/`neon deploy` into `.env`) wins over `DATABASE_URL` when both are set.
  With neither set the API falls back to SQLite; on Render that file is wiped at every restart, so `REQUIRE_POSTGRES=true`
  (in `render.yaml`) makes it refuse to start instead. `/readyz` reports `database_backend` (`postgres` or `sqlite`).
  The repo is linked to a Neon project (its id is in the git-ignored `.neon`; `neon.ts` is the branch policy). Local
  `.env` points at the Neon `dev` branch (created 2026-12-08, expires 2026-12-15 per `neon.ts`; recreate with
  `neon checkout dev --create`). The `production` branch is Render's: never point local `.env` or a migration at it.
  `neon.ts` imports `@neon/config`; the root `package.json` the Neon CLI made is not committed (`npm i @neon/config @neon/env` to restore).
- Playwright is configured with `reuseExistingServer`: servers left on 8765 (API) or 3100 (UI) from an earlier E2E run are
  reused, so they can serve STALE code. If something is already listening there (`lsof -nP -iTCP:8765,3100 -sTCP:LISTEN`;
  on the owner's machine the OS refused to let the agent kill such leftovers), run E2E on other ports:
  `E2E_API_PORT=8766 E2E_WEB_PORT=3101 PLAYWRIGHT_CHANNEL=chrome npm run test:e2e`. A full run takes a few minutes because
  it builds Next.js first; run it in the background and read the log. macOS has no `timeout` command.
- The E2E API relaxes the per-minute request limit (`tests/e2e_server.py`): the suite polls and streams from one token, and 31 tests exceeded the default
  120 a minute (a run creation was refused with "request rate limit exceeded"). Keep that headroom when adding tests.
- The cost model is generated: `scripts/cost_model.py project` prints the tables embedded in `docs/COST_MODEL.md`, and a test fails if they differ.
  A test also fails if `config/pricing.yaml` changes without re-extracting `config/cost_profile.yaml` (`scripts/cost_model.py extract <eval.db>`),
  because the model would then quote stale prices. Do both together.
- Security behaviour to remember: every `/runs/{id}` route is owner-scoped (another token gets 404), wrong tokens are
  throttled per client address (a locked-out address is refused even with a valid token), and `/docs` is off in production.
  The E2E API runs with `TRUST_FORWARDED_FOR=true` and 5 failures a minute, so a browser test can present as its own address;
  never fail more than 4 logins a minute from the default address in a test. The owner is a token fingerprint, so
  replacing a token hides its old runs. A signed-in person's runs are filed under `runs.user_id` (`gh:<id>`); token
  callers never see them and they never see token runs. The ownership rule lives only in `_mine` in `persistence/repository.py`:
  change it there, and fetch a run for a caller with `get_owned`, not `get` plus a comparison. Pages render per request (CSP nonce): do not add a static page or an inline
  `<script>`/`<style>` without a nonce, and E2E records CSP violations.
- Live and eval runs spend against the aggregate ceilings too. A full evaluation (about $4) is well inside the $25 daily default.
- Tests for the quote matcher must use a long gap between fragments to exercise the stitched rules: a short gap is also
  accepted by the older whole-quote fuzzy fallback, which runs first (monotonicity), and which tolerates a dropped negation (known gap).

## Where the project stands (2026-12-13, `claude/project-thread-gsm0th`)

**Done and tested offline:** backend (graph, agents, gateway with 3 providers, tools, API, persistence, SSE, resume,
cancel, plan review, aggregate spend ceilings, ellipsis-stitched quote grounding), frontend (login, dashboard, run page,
plan review, report, claim verification, live trace, usage meters, provider dropdown, spend ceilings panel), single-agent
baseline, evaluation harness, ADR-001..009, risk register, architecture and evaluation docs. 821 backend tests (+4 xfail),
59 browser tests including axe WCAG 2.2 AA scans, a security spec, a hostile-report spec, a follow-up spec and an intent and downloads spec.

**Plan review (ADR-008, T-69 to T-76, built 2026-12-09):** every multi-agent run pauses after planning (API default
`require_plan_approval=true`; the eval harness and `tests/offline_run.py` pass false). `POST /runs/{id}/approve` takes
`{action: approve | reject | revise, edits?, feedback?}`; approve runs the plan in state, never one from the client; revise
re-runs the planner (`planner_revise.md`) at most `PLAN_MAX_ROUNDS` (3) times, then the plan is locked. Person text goes through
the input gate first. `GET /runs/{id}` carries `review` (round, deadline, estimate). Unanswered plans expire after
`PLAN_APPROVAL_TTL_HOURS` (24), checked lazily. Rounds and deadlines come from persisted events, so no migration.

**Follow-up rounds (ADR-009 part A, T-77 to T-81, built 2026-12-13 on `claude/project-thread-a3c06d`):** a finished multi-agent run
can be asked "Not what I needed" (`POST /runs/{id}/followup`). Its graph thread is invoked again; a router at `START` sends it to
the gap planner, the run pauses on the gap plan (`awaiting_approval`, last event `kind: followup`, approve or reject only), then
researches only the gap questions, the writer revises with the new evidence, and the critic gets one revision. Each round gets its
own allowance on top of what was spent (`FOLLOWUP_MAX_COST_USD` 0.15, `FOLLOWUP_MAX_ROUNDS` 2). Every report is kept in
`report_versions`. Reject, cancel and expiry of a gap plan put the run back to its previous status with its report. Known limits
are listed in ADR-009. The live check (5 scripted follow-ups) has not been run.

**Report check (ADR-009 part B, T-82 to T-86, built offline 2026-12-13 on `claude/project-thread-80qty5`):** node `verify` runs after the
critic on every round (follow-ups included) and stores `result.assessment`: each claim mapped to the questions it answers
(`Claim.answers`, validated, fallback to the cited sources' question), a status per question by a code rule (missing, partial,
answered) that one cheap AI call (`VERIFIER_ROUTE`, no page text) can only lower, verdict codes (`ClaimVerdict.code`, set in code)
and claim flags, source type, rating and page date (`config/source_quality.yaml`, self-checked at start; trafilatura date).
Off-target sections move to an appendix (never all). A failed AI call never blocks. Evidence panel on the run page and a
"Report check" section in the Markdown. No score until calibrated (T-87 needs the owner's labels and a live eval; T-88 blocked).
Live spend was held by the owner on 2026-12-13: the relevance call's cost per run is an estimate (about $0.001).

**Intent and downloads (ADR-009 part C, T-89 to T-92, built offline 2026-12-13 on `claude/project-thread-gsm0th`):** `intent`
(`general` default, `presentation`, `data_analysis`, `learning`, `decision_brief`) and `audience` (input gate) on the new-run form and
`POST /api/runs`, fixed for the run. `agents/intent.py` adds one guidance line to planner, writer and relevance messages and places
the intent's lead and tail sections around the planner's outline in code; a general run with no audience sends the old prompts.
`GET /runs/{id}/report.pdf` (fpdf2, bundled DejaVu Sans in `exports/fonts`), `/report.xlsx` (Questions, Claims, Sources) and
`/claims.csv`, built from the latest stored report, owner-scoped; untrusted text never becomes a formula or a tag. Fit to purpose
was checked by an owner spot check on 2026-12-14 (one live run per intent, mean 3.75 of 5, `docs/EVALUATION.md` section 6) instead of
the 16-run eval; after it an intent's own sections render as bullets and the writer guidance was sharpened. An optional
"Note to the report writer" (`writer_note`, 500 chars, input gate, `<writer_note>` tag) goes with the topic to the planner, writer
and relevance call. PowerPoint (T-93) deferred.

**Measured (full eval, OpenAI generator, independent Anthropic judge):** citation accuracy 0.96 in both modes (bar is
0.85). Multi mode costs $0.151 and takes 54 s per run; single mode $0.064 and 30 s. Multi wins on verbatim quotes (100% vs 90%),
expectations met (12/12 vs 9/12) and abstaining on thin evidence. ADR-001's revisit trigger is met but the decision is unchanged.

**Not yet done or not yet proven:**
- Gemini has never been through the evaluation harness: its quality is unmeasured.
- T-45's saving (fewer revisions, lower cost) is not measured: it needs a live evaluation re-run with real keys (about $4).
- Known gap pinned by a strict xfail: the fuzzy quote fallback tolerates a dropped negation in a plain quote (T-35).
- Judge-versus-human agreement (T-36) needs a human to label rows.
- No data retention (T-20), no dependency scan in CI (T-53).
- CI, the backend Dockerfile, `render.yaml` and `docs/DEPLOYMENT_MODEL.md` exist (2026-12-08) but CI has not run on GitHub yet,
  the image has never been built (no Docker locally) and the Postgres path is first exercised by CI's `postgres` job.
- Langfuse tracing is implemented but unverified (no keys, T-41). Postgres untested (T-42); the paused-run restart test (T-74)
  has only run on SQLite.

## Next steps, in priority order (functionality first)

Done recently: T-89 to T-92 (intent and downloads, ADR-009 part C; fit checked by owner spot check), T-82 to T-86 (report check, ADR-009 part B), T-77 to T-81 (follow-up rounds, ADR-009 part A), T-69 to T-76 (plan review, ADR-008; T-74's Postgres run waits for CI), T-19 (spend ceilings), T-45 (stitched quotes; saving still unmeasured), T-16/T-17/T-18/T-44 (security), T-05 (cost model).

**0. In flight (decided 2026-12-07, ADR-006 and ADR-007): search control and input hardening, T-60 to T-68.** Read
`docs/plans/search-control-and-input-hardening.md` first (owner decisions D-1 to D-10 with reasons, verified facts, designs, probe results in section 9).
**Done:** T-60 (Tavily probe), **T-61 input gate** (`input_gate.py`: refuses injection-looking topics and plan edits with a 422 before any run, search or
model call; user text is tagged as data in every prompt) and **T-62 content policy** (`content_policy.py` + `config/content_policy.yaml`, self-checked at
every start) and **T-64** (injection-flagged web pages are dropped before any model sees them; the run page counts them) and **T-63** (per-run allowed and blocked sites plus the operator's `BLOCKED_DOMAINS`, enforced in code, empty result shown to the user,
no open-web fallback). **Next, in order:** T-68 tool
concurrency cap, T-65 then T-66 (absolute score floor `SEARCH_MIN_SCORE`, start 0.5, no minimum-pages guarantee). T-67 (reranker) only if T-65 shows waste.
**Owner action:** review the 9 categories and messages in `config/content_policy.yaml`.

1. **T-20 data retention**: a delete-run endpoint and a retention setting that purges runs, events and checkpoint state
   (checkpoints hold full fetched page text).
2. **T-35 adversarial eval cases**, then **T-43** (settle ADR-001 with repeats and harder topics). Include the pinned
   dropped-negation gap and, ideally, an evaluation run with fewer searches per sub-question (the biggest cost lever in
   `docs/COST_MODEL.md`). Re-running the eval also measures T-45 and lets you re-extract `config/cost_profile.yaml`.
3. **T-12 Resume E2E test**, **T-39 record the resolved model snapshot per call**. (T-14 done 2026-12-09 with T-75.)
4. **Deployment (Render + Neon + Vercel, owner decision 2026-12-08):** push and get CI green (T-50, T-42 via the `postgres`
   job), then the first hosted deploy per `docs/DEPLOYMENT_MODEL.md` (T-51, T-04). Then T-53 (dependency scan).
5. **Owner action, not code:** confirm the Tavily plan covers about 12,000 searches a month (43% of the bill).

The full backlog with ids, dependencies and "done when" criteria is in `docs/PROGRESS.md` section 5.

## How to work

1. Read `docs/PROGRESS.md`, run the quick state check (section 1 there), and fix or record any drift before starting.
2. Pick the top unclaimed item above. Read the code you will touch and its tests first.
3. Make small diffs. Write the test first or alongside. Keep the offline suite green and free.
4. Run the checks listed under "Commands". For UI or contract changes, run the browser suite too.
5. Update `docs/PROGRESS.md` (status, session log row, test counts) and any ADR the change affects, then commit.
6. If you spend money (eval runs, live calls), set a hard ceiling (`--max-cost`) and record the result with its cost.
7. If something is blocked on the human (labels, keys, accounts), mark it BLOCKED in the tracker and move to the next item.
