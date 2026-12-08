"""Planner agent (FR-01)."""

from __future__ import annotations

from research_team.agents.deps import AgentDeps
from research_team.agents.prompts import load_prompt
from research_team.agents.schemas import (
    MAX_OUTLINE_ITEM_CHARS,
    MAX_OUTLINE_ITEMS,
    MAX_QUERIES_PER_QUESTION,
    MAX_QUERY_CHARS,
    MAX_QUESTION_CHARS,
    MAX_RATIONALE_CHARS,
    ResearchPlan,
    SubQuestion,
)
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_user_input


async def create_plan(deps: AgentDeps, topic: str) -> ResearchPlan:
    request = LLMRequest(
        purpose="planner.plan",
        tier=ModelTier.STRONG,
        system=load_prompt("planner", MAX_SUB_QUESTIONS=deps.config.max_sub_questions),
        messages=(Message("user", f"Research topic:\n{wrap_user_input('topic', topic)}"),),
        response_schema=ResearchPlan,
        max_output_tokens=1_500,
    )
    plan, _ = await deps.gateway.structured(request, ResearchPlan, deps.ctx)
    return normalize_plan(plan, deps.config.max_sub_questions)


def normalize_plan(plan: ResearchPlan, max_sub_questions: int) -> ResearchPlan:
    """Enforce limits in code, never trust the model to obey them (NFR-01). Over-long text is truncated here;
    a person's over-long edit never gets this far (the input gate rejects it)."""
    sub_questions = []
    for index, sq in enumerate(plan.sub_questions[:max_sub_questions], start=1):
        question = sq.question.strip()[:MAX_QUESTION_CHARS]
        queries = [q.strip()[:MAX_QUERY_CHARS] for q in sq.search_queries if q.strip()][:MAX_QUERIES_PER_QUESTION]
        sub_questions.append(SubQuestion(
            id=f"q{index}", question=question, search_queries=queries or [question[:MAX_QUERY_CHARS]],
            rationale=sq.rationale[:MAX_RATIONALE_CHARS],
        ))
    if not sub_questions:
        raise ValueError("Plan contains no sub-questions")
    outline = [item.strip()[:MAX_OUTLINE_ITEM_CHARS] for item in plan.report_outline[:MAX_OUTLINE_ITEMS]]
    return ResearchPlan(sub_questions=sub_questions, report_outline=outline)
