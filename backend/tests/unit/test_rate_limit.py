"""Rate limiter additions for the failed-auth throttle: peek (no side effects) and bounded memory."""

from __future__ import annotations

import pytest

from research_team.core.rate_limit import KeyedRateLimiter, TokenBucket
from tests.unit.test_core import FakeClock


def test_peek_reports_the_wait_without_consuming_anything() -> None:
    clock = FakeClock()
    bucket = TokenBucket(rate_per_second=1, capacity=2, clock=clock)
    assert bucket.peek() == 0.0 and bucket.peek() == 0.0, "peeking twice must not use up tokens"
    assert bucket.try_acquire() == 0.0 and bucket.try_acquire() == 0.0
    assert bucket.peek() == pytest.approx(1.0)
    clock.now = 1.0
    assert bucket.peek() == 0.0, "refills with time, like try_acquire"


def test_a_bucket_is_full_only_when_nothing_has_been_spent_or_everything_refilled() -> None:
    clock = FakeClock()
    bucket = TokenBucket(rate_per_second=1, capacity=2, clock=clock)
    assert bucket.is_full
    bucket.try_acquire()
    assert not bucket.is_full
    clock.now = 5.0
    assert bucket.is_full


def test_peeking_an_unknown_key_creates_no_state() -> None:
    limiter = KeyedRateLimiter(lambda: TokenBucket(rate_per_second=1, capacity=1))
    assert limiter.peek("never-seen") == 0.0
    assert len(limiter) == 0, "a scanner probing random addresses must not be able to grow memory by peeking"


def test_memory_is_bounded_and_forgets_fully_refilled_buckets_before_penalised_ones() -> None:
    clock = FakeClock()
    limiter = KeyedRateLimiter(lambda: TokenBucket(rate_per_second=1, capacity=2, clock=clock), max_keys=3)
    limiter.try_acquire("penalised-1")
    limiter.try_acquire("penalised-1")  # empty bucket: this key is mid-penalty
    limiter.try_acquire("recovering")
    limiter.try_acquire("idle")
    clock.now = 10.0  # "recovering" and "idle" refill completely; "penalised-1" too, so spend again to keep it hot
    limiter.try_acquire("penalised-1")
    limiter.try_acquire("penalised-1")
    limiter.try_acquire("newcomer")  # at the cap: the two refilled buckets can go, the penalty must stay
    assert len(limiter) <= 3
    assert limiter.peek("penalised-1") > 0, "an active penalty must survive eviction"


def test_even_when_everyone_is_penalised_the_cap_still_holds() -> None:
    clock = FakeClock()
    limiter = KeyedRateLimiter(lambda: TokenBucket(rate_per_second=0.001, capacity=1, clock=clock), max_keys=5)
    for i in range(50):
        limiter.try_acquire(f"address-{i}")
    assert len(limiter) <= 5
