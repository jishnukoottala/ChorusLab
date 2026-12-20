"""Health, readiness and system status endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status

from research_team.api.routes_runs import container
from research_team.api.security import Caller, require_admin, require_token
from research_team.container import Container

router = APIRouter(tags=["system"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up. No dependency checks (avoid restart storms)."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(response: Response, c: Container = Depends(container)) -> dict[str, Any]:
    """Readiness: can this instance serve runs right now?"""
    try:
        database = await c.repository.ping()
    except Exception:
        database = False
    checks = {
        "database": database,
        # Which kind, never the URL: "sqlite" on a hosted instance means DATABASE_URL is missing and data is temporary.
        "database_backend": "sqlite" if c.settings.is_sqlite else "postgres",
        "llm_providers": c.gateway.provider_names,
        "search_configured": c.search_configured,
        "api_tokens_configured": bool(c.settings.api_tokens or c.settings.proxy_tokens),
    }
    ready = database and bool(c.gateway.provider_names) and c.search_configured and checks["api_tokens_configured"]
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"ready": ready, "checks": checks}


@router.get("/api/auth/check", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_token)])
async def auth_check() -> Response:
    """Used by the frontend BFF at login to validate a token."""
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/system/me")
async def me(caller: Caller = Depends(require_token)) -> dict[str, Any]:
    """Who the caller is, as the server sees it (ADR-011). The frontend shows or hides admin-only parts from this;
    the server enforces them anyway."""
    return {"role": caller.role, "login": caller.login, "user_id": caller.user_id}


@router.get("/api/system/status", dependencies=[Depends(require_admin)])
async def system_status(request: Request, c: Container = Depends(container)) -> dict[str, Any]:
    s = c.settings
    spend = await c.service.spend_status()
    return {
        "providers": c.gateway.health(),
        "spend": {
            name: {"committed_usd": w.committed_usd, "ceiling_usd": w.ceiling_usd, "remaining_usd": w.remaining_usd}
            for name, w in (("daily", spend.daily), ("monthly", spend.monthly))
        },
        "active_runs": c.service.active_runs,
        "max_concurrent_runs": s.max_concurrent_runs,
        "default_limits": {"max_steps": s.max_steps, "max_tokens": s.max_tokens,
                           "max_cost_usd": s.max_cost_usd, "max_revisions": s.max_revisions},
        "langfuse_enabled": s.langfuse_enabled,
        "search_configured": c.search_configured,
    }
