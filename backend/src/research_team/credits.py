"""Credits for regular users (ADR-011, T-114).

1 credit = 1 US cent of actual provider and search cost. A person's balance is the sum of their ledger entries; what
their runs in flight may still spend is reserved, so `available = balance - reserved`. A paid run's cap is the credit
cap the person chose, so the existing `BudgetGuard` already keeps a run within what they can pay. Every pause and every
end settles what the run spent since the last settle; a failed run is refunded in full; an overshoot past zero is
written off. Admins and API tokens are never charged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from research_team.core.errors import ResearchTeamError
from research_team.persistence.models import RunRecord
from research_team.persistence.repository import MICRO, RunRepository, to_micro

MICRO_PER_CREDIT = MICRO // 100


class InsufficientCreditsError(ResearchTeamError):
    """The person's available credits do not cover what the action needs (HTTP 402)."""


def credits(micro: int) -> float:
    """Micro-USD as credits, to one decimal (what a person sees)."""
    return round(micro / MICRO_PER_CREDIT, 1)


@dataclass(frozen=True)
class CreditPolicy:
    welcome_credits: int = 50  # granted once, on a person's first visit (Q-17: existing people get it too)
    min_run_credits: int = 10  # the smallest per-run cap a person may choose (Q-7)
    max_run_credits: int = 30  # the largest (Q-5); never above what is available


@dataclass(frozen=True)
class CreditAccount:
    balance_micro: int
    reserved_micro: int

    @property
    def available_micro(self) -> int:
        return max(0, self.balance_micro - self.reserved_micro)


class CreditService:
    def __init__(self, repository: RunRepository, policy: CreditPolicy) -> None:
        self._repo = repository
        self.policy = policy

    async def account(self, user_id: str, login: str | None = None) -> CreditAccount:
        """A person's balance and reservations, granting the welcome credits on their first visit."""
        await self._repo.touch_user(user_id, login)
        await self._repo.add_credit(user_id, "welcome", self.policy.welcome_credits * MICRO_PER_CREDIT,
                                    f"welcome:{user_id}")
        return CreditAccount(await self._repo.credit_balance(user_id), await self._repo.credits_reserved(user_id))

    async def cap_for_new_run(self, user_id: str, login: str | None, requested: int | None) -> int:
        """The credit cap of a new paid run: the person's choice, or by default the most they may choose. The API has
        already checked the choice is within the policy's range; this checks it against what is available."""
        available = (await self.account(user_id, login)).available_micro
        floor = self.policy.min_run_credits * MICRO_PER_CREDIT
        if available < floor:
            raise InsufficientCreditsError(self._short(self.policy.min_run_credits, available))
        cap = requested if requested is not None else min(self.policy.max_run_credits, available // MICRO_PER_CREDIT)
        if cap * MICRO_PER_CREDIT > available:
            raise InsufficientCreditsError(self._short(cap, available))
        return cap

    async def allowance_micro(self, user_id: str, wanted_micro: int) -> int:
        """How much of `wanted_micro` a paid run may go on to spend (approve, resume, a follow-up round): all of it if
        available, otherwise what is available, but never less than the per-run minimum (else 402)."""
        available = (await self.account(user_id)).available_micro
        if available >= wanted_micro:
            return wanted_micro
        floor = min(wanted_micro, self.policy.min_run_credits * MICRO_PER_CREDIT)
        if available < floor:
            raise InsufficientCreditsError(self._short(credits(floor), available))
        return available

    async def limits_to_go_on(self, run: RunRecord, remaining_usd: float) -> dict[str, Any]:
        """For a paid run going on (approve, resume): the rest of its cap if the person has it available, else a cap
        lowered to what they have (never under the per-run minimum: 402). Empty for an unpaid run."""
        if run.credits_settled_micro is None or run.user_id is None or remaining_usd <= 0:
            return {}
        allowed = await self.allowance_micro(run.user_id, to_micro(remaining_usd))
        if allowed >= to_micro(remaining_usd):
            return {}
        return {"limits": {**run.limits, "max_cost_usd": round(run.cost_usd + allowed / MICRO, 6)}}

    async def followup_allowance(self, run: RunRecord, cap_usd: float) -> float:
        """A follow-up round's own allowance for a paid run: the usual one, or what the person has available."""
        if run.credits_settled_micro is None or run.user_id is None:
            return cap_usd
        return await self.allowance_micro(run.user_id, to_micro(cap_usd)) / MICRO

    async def settle(self, run_id: str, status: str) -> None:
        await self._repo.settle_run_credits(run_id, refund=status == "failed")

    @staticmethod
    def _short(needed: float, available_micro: int) -> str:
        return (f"This needs at least {needed:g} credits and you have {credits(available_micro):g}. "
                "Ask the admin to add more.")
