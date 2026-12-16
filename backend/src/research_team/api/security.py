"""Bearer-token auth + per-token rate limiting (NFR-07, NFR-08)."""

from __future__ import annotations

import hashlib
import hmac
import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from research_team.core.rate_limit import KeyedRateLimiter
from research_team.input_gate import InputRejected

_bearer = HTTPBearer(auto_error=False)
logger = logging.getLogger("research_team.security")

USER_HEADER = "x-choruslab-user"
LOGIN_HEADER = "x-choruslab-login"
# What the Next.js server sends for a GitHub sign-in: the numeric GitHub account id (stable across renames).
_USER_ID = re.compile(r"^gh:[0-9]{1,20}$")
_LOGIN = re.compile(r"^[A-Za-z0-9-]{1,39}$")  # GitHub's username alphabet and length


Role = Literal["admin", "user"]


@dataclass(frozen=True)
class Caller:
    """Who is calling. `owner` (a fingerprint) keys rate limits and token-mode ownership; a signed-in person also has
    `user_id`, which is what their runs are filed under. `login` is display-only and never used to decide access.

    `role` (ADR-011) is decided here, on the server, for every request: a plain API token is the owner's own key and
    is `admin`; a signed-in person is `admin` only if their GitHub id is in `ADMIN_USER_IDS`, otherwise `user`.
    Nothing the browser sends can change it."""

    owner: str
    user_id: str | None = None
    login: str | None = None
    role: Role = "admin"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def token_fingerprint(token: str) -> str:
    """Non-reversible id for logs/ownership: the raw token is never stored."""
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def _rate_limited(wait_seconds: float, what: str, message: str | None = None) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail=message or f"{what} rate limit exceeded; retry in {math.ceil(wait_seconds)}s",
        headers={"Retry-After": str(math.ceil(wait_seconds))},
    )


def client_address(request: Request) -> str:
    """Who is calling. Behind our own proxy the socket peer is the proxy, so (only if configured to trust it)
    use the right-most X-Forwarded-For entry: the one the nearest trusted proxy appended, not a client forgery."""
    if request.app.state.settings.trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded.strip():
            return forwarded.rsplit(",", 1)[-1].strip()
    return request.client.host if request.client else "unknown"


async def require_token(
    request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)
) -> Caller:
    """Validate the bearer token (constant-time, fail closed) and apply the request rate limit.

    Wrong tokens are throttled per client address (T-17). The lockout is checked BEFORE the token is compared:
    otherwise a locked-out attacker could still tell a right guess (200) from a wrong one (429).
    """
    address = client_address(request)
    failures: KeyedRateLimiter = request.app.state.auth_failure_limiter
    if (wait := failures.peek(address)) > 0:
        raise _rate_limited(wait, "failed-authentication")
    settings = request.app.state.settings
    presented = credentials.credentials.encode() if credentials else b""
    # Compare against every token (no early exit) so timing doesn't reveal which one matched.
    direct = [hmac.compare_digest(presented, t.get_secret_value().encode()) for t in settings.api_tokens]
    proxied = [hmac.compare_digest(presented, t.get_secret_value().encode()) for t in settings.proxy_tokens]
    if not presented or not (any(direct) or any(proxied)):
        if presented:  # a missing header is not a guess; only wrong tokens spend the allowance
            failures.try_acquire(address)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid or missing API token",
                            headers={"WWW-Authenticate": "Bearer"})
    if any(proxied):
        # Only the sign-in server holds a proxy token, so it alone may say who the person is. Runs are owned by
        # that person; a fingerprint keeps the owner column at 16 characters and the raw id out of the database.
        user = request.headers.get(USER_HEADER, "")
        if not _USER_ID.fullmatch(user):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="signed-in user missing")
        login = request.headers.get(LOGIN_HEADER, "")  # optional and cosmetic: a malformed one is just dropped
        role: Role = "admin" if user in settings.admin_user_ids else "user"
        caller = Caller(token_fingerprint(f"user:{user}"), user, login if _LOGIN.fullmatch(login) else None, role)
    else:  # an ordinary token: any user or login header is ignored, only the sign-in server may name a person
        caller = Caller(token_fingerprint(presented.decode()))
    request.state.caller = caller  # error handlers word some messages by role (ADR-011)
    limiter: KeyedRateLimiter = request.app.state.request_limiter
    if (wait := limiter.try_acquire(caller.owner)) > 0:
        raise _rate_limited(wait, "request")
    return caller


async def require_admin(caller: Caller = Depends(require_token)) -> Caller:
    """Admin-only routes (ADR-011). A regular user gets 403: the route exists, but not for them."""
    if not caller.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="This is only available to the admin.")
    return caller


async def limit_run_creation(request: Request, caller: Caller = Depends(require_token)) -> Caller:
    """Stricter budget for the expensive endpoint (it spends LLM + search money)."""
    limiter: KeyedRateLimiter = request.app.state.run_limiter
    if (wait := limiter.try_acquire(caller.owner)) > 0:
        raise _rate_limited(wait, "run creation")
    return caller


def screened[T](request: Request, owner: str, screen: Callable[[], T]) -> T:
    """Run an input-gate check for `owner`. A refusal is logged (rule, field, digest and length; never the text) and
    spends one of the token's rejection allowance; with none left the token may not submit free text until it refills.

    Like the failed-login throttle, the lockout is checked BEFORE screening: otherwise a locked-out prober could still
    tell a phrasing that passes from one that does not.
    """
    limiter: KeyedRateLimiter = request.app.state.rejection_limiter
    if (wait := limiter.peek(owner)) > 0:
        raise _rate_limited(wait, "rejected-input", message=(
            f"Too many of your inputs were refused recently. Please try again in {math.ceil(wait / 60)} minute(s)."))
    try:
        return screen()
    except InputRejected as rejected:
        limiter.try_acquire(owner)
        logger.warning("input_rejected", extra={"owner": owner, "rule": rejected.rule, "field": rejected.field,
                                                "digest": rejected.digest, "length": rejected.length})
        raise
