"""Builds the LLMGateway from settings. The only place that knows about concrete adapters."""

from __future__ import annotations

import logging
from collections.abc import Callable

from research_team.config import ProviderName, Settings
from research_team.llm.base import LLMProvider
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.llm.pricing import PriceTable
from research_team.llm.types import ModelTier
from research_team.observability.tracing import Tracer

logger = logging.getLogger(__name__)


def _openai(settings: Settings) -> LLMProvider | None:
    if settings.openai_api_key is None:
        return None
    from research_team.llm.adapters.openai_adapter import OpenAIProvider

    return OpenAIProvider(
        api_key=settings.openai_api_key.get_secret_value(),
        models={ModelTier.STRONG: settings.openai_model_strong, ModelTier.FAST: settings.openai_model_fast},
        timeout_seconds=settings.llm_timeout_seconds,
        base_url=settings.openai_base_url,
    )


def _anthropic(settings: Settings) -> LLMProvider | None:
    if settings.anthropic_api_key is None:
        return None
    from research_team.llm.adapters.anthropic_adapter import AnthropicProvider

    return AnthropicProvider(
        api_key=settings.anthropic_api_key.get_secret_value(),
        models={ModelTier.STRONG: settings.anthropic_model_strong, ModelTier.FAST: settings.anthropic_model_fast},
        timeout_seconds=settings.llm_timeout_seconds,
    )


def _gemini(settings: Settings) -> LLMProvider | None:
    if settings.google_gemini_api_key is None:
        return None
    from research_team.llm.adapters.gemini_adapter import GeminiProvider

    return GeminiProvider(
        api_key=settings.google_gemini_api_key.get_secret_value(),
        models={ModelTier.STRONG: settings.gemini_model_strong, ModelTier.FAST: settings.gemini_model_fast},
        timeout_seconds=settings.llm_timeout_seconds,
    )


# Registry: a new provider = one builder function + one entry here (open/closed).
PROVIDER_BUILDERS: dict[ProviderName, Callable[[Settings], LLMProvider | None]] = {
    "openai": _openai,
    "anthropic": _anthropic,
    "gemini": _gemini,
}


def build_gateway(settings: Settings, tracer: Tracer) -> LLMGateway:
    providers = []
    for name in settings.llm_provider_order:
        provider = PROVIDER_BUILDERS[name](settings)
        if provider is None:
            logger.warning("LLM provider %r has no API key configured: skipped", name)
        else:
            providers.append(provider)
    if not providers:
        logger.error("No LLM providers configured: runs will fail until keys are added to .env")
    return LLMGateway(
        providers=providers,
        pricing=PriceTable.load(settings.pricing_file),
        tracer=tracer,
        policy=GatewayPolicy(
            max_retries=settings.llm_max_retries,
            timeout_seconds=settings.llm_timeout_seconds,
            requests_per_minute=settings.llm_requests_per_minute,
            max_concurrency=settings.llm_max_concurrency,
            breaker_failure_threshold=settings.circuit_breaker_failure_threshold,
            breaker_cooldown_seconds=settings.circuit_breaker_cooldown_seconds,
        ),
    )
