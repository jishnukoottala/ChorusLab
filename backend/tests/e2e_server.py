"""Offline backend for the browser E2E tests (test-only: never imported by production code).

A real FastAPI app on a real (throwaway) SQLite database, with the LLM, search and page
fetcher replaced by the scripted fakes. Every second page is a hostile one (InjectedFetcher), so the
UI's "sources left out" banner is always exercised. The fake planner also answers the plan review's revise prompt
(`agent_fakes.revise_like_a_planner`): it keeps the person's edits, writes "fresh ..." searches for reworded questions,
and with only a note narrows the first question to the note. A small LLM delay keeps runs alive long enough for
the UI to show the live trace and for the cancel / approve flows to be exercised.

    uv run python -m tests.e2e_server --port 8765
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from research_team.api.app import create_app
from research_team.config import Settings
from research_team.container import ContainerOverrides
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.observability.tracing import NoopTracer
from tests.agent_fakes import FakeSearch, InjectedFetcher, research_llm
from tests.fakes import PRICING, FakeProvider
from tests.migrations_util import migrate

E2E_TOKEN = "e2e-token"
LLM_DELAY_SECONDS = 0.4


def build_app(database_path: Path, llm_delay: float = LLM_DELAY_SECONDS) -> FastAPI:
    database_url = f"sqlite+aiosqlite:///{database_path}"
    migrate(database_url)
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        app_env="test", api_tokens=[SecretStr(E2E_TOKEN)], database_url=database_url,
        # Trust X-Forwarded-For so a browser test can present as its own client address and exercise the
        # failed-login lockout without locking out the other tests (which arrive from the default address).
        trust_forwarded_for=True, auth_failures_per_minute=5, rate_limit_runs_per_hour=10_000,
        # The suite polls and streams from one token; the API rate limits have their own tests (tests/api).
        rate_limit_requests_per_minute=10_000,
        openai_api_key=None, anthropic_api_key=None, tavily_api_key=None,
        langfuse_public_key=None, langfuse_secret_key=None,
        planner_route="", verifier_route="",  # the fake provider is named "openai": keep its fake model and price
    )
    provider = FakeProvider("openai", default=research_llm(), delay=llm_delay)
    gateway = LLMGateway([provider], PRICING, policy=GatewayPolicy(
        max_retries=0, requests_per_minute=100_000, breaker_failure_threshold=100))
    overrides = ContainerOverrides(
        gateway=gateway, search=FakeSearch(), fetcher=InjectedFetcher(), tracer=NoopTracer(),
        checkpointer=InMemorySaver(),
    )
    return create_app(settings, overrides)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    port = parser.parse_args().port
    with tempfile.TemporaryDirectory() as directory:
        uvicorn.run(build_app(Path(directory) / "e2e.db"), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
