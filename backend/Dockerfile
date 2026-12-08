# Backend API image (Render, or any container host). Build from the REPOSITORY ROOT so config/ is included:
#   docker build -f backend/Dockerfile -t choruslab-api .
# The layout mirrors the repo (/app/backend, /app/config) because config.py finds config/ relative to the source.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/backend/.venv \
    PATH=/app/backend/.venv/bin:$PATH

WORKDIR /app/backend

# Dependencies first (cached until the lockfile changes). Postgres drivers come from the `postgres` extra.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --extra postgres --no-install-project

COPY config/ /app/config/
COPY backend/ /app/backend/
RUN uv sync --frozen --no-dev --extra postgres \
    && useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin app \
    && chmod 0755 /app/backend/docker-entrypoint.sh

USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/healthz', timeout=4)"
CMD ["/app/backend/docker-entrypoint.sh"]
