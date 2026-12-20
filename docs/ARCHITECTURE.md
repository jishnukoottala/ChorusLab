# Architecture guide

For a developer new to the codebase. It explains how the code is organised and how a request
flows through it. For *why* things are the way they are, see `docs/decisions/` (ADRs); for what
must be true, see `docs/REQUIREMENTS.md`; for what is done, see `docs/PROGRESS.md`.

## 1. The product in one paragraph

A user submits a research topic. A **Planner** splits it into sub-questions, parallel
**Researchers** search and read the web, a **Writer** drafts a report where every claim carries a
citation and a verbatim quote, and a **Critic** checks each claim against the stored source text.
Unsupported claims go back to the Writer (bounded rounds). The result is a Markdown report with
numbered citations, plus a live trace, token counts and cost per step. A **single-agent** mode
(one model, no critic) exists as the baseline the evaluation harness compares against.

## 2. Repository map

```
backend/src/research_team/
  api/            HTTP layer only: FastAPI app, routes, auth, request/response schemas
  service.py      RunService: the use-case layer (start, approve, cancel, resume a run)
  container.py    Composition root: builds and wires every dependency (the only place that does)
  graph/          LangGraph orchestration: nodes, routing functions, state
  agents/         Planner, researcher, writer, critic, single agent, prompts/*.md, quote verification
  llm/            Provider-neutral gateway (retry, failover, circuit breaker, budget) + vendor adapters
  tools/          web search, page fetch (SSRF-safe), untrusted-content sanitising, tool instrumentation
  core/           Budget guard, run context, retry, rate limit, circuit breaker, errors (no framework deps)
  persistence/    SQLAlchemy models, the repository (the only module that issues SQL), migrations helper
  events.py       Event bus: persist each trace event, then fan out to live SSE subscribers
  observability/  Structured logging and the Langfuse tracer (no-op when unconfigured)
  evaluation/     Evaluation harness (see docs/EVALUATION.md)
backend/migrations/   Alembic migrations          backend/tests/   unit, integration, api, fakes
frontend/src/         Next.js app (UI + a same-origin proxy to the API)    frontend/e2e/   Playwright + axe
config/               decision_matrix.yaml (architecture scoring + thresholds), pricing.yaml (USD per token)
eval/golden/          The versioned golden dataset      eval/results/   Run output (git-ignored)
docs/                 Requirements, ADRs, risk register, this guide, progress tracker
```

## 3. Layering rules (enforced by `tests/unit/test_architecture.py`)

Dependencies point inward: `api → service → graph → agents → llm/tools → core`.

- Vendor SDKs (`openai`, `anthropic`) are imported **only** inside `llm/adapters/` (the Gemini adapter uses plain `httpx`).
- Agents never import adapters. They talk to the `LLMGateway`, which knows nothing about vendors.
- LangGraph is confined to `graph/`, `container.py` and `service.py`. Agents, tools, the gateway
  and core are plain Python, so the orchestration framework can be replaced (ADR-003).
- Only `persistence/repository.py` issues SQL.

## 4. Life of a request

```mermaid
sequenceDiagram
    participant B as Browser
    participant P as Next.js proxy
    participant A as FastAPI
    participant S as RunService
    participant G as LangGraph
    participant D as DB
    B->>P: POST /api/backend/runs (session cookie)
    P->>A: POST /runs (bearer token added)
    A->>S: start(topic, mode, limits)
    S->>D: insert run (pending)
    S-->>A: 202 run id
    S->>G: background task: ainvoke(state, thread_id = run id)
    loop each node
        G->>D: checkpoint state; events persisted
    end
    B->>P: GET /runs/{id}/events (SSE)
    P->>A: stream passes straight through
    A-->>B: replay stored events then live events
    G-->>S: final state
    S->>D: status, report, usage, cost
```

1. **Auth and proxy.** The browser holds only an httpOnly session cookie. The Next.js route
   `app/api/backend/[...path]/route.ts` reads the API token from it, adds the bearer header, allows
   only `runs` and `system` paths, and streams the response (that is what makes SSE work).
2. **API.** `api/routes_runs.py` validates input (`api/schemas.py`) and calls `RunService`. Routes
   contain no business logic. Errors map to HTTP status codes in `api/app.py`.
3. **Service.** `RunService.start` stores a `pending` run, then spawns an asyncio task
   (`_execute`). It builds a per-run `BudgetGuard` and `RunContext`, runs the graph (multi) or the
   single agent, then writes the final status, report, usage and cost. It also handles
   cancellation, shutdown (`interrupted`, resumable), plan review and resume. Plan review (ADR-008): a
   multi-agent run pauses after planning (`awaiting_approval`); `approve_plan` takes a `PlanDecision`
   (approve the plan in state, reject, or revise with edits and a note, which runs `replan_node` and pauses
   again, at most `PLAN_MAX_ROUNDS`). Rounds, the deadline and what changed are read from persisted events
   (`plan_revised`, `awaiting_approval`), so they survive a restart; a plan unanswered for
   `PLAN_APPROVAL_TTL_HOURS` becomes `expired`, checked lazily on read, list, approve and at startup.
   Follow-up rounds (ADR-009): `request_followup` re-invokes a finished run's graph thread with a screened
   `followup_request`; a router at `START` sends it to the gap planner (`followup_plan_node`), which pauses
   on a gap plan (`awaiting_approval` with `kind: followup`). `answer_followup` approves it (research on the
   gap questions only, the writer revises with the new evidence, the critic gets one revision) or rejects
   it; reject, cancel and expiry return the run to its previous status with its report unchanged. Each
   round raises the run's limits by its own allowance (`FOLLOWUP_MAX_COST_USD`, at most
   `FOLLOWUP_MAX_ROUNDS` approved rounds). Every report is saved in `report_versions`; `runs.report_markdown`
   and `runs.result` hold the latest, and a follow-up version lists its new claim ids.
   Report check (ADR-009 part B): node `verify` runs after the critic's last verdict on every round and
   stores `result.assessment` (`agents/assessment.py`: claim to question mapping, a status per question by a
   code rule, verdict codes and claim flags, source type, rating and date from `source_quality.py`). One
   cheap AI call (`agents/relevance.py`, `VERIFIER_ROUTE`, no page text) can only lower a status and can move
   off-target sections to an appendix; if it fails the report is published with the code check alone.
   Intent (ADR-009 part C): `runs.intent` and `runs.audience` go into the graph's input; `agents/intent.py`
   adds one guidance line to the planner, writer and relevance messages and fixes the outline's lead and tail
   sections in code. Downloads (`exports/`): PDF (fpdf2, bundled DejaVu Sans), XLSX and a claims CSV
   (openpyxl), built on request from the latest stored report and result by `routes_runs.py`, never by a model.
4. **Events.** Every step emits a `TraceEvent` through the `RunContext`. `events.py` stores it with
   a per-run sequence number and fans it out to live subscribers. The SSE route replays stored
   events after `Last-Event-ID`, then streams live ones, so a reconnecting client misses nothing.
   **Attribution (T-126, 2026-12-16):** each graph node opens a `step_scope` (`core/scope.py`, a `ContextVar`
   copied into every asyncio task) holding stage, plan question, revision and follow-up round. The gateway and the
   tool instrument stamp it on every `llm_call`, `llm_retry`, `llm_failover` and `tool_call` event and on the Langfuse
   observation, so parallel researchers' calls can be told apart. `llm_call` also records `resolved_model` (the
   snapshot that answered, T-39); `node_finished` records `duration_ms`. Single-agent runs use one `single_agent` scope.
   **Langfuse (T-125):** with `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` set (host `LANGFUSE_HOST`, default the EU
   cloud), each run is a Langfuse session (session id = run id) tagged with `user_id` (`gh:<id>`, never an email),
   `mode:` and `intent:` tags; prompts and outputs are exported in full (owner decision, roles plan Q-22).

### Authentication: what the API token is and how it flows

> **Two sign-in modes (frontend `AUTH_MODE`).** `token` (default, local and E2E) is described below.
> `github` (for the hosted app): invite-only GitHub OAuth. The Next.js server checks every verified email and the
> username against `ALLOWED_GITHUB_EMAILS`, then keeps an HMAC-signed session (`SESSION_SECRET`, 8 hours) in the same
> httpOnly cookie. It calls the backend with `BACKEND_PROXY_TOKEN` (listed in the backend's `PROXY_TOKENS`) plus
> `X-ChorusLab-User: gh:<github id>` and, for display, `X-ChorusLab-Login: <username>`. The backend trusts those headers
> only alongside a proxy token (`require_token` returns a `Caller`: owner fingerprint, user id, login). Creating a run
> upserts the person's `users` row (id, login, created and last-seen times) and files the run under `runs.user_id`.
> Every run route, the run list and `MAX_USER_DAILY_COST_USD` use one rule (`_mine` in `persistence/repository.py`): a
> signed-in person sees runs with their user id, plus their runs from before the `users` table (user_id NULL, matched
> by the fingerprint of their id); a token caller sees only token runs with its own fingerprint. Anything else is 404.
> Access never depends on the login, which can change on GitHub. Code: `frontend/src/lib/session.ts`,
> `frontend/src/app/api/auth/github/`, `backend/src/research_team/api/security.py`.
>
> **Roles (ADR-011).** `require_token` also decides `Caller.role` on every request: a plain API token is `admin`; a
> signed-in person is `admin` only when their id is in `ADMIN_USER_IDS`, otherwise `user`. Nothing the browser sends
> changes it. `require_admin` guards admin routes (403). A user's run JSON comes from `api/user_views.py`, built as
> allow-lists from the admin schemas (no mode, provider, limits, usage, USD or model route; credits instead, 1 credit =
> 1 cent), and their live trace keeps only allow-listed progress events and payload keys. A user who sends mode,
> provider, the plan-review flag or limits gets 403. `GET /api/system/me` tells the frontend which view to show; the
> frontend fails closed to the user view.
>
> **Credits (ADR-011).** A regular user's run is paid in credits (1 credit = 1 US cent of actual cost). `credit_ledger`
> is append-only in integer micro-USD; the balance is its sum. `runs.credits_settled_micro` is what has been debited for
> a run (NULL = not paid: admins, API tokens, runs from before credits). The person picks `credit_cap` (10 to 30); it
> becomes the run's `max_cost_usd`, so `BudgetGuard` keeps the run within it. Paid runs in flight reserve cap minus
> settled; `available = balance - reserved` is checked under the start lock at create, approve, resume and follow-up
> (402 `insufficient_credits`, after the 429 ceilings). `RunService._finish` settles the delta at every pause and end
> (`RunRepository.settle_run_credits`, one transaction), refunds a `failed` run and writes off an overshoot past zero.
> Welcome credits are granted once on the first `GET /api/system/me`; `scripts/people.py` loads and adjusts credits.

- **What it is.** A shared secret that *you* generate; there are no accounts or sign-up. It lives in
  the backend's `.env` as `API_TOKENS` (comma-separated, so several can be valid at once). Generate one
  with `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`. The offline demo and browser
  tests use the fixed token `e2e-token`.
- **Sign-in.** You paste the token into the login page. The Next.js server checks it against the
  backend (`GET /api/auth/check`) and, if accepted, stores it in an **httpOnly, SameSite=Strict cookie**
  (`Secure` in production) that expires after 8 hours. Page JavaScript can never read it.
- **Every request.** The browser calls only the Next.js proxy. The proxy reads the cookie and adds
  `Authorization: Bearer <token>`. The backend compares it in constant time against every configured
  token, fails closed (no tokens configured means every call is rejected), and rate-limits per token
  (120 requests per minute, 20 run creations per hour).
- **Is it temporary?** The *design* is permanent for a single user or small team (ADR-004, assumption A1).
  The *cookie* is temporary: after 8 hours you are sent back to the login page and paste the token again.
  The *token* does not expire. To revoke or rotate it, edit `API_TOKENS` and restart the backend (add the
  new one, switch clients, then remove the old one).
- **Limits to know about.** One shared token means no per-user identity, and "sign out" only clears the
  cookie. Each run records a non-reversible fingerprint of its creator's token as `owner`, and every run
  endpoint is scoped to it (another token gets 404), so replacing a token hides its old runs. Wrong tokens are throttled
  per client address (the lockout is checked before the comparison), pages carry a nonce Content-Security-Policy,
  and state-changing proxy requests must be same-origin (ADR-004). Moving to real accounts or single sign-on is
  option D in ADR-004 and would be added in the proxy.

## 12. Testing

| Layer | Where | Notes |
|---|---|---|
| Unit | `backend/tests/unit` | Budget, gateway, adapters, tools, architecture rules, evaluation maths |
| Integration | `backend/tests/integration` | Whole graph and the whole evaluation harness, with scripted fakes |
| API | `backend/tests/api` | FastAPI app against a real SQLite database and fakes |
| Browser | `frontend/e2e` | Playwright + axe (WCAG 2.2 AA) against a fake-backed backend (`tests/e2e_server.py`) |

All of these run **without any API key**. Fakes live in `tests/fakes.py` and `tests/agent_fakes.py`
(scripted `FakeProvider`, `FakeSearch`, `FakeFetcher`). Browser tests need `PLAYWRIGHT_CHANNEL=chrome`
on machines without Playwright's bundled browser.

```bash
cd backend && uv run pytest -q && uv run ruff check . && uv run mypy src
cd frontend && npm run typecheck && npm run lint && PLAYWRIGHT_CHANNEL=chrome npm run test:e2e
```

## 13. Where do I change X?

| I want to... | Go to |
|---|---|
| Change what an agent says or how strict it is | `agents/prompts/*.md` (versioned by content hash in traces) |
| Add or change a graph step or routing rule | `graph/builder.py` (routing functions are pure and unit-testable) |
| Add a model provider | a new adapter in `llm/adapters/`, register it in `llm/factory.py`, add prices to `config/pricing.yaml` |
| Change limits or defaults | `config.py` and `.env.example` |
| Add an API endpoint | `api/routes_runs.py` + `api/schemas.py`, logic in `service.py` |
| Add a database column | `persistence/models.py` + a new Alembic migration |
| Add an evaluation topic or metric | `eval/golden/topics.yaml` (bump `version`) or `evaluation/metrics.py` |
| Check an architectural choice | `docs/decisions/` and `config/decision_matrix.yaml` |
