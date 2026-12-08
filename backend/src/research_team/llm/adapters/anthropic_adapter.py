"""Anthropic adapter: the only module allowed to import the `anthropic` SDK."""

from __future__ import annotations

import json
import time
from typing import Any

import anthropic
from anthropic import AsyncAnthropic

from research_team.llm.base import (
    ProviderError,
    ProviderErrorKind,
    parse_retry_after,
    status_to_kind,
)
from research_team.llm.schema import to_json_schema
from research_team.llm.types import LLMRequest, ModelTier, ProviderResponse

_STRUCTURED_TOOL = "submit_result"


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        models: dict[ModelTier, str],
        timeout_seconds: float,
        http_client: Any = None,  # injectable (tests, custom proxy/CA); SDK default otherwise
    ) -> None:
        self._client = AsyncAnthropic(
            api_key=api_key, timeout=timeout_seconds, max_retries=0, http_client=http_client
        )
        self._models = models

    def model_for(self, tier: ModelTier) -> str:
        return self._models[tier]

    async def complete(self, request: LLMRequest, model: str) -> ProviderResponse:
        # Note: the Anthropic SDK (2.x) exposes no `temperature`; request.temperature is ignored.
        kwargs: dict[str, Any] = {
            "model": model,
            "system": request.system,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "max_tokens": request.max_output_tokens,
        }
        if request.response_schema is not None:
            # Structured output via a forced tool call: input_schema == our Pydantic schema.
            kwargs["tools"] = [{
                "name": _STRUCTURED_TOOL,
                "description": "Return the result using exactly this structure.",
                "input_schema": to_json_schema(request.response_schema),
            }]
            kwargs["tool_choice"] = {"type": "tool", "name": _STRUCTURED_TOOL}

        started = time.perf_counter()
        try:
            response = await self._client.messages.create(**kwargs)
        except anthropic.APITimeoutError as exc:
            raise ProviderError(self.name, ProviderErrorKind.TIMEOUT, str(exc)) from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(self.name, ProviderErrorKind.CONNECTION, str(exc)) from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(
                self.name,
                status_to_kind(exc.status_code),
                exc.message,
                status=exc.status_code,
                retry_after=parse_retry_after(exc.response.headers.get("retry-after")),
            ) from exc

        tokens_in, tokens_out = response.usage.input_tokens, response.usage.output_tokens
        if response.stop_reason == "max_tokens":
            raise ProviderError(
                self.name, ProviderErrorKind.INVALID_OUTPUT, "output truncated at max tokens",
                tokens_in=tokens_in, tokens_out=tokens_out,
            )
        if request.response_schema is not None:
            tool_inputs = [b.input for b in response.content if b.type == "tool_use"]
            if not tool_inputs:
                raise ProviderError(
                    self.name, ProviderErrorKind.INVALID_OUTPUT, "no structured tool output",
                    tokens_in=tokens_in, tokens_out=tokens_out,
                )
            text = json.dumps(tool_inputs[0])
        else:
            text = "".join(b.text for b in response.content if b.type == "text")
        return ProviderResponse(
            provider=self.name,
            model=response.model or model,
            text=text,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=(time.perf_counter() - started) * 1000,
        )
