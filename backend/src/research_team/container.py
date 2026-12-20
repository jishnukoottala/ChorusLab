"""Composition root: builds every component from Settings (the only place that wires concretes)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta

import httpx
from langgraph.types import Checkpointer

from research_team import __version__
from research_team.agents.deps import AgentConfig, AgentDeps
from research_team.config import Settings
from research_team.content_policy import ContentPolicy
from research_team.core.context import RunContext
from research_team.core.errors import ToolError
from research_team.core.spend import SpendCeilings
from research_team.cost_estimate import CostEstimator
from research_team.credits import CreditPolicy, CreditService
from research_team.events import RunEventBus
from research_team.graph.builder import build_graph
from research_team.input_gate import InputGate
from research_team.llm.factory import build_gateway
from research_team.llm.gateway import LLMGateway
from research_team.llm.pricing import PriceTable
from research_team.llm.types import parse_route
from research_team.observability.tracing import Tracer, build_tracer
from research_team.persistence.repository import RunRepository, create_engine
from research_team.service import FollowupPolicy, RunService
from research_team.source_quality import SourceQuality
from research_team.tools.fetch import HttpPageFetcher, PageFetcher
from research_team.tools.instrument import ToolInstrumentation
from research_team.tools.search import SearchProvider, SearchResult, TavilySearch

logger = logging.getLogger(__name__)
USER_AGENT = f"MultiAgentResearchTeam/{__version__} (+https://github.com/; research bot)"
# Checkpoint connections are short (one read or write per graph step); parallel researchers share a few.
CHECKPOINT_POOL_MAX_SIZE = 10


class UnconfiguredSearch:
    """Fails loudly per call instead of crashing the app when TAVILY_API_KEY is missing."""

    name = "tavily_search"

    async def search(
        self, query: str, max_results: int, *,
        include_domains: tuple[str, ...] = (), exclude_domains: tuple[str, ...] = (),
    ) -> list[SearchResult]:
        raise ToolError(self.name, "TAVILY_API_KEY is not configured")


@dataclass(frozen=True)
class ContainerOverrides:
    """Test seam: swap external dependencies without monkeypatching."""

    gateway: LLMGateway | None = None
    search: SearchProvider | None = None
    fetcher: PageFetcher | None = None
    tracer: Tracer | None = None
    checkpointer: Checkpointer | None = None
    # Decorate the real fetcher (for example to record fetched pages) without re-wiring it.
    wrap_fetcher: Callable[[PageFetcher], PageFetcher] | None = None


@dataclass
class Container:
    settings: Settings
    repository: RunRepository
    bus: RunEventBus
    gateway: LLMGateway
    search: SearchProvider
    service: RunService
    gate: InputGate
    estimator: CostEstimator
    credits: CreditService

    @property
    def search_configured(self) -> bool:
        return not isinstance(self.search, UnconfiguredSearch)


@asynccontextmanager
async def open_checkpointer(settings: Settings) -> AsyncIterator[Checkpointer]:
    if settings.is_sqlite:
        from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

        # Separate file from the domain DB: avoids SQLite writer-lock contention.
        db_path = settings.database_url.split("///", 1)[-1]
        path = db_path.replace(".db", ".checkpoints.db") if db_path.endswith(".db") else ":memory:"
        async with AsyncSqliteSaver.from_conn_string(path) as saver:
            yield saver
    else:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg import AsyncConnection
        from psycopg.rows import DictRow, dict_row
        from psycopg_pool import AsyncConnectionPool

        # A pool, not AsyncPostgresSaver.from_conn_string: that opens ONE connection for the life of the API, so
        # after any database restart (deploy, maintenance, a free tier's compute suspend) every run failed with
        # AdminShutdown until the API was restarted. `check` tests each connection before handing it out and
        # replaces a dead one. The kwargs are the ones from_conn_string sets (autocommit, no server-side
        # prepared statements, dict rows), which the saver relies on.
        async with AsyncConnectionPool[AsyncConnection[DictRow]](
            settings.checkpoint_dsn,
            min_size=1,
            max_size=CHECKPOINT_POOL_MAX_SIZE,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
            check=AsyncConnectionPool.check_connection,
            open=False,
        ) as pool:
            pg_saver = AsyncPostgresSaver(pool)
            await pg_saver.setup()
            yield pg_saver


@asynccontextmanager
async def open_container(settings: Settings, overrides: ContainerOverrides | None = None) -> AsyncIterator[Container]:
    overrides = overrides or ContainerOverrides()
    # First, so that a broken policy fails before any connection is opened.
    content_policy = ContentPolicy.load(settings.content_policy_file)
    source_quality = SourceQuality.load(settings.source_quality_file)
    async with AsyncExitStack() as stack:
        tracer = overrides.tracer or build_tracer(
            settings.langfuse_public_key.get_secret_value() if settings.langfuse_public_key else None,
            settings.langfuse_secret_key.get_secret_value() if settings.langfuse_secret_key else None,
            settings.langfuse_host, settings.app_env,
        )
        http = await stack.enter_async_context(httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT}, follow_redirects=False,
            limits=httpx.Limits(max_connections=50),
        ))
        pricing = PriceTable.load(settings.pricing_file)
        estimator = CostEstimator.load(settings.cost_profile_file, pricing)
        gateway = overrides.gateway or build_gateway(settings, tracer)
        search: SearchProvider = overrides.search or (
            TavilySearch(settings.tavily_api_key.get_secret_value(), http,
                         timeout=settings.tool_timeout_seconds, attempts=settings.tool_max_retries)
            if settings.tavily_api_key else UnconfiguredSearch()
        )
        fetcher = overrides.fetcher or HttpPageFetcher(
            http, timeout=settings.tool_timeout_seconds, attempts=settings.tool_max_retries,
            max_bytes=settings.max_download_bytes, max_chars=settings.max_page_chars,
        )
        if overrides.wrap_fetcher is not None:
            fetcher = overrides.wrap_fetcher(fetcher)
        engine = create_engine(settings.database_url)
        stack.push_async_callback(engine.dispose)
        repository = RunRepository(engine)
        bus = RunEventBus(repository)
        checkpointer = overrides.checkpointer or await stack.enter_async_context(open_checkpointer(settings))
        tools = ToolInstrumentation(tracer, pricing)
        agent_config = AgentConfig(
            max_sub_questions=settings.max_sub_questions,
            search_results_per_query=settings.search_results_per_query,
            max_sources_per_question=settings.max_sources_per_question,
            plan_max_rounds=settings.plan_max_rounds,
            critic_route=parse_route(settings.critic_route),
            planner_route=parse_route(settings.planner_route),
            verifier_route=parse_route(settings.verifier_route),
            source_quality=source_quality,
        )

        def deps_factory(ctx: RunContext, config: AgentConfig) -> AgentDeps:
            return AgentDeps(gateway=gateway, search=search, fetcher=fetcher, tools=tools,
                             tracer=tracer, ctx=ctx, config=config)

        credits = CreditService(repository, CreditPolicy(
            settings.welcome_credits, settings.user_min_run_credits, settings.user_max_run_credits))
        service = RunService(
            credits=credits, repository=repository, bus=bus, graph=build_graph(checkpointer), deps_factory=deps_factory,
            agent_config=agent_config, tracer=tracer, max_concurrent_runs=settings.max_concurrent_runs,
            spend_ceilings=SpendCeilings(settings.max_daily_cost_usd, settings.max_monthly_cost_usd,
                                          settings.max_user_daily_cost_usd),
            blocked_domains=tuple(settings.blocked_domains),
            plan_approval_ttl=timedelta(hours=settings.plan_approval_ttl_hours),
            followup=FollowupPolicy(settings.followup_max_rounds, settings.followup_max_cost_usd,
                                    settings.max_steps, settings.max_tokens),
        )
        orphaned = await repository.mark_orphaned_runs_interrupted()
        if orphaned:
            logger.warning("Marked %d orphaned run(s) as interrupted (resumable)", orphaned)
        if expired := await service.expire_overdue_plans():
            logger.info("Expired %d plan(s) left unanswered past PLAN_APPROVAL_TTL_HOURS", expired)
        stack.push_async_callback(service.shutdown)  # LIFO: runs before engine/http close
        yield Container(settings, repository, bus, gateway, search, service, InputGate(content_policy), estimator,
                        credits)
        tracer.flush()
