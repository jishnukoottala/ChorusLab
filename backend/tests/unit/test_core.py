from __future__ import annotations

import pytest

from research_team.core.budget import BudgetGuard, RunLimits
from research_team.core.circuit_breaker import CircuitBreaker, CircuitState
from research_team.core.errors import BudgetExceededError
from research_team.core.rate_limit import KeyedRateLimiter, TokenBucket
from research_team.core.retry import retry_async


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_token_bucket_refills_over_time() -> None:
    clock = FakeClock()
    bucket = TokenBucket(rate_per_second=1, capacity=2, clock=clock)
    assert bucket.try_acquire() == 0 and bucket.try_acquire() == 0
    assert bucket.try_acquire() == pytest.approx(1.0)
    clock.now = 1.0
    assert bucket.try_acquire() == 0


def test_keyed_limiter_isolates_keys() -> None:
    limiter = KeyedRateLimiter(lambda: TokenBucket(rate_per_second=0.001, capacity=1))
    assert limiter.try_acquire("a") == 0
    assert limiter.try_acquire("a") > 0
    assert limiter.try_acquire("b") == 0


def test_circuit_breaker_lifecycle() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=10, clock=clock)
    breaker.record_failure()
    assert breaker.state is CircuitState.CLOSED
    breaker.record_failure()
    assert breaker.state is CircuitState.OPEN and not breaker.allow_request()
    clock.now = 10
    assert breaker.state is CircuitState.HALF_OPEN and breaker.allow_request()
    breaker.record_failure()  # failed probe re-opens
    assert breaker.state is CircuitState.OPEN
    clock.now = 20
    breaker.record_success()
    assert breaker.state is CircuitState.CLOSED


async def test_retry_stops_on_non_retryable_and_respects_attempts() -> None:
    calls = 0

    async def flaky() -> str:
        nonlocal calls
        calls += 1
        raise ValueError("transient")

    with pytest.raises(ValueError):
        await retry_async(flaky, attempts=3, is_retryable=lambda e: True, base_delay=0)
    assert calls == 3
    calls = 0
    with pytest.raises(ValueError):
        await retry_async(flaky, attempts=3, is_retryable=lambda e: False, base_delay=0)
    assert calls == 1


async def test_retry_returns_after_transient_failure() -> None:
    outcomes = iter([ConnectionError(), "ok"])

    async def op() -> str:
        item = next(outcomes)
        if isinstance(item, Exception):
            raise item
        return item

    assert await retry_async(op, attempts=2, is_retryable=lambda e: True, base_delay=0) == "ok"


def test_budget_reservation_blocks_overcommit_and_settles() -> None:
    guard = BudgetGuard(RunLimits(max_steps=2, max_tokens=1000, max_cost_usd=1.0, max_revisions=1))
    first = guard.reserve(tokens=400, cost_usd=0.6)
    with pytest.raises(BudgetExceededError, match="cost_usd"):
        guard.reserve(tokens=100, cost_usd=0.5)  # 0.6 held + 0.5 > 1.0
    guard.settle(first, tokens_in=100, tokens_out=50, cost_usd=0.2)
    assert guard.spent.cost_usd == pytest.approx(0.2) and guard.reserved_cost == 0
    guard.reserve(tokens=100, cost_usd=0.5)  # now fits
    with pytest.raises(BudgetExceededError, match="tokens"):
        guard.reserve(tokens=900, cost_usd=0.0)


def test_budget_step_limit() -> None:
    guard = BudgetGuard(RunLimits(max_steps=1, max_tokens=1, max_cost_usd=1, max_revisions=1))
    guard.record_step()
    with pytest.raises(BudgetExceededError, match="steps"):
        guard.record_step()


def test_a_budget_stop_is_described_in_words() -> None:
    """T-76: the owner saw `cost_usd budget exceeded: used=0.1545 + requested=0.04849 > cap=0.2`."""
    from research_team.core.budget import Usage, describe_stop

    cost = BudgetExceededError("cost_usd", 0.1545, 0.04849, 0.2)
    assert describe_stop(cost, Usage(cost_usd=0.1545), has_report=True) == (
        "This run stopped at its $0.20 cost limit after spending $0.15. The report below is partial.")
    tokens = BudgetExceededError("tokens", 299_000, 5_000, 300_000)
    assert describe_stop(tokens, Usage(tokens_in=200_000, tokens_out=99_000), has_report=False) == (
        "This run stopped at its limit of 300,000 tokens after using 299,000. It stopped before a report was written.")
    steps = BudgetExceededError("steps", 40, 1, 40)
    stopped = describe_stop(steps, Usage(steps=40), has_report=True)
    assert stopped.startswith("This run stopped at its limit of 40 steps")
    small = BudgetExceededError("cost_usd", 0.0045, 0.003, 0.006)
    assert describe_stop(small, Usage(cost_usd=0.0045), has_report=False).startswith(
        "This run stopped at its $0.0060 cost limit after spending $0.0045.")
