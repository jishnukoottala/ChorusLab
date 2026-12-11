"""OpenAI adapter: the only module allowed to import the `openai` SDK."""

from __future__ import annotations

import time
from typing import Any

import openai
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from research_team.llm.base import (
    ProviderError,
    ProviderErrorKind,
    parse_retry_after,
    status_to_kind,
)
from research_team.llm.schema import to_json_schema
from research_team.llm.types import LLMRequest, ModelTier, ProviderResponse

# GPT-6 models (gpt-6-luna, gpt-6.1-terra, ...) reason before answering, and the hidden reasoning tokens count against
# max_completion_tokens. Without headroom gpt-6-luna cut off about one researcher answer in five (eval 2026-12-10).
# Reasoning tokens are billed as output and are already in usage.completion_tokens. Harmless for gpt-4.1: it is a cap.
REASONING_HEADROOM_TOKENS = 2_048


class OpenAIProvider:
    name = "openai"

    def __init__(
        self,
        api_key: str,
        models: dict[ModelTier, str],
        timeout_seconds: float,
        base_url: str | None = None,
        http_client: Any = None,  # injectable (tests, custom proxy/CA); SDK default otherwise
    ) -> None:
        # max_retries=0: retries are owned by the gateway, not duplicated in the SDK.
        self._client = AsyncOpenAI(
            api_key=api_key, base_url=base_url, timeout=timeout_seconds, max_retries=0,
            http_client=http_client,
        )
        self._models = models

    def model_for(self, tier: ModelTier) -> str:
        return self._models[tier]

    async def complete(self, request: LLMRequest, model: str) -> ProviderResponse:
        messages: list[ChatCompletionMessageParam] = [{"role": "system", "content": request.system}]
        for m in request.messages:
            if m.role == "user":
                messages.append({"role": "user", "content": m.content})
            else:
                messages.append({"role": "assistant", "content": m.content})
        extra: dict[str, Any] = {}
        if request.temperature is not None:
            extra["temperature"] = request.temperature
        if request.response_schema is not None:
            extra["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.response_schema.__name__,
                    "schema": to_json_schema(request.response_schema),
                },
            }
        started = time.perf_counter()
        try:
            response = await self._client.chat.completions.create(
                model=model,
                messages=messages,
                max_completion_tokens=request.max_output_tokens + REASONING_HEADROOM_TOKENS,
                **extra,
            )
        except openai.APITimeoutError as exc:  # subclass of APIConnectionError: keep first
            raise ProviderError(self.name, ProviderErrorKind.TIMEOUT, str(exc)) from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(self.name, ProviderErrorKind.CONNECTION, str(exc)) from exc
        except openai.APIStatusError as exc:
            raise ProviderError(
                self.name,
                status_to_kind(exc.status_code),
                exc.message,
                status=exc.status_code,
                retry_after=parse_retry_after(exc.response.headers.get("retry-after")),
            ) from exc

        usage = response.usage
        tokens_in = usage.prompt_tokens if usage else 0
        tokens_out = usage.completion_tokens if usage else 0
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise ProviderError(
                self.name, ProviderErrorKind.INVALID_OUTPUT, "output truncated at max tokens",
                tokens_in=tokens_in, tokens_out=tokens_out,
            )
        return ProviderResponse(
            provider=self.name,
            model=response.model or model,
            text=choice.message.content or "",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=(time.perf_counter() - started) * 1000,
        )
