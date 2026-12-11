"""Adapters exercised through the real vendor SDKs with an injected mock HTTP transport.

openai>=3 / anthropic>=2 ship on `httpx2`, so respx (which patches `httpx`) can't see
them; we inject an `httpx2.AsyncClient(transport=MockTransport(...))` instead.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel

from research_team.llm.adapters.anthropic_adapter import AnthropicProvider
from research_team.llm.adapters.openai_adapter import REASONING_HEADROOM_TOKENS, OpenAIProvider
from research_team.llm.base import ProviderError, ProviderErrorKind
from research_team.llm.types import LLMRequest, Message, ModelTier

MODELS = {ModelTier.STRONG: "strong-model", ModelTier.FAST: "fast-model"}


class Verdict(BaseModel):
    ok: bool
    reason: str


class Recorder:
    """Mock transport returning scripted responses and recording request bodies."""

    def __init__(self, *responses: httpx2.Response | Exception) -> None:
        self._responses = list(responses)
        self.bodies: list[dict[str, Any]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler))


def req(schema: type[BaseModel] | None = None, temperature: float | None = None) -> LLMRequest:
    return LLMRequest(purpose="critic.verify", tier=ModelTier.STRONG, system="be strict",
                      messages=(Message("user", "check this"),), response_schema=schema,
                      temperature=temperature)


def openai_body(content: str, finish: str = "stop") -> dict[str, object]:
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": "strong-model",
            "choices": [{"index": 0, "finish_reason": finish,
                         "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19}}


def anthropic_body(content: list[dict[str, object]], stop: str = "end_turn") -> dict[str, object]:
    return {"id": "m1", "type": "message", "role": "assistant", "model": "strong-model",
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 12, "output_tokens": 7}}


def openai(rec: Recorder) -> OpenAIProvider:
    return OpenAIProvider("sk-test", MODELS, timeout_seconds=5, http_client=rec.client())


def anthropic(rec: Recorder) -> AnthropicProvider:
    return AnthropicProvider("sk-ant-test", MODELS, timeout_seconds=5, http_client=rec.client())


async def test_openai_structured_request_and_response() -> None:
    rec = Recorder(httpx2.Response(200, json=openai_body('{"ok": true, "reason": "fine"}')))
    response = await openai(rec).complete(req(Verdict, temperature=0.1), "strong-model")
    sent = rec.bodies[0]
    assert sent["messages"][0] == {"role": "system", "content": "be strict"}
    assert sent["response_format"]["json_schema"]["name"] == "Verdict"
    assert sent["temperature"] == 0.1
    assert (response.tokens_in, response.tokens_out) == (12, 7)
    assert Verdict.model_validate_json(response.text).ok


async def test_openai_leaves_room_for_reasoning_tokens() -> None:
    rec = Recorder(httpx2.Response(200, json=openai_body("hi")))
    request = req()
    await openai(rec).complete(request, "strong-model")
    assert rec.bodies[0]["max_completion_tokens"] == request.max_output_tokens + REASONING_HEADROOM_TOKENS


async def test_openai_omits_temperature_when_unset() -> None:
    rec = Recorder(httpx2.Response(200, json=openai_body("hi")))
    await openai(rec).complete(req(), "strong-model")
    assert "temperature" not in rec.bodies[0]


@pytest.mark.parametrize(("status", "kind"), [
    (429, ProviderErrorKind.RATE_LIMIT), (500, ProviderErrorKind.SERVER),
    (401, ProviderErrorKind.AUTH), (400, ProviderErrorKind.BAD_REQUEST),
])
async def test_openai_maps_http_errors(status: int, kind: ProviderErrorKind) -> None:
    rec = Recorder(httpx2.Response(status, json={"error": {"message": "nope"}},
                                   headers={"retry-after": "3"}))
    with pytest.raises(ProviderError) as info:
        await openai(rec).complete(req(), "strong-model")
    assert info.value.kind is kind and info.value.status == status
    assert info.value.retry_after == 3.0


async def test_openai_truncated_output_is_invalid_and_charged() -> None:
    rec = Recorder(httpx2.Response(200, json=openai_body("{", "length")))
    with pytest.raises(ProviderError) as info:
        await openai(rec).complete(req(), "strong-model")
    assert info.value.kind is ProviderErrorKind.INVALID_OUTPUT and info.value.tokens_in == 12


@pytest.mark.parametrize(("error", "kind"), [
    (httpx2.ConnectError("down"), ProviderErrorKind.CONNECTION),
    (httpx2.ReadTimeout("slow"), ProviderErrorKind.TIMEOUT),
])
async def test_openai_transport_errors(error: Exception, kind: ProviderErrorKind) -> None:
    with pytest.raises(ProviderError) as info:
        await openai(Recorder(error)).complete(req(), "strong-model")
    assert info.value.kind is kind


async def test_anthropic_structured_output_uses_forced_tool() -> None:
    rec = Recorder(httpx2.Response(200, json=anthropic_body(
        [{"type": "tool_use", "id": "t1", "name": "submit_result",
          "input": {"ok": False, "reason": "unsupported"}}], stop="tool_use")))
    response = await anthropic(rec).complete(req(Verdict, temperature=0.3), "strong-model")
    sent = rec.bodies[0]
    assert sent["system"] == "be strict" and "temperature" not in sent
    assert sent["tool_choice"] == {"type": "tool", "name": "submit_result"}
    assert sent["tools"][0]["input_schema"]["properties"]["reason"]["type"] == "string"
    assert Verdict.model_validate_json(response.text) == Verdict(ok=False, reason="unsupported")


async def test_anthropic_plain_text_and_overloaded_error() -> None:
    rec = Recorder(
        httpx2.Response(200, json=anthropic_body([{"type": "text", "text": "hello"}])),
        httpx2.Response(529, json={"type": "error",
                                   "error": {"type": "overloaded_error", "message": "busy"}}),
    )
    provider = anthropic(rec)
    assert (await provider.complete(req(), "strong-model")).text == "hello"
    with pytest.raises(ProviderError) as info:
        await provider.complete(req(), "strong-model")
    assert info.value.kind is ProviderErrorKind.SERVER


async def test_anthropic_missing_tool_output_is_invalid() -> None:
    rec = Recorder(httpx2.Response(200, json=anthropic_body([{"type": "text", "text": "oops"}])))
    with pytest.raises(ProviderError) as info:
        await anthropic(rec).complete(req(Verdict), "strong-model")
    assert info.value.kind is ProviderErrorKind.INVALID_OUTPUT
