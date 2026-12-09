"""Gemini adapter: talks to the Generative Language REST API over plain httpx (no vendor SDK)."""

from __future__ import annotations

import time
from typing import Any

import httpx

from research_team.llm.base import (
    ProviderError,
    ProviderErrorKind,
    parse_retry_after,
    status_to_kind,
)
from research_team.llm.schema import to_json_schema
from research_team.llm.types import LLMRequest, ModelTier, ProviderResponse

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
# Gemini 3 models "think" before answering and the hidden thinking tokens count against
# maxOutputTokens. Without extra room a long answer is cut off mid-JSON, so allow for it.
THINKING_HEADROOM_TOKENS = 8_192  # 2,048 cut gemini-4-hydrogen off mid-answer as the critic (2026-12-09)


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str,
        models: dict[ModelTier, str],
        timeout_seconds: float,
        base_url: str = BASE_URL,
        http_client: httpx.AsyncClient | None = None,  # injectable (tests, custom proxy/CA)
    ) -> None:
        # The key travels in a header, never in the URL, so it cannot leak into logs or errors.
        self._client = http_client or httpx.AsyncClient(timeout=timeout_seconds)
        self._headers = {"x-goog-api-key": api_key}
        self._base_url = base_url.rstrip("/")
        self._models = models

    def model_for(self, tier: ModelTier) -> str:
        return self._models[tier]

    async def complete(self, request: LLMRequest, model: str) -> ProviderResponse:
        started = time.perf_counter()
        data = await self._post(model, self._body(request))
        usage = data.get("usageMetadata", {})
        tokens_in = int(usage.get("promptTokenCount", 0))
        # Thinking tokens are billed as output, so they belong in tokens_out.
        tokens_out = int(usage.get("candidatesTokenCount", 0)) + int(usage.get("thoughtsTokenCount", 0))
        text = self._text(data, tokens_in, tokens_out)
        return ProviderResponse(
            provider=self.name,
            model=data.get("modelVersion") or model,
            text=text,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    # --- internals -----------------------------------------------------------------

    @staticmethod
    def _body(request: LLMRequest) -> dict[str, Any]:
        config: dict[str, Any] = {"maxOutputTokens": request.max_output_tokens + THINKING_HEADROOM_TOKENS}
        if request.temperature is not None:
            config["temperature"] = request.temperature
        if request.response_schema is not None:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = to_json_schema(request.response_schema)
        return {
            "systemInstruction": {"parts": [{"text": request.system}]},
            "contents": [
                {"role": "user" if m.role == "user" else "model", "parts": [{"text": m.content}]}
                for m in request.messages
            ],
            "generationConfig": config,
        }

    async def _post(self, model: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post(
                f"{self._base_url}/models/{model}:generateContent", json=body, headers=self._headers
            )
        except httpx.TimeoutException as exc:  # subclass of TransportError: keep first
            raise ProviderError(self.name, ProviderErrorKind.TIMEOUT, repr(exc)) from exc
        except httpx.TransportError as exc:
            raise ProviderError(self.name, ProviderErrorKind.CONNECTION, repr(exc)) from exc
        if response.status_code != httpx.codes.OK:
            raise ProviderError(
                self.name,
                status_to_kind(response.status_code),
                _error_message(response),
                status=response.status_code,
                retry_after=parse_retry_after(response.headers.get("retry-after")),
            )
        data: dict[str, Any] = response.json()
        return data

    def _text(self, data: dict[str, Any], tokens_in: int, tokens_out: int) -> str:
        def invalid(message: str) -> ProviderError:
            return ProviderError(
                self.name, ProviderErrorKind.INVALID_OUTPUT, message, tokens_in=tokens_in, tokens_out=tokens_out
            )

        candidates = data.get("candidates") or []
        if not candidates:  # e.g. the prompt itself was blocked
            raise invalid(f"no candidates returned: {data.get('promptFeedback', {})}")
        candidate = candidates[0]
        finish = candidate.get("finishReason", "STOP")
        if finish == "MAX_TOKENS":
            raise invalid("output truncated at max tokens")
        if finish != "STOP":
            raise invalid(f"generation stopped: {finish}")
        parts = candidate.get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))


def _error_message(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["message"])[:500]
    except (ValueError, KeyError, TypeError):
        return response.text[:500]
