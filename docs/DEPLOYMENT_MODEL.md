# Deployment model

How ChorusLab is built, tested, deployed and rolled back. This is a personal proof of concept with a handful of invited
testers, so every hosted piece uses a free plan. Status words follow the tracker: what is verified is said to be, and
what is not yet run is marked as such.

## 1. Environments

| Environment | Frontend | Backend API | Database | Who signs in |
|---|---|---|---|---|
| Local | `next dev` on 3001 (or 3000) | `uvicorn` on 8001 (or 8000) | SQLite in `backend/data/`, or Neon when `.env` holds a URL (`DATABASE_URL_UNPOOLED` wins over `DATABASE_URL`) | API token (`AUTH_MODE=token`) |
| Offline demo / E2E | `next start` on 3100 | `tests.e2e_server` on 8765, scripted fakes | throwaway SQLite | token `e2e-token` |
| Hosted | Vercel (Hobby, free) | Render web service (free, Docker) | Neon Postgres (free) | invited GitHub accounts (`AUTH_MODE=github`) |

There is no separate staging environment. Pull requests get Vercel preview deployments of the frontend; they talk to the
same Render API, so a preview should not be used for destructive testing.

### What runs where (hosted)

- **Vercel** serves the Next.js app. Its server routes hold the session cookie and the backend proxy token and call
  the API server to server; the browser never talks to Render directly (ADR-004).
- **Render** builds `backend/Dockerfile` from the repository root (`render.yaml`). On start the container runs
  `alembic upgrade head` and then `uvicorn`. Health check: `GET /healthz` (no dependencies, so a slow database does not
  restart the service). `GET /readyz` reports database, providers, search and tokens for humans and monitors.
- **Neon** holds all state: `users`, `runs`, `run_events` and LangGraph's checkpoint tables (created on first start by
  `AsyncPostgresSaver.setup()`). Checkpoints hold full fetched page text and are the largest part.

### Free-plan limits to know

- Render free web services sleep after 15 idle minutes. The first request after that waits for a cold start (often
  30 to 60 seconds). A run in progress keeps the service awake.
- Render's free plan has no pre-deploy hook and no persistent disk; that is why the migration runs at container start
  and why the database is external.
- Neon free suspends compute when idle; the first query wakes it (a second or so). `pool_pre_ping` covers dropped
  connections.
- Vercel Hobby cuts a function off at 300 s. The live trace (SSE) reconnects with `Last-Event-ID`, so long runs keep
  streaming.

## 2. First-time setup (hosted)

1. **Neon.** Create a project in the region nearest the Render region (`render.yaml` uses `oregon`; pair it with
   Neon's `us-west-2`). Copy the **direct** connection string, not the `-pooler` one: asyncpg's prepared statements do
   not work through PgBouncer in transaction mode. Paste it exactly as Neon prints it
   (`postgresql://...?sslmode=require&channel_binding=require`); the backend converts it for both drivers
   (`sqlalchemy_database_url` and `psycopg_dsn` in `config.py`).
2. **Render.** New > Blueprint, pick this repository. Render reads `render.yaml` and asks for every `sync: false`
   value: `DATABASE_URL` (step 1), `PROXY_TOKENS` (generate with
   `python3 -c "import secrets; print(secrets.token_urlsafe(32))"`), `ADMIN_USER_IDS` (`gh:` plus your numeric GitHub
   account id; without it you sign in as a regular user, ADR-011), the LLM keys you have, `TAVILY_API_KEY`, and
   optionally the Langfuse keys. Leave `API_TOKENS` unset: in production only the sign-in server calls the API.
   Wait for the first deploy and check `https://<service>.onrender.com/healthz`.
3. **GitHub OAuth app.** Callback URL `https://<your-vercel-domain>/api/auth/github/callback`.
4. **Vercel.** Import the repository with root directory `frontend`. Environment variables: `BACKEND_URL` (the Render
   URL), `AUTH_MODE=github`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `SESSION_SECRET` (32+ random characters),
   `BACKEND_PROXY_TOKEN` (the same value as Render's `PROXY_TOKENS`), `ALLOWED_GITHUB_EMAILS`.
5. Sign in, start a cheap run, and check `/readyz` shows `"ready": true`.

## 3. Secrets

Secrets live only in the Render and Vercel dashboards (and in your own git-ignored `.env` for local work). Nothing in the
repository holds one: `render.yaml` marks them `sync: false`, `.dockerignore` keeps every `.env` out of the image, and
CI needs none because all tests use scripted fakes.

Rotation: add the new proxy token to Render's `PROXY_TOKENS` (comma-separated, both valid at once), switch Vercel's
`BACKEND_PROXY_TOKEN`, redeploy Vercel, then remove the old value from Render. Rotating a proxy token does not hide
anyone's runs: runs belong to the GitHub account id, not to the token.

## 4. CI stages (`.github/workflows/ci.yml`)

Runs on every push to `main` and on every pull request. No job needs a secret or spends money.

| Job | What it checks |
|---|---|
| `backend` | `uv sync --frozen`, ruff, mypy (strict), the full pytest suite on SQLite |
| `postgres` | A `postgres:16` service: `alembic upgrade head`, `downgrade base`, `upgrade head` again, then `tests/api` against Postgres (`TEST_DATABASE_URL`), including the models-versus-migrations drift check |
| `frontend` | `npm ci`, typecheck, lint, production build |
| `e2e` | After backend and frontend pass: Playwright with Chromium and the axe WCAG scan against the scripted stack; the HTML report is uploaded on failure |

Status: written on 2026-12-08 and not yet run on GitHub. The `postgres` job is the first time the Postgres path
(T-42) runs anywhere; treat its first result as the real test.

## 5. Deploy flow

1. Work on a branch, open a pull request. CI runs; Vercel posts a preview URL for the frontend.
2. Merge to `main` when CI is green.
3. Render auto-deploys `main` (`autoDeploy: true`): it builds the image, starts it (which applies any new migration),
   waits for `/healthz`, then switches traffic. If the new container never becomes healthy, the old one keeps serving.
4. Vercel deploys `main` to production at the same time.

Migrations must stay backward compatible for one release (add columns as nullable, never rename in place), because for
a short moment the old API serves on the new schema, and because a rollback (below) runs old code on the new schema
until you also downgrade.

## 6. Rollback

Decide first whether the schema changed in the bad release (`git diff <good>..<bad> -- backend/migrations/versions`).

**Code only (no new migration):**

1. Render: service > Events (or Deploys) > the last good deploy > **Rollback**. This redeploys that exact image.
2. Vercel: Deployments > the last good production deployment > **Instant Rollback**.
3. Fix forward on a branch. Note: while a Render rollback is active, auto-deploy may be paused; re-enable it after the
   fix lands.

**Code and a migration:**

1. Downgrade the schema while the bad code is still deployed (its image contains the migration file the downgrade
   needs): open the Render service's **Shell** tab and run `cd /app/backend && alembic downgrade -1` (once per
   migration to undo; `alembic current` shows where you are). The free plan may not offer the shell; then run the
   same command from your machine against Neon:
   `cd backend && DATABASE_URL='<neon direct url>' uv run --extra postgres alembic downgrade -1`.
2. Then roll back Render and Vercel as above.
3. Downgrades that drop a column drop its data (for example `d7e3a91b5c42` drops `runs.user_id` and `users`). For
   anything you cannot lose, take a Neon branch first: Neon > Branches > create from the current state. It is
   instant and free, and you can restore from it.

**Database restore:** Neon keeps history for its free retention window; restore a branch to a point in time from the
Neon console if data, not code, went wrong.

## 7. Not done yet

- No dependency or security scan in CI (T-53), no coverage gate (T-52).
- The Postgres checkpointer (`AsyncPostgresSaver`) is not exercised by CI: the API tests use an in-memory checkpointer.
  The first hosted run that pauses for plan approval and resumes is its first real test.
- No frontend Dockerfile or compose file: Vercel builds the frontend itself, and there is no Docker on the
  development machine. The backend image was not built locally either (no Docker); its layout was checked by installing
  and booting the same file tree with `uv sync --frozen --no-dev --extra postgres`.
- No data retention or delete endpoint (T-20).
