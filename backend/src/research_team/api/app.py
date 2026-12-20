"""FastAPI application factory.  Run: uvicorn research_team.api.app:create_app --factory"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from research_team import __version__
from research_team.api import routes_runs, routes_system
from research_team.config import Settings, get_settings
from research_team.container import ContainerOverrides, open_container
from research_team.core.rate_limit import KeyedRateLimiter, TokenBucket
from research_team.credits import InsufficientCreditsError
from research_team.input_gate import InputRejected
from research_team.observability.logging import configure_logging, request_id_var
from research_team.service import CapacityError, RunConflictError, RunNotFoundError, SpendCeilingError

logger = logging.getLogger("research_team.access")


def create_app(settings: Settings | None = None, overrides: ContainerOverrides | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    if not settings.api_tokens and not settings.proxy_tokens:
        logging.getLogger(__name__).error(
            "API_TOKENS and PROXY_TOKENS are empty: every /api request will be rejected (fail closed)")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_container(settings, overrides) as container:
            app.state.container = container
            yield

    # The interactive docs and the schema are served without authentication, so they are not exposed in
    # production (T-16).
    production = settings.app_env == "production"
    app = FastAPI(
        title="Multi-Agent Research Team API", version=__version__, lifespan=lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    app.state.settings = settings
    app.state.auth_failure_limiter = KeyedRateLimiter(
        lambda: TokenBucket.per_minute(settings.auth_failures_per_minute))
    app.state.request_limiter = KeyedRateLimiter(
        lambda: TokenBucket.per_minute(settings.rate_limit_requests_per_minute))
    app.state.run_limiter = KeyedRateLimiter(lambda: TokenBucket.per_hour(settings.rate_limit_runs_per_hour))
    app.state.rejection_limiter = KeyedRateLimiter(
        lambda: TokenBucket.per_hour(settings.input_rejections_per_hour))

    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                       allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type", "Last-Event-ID"])

    @app.middleware("http")
    async def request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = request_id
        if request.url.path not in ("/healthz", "/readyz"):
            logger.info("request", extra={"method": request.method, "path": request.url.path,
                                          "status": response.status_code, "request_id": request_id,
                                          "latency_ms": round((time.perf_counter() - started) * 1000)})
        return response

    def error(code: int, kind: str, message: str) -> JSONResponse:
        return JSONResponse(status_code=code, content={"detail": message, "code": kind})

    @app.exception_handler(RunNotFoundError)
    async def _not_found(_: Request, exc: RunNotFoundError) -> JSONResponse:
        return error(status.HTTP_404_NOT_FOUND, "run_not_found", f"run {exc} not found")

    @app.exception_handler(RunConflictError)
    async def _conflict(_: Request, exc: RunConflictError) -> JSONResponse:
        return error(status.HTTP_409_CONFLICT, "invalid_state", str(exc))

    @app.exception_handler(CapacityError)
    async def _capacity(_: Request, exc: CapacityError) -> JSONResponse:
        response = error(status.HTTP_429_TOO_MANY_REQUESTS, "capacity", str(exc))
        response.headers["Retry-After"] = "30"
        return response

    @app.exception_handler(InsufficientCreditsError)
    async def _credits(_: Request, exc: InsufficientCreditsError) -> JSONResponse:
        return error(status.HTTP_402_PAYMENT_REQUIRED, "insufficient_credits", str(exc))

    @app.exception_handler(SpendCeilingError)
    async def _spend(request: Request, exc: SpendCeilingError) -> JSONResponse:
        # 429, not 503: the server is healthy, the caller's budget window is exhausted. A regular user is not told
        # USD amounts or setting names (ADR-011).
        caller = getattr(request.state, "caller", None)
        message = str(exc) if caller is None or caller.is_admin else exc.user_message
        return error(status.HTTP_429_TOO_MANY_REQUESTS, "spend_ceiling", message)

    @app.exception_handler(InputRejected)
    async def _rejected(_: Request, exc: InputRejected) -> JSONResponse:
        """422 with a generic message and the offending field; never the rule that matched."""
        # The message is generic by design (it never names the rule); `field` says where, so a form can point at it.
        return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                            content={"detail": exc.message, "code": "input_rejected", "field": exc.field})

    app.include_router(routes_system.router)
    app.include_router(routes_runs.router)
    return app
