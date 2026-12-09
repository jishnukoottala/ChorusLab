# Multi-Agent Research Team

Give it a topic and it returns a **cited research report where every claim is checked against its source**.
A planner splits the topic into sub-questions, parallel researchers search and read the web, a writer drafts
a report in which each claim carries a verbatim quote, and a critic verifies every claim before anything is
published. You can watch each step live, with tokens and cost, and cap what a run may spend.

> **Project status (read this first).** The backend, the web UI and the offline test suites are complete and
> passing. **Live verification is minimal**: OpenAI and Tavily were checked with real keys and one topic was run
> end to end in both modes (about $0.20), but there is no full evaluation yet, so quality, latency and cost
> numbers are indicative only (one run). Most things below marked "verified" were verified with scripted fakes.
> A full evaluation run, CI and deployment artefacts are the next work.
> The authoritative status is [`docs/PROGRESS.md`](docs/PROGRESS.md).

## The problem

An LLM that writes a research report will happily produce fluent sentences with invented quotes and
plausible-looking citations. The hard part is not calling a model; it is making an agent system that is
**reliable** (claims checked), **bounded** (no runaway loops or spend) and **visible** (every step traceable).

## Key features

- **Verified claims.** Every claim has citations and a verbatim quote. A free, deterministic check confirms the quote really appears in the cited source before a model is asked to judge it ([ADR-005](docs/decisions/ADR-005-claim-verification.md)).
- **Parallel research** with a bounded revision loop. The critic can send claims back to the writer or request more research, at most `MAX_REVISIONS` times. Routing is plain code over validated verdicts, so web text cannot steer it.
- **Hard budgets.** Cost, tokens and steps are reserved before each model call. A run stops with its partial report when a limit is reached. Daily and monthly spend ceilings across all runs refuse new runs that could exceed them.
- **Provider failover.** OpenAI first, then Anthropic, then Gemini, or pin a run to one provider from the UI, with retries, timeouts, rate limits and a circuit breaker ([ADR-002](docs/decisions/ADR-002-llm-provider-strategy.md)).
- **Human in the loop.** Every multi-agent run pauses after planning: edit, add or drop sub-questions, their searches and the outline, or write a note, and send it back to the planner (up to 3 rounds), with a cost estimate against the run's limit. Nothing is researched until you approve; an unanswered plan expires after 24 hours (ADR-008).
- **Live trace** over server-sent events, with per-step agent, tokens and cost; runs are persisted and interrupted runs can be resumed.
- **Single-agent baseline mode**, kept so an evaluation can show what the extra machinery buys.
- **Untrusted-content handling:** SSRF-safe fetching, prompt-injection heuristics, and the token never reaches browser scripts.
- **Accessible UI** built to WCAG 2.2 AA, with automated axe scans in the browser tests.

## Technology

| Layer | Choice |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy 2 (async), Alembic |
| Orchestration | LangGraph ([ADR-003](docs/decisions/ADR-003-orchestration-framework.md)) |
| Models | OpenAI, Anthropic and Gemini behind our own gateway |
| Search and fetch | Tavily, httpx, trafilatura |
| Storage | SQLite locally, PostgreSQL intended for production (not yet verified) |
| Observability | Persisted run events plus optional Langfuse |
| Frontend | Next.js 16, React 19, Tailwind 4, react-markdown |
| Tests | pytest, Playwright, axe-core |

## Architecture

```mermaid
flowchart LR
    Browser -->|session cookie| Proxy["Next.js server<br/>(proxy + UI)"]
    Proxy -->|Bearer token| API["FastAPI"]
    API --> Service["Run service"]
    Service --> Graph["LangGraph"]
    Graph --> Gateway["LLM gateway"]
    Gateway --> OpenAI
    Gateway --> Anthropic
    Graph --> Tools["Search + safe fetch"]
    Tools --> Tavily
    Service --> DB[("SQLite / Postgres<br/>runs, events, checkpoints")]
    Service -.optional.-> Langfuse
```

The research graph:

```mermaid
flowchart TD
    Plan --> Approve{"Plan review<br/>(always, multi-agent)"}
    Approve -->|edits or a note, up to 3 rounds| Replan
    Replan --> Approve
    Approve -->|rejected| End
    Approve -->|approved| R1["Researcher per sub-question<br/>(parallel)"]
    R1 --> Write
    Write --> Critique
    Critique -->|all supported, or revisions spent| Finalize
    Critique -->|unsupported| Write
    Critique -->|insufficient evidence| R1
    Finalize --> End
```

Why this shape, and what else was considered: [`docs/decisions/`](docs/decisions/README.md). The browser never holds the API
token: the Next.js server keeps it in an httpOnly cookie and proxies requests ([ADR-004](docs/decisions/ADR-004-browser-authentication.md)).

## Prerequisites

- Python 3.12 or newer and [uv](https://docs.astral.sh/uv/)
- Node.js 20 or newer (developed on 24) and npm
- git
- For the browser tests: Chrome, or a Playwright-installed Chromium
- For live runs: an OpenAI, Anthropic or Gemini key and a Tavily key. Not needed to try the app (see below).

## Install

```bash
git clone <this repo> && cd ChorusLab

cd backend && uv sync && cd ..       # add --extra postgres for the Postgres drivers
cd frontend && npm ci && cd ..
```

> If Playwright cannot download its browsers on your network, use installed Chrome with `PLAYWRIGHT_CHANNEL=chrome`.

## Try it with no API keys

A scripted fake model, search and fetcher stand in for the real services. This is the same stack the browser tests use.

```bash
cd backend && uv run python -m tests.e2e_server --port 8765        # terminal 1
cd frontend && BACKEND_URL=http://127.0.0.1:8765 npm run dev       # terminal 2
```

Open http://localhost:3000 and sign in with the token `e2e-token`. Runs take a few seconds and the report text is canned.

## Configuration

```bash
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"      # put the result in API_TOKENS
```

Every setting maps to `backend/src/research_team/config.py`. Blank values mean "not configured". The important ones:

| Variable | Default | Purpose |
|---|---|---|
| `API_TOKENS` | none (required) | Comma-separated bearer tokens. With none set, every API call is rejected |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_GEMINI_API_KEY` | unset | Providers; a provider with no key is skipped. At least one is needed for real runs |
| `LLM_PROVIDER_ORDER` | `openai,anthropic,gemini` | Failover order. A run can instead be pinned to one provider (dropdown in the UI, `llm_provider` in the API) |
| `TAVILY_API_KEY` | unset | Web search |
| `BLOCKED_DOMAINS` | empty | Comma-separated bare domains (like `example.com`) no run may use; it wins over a person's own lists. A bad entry stops startup |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | unset | Optional tracing export. See the privacy note below |
| `DATABASE_URL` | SQLite file in `backend/data/` | Use a `postgresql+asyncpg://` URL for Postgres |
| `MAX_COST_USD`, `MAX_TOKENS`, `MAX_STEPS`, `MAX_REVISIONS` | `0.50`, `300000`, `40`, `2` | Per-run limits. Clients may only lower them |
| `MAX_DAILY_COST_USD`, `MAX_MONTHLY_COST_USD` | `25`, `300` | Aggregate ceilings over rolling 24 hours and 30 days, across all runs. A new run is refused (HTTP 429) if its cost cap could push either total over |
| `MAX_SUB_QUESTIONS`, `MAX_CONCURRENT_RUNS` | `5`, `3` | Plan size and parallel runs |
| `RATE_LIMIT_REQUESTS_PER_MINUTE`, `RATE_LIMIT_RUNS_PER_HOUR` | `120`, `20` | Per-token API limits |
| `AUTH_FAILURES_PER_MINUTE` | `10` | Wrong tokens allowed per client address per minute; after that the address gets 429, even with a valid token |
| `CONTENT_POLICY_FILE` | `config/content_policy.yaml` | The content policy the input gate applies; an invalid file stops the server at startup |
| `INPUT_REJECTIONS_PER_HOUR` | `10` | Topics or plan edits the input gate may refuse per token per hour; after that the token gets 429 until the allowance refills |
| `TRUST_FORWARDED_FOR` | `false` | Identify clients by the right-most `X-Forwarded-For` entry. Enable only behind a proxy that appends the client address |
| `CORS_ORIGINS` | empty | The browser never calls the API directly, so CORS is off. List origins only for another browser client |
| `BACKEND_URL` (frontend) | `http://127.0.0.1:8000` | Where the Next.js server finds the API |

Model prices live in `config/pricing.yaml` and are maintained by hand; check them against the vendors' pricing pages.

> **Privacy.** Use public topics only. Topics and fetched page text are sent to the model vendors and the search provider,
> and, if Langfuse keys are set, the full prompts are sent to Langfuse as well. Runs and fetched text are stored locally with
> no automatic deletion yet. See [`docs/RISK_REGISTER.md`](docs/RISK_REGISTER.md) (R-10, R-11).

## Run it for real

```bash
# 1. backend (apply migrations BEFORE the first start, or startup fails with "no such table")
cd backend
uv run alembic upgrade head
uv run uvicorn research_team.api.app:create_app --factory --port 8000

# 2. frontend, in another terminal
cd frontend && npm run dev
```

Open http://localhost:3000 and sign in with a value from `API_TOKENS`. `GET /readyz` returns 503 until at least one model provider is configured.

## Tests

```bash
cd backend  && uv run pytest -q                                  # 197 tests, offline, no cost
cd backend  && uv run ruff check . && uv run mypy src            # lint and strict types
cd frontend && npm run typecheck && npm run lint
cd frontend && PLAYWRIGHT_CHANNEL=chrome npm run test:e2e        # 40 browser tests incl. WCAG 2.2 AA scans
```

The browser tests start the fake-backed stack themselves. Architecture rules (vendor SDKs only in adapters, LangGraph only
in the graph module, ADR tables match the decision matrix) are enforced by tests, so they cannot erode quietly.

## Local debugging

Editor configuration is committed in `.vscode/`, and works in VS Code and Cursor: `launch.json` (debug configurations), `tasks.json` (checks),
`extensions.json` (recommended extensions) and `settings.json` (interpreter, pytest and ESLint paths). Open the repository root as the workspace
and accept the recommended extensions. One-time setup: `cd backend && uv sync` (creates `backend/.venv`, which the editor uses) and `cd frontend && npm install`.

### Step through one run: no keys, no network, no real money

```bash
cd backend && uv run python -m tests.offline_run "How do vector databases work?"
cd backend && uv run python -m tests.offline_run "Is a hot dog a sandwich?" --mode single      # the single-agent baseline
```

This runs one research job in-process in about ten seconds, then prints the event trace and the report. Scripted fakes stand in for the model, search and page
fetcher; everything else is the real code (the service, the LangGraph graph, the gateway, budget, claim verification and the database), so a breakpoint anywhere
under `backend/src/research_team` is hit. The cost it prints is simulated from the fake token counts and the prices in `config/pricing.yaml`.

To debug it: open `backend/src/research_team/service.py`, click the gutter next to the first line of `RunService._execute`, choose **Backend: one offline run (step through the graph)**
in the Run and Debug panel and press F5. It asks for a topic and a mode. Other useful first breakpoints: `route_after_critic` in `graph/builder.py` (why did it revise?),
`LLMGateway._invoke` in `llm/gateway.py` (one physical model call) and `ground_claim` in `agents/verification.py` (why was a claim rejected?).

### Debug configurations

| Configuration (Run and Debug panel) | What it does | Needs keys |
|---|---|---|
| Backend: one offline run (step through the graph) | The runner above, under the debugger | no |
| Backend: API offline (fake model, no keys, no cost) | The fake-backed API on port 8001. Sign in to the UI with the token `e2e-token` | no |
| Backend: API (real providers) | The real API on port 8001. Applies migrations first (pre-launch task) and reads `.env` as usual | yes, spends real money |
| Backend: pytest (current file) | Runs the open test file under the debugger, stopping at the first failure and showing prints | no |
| Python: current script (backend environment) | Runs any open file with the backend interpreter | depends |
| Frontend: server side (Next.js) | `next dev` with the Node inspector, for the proxy, route handlers and server components | no |
| Frontend: browser side (Chrome, attach to a running UI) | Chrome debugger on http://localhost:3000, for client components | no |
| Frontend: full stack (Next.js server + Chrome) | Both of the above in one go | no |
| Browser tests: Playwright with the Inspector | Steps through the browser tests, using your installed Chrome | no |

Two compound launches start the API and the UI together: **Full stack: offline, no keys, no cost (API + UI)** and **Full stack: real providers (API + UI)**.
Then open http://localhost:3000. The API uses port 8001 and the UI 3000; the API is not on 8000 because a stale process often holds it. To move the API, change the port in the three
"Backend" configurations *and* the `BACKEND_URL` in the "Frontend" ones (`launch.json` says so at the top).

Terminal, Run Task: **Backend: migrate database**, **Backend: checks (ruff, mypy, pytest)**, **Frontend: checks (typecheck, lint)** and **Browser tests (Playwright, installed Chrome)**.

### Tracing and troubleshooting

- Every run's event trace is stored locally and shown live on the run page. Langfuse export is optional: see [`docs/prep/langfuse-setup.md`](docs/prep/langfuse-setup.md) and `scripts/check_langfuse.py`.
- The UI shows no spend panel or a wrong data set? Check that the Next.js server was started with the right `BACKEND_URL`; it is read at start-up, so restart it after changing it.
- A port is in use? `lsof -nP -iTCP:8001 -sTCP:LISTEN` shows the owner. The browser tests start their own API and UI on separate ports, so they do not need yours.
- Sign-in rejected? The offline API accepts only `e2e-token`; the real API accepts a value from `API_TOKENS`.
- `uv run uvicorn ...` fails at once with a traceback through `/Library/Frameworks/Python.framework/.../bin/uvicorn` (or any path outside `backend/.venv`)?
  You ran it outside `backend/`, so `uv` did not find the project and used a global `uvicorn` that lacks our dependencies. Run it from `backend/`
  (`cd backend`), or from anywhere with `uv run --directory backend uvicorn research_team.api.app:create_app --factory --port 8000`.
- The first start takes about 5 seconds before `/readyz` answers. That is normal.

## API

All `/api/*` routes need `Authorization: Bearer <token>`. The browser does not call them directly; it goes through the Next.js proxy.
Interactive documentation is served by FastAPI at `/docs` (unauthenticated, which is fine locally).

| Method and path | Purpose |
|---|---|
| `POST /api/runs` | Start a run (`topic`, `mode` of `multi` or `single`, `require_plan_approval` (default `true`; the evaluation harness sends `false`), optional lower `limits`) |
| `GET /api/runs`, `GET /api/runs/{id}` | List runs; one run with its report and verification result |
| `GET /api/runs/{id}/events` | Live trace as server-sent events; replays missed events using `Last-Event-ID` |
| `POST /api/runs/{id}/approve` | Answer a paused plan: `{"action": "approve"}` (runs the plan as shown), `{"action": "reject"}`, or `{"action": "revise", "edits"?: plan, "feedback"?: note}` (back to the planner) |
| `POST /api/runs/{id}/cancel`, `POST /api/runs/{id}/resume` | Cancel; resume an interrupted or failed run |
| `GET /api/runs/{id}/report.md` | Download the report as Markdown |
| `GET /api/system/status`, `GET /api/auth/check` | Provider and circuit state; token check |
| `GET /healthz`, `GET /readyz` | Liveness and readiness (no auth) |

## Repository layout

```
backend/    FastAPI app, agents, LLM gateway, tools, persistence, migrations, tests
frontend/   Next.js UI, session proxy, browser tests (frontend/e2e)
config/     decision_matrix.yaml (scored architecture choices), pricing.yaml
scripts/    decision_matrix.py (generates the tables in the ADRs)
docs/       REQUIREMENTS, PROGRESS (status tracker), RISK_REGISTER, decisions/ (ADRs), reference/
eval/       golden dataset (eval/golden) and git-ignored results; code in backend/src/research_team/evaluation
```

## Build and deployment

Hosted on free plans: frontend on Vercel, backend API on Render (Docker, `render.yaml`), data in Neon Postgres. CI runs
backend, Postgres, frontend and browser jobs on every push and pull request (`.github/workflows/ci.yml`). Setup, secrets,
the deploy flow and the rollback procedure are in [`docs/DEPLOYMENT_MODEL.md`](docs/DEPLOYMENT_MODEL.md).

## Documentation

| Document | What it covers |
|---|---|
| [`docs/PROGRESS.md`](docs/PROGRESS.md) | What is done, what is not, and the backlog. Start here when resuming work |
| [`docs/DEPLOYMENT_MODEL.md`](docs/DEPLOYMENT_MODEL.md) | Environments, CI stages, deploying to Render + Neon + Vercel, secrets and rollback |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | How the code is organised and how a request flows through it. Start here to understand the code |
| [`docs/EVALUATION.md`](docs/EVALUATION.md) | Metrics, thresholds, how to run the evaluation, how to read a scorecard, known limits |
| [`docs/COST_MODEL.md`](docs/COST_MODEL.md) | What a run costs, the monthly projection against the $300 ceiling, and what each lever would save (tables generated by `scripts/cost_model.py`) |
| [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) | Functional and non-functional requirements with IDs |
| [`docs/decisions/`](docs/decisions/README.md) | Architecture decision records, with scored matrices |
| [`docs/RISK_REGISTER.md`](docs/RISK_REGISTER.md) | 25 risks across 6 categories, with mitigations and residual risk |
| [`docs/prep/architecture-qa.md`](docs/prep/architecture-qa.md) | Spoken-style answers to six design questions (agents, failover, search, hallucination, evaluation, scale), each tagged measured, from code, calculated, or designed-not-built |

## Roadmap

Next, in order: a full evaluation run and human labels to validate the judge (the harness is built), adversarial
test cases, the cost model, CI and containers, and the deployment model with rollback. Several security hardening
items (spend ceiling, auth throttling, Content-Security-Policy, data retention) come from the risk register. The full list
with dependencies is in [`docs/PROGRESS.md`](docs/PROGRESS.md).
