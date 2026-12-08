"""Gemini adapter exercised through a mock httpx transport (no network, no key)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from research_team.llm.adapters.gemini_adapter import THINKING_HEADROOM_TOKENS, GeminiProvider
from research_team.llm.base import ProviderError, ProviderErrorKind
from research_team.llm.types import LLMRequest, Message, ModelTier

MODELS = {ModelTier.STRONG: "strong-model", ModelTier.FAST: "fast-model"}
SECRET = "AIza-super-secret"


class Verdict(BaseModel):
    ok: bool
    reason: str


class Recorder:
    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self._responses = list(responses)
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def body(self) -> dict[str, Any]:
        return json.loads(self.requests[-1].content)  # type: ignore[no-any-return]

    def provider(self) -> GeminiProvider:
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
        return GeminiProvider(SECRET, MODELS, timeout_seconds=5, http_client=client)


def reply(text: str = "hello", finish: str = "STOP", **usage: int) -> httpx.Response:
    counts = {"promptTokenCount": 12, "candidatesTokenCount": 7, **usage}
    candidate = {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}
    return httpx.Response(200, json={"candidates": [candidate], "usageMetadata": counts,
                                     "modelVersion": "strong-model-001"})


def req(schema: type[BaseModel] | None = None, temperature: float | None = None) -> LLMRequest:
    return LLMRequest(purpose="critic.verify", tier=ModelTier.STRONG, system="be strict",
                      messages=(Message("user", "check this"), Message("assistant", "ok"), Message("user", "again")),
                      response_schema=schema, temperature=temperature, max_output_tokens=500)


async def test_request_shape_and_secret_handling() -> None:
    rec = Recorder(reply())
    await rec.provider().complete(req(Verdict, temperature=0.2), "strong-model")
    sent = rec.requests[0]
    assert sent.url.path.endswith("/models/strong-model:generateContent")
    assert sent.headers["x-goog-api-key"] == SECRET
    assert SECRET not in str(sent.url), "the key must travel in a header, never in the URL"
    body = rec.body
    assert body["systemInstruction"] == {"parts": [{"text": "be strict"}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    config = body["generationConfig"]
    assert config["maxOutputTokens"] == 500 + THINKING_HEADROOM_TOKENS
    assert config["temperature"] == 0.2
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"]["required"] == ["ok", "reason"]


async def test_plain_text_request_sends_no_schema() -> None:
    rec = Recorder(reply())
    await rec.provider().complete(req(), "strong-model")
    assert "responseJsonSchema" not in rec.body["generationConfig"]
    assert "temperature" not in rec.body["generationConfig"]


async def test_thinking_tokens_are_billed_as_output_and_thought_parts_are_dropped() -> None:
    parts = [{"text": "private reasoning", "thought": True}, {"text": '{"ok": true}'}]
    candidate = {"content": {"parts": parts}, "finishReason": "STOP"}
    rec = Recorder(httpx.Response(200, json={
        "candidates": [candidate],
        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 20, "thoughtsTokenCount": 129}}))
    out = await rec.provider().complete(req(), "strong-model")
    assert (out.text, out.tokens_in, out.tokens_out) == ('{"ok": true}', 10, 149)
    assert out.model == "strong-model", "falls back to the requested model when the API omits modelVersion"


async def test_reports_the_resolved_model_version() -> None:
    out = await Recorder(reply()).provider().complete(req(), "strong-model")
    assert out.model == "strong-model-001"


@pytest.mark.parametrize(("status", "kind", "retryable"), [
    (429, ProviderErrorKind.RATE_LIMIT, True),
    (503, ProviderErrorKind.SERVER, True),
    (403, ProviderErrorKind.AUTH, False),
    (404, ProviderErrorKind.BAD_REQUEST, False),
])
async def test_http_errors_are_classified(status: int, kind: ProviderErrorKind, retryable: bool) -> None:
    rec = Recorder(httpx.Response(status, json={"error": {"message": "nope"}}, headers={"retry-after": "3"}))
    with pytest.raises(ProviderError) as caught:
        await rec.provider().complete(req(), "strong-model")
    assert (caught.value.kind, caught.value.retryable, caught.value.status) == (kind, retryable, status)
    assert "nope" in str(caught.value)
    assert caught.value.retry_after == 3.0


async def test_non_json_error_body_does_not_crash_classification() -> None:
    rec = Recorder(httpx.Response(502, text="<html>bad gateway</html>"))
    with pytest.raises(ProviderError) as caught:
        await rec.provider().complete(req(), "strong-model")
    assert caught.value.kind is ProviderErrorKind.SERVER


@pytest.mark.parametrize(("exc", "kind"), [
    (httpx.ConnectTimeout("slow"), ProviderErrorKind.TIMEOUT),
    (httpx.ConnectError("connection refused"), ProviderErrorKind.CONNECTION),
])
async def test_transport_failures_are_classified(exc: Exception, kind: ProviderErrorKind) -> None:
    with pytest.raises(ProviderError) as caught:
        await Recorder(exc).provider().complete(req(), "strong-model")
    assert caught.value.kind is kind and caught.value.retryable


async def test_truncated_output_is_invalid_and_keeps_token_counts() -> None:
    rec = Recorder(reply('{"ok"', finish="MAX_TOKENS", thoughtsTokenCount=900))
    with pytest.raises(ProviderError) as caught:
        await rec.provider().complete(req(), "strong-model")
    assert caught.value.kind is ProviderErrorKind.INVALID_OUTPUT
    assert (caught.value.tokens_in, caught.value.tokens_out) == (12, 907), "failed calls still cost money"


async def test_safety_stop_and_blocked_prompt_are_invalid_output() -> None:
    blocked = httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})
    for response in (reply(finish="SAFETY"), blocked):
        with pytest.raises(ProviderError) as caught:
            await Recorder(response).provider().complete(req(), "strong-model")
        assert caught.value.kind is ProviderErrorKind.INVALID_OUTPUT
