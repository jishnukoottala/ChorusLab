"""Follow-up rounds on a finished report (ADR-009, FR-20): the gap planner, and the writer's revision for a request.

The person's request has already passed the input gate; here it is wrapped as user input in every prompt.
"""

from __future__ import annotations

from research_team.agents.deps import AgentDeps
from research_team.agents.planner import PLANNER_MAX_OUTPUT_TOKENS
from research_team.agents.prompts import load_prompt
from research_team.agents.schemas import (
    MAX_GAP_QUESTIONS,
    MAX_OUTLINE_ITEM_CHARS,
    MAX_OUTLINE_ITEMS,
    MAX_QUERIES_PER_QUESTION,
    MAX_QUERY_CHARS,
    MAX_QUESTION_CHARS,
    MAX_RATIONALE_CHARS,
    DraftReport,
    FollowupRequest,
    GapPlan,
    ResearchPlan,
    SubQuestion,
)
from research_team.agents.writer import renumber_claims
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_user_input


def render_request(request: FollowupRequest) -> str:
    """The person's request as one block of user input (every part they wrote, labelled)."""
    lines = [f"Missing question: {q}" for q in request.missing_questions]
    lines += [f"Wanted section: {s}" for s in request.missing_sections]
    if request.angle:
        lines.append(f"Different angle: {request.angle}")
    if request.note:
        lines.append(f"Note: {request.note}")
    return wrap_user_input("followup_request", "\n".join(lines))


def render_gap_plan(gap: GapPlan) -> str:
    """The approved gap plan, for the writer. Model-written from the person's request, so wrapped as user input."""
    lines = [f"{sq.id}: {sq.question}" for sq in gap.sub_questions]
    lines.append("Sections to change: " + ("; ".join(gap.sections_to_change) or "none"))
    lines.append("Sections to add: " + ("; ".join(gap.new_sections) or "none"))
    return wrap_user_input("outline", "\n".join(lines))


async def plan_followup(
    deps: AgentDeps, topic: str, plan: ResearchPlan, headings: list[str], request: FollowupRequest, first_id: int
) -> GapPlan:
    """One cheap planner call: the request becomes at most MAX_GAP_QUESTIONS new questions with searches."""
    done = "\n".join(f"{sq.id}: {sq.question}" for sq in plan.sub_questions) or "(none)"
    message = "\n\n".join([
        f"Research topic:\n{wrap_user_input('topic', topic)}",
        f"Questions already researched:\n{done}",
        f"Report sections:\n{wrap_user_input('outline', '; '.join(headings) or '(none)')}",
        f"The person's request:\n{render_request(request)}",
    ])
    llm_request = LLMRequest(
        purpose="planner.followup",
        tier=ModelTier.STRONG,
        system=load_prompt("planner_followup", today=deps.ctx.today, MAX_GAP_QUESTIONS=MAX_GAP_QUESTIONS),
        messages=(Message("user", message),),
        response_schema=GapPlan,
        max_output_tokens=PLANNER_MAX_OUTPUT_TOKENS,
        route=deps.config.planner_route,
    )
    gap, _ = await deps.gateway.structured(llm_request, GapPlan, deps.ctx)
    return normalize_gap_plan(gap, first_id)


def normalize_gap_plan(gap: GapPlan, first_id: int) -> GapPlan:
    """Limits in code (NFR-01): at most MAX_GAP_QUESTIONS questions with ids g<first_id>, g<first_id+1>, ... so ids
    stay unique across rounds; text truncated like a model-written plan."""
    questions = []
    for offset, sq in enumerate(gap.sub_questions[:MAX_GAP_QUESTIONS]):
        question = sq.question.strip()[:MAX_QUESTION_CHARS]
        if not question:
            continue
        queries = [q.strip()[:MAX_QUERY_CHARS] for q in sq.search_queries if q.strip()][:MAX_QUERIES_PER_QUESTION]
        questions.append(SubQuestion(id=f"g{first_id + offset}", question=question,
                                     search_queries=queries or [question[:MAX_QUERY_CHARS]],
                                     rationale=sq.rationale[:MAX_RATIONALE_CHARS]))

    def headings(items: list[str]) -> list[str]:
        return [h.strip()[:MAX_OUTLINE_ITEM_CHARS] for h in items if h.strip()][:MAX_OUTLINE_ITEMS]

    return GapPlan(sub_questions=questions, sections_to_change=headings(gap.sections_to_change),
                   new_sections=headings(gap.new_sections))


async def write_followup(
    deps: AgentDeps, topic: str, previous: DraftReport, evidence_block: str, gap: GapPlan, request: FollowupRequest,
    brief: str | None = None,
) -> DraftReport:
    """The writer revises the finished draft for the request, with the NEW evidence only (the previous draft already
    carries the old claims and their quotes), so the prompt stays small."""
    message = "\n\n".join([
        f"Topic: {wrap_user_input('topic', topic)}",
        *([brief] if brief else []),
        f"Previous draft (JSON):\n{previous.model_dump_json()}",
        f"Follow-up request:\n{render_request(request)}",
        f"Approved follow-up plan:\n{render_gap_plan(gap)}",
        f"New evidence:\n{evidence_block}",
    ])
    llm_request = LLMRequest(
        purpose="writer.followup",
        tier=ModelTier.STRONG,
        system=load_prompt("writer", today=deps.ctx.today),
        messages=(Message("user", message),),
        response_schema=DraftReport,
        max_output_tokens=4_000,
    )
    draft, _ = await deps.gateway.structured(llm_request, DraftReport, deps.ctx)
    return renumber_claims(draft)
