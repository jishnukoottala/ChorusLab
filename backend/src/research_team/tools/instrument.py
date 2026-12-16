"""One wrapper for every tool call: budget, tracing, run events, error capture (DRY)."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from research_team.core.context import RunContext, TraceEvent
from research_team.core.scope import scope_fields
from research_team.llm.pricing import PriceTable
from research_team.observability.tracing import Tracer


class ToolInstrumentation:
    def __init__(self, tracer: Tracer, pricing: PriceTable) -> None:
        self._tracer = tracer
        self._pricing = pricing

    async def run[T](
        self,
        ctx: RunContext | None,
        *,
        tool: str,
        agent: str,
        args: dict[str, Any],
        call: Callable[[], Awaitable[T]],
        summarize: Callable[[T], dict[str, Any]],
    ) -> T:
        cost = self._pricing.tool_cost(tool)
        reservation = None
        if ctx is not None:
            ctx.check_cancelled()
            reservation = ctx.budget.reserve(tokens=0, cost_usd=cost)
        started = time.perf_counter()
        ok, summary, error = False, {}, None
        scope = scope_fields()
        with self._tracer.observe(f"tool.{tool}", as_type="tool", input=args, metadata=scope or None) as observation:
            try:
                result = await call()
                ok, summary = True, summarize(result)
                observation.update(output=summary)
                return result
            except Exception as exc:
                error = str(exc)[:500]
                observation.update(level="ERROR", status_message=error)
                raise
            finally:
                if ctx is not None and reservation is not None:
                    # Paid calls are charged even on failure: the provider may still bill.
                    ctx.budget.settle(reservation, 0, 0, cost)
                    await ctx.emit(TraceEvent(
                        type="tool_call",
                        agent=agent,
                        payload={"tool": tool, "args": args, "ok": ok, "error": error,
                                 "latency_ms": round((time.perf_counter() - started) * 1000),
                                 **summary, **scope},
                        cost_usd=cost,
                    ))
