"""Aggregate spend ceilings (T-19, risk R-18).

The per-run cap (`core/budget.py`) bounds ONE run. These ceilings bound the SUM of runs over a rolling window,
so a burst of runs (or a leaked token) cannot spend more than the owner agreed to.

Accounting rule: a finished run counts at its actual cost; a run still in flight counts at its per-run cap,
because its real cost is only written when it ends. A new run is accepted only if
`committed + this run's cap <= ceiling` for every window, so a ceiling is never exceeded, even in the worst case.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

DAILY_WINDOW = timedelta(hours=24)
MONTHLY_WINDOW = timedelta(days=30)
_EPSILON = 1e-9  # float noise: 0.1 + 0.2 must not trip a 0.3 ceiling


@dataclass(frozen=True)
class SpendCeilings:
    daily_usd: float
    monthly_usd: float
    user_daily_usd: float | None = None  # per run owner (one signed-in person); None = no per-person limit


@dataclass(frozen=True)
class SpendWindow:
    label: str  # human wording used in error messages, e.g. "24-hour"
    committed_usd: float
    ceiling_usd: float

    @property
    def remaining_usd(self) -> float:
        return max(0.0, self.ceiling_usd - self.committed_usd)

    def admits(self, run_cap_usd: float) -> bool:
        return self.committed_usd + run_cap_usd <= self.ceiling_usd + _EPSILON


@dataclass(frozen=True)
class SpendStatus:
    daily: SpendWindow
    monthly: SpendWindow

    def blocking_window(self, run_cap_usd: float) -> SpendWindow | None:
        """The first window that would be exceeded by a run of this worst-case cost, if any."""
        return next((w for w in (self.daily, self.monthly) if not w.admits(run_cap_usd)), None)
