"""Bounded async retry with exponential backoff and full jitter (NFR-03)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import random
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)


async def retry_async[T](
    operation: Callable[[], Awaitable[T]],
    *,
    attempts: int,
    is_retryable: Callable[[BaseException], bool],
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    retry_after: Callable[[BaseException], float | None] = lambda _: None,
    on_retry: Callable[[int, BaseException, float], Any] | None = None,
) -> T:
    """Run `operation`, retrying retryable failures up to `attempts` total tries.

    Delay = min(max_delay, base_delay * 2**n) * U(0, 1) (full jitter), unless the error
    carries a server-provided Retry-After, which wins (capped at max_delay).
    `on_retry(attempt, error, delay)` runs before each wait; it may be a coroutine function (it is awaited).
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    for attempt in range(1, attempts + 1):
        try:
            return await operation()
        except Exception as exc:
            if attempt == attempts or not is_retryable(exc):
                raise
            hinted = retry_after(exc)
            backoff = min(max_delay, base_delay * 2 ** (attempt - 1))
            delay = min(max_delay, hinted) if hinted is not None else random.uniform(0, backoff)  # noqa: S311
            if on_retry:
                outcome = on_retry(attempt, exc, delay)
                if inspect.isawaitable(outcome):
                    await outcome
            logger.debug("retrying after %.2fs (attempt %d/%d): %s", delay, attempt, attempts, exc)
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")  # pragma: no cover
