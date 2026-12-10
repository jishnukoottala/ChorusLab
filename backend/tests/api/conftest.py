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
    lifespan: Any = None

    async def stop(self) -> None:
        """Shut this stack down as a server stop would (in-flight runs become 'interrupted'); idempotent."""
        if self.lifespan is not None:
            await self.client.aclose()
            await self.lifespan.__aexit__(None, None, None)
            self.lifespan = None

    def client_for(self, token: str | None = None, address: str = "127.0.0.1") -> httpx.AsyncClient:
        """A client that authenticates with `token` (none = anonymous) and appears to come from `address`."""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        transport = httpx.ASGITransport(app=self.app, client=(address, 50_000))
        return httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers)

    async def wait_for(
        self, run_id: str, *statuses: str, timeout: float = 10, after_round: int = 0
    ) -> dict[str, Any]:
        """Poll until the run reaches one of `statuses` (and, when paused for review, at least plan round
        `after_round`: a revise sets the status to running only once its task starts)."""
        deadline = asyncio.get_running_loop().time() + timeout
        service = self.app.state.container.service
        while True:
            response = await self.client.get(f"/api/runs/{run_id}")
            if response.status_code == 429:  # polling hit the per-minute request limit: wait it out (slow CI)
                await asyncio.sleep(1.0)
            else:
                run = response.json()
                review_round = (run.get("review") or {}).get("round", 0)
                # A run reports its new status (paused, failed, ...) just before its task ends, and approve or resume
                # refuses it until then: on a slow machine the test must wait for the task too.
                settled = run["status"] == "running" or not service.is_active(run_id)
                if run["status"] in statuses and review_round >= after_round and settled:
                    return run  # type: ignore[no-any-return]
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError(f"run {run_id} did not reach {statuses} in {timeout} s")
            await asyncio.sleep(0.05)


ApiFactory = Callable[..., Any]


@pytest.fixture
async def make_api(tmp_path: Path) -> AsyncIterator[ApiFactory]:
    stacks: list[Api] = []

    async def factory(
        *, fetcher: PageFetcher | None = None, restart_of: Api | None = None, durable_checkpoints: bool = False,
        **settings_overrides: Any,
    ) -> Api:
        """A fresh API stack. `restart_of` reuses that stack's database (a server restart); `durable_checkpoints`
        uses the real LangGraph saver for the database (SQLite file or Postgres) instead of an in-memory one."""
        if restart_of is not None:
            database_url = restart_of.database_url
        elif POSTGRES_URL:  # stacks within one test share the database; the first one starts it empty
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
                # The fake provider is named "openai": a route to a real model id would be priced as unknown.
                "planner_route": "",
                **settings_overrides,  # a test may replace anything above, e.g. api_tokens
            },
        )
        provider = FakeProvider("openai", default=research_llm())
        search = FakeSearch()
        overrides = ContainerOverrides(
            gateway=LLMGateway([provider], PRICING, policy=GatewayPolicy(
                max_retries=0, requests_per_minute=100_000, breaker_failure_threshold=100)),
            search=search, fetcher=fetcher or FakeFetcher(), tracer=NoopTracer(),
            checkpointer=None if durable_checkpoints else InMemorySaver(),
        )
        app = create_app(settings, overrides)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers=AUTH)
        api = Api(client, provider, search, database_url, app, lifespan)
        stacks.append(api)
        return api

    yield factory
    for api in reversed(stacks):
        await api.stop()
