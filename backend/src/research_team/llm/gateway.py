"""Multi-provider LLM orchestration layer (FR-15, NFR-01, NFR-03, NFR-04, NFR-08, NFR-09).

The ONLY entry point the application uses to talk to models. Responsibilities:
  * tier -> model routing per provider (strong vs fast)
  * ordered failover (e.g. OpenAI -> Anthropic) with the *identical* request
  * per-provider circuit breaker, rate limiter and concurrency cap
  * bounded retries with backoff for transient errors
  * hard timeout per call
  * worst-case budget reservation before each call, settlement after
  * structured-output validation (Pydantic) with one repair attempt
  * cost accounting, run events and Langfuse generations
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel, ValidationError

from research_team.core.circuit_breaker import CircuitBreaker
from research_team.core.context import RunContext, TraceEvent
from research_team.core.rate_limit import TokenBucket
from research_team.core.retry import retry_async
from research_team.core.scope import scope_fields
from research_team.llm.base import (
    AllProvidersFailedError,
    LLMProvider,
    ProviderError,
    ProviderErrorKind,
)
from research_team.llm.pricing import PriceTable, estimate_tokens
from research_team.llm.types import AttemptRecord, LLMRequest, LLMResult, Message, ProviderResponse, RouteStep
from research_team.observability.tracing import NoopTracer, Tracer

logger = logging.getLogger(__name__)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


@dataclass(frozen=True)
class GatewayPolicy:
    max_retries: int = 2
    timeout_seconds: float = 60.0
    requests_per_minute: int = 60
    max_concurrency: int = 8
    breaker_failure_threshold: int = 3
    breaker_cooldown_seconds: float = 30.0
    retry_base_delay: float = 0.5
    retry_max_delay: float = 8.0


class _ProviderSlot:
    def __init__(self, provider: LLMProvider, policy: GatewayPolicy) -> None:
        self.provider = provider
        self.breaker = CircuitBreaker(policy.breaker_failure_threshold, policy.breaker_cooldown_seconds)
        self.limiter = TokenBucket.per_minute(policy.requests_per_minute)
        self.semaphore = asyncio.Semaphore(policy.max_concurrency)


class LLMGateway:
    def __init__(
        self,
        providers: Sequence[LLMProvider],
        pricing: PriceTable,
        tracer: Tracer | None = None,
        policy: GatewayPolicy | None = None,
    ) -> None:
        self._policy = policy or GatewayPolicy()
        self._slots = [_ProviderSlot(p, self._policy) for p in providers]
        self._pricing = pricing
        self._tracer = tracer or NoopTracer()

    @property
    def provider_names(self) -> list[str]:
        return [slot.provider.name for slot in self._slots]

    def health(self) -> list[dict[str, str]]:
        return [{"provider": s.provider.name, "circuit": s.breaker.state.value} for s in self._slots]

    def _chain_for(self, request: LLMRequest, ctx: RunContext | None) -> list[tuple[_ProviderSlot, str]]:
        """The failover chain for this call, as (slot, model) pairs.

        A run pinned to one provider uses only that provider (the pin wins over a request's route). Otherwise a
        request's route picks the order and models; route providers without a key are skipped, and a route with
        none configured falls back to the normal order. No route = every configured provider, in order.
        """
        pinned = ctx.llm_provider if ctx is not None else None
        if pinned is not None:
            slots = [s for s in self._slots if s.provider.name == pinned]
            if not slots:
                raise AllProvidersFailedError(
                    [ProviderError(pinned, ProviderErrorKind.AUTH, "provider is not configured")]
                )
            return [(s, s.provider.model_for(request.tier)) for s in slots]
        routed = [pair for step in request.route if (pair := self._resolve(step, request)) is not None]
        if routed:
            return routed
        if request.route:
            logger.warning("No provider in the route for %s is configured: using the normal order", request.purpose)
        return [(s, s.provider.model_for(request.tier)) for s in self._slots]

    def _resolve(self, step: RouteStep, request: LLMRequest) -> tuple[_ProviderSlot, str] | None:
        slot = next((s for s in self._slots if s.provider.name == step.provider), None)
        if slot is None:
            return None
        return slot, step.model or slot.provider.model_for(request.tier)

    async def generate(self, request: LLMRequest, ctx: RunContext | None = None) -> LLMResult:
        attempts: list[AttemptRecord] = []
        errors: list[ProviderError] = []
        chain = self._chain_for(request, ctx)
        for index, (slot, model) in enumerate(chain):
            name = slot.provider.name
            if not slot.breaker.allow_request():
                err = ProviderError(name, ProviderErrorKind.CIRCUIT_OPEN, "circuit open, skipped")
            else:
                try:
                    result = await self._call_provider(slot, model, request, ctx)
                except ProviderError as exc:
                    slot.breaker.record_failure()
                    err = exc
                else:
                    slot.breaker.record_success()
                    attempts.append(AttemptRecord(name, model, ok=True))
                    return replace(result, attempts=tuple(attempts))
            attempts.append(AttemptRecord(name, model, ok=False, error_kind=err.kind, error=str(err)))
            errors.append(err)
            logger.warning("LLM provider %s failed for %s: %s", name, request.purpose, err)
            if ctx is not None and index + 1 < len(chain):
                await ctx.emit(TraceEvent(
                    type="llm_failover",
                    agent="gateway",
                    payload={
                        "purpose": request.purpose,
                        "from": name,
                        "to": chain[index + 1][0].provider.name,
                        "error_kind": err.kind,
                        "error": str(err)[:500],
                        **scope_fields(),
                    },
                ))
        raise AllProvidersFailedError(errors)

    async def structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T], ctx: RunContext | None = None
    ) -> tuple[T, LLMResult]:
        """Typed convenience wrapper: returns the validated model and the call metadata."""
        if request.response_schema is not schema:
            raise ValueError("request.response_schema must match the requested schema")
        result = await self.generate(request, ctx)
        assert isinstance(result.parsed, schema)
        return result.parsed, result

    # --- internals -----------------------------------------------------------------

    async def _call_provider(
        self, slot: _ProviderSlot, model: str, request: LLMRequest, ctx: RunContext | None
    ) -> LLMResult:
        response = await retry_async(
            lambda: self._invoke(slot, model, request, ctx),
            attempts=1 + self._policy.max_retries,
            is_retryable=lambda exc: isinstance(exc, ProviderError) and exc.retryable,
            retry_after=lambda exc: exc.retry_after if isinstance(exc, ProviderError) else None,
            base_delay=self._policy.retry_base_delay,
            max_delay=self._policy.retry_max_delay,
            on_retry=lambda attempt, exc, delay: self._emit_retry(ctx, request, slot, model, attempt, exc, delay),
        )
        responses = [response]
        parsed: BaseModel | None = None
        if request.response_schema is not None:
            parsed, error = _validate(request.response_schema, response.text)
            if parsed is None:
                # One repair attempt on the same provider, with the validation error as feedback.
                repair = request.with_messages(
                    Message("assistant", response.text),
                    Message("user", "Your previous output failed schema validation:\n"
                            f"{error}\nReturn ONLY corrected output matching the schema."),
                )
                responses.append(await self._invoke(slot, model, repair, ctx))
                parsed, error = _validate(request.response_schema, responses[-1].text)
                if parsed is None:
                    raise ProviderError(slot.provider.name, ProviderErrorKind.INVALID_OUTPUT, error)
        tokens_in = sum(r.tokens_in for r in responses)
        tokens_out = sum(r.tokens_out for r in responses)
        return LLMResult(
            provider=slot.provider.name,
            model=responses[-1].model,
            text=responses[-1].text,
            parsed=parsed,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=self._pricing.cost(model, tokens_in, tokens_out),
        )

    async def _emit_retry(
        self, ctx: RunContext | None, request: LLMRequest, slot: _ProviderSlot, model: str,
        attempt: int, exc: BaseException, delay: float,
    ) -> None:
        """A transient failure that will be retried on the same provider (T-129): visible in the trace."""
        if ctx is None:
            return
        await ctx.emit(TraceEvent(type="llm_retry", agent="gateway", payload={
            "purpose": request.purpose, "provider": slot.provider.name, "model": model, "attempt": attempt,
            "error_kind": exc.kind if isinstance(exc, ProviderError) else type(exc).__name__,
            "error": str(exc)[:500], "wait_ms": round(delay * 1000), **scope_fields()}))

    async def _invoke(
        self, slot: _ProviderSlot, model: str, request: LLMRequest, ctx: RunContext | None
    ) -> ProviderResponse:
        """Exactly one physical provider call: budget -> rate limit -> timeout -> settle."""
        name = slot.provider.name
        if ctx is not None:
            ctx.check_cancelled()
            est_in = estimate_tokens(request.prompt_chars)
            reservation = ctx.budget.reserve(
                est_in + request.max_output_tokens,
                self._pricing.cost(model, est_in, request.max_output_tokens),
            )
        tokens_in = tokens_out = 0
        with self._tracer.observe(
            request.purpose, as_type="generation", model=model,
            input=_trace_input(request), metadata={"provider": name, **scope_fields()},
        ) as observation:
            try:
                await slot.limiter.acquire()
                async with slot.semaphore, asyncio.timeout(self._policy.timeout_seconds):
                    response = await slot.provider.complete(request, model)
                tokens_in, tokens_out = response.tokens_in, response.tokens_out
            except ProviderError as exc:
                tokens_in, tokens_out = exc.tokens_in, exc.tokens_out
                observation.update(level="ERROR", status_message=str(exc))
                raise
            except TimeoutError as exc:
                observation.update(level="ERROR", status_message="gateway timeout")
                raise ProviderError(name, ProviderErrorKind.TIMEOUT, "gateway timeout") from exc
            except Exception as exc:  # adapter bug or unknown SDK error: isolate it, fail over
                logger.exception("Unexpected error from provider %s", name)
                observation.update(level="ERROR", status_message=repr(exc))
                raise ProviderError(name, ProviderErrorKind.UNEXPECTED, repr(exc)) from exc
            finally:
                cost = self._pricing.cost(model, tokens_in, tokens_out)
                if ctx is not None:
                    ctx.budget.settle(reservation, tokens_in, tokens_out, cost)
            observation.update(
                output=response.text[:4_000],
                usage_details={"input": tokens_in, "output": tokens_out},
                cost_details={"total": cost},
            )
        if ctx is not None:
            await ctx.emit(TraceEvent(
                type="llm_call",
                agent=request.purpose.split(".", 1)[0],
                # `model` is what we asked for (an alias such as gpt-4.1); `resolved_model` is the snapshot that
                # answered (T-39), as the provider reported it.
                payload={"purpose": request.purpose, "provider": name, "model": model,
                         "resolved_model": response.model or model, "latency_ms": round(response.latency_ms),
                         **scope_fields()},
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=cost,
            ))
        return response


def _validate(schema: type[BaseModel], text: str) -> tuple[BaseModel | None, str]:
    try:
        return schema.model_validate_json(_FENCE.sub("", text.strip())), ""
    except ValidationError as exc:
        return None, str(exc)[:2_000]


def _trace_input(request: LLMRequest) -> list[dict[str, Any]]:
    return [{"role": "system", "content": request.system}] + [
        {"role": m.role, "content": m.content} for m in request.messages
    ]
