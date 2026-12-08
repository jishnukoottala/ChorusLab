"""Token-bucket rate limiting, shared by the API layer and the LLM gateway (NFR-08).

In-memory by design (single process). The documented scale path is a Redis-backed
bucket behind the same interface once the API runs with multiple replicas.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable


class TokenBucket:
    def __init__(
        self,
        rate_per_second: float,
        capacity: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if rate_per_second <= 0 or capacity <= 0:
            raise ValueError("rate and capacity must be positive")
        self._rate = rate_per_second
        self._capacity = capacity
        self._tokens = capacity
        self._clock = clock
        self._updated = clock()
        self._lock = asyncio.Lock()

    @classmethod
    def per_minute(cls, count: int, **kwargs: Callable[[], float]) -> TokenBucket:
        return cls(rate_per_second=count / 60.0, capacity=count, **kwargs)

    @classmethod
    def per_hour(cls, count: int, **kwargs: Callable[[], float]) -> TokenBucket:
        return cls(rate_per_second=count / 3600.0, capacity=count, **kwargs)

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(self._capacity, self._tokens + (now - self._updated) * self._rate)
        self._updated = now

    def try_acquire(self, cost: float = 1.0) -> float:
        """Non-blocking. Returns 0.0 on success, else seconds until enough tokens exist."""
        self._refill()
        if self._tokens >= cost:
            self._tokens -= cost
            return 0.0
        return (cost - self._tokens) / self._rate

    def peek(self, cost: float = 1.0) -> float:
        """Like `try_acquire` but consumes nothing: 0.0 if `cost` is available now, else seconds to wait."""
        self._refill()
        return 0.0 if self._tokens >= cost else (cost - self._tokens) / self._rate

    @property
    def is_full(self) -> bool:
        """A full bucket is indistinguishable from a brand-new one, so it can be forgotten."""
        self._refill()
        return self._tokens >= self._capacity

    async def acquire(self, cost: float = 1.0) -> None:
        """Blocking: waits (fairly, under a lock) until `cost` tokens are available."""
        async with self._lock:
            # Not a busy-wait: each sleep is the exact token deficit.
            while (wait := self.try_acquire(cost)) > 0:  # noqa: ASYNC110
                await asyncio.sleep(wait)


class KeyedRateLimiter:
    """One bucket per key (e.g. per API token or client address), created lazily.

    Memory is bounded: keys can be attacker-chosen (client addresses), so above `max_keys` we first forget
    buckets that have fully refilled (no information lost), then, as a last resort, the oldest ones.
    """

    def __init__(self, factory: Callable[[], TokenBucket], max_keys: int = 10_000) -> None:
        self._factory = factory
        self._max_keys = max_keys
        self._buckets: dict[str, TokenBucket] = {}

    def try_acquire(self, key: str, cost: float = 1.0) -> float:
        bucket = self._buckets.get(key)
        if bucket is None:
            self._make_room()
            bucket = self._buckets[key] = self._factory()
        return bucket.try_acquire(cost)

    def peek(self, key: str, cost: float = 1.0) -> float:
        """Seconds until `key` could acquire `cost`, consuming nothing and creating nothing."""
        bucket = self._buckets.get(key)
        return 0.0 if bucket is None else bucket.peek(cost)

    def __len__(self) -> int:
        return len(self._buckets)

    def _make_room(self) -> None:
        if len(self._buckets) < self._max_keys:
            return
        for key in [k for k, b in self._buckets.items() if b.is_full]:
            del self._buckets[key]
        while len(self._buckets) >= self._max_keys:  # everyone is mid-penalty: drop the oldest
            del self._buckets[next(iter(self._buckets))]
