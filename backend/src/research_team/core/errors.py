"""Domain exceptions shared across layers."""

from __future__ import annotations


class ResearchTeamError(Exception):
    """Base class for all application errors."""


class BudgetExceededError(ResearchTeamError):
    """A hard per-run limit (steps, tokens, cost) would be exceeded (NFR-01)."""

    def __init__(self, limit: str, used: float, requested: float, cap: float) -> None:
        self.limit = limit
        self.used = used
        self.requested = requested
        self.cap = cap
        super().__init__(
            f"{limit} budget exceeded: used={used:.4g} + requested={requested:.4g} > cap={cap:.4g}"
        )


class RunCancelledError(ResearchTeamError):
    """The run was cancelled by the user."""


class ToolError(ResearchTeamError):
    """A tool call failed. `retryable` drives the retry policy (NFR-03)."""

    def __init__(self, tool: str, message: str, *, retryable: bool = False) -> None:
        self.tool = tool
        self.retryable = retryable
        super().__init__(f"[{tool}] {message}")


class UnsafeURLError(ToolError):
    """URL rejected by the SSRF guard (NFR-06). Never retryable."""

    def __init__(self, url: str, reason: str) -> None:
        super().__init__("fetch", f"blocked unsafe URL {url!r}: {reason}", retryable=False)
