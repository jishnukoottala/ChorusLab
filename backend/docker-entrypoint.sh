#!/bin/sh
# Container start: bring the schema up to date, then serve. Alembic is idempotent, so restarts are safe.
# Render's free plan has no pre-deploy hook, which is why the migration runs here.
set -eu
cd /app/backend
alembic upgrade head
exec uvicorn research_team.api.app:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}"
