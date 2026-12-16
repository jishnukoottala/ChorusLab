#!/bin/sh
# Container start: bring the schema up to date, then serve. Alembic is idempotent, so restarts are safe.
# Render's free plan has no pre-deploy hook, which is why the migration runs here.
set -eu
cd /app/backend
if ! alembic upgrade head; then
  # The traceback above is long; this line is what to look for in the Render log.
  echo "STARTUP FAILED: could not migrate the database. Check DATABASE_URL_UNPOOLED (used first if set) and" \
       "DATABASE_URL on this service: the host, user and password must match the Neon branch's current" \
       "connection string. A 'password authentication failed' above means the password was reset in Neon." >&2
  exit 1
fi
exec uvicorn research_team.api.app:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}"
