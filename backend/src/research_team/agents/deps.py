"""Dependency bundle injected into agents and graph nodes (via LangGraph Runtime.context)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from pydantic import BaseModel

from research_team.core.context import RunContext
from research_team.llm.gateway import LLMGateway
from research_team.llm.types import RouteStep
from research_team.observability.tracing import Tracer
from research_team.tools.fetch import PageFetcher
from research_team.tools.instrument import ToolInstrumentation
from research_team.tools.search import SearchProvider

DEFAULT_PLAN_MAX_ROUNDS = 3


@dataclass(frozen=True)
class AgentConfig:
    max_sub_questions: int = 5
    search_results_per_query: int = 5
    max_sources_per_question: int = 4
    require_plan_approval: bool = False
    plan_max_rounds: int = DEFAULT_PLAN_MAX_ROUNDS  # planner revisions per run during plan review (ADR-008)
    single_agent_max_searches: int = 4
    critic_route: tuple[RouteStep, ...] = ()  # empty = the normal provider order
    planner_route: tuple[RouteStep, ...] = ()  # empty = the normal provider order


@dataclass
class AgentDeps:
    gateway: LLMGateway
    search: SearchProvider
    fetcher: PageFetcher
    tools: ToolInstrumentation
    tracer: Tracer
    ctx: RunContext
    config: AgentConfig


class Source(BaseModel):
    """A fetched page. `text` is untrusted web content."""

    id: str
    url: str
    title: str
    text: str
    sub_question_id: str
    # Always empty for a source kept in a run since T-64 (a flagged page is excluded before it becomes a Source).
    # The field stays so runs recorded earlier, and the evaluation records, still load.
    injection_flags: list[str] = []


def source_id_for(url: str) -> str:
    """Stable id derived from the URL: parallel researchers need no shared counter."""
    return "S" + hashlib.sha1(url.encode(), usedforsecurity=False).hexdigest()[:6]
