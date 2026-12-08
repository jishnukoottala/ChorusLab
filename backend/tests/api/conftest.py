from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr

from research_team.api.app import create_app
from research_team.config import Settings
from research_team.container import ContainerOverrides
from research_team.llm.gateway import GatewayPolicy, LLMGateway
from research_team.observability.tracing import NoopTracer
from research_team.tools.fetch import PageFetcher
from tests.agent_fakes import FakeFetcher, FakeSearch, research_llm
from tests.fakes import PRICING, FakeProvider
from tests.migrations_util import migrate, reset

# Opt-in: run the API tests against a real PostgreSQL (CI's postgres job). Each test starts from an empty schema.
POSTGRES_URL = os.environ.get("TEST_DATABASE_URL")

TOKEN = "test-token-123"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@dataclass
class Api:
    client: httpx.AsyncClient
    provider: FakeProvider
    search: FakeSearch
    database_url: str
    app: Any = None

    def client_for(self, token: str | None = None, address: str = "127.0.0.1") -> httpx.AsyncClient:
        """A client that authenticates with `token` (none = anonymous) and appears to come from `address`."""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        transport = httpx.ASGITransport(app=self.app, client=(address, 50_000))
        return httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers)

    async def wait_for(self, run_id: str, *statuses: str, timeout: float = 10) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            run = (await self.client.get(f"/api/runs/{run_id}")).json()
            if run["status"] in statuses:
                return run  # type: ignore[no-any-return]
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError(f"run stuck in {run['status']}: {run.get('error')}")
            await asyncio.sleep(0.02)


ApiFactory = Callable[..., Any]


@pytest.fixture
async def make_api(tmp_path: Path) -> AsyncIterator[ApiFactory]:
    stacks: list[Any] = []

    async def factory(*, fetcher: PageFetcher | None = None, **settings_overrides: Any) -> Api:
        if POSTGRES_URL:  # stacks within one test share the database; the first one starts it empty
            database_url = POSTGRES_URL
            await asyncio.to_thread(reset if not stacks else migrate, database_url)
        else:
            database_url = f"sqlite+aiosqlite:///{tmp_path}/api-{len(stacks)}.db"
            await asyncio.to_thread(migrate, database_url)
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            **{
                "app_env": "test", "api_tokens": [SecretStr(TOKEN)], "database_url": database_url,
                "openai_api_key": None, "anthropic_api_key": None, "tavily_api_key": None,
                "langfuse_public_key": None, "langfuse_secret_key": None,
                **settings_overrides,  # a test may replace anything above, e.g. api_tokens
            },
        )
        provider = FakeProvider("openai", default=research_llm())
        search = FakeSearch()
        overrides = ContainerOverrides(
            gateway=LLMGateway([provider], PRICING, policy=GatewayPolicy(
                max_retries=0, requests_per_minute=100_000, breaker_failure_threshold=100)),
            search=search, fetcher=fetcher or FakeFetcher(), tracer=NoopTracer(), checkpointer=InMemorySaver(),
        )
        app = create_app(settings, overrides)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=AUTH)
        stacks.append((lifespan, client))
        return Api(client, provider, search, database_url, app)

    yield factory
    for lifespan, client in reversed(stacks):
        await client.aclose()
        await lifespan.__aexit__(None, None, None)
