"""Provider-neutral LLM request/response types.

Every provider receives the *same* LLMRequest. That is what makes failover safe:
the fallback model sees the identical system prompt, history and output schema.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel


class ModelTier(StrEnum):
    STRONG = "strong"  # planner, writer, critic
    FAST = "fast"  # researchers (high volume, cheaper)


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class LLMRequest:
    purpose: str  # e.g. "planner.plan": used for tracing and events
    tier: ModelTier
    system: str
    messages: tuple[Message, ...]
    response_schema: type[BaseModel] | None = None
    max_output_tokens: int = 2_000
    temperature: float | None = None  # None = provider default (some models reject it)

    def with_messages(self, *extra: Message) -> LLMRequest:
        return LLMRequest(
            purpose=self.purpose,
            tier=self.tier,
            system=self.system,
            messages=self.messages + extra,
            response_schema=self.response_schema,
            max_output_tokens=self.max_output_tokens,
            temperature=self.temperature,
        )

    @property
    def prompt_chars(self) -> int:
        return len(self.system) + sum(len(m.content) for m in self.messages)


@dataclass(frozen=True)
class ProviderResponse:
    """Raw output of one provider call. `text` holds JSON when a schema was requested."""

    provider: str
    model: str
    text: str
    tokens_in: int
    tokens_out: int
    latency_ms: float


@dataclass(frozen=True)
class AttemptRecord:
    provider: str
    model: str
    ok: bool
    error_kind: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class LLMResult:
    provider: str
    model: str
    text: str
    parsed: BaseModel | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    attempts: tuple[AttemptRecord, ...] = field(default_factory=tuple)

    @property
    def used_fallback(self) -> bool:
        return any(not a.ok for a in self.attempts)

    def value(self) -> Any:
        return self.parsed if self.parsed is not None else self.text
