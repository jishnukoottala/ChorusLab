"""Per-run hard limits with worst-case reservation (NFR-01).

Why reservations: researchers run in parallel. A naive "check spent < cap, then call"
lets N concurrent calls each pass the check and jointly overshoot. Instead each call
reserves its *worst-case* cost (input estimate + max output tokens) up front; the
reservation is settled to the actual cost afterwards. spent + reserved never exceeds
the cap, so the cap holds as long as actual <= reserved (we pad estimates for that).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from research_team.core.errors import BudgetExceededError


@dataclass(frozen=True)
class RunLimits:
    max_steps: int
    max_tokens: int
    max_cost_usd: float
    max_revisions: int


@dataclass
class Usage:
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out


@dataclass(frozen=True)
class Reservation:
    id: int
    tokens: int
    cost_usd: float


@dataclass
class BudgetGuard:
    limits: RunLimits
    spent: Usage = field(default_factory=Usage)
    _reserved: dict[int, Reservation] = field(default_factory=dict)
    _ids: itertools.count[int] = field(default_factory=itertools.count)

    @property
    def reserved_tokens(self) -> int:
        return sum(r.tokens for r in self._reserved.values())

    @property
    def reserved_cost(self) -> float:
        return sum(r.cost_usd for r in self._reserved.values())

    def record_step(self) -> None:
        if self.spent.steps + 1 > self.limits.max_steps:
            raise BudgetExceededError("steps", self.spent.steps, 1, self.limits.max_steps)
        self.spent.steps += 1

    def reserve(self, tokens: int, cost_usd: float) -> Reservation:
        """Atomically (single event loop, no awaits) check and hold worst-case spend."""
        committed_tokens = self.spent.tokens + self.reserved_tokens
        if committed_tokens + tokens > self.limits.max_tokens:
            raise BudgetExceededError("tokens", committed_tokens, tokens, self.limits.max_tokens)
        committed_cost = self.spent.cost_usd + self.reserved_cost
        if committed_cost + cost_usd > self.limits.max_cost_usd:
            raise BudgetExceededError("cost_usd", committed_cost, cost_usd, self.limits.max_cost_usd)
        reservation = Reservation(next(self._ids), tokens, cost_usd)
        self._reserved[reservation.id] = reservation
        return reservation

    def settle(self, reservation: Reservation, tokens_in: int, tokens_out: int, cost_usd: float) -> None:
        """Release the hold and record what was actually spent (also on failed attempts)."""
        self._reserved.pop(reservation.id, None)
        self.spent.tokens_in += tokens_in
        self.spent.tokens_out += tokens_out
        self.spent.cost_usd += cost_usd

    def release(self, reservation: Reservation) -> None:
        self._reserved.pop(reservation.id, None)

    def remaining_cost(self) -> float:
        return self.limits.max_cost_usd - self.spent.cost_usd - self.reserved_cost


def _usd(value: float) -> str:
    """Cents where that is exact or the amount is $0.10 or more; otherwise four places, so $0.006 is not "$0.01"."""
    return f"${value:.2f}" if value >= 0.1 or round(value, 2) == value else f"${value:.4f}"


def describe_stop(exc: BudgetExceededError, spent: Usage, has_report: bool) -> str:
    """The budget stop in words for the person (T-76). The raw `exc` text stays in the trace for debugging."""
    if exc.limit == "cost_usd":
        stopped = f"This run stopped at its {_usd(exc.cap)} cost limit after spending {_usd(spent.cost_usd)}."
    elif exc.limit == "tokens":
        stopped = f"This run stopped at its limit of {exc.cap:,.0f} tokens after using {spent.tokens:,}."
    else:
        stopped = f"This run stopped at its limit of {exc.cap:,.0f} {exc.limit}."
    tail = " The report below is partial." if has_report else " It stopped before a report was written."
    return stopped + tail
