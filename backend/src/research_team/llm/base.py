"""The provider port: every vendor adapter implements `LLMProvider`."""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol, runtime_checkable

from research_team.llm.types import LLMRequest, ModelTier, ProviderResponse


class ProviderErrorKind(StrEnum):
    TIMEOUT = "timeout"
    RATE_LIMIT = "rate_limit"
    SERVER = "server"
    CONNECTION = "connection"
    AUTH = "auth"
    BAD_REQUEST = "bad_request"
    INVALID_OUTPUT = "invalid_output"
    CIRCUIT_OPEN = "circuit_open"
    UNEXPECTED = "unexpected"


RETRYABLE_KINDS = frozenset(
    {ProviderErrorKind.TIMEOUT, ProviderErrorKind.RATE_LIMIT,
     ProviderErrorKind.SERVER, ProviderErrorKind.CONNECTION}
)


class ProviderError(Exception):
    """Normalised provider failure. Adapters translate vendor exceptions into this.

    Retryable kinds are retried on the same provider; *every* kind is eligible for
    failover, because the next provider has different limits, keys and outages.
    """

    def __init__(
        self,
        provider: str,
        kind: ProviderErrorKind,
        message: str,
        *,
        status: int | None = None,
        retry_after: float | None = None,
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> None:
        self.provider = provider
        self.kind = kind
        self.status = status
        self.retry_after = retry_after
        self.tokens_in = tokens_in  # tokens consumed even though the call failed
        self.tokens_out = tokens_out
        super().__init__(f"{provider}:{kind}: {message}")

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE_KINDS


class AllProvidersFailedError(Exception):
    def __init__(self, errors: list[ProviderError]) -> None:
        self.errors = errors
        summary = "; ".join(str(e) for e in errors) or "no providers configured"
        super().__init__(f"All LLM providers failed: {summary}")


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def model_for(self, tier: ModelTier) -> str: ...

    async def complete(self, request: LLMRequest, model: str) -> ProviderResponse:
        """Return JSON text when request.response_schema is set. Raise ProviderError."""
        ...


def parse_retry_after(header: str | None) -> float | None:
    """Parse a Retry-After header given in seconds; ignore HTTP-date forms."""
    try:
        return float(header) if header else None
    except ValueError:
        return None


def status_to_kind(status: int) -> ProviderErrorKind:
    """Shared HTTP-status classification used by all HTTP-based adapters (DRY)."""
    if status == 429:
        return ProviderErrorKind.RATE_LIMIT
    if status in (401, 403):
        return ProviderErrorKind.AUTH
    if status == 408:
        return ProviderErrorKind.TIMEOUT
    if status >= 500:
        return ProviderErrorKind.SERVER
    return ProviderErrorKind.BAD_REQUEST
