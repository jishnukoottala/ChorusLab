"""Planner agent (FR-01), and its revision after a person reviews the plan (FR-09, ADR-008)."""

from __future__ import annotations

from dataclasses import dataclass, field

from research_team.agents.deps import AgentDeps
from research_team.agents.intent import apply_outline, planner_brief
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

PLANNER_MAX_OUTPUT_TOKENS = 1_500


async def create_plan(
    deps: AgentDeps, topic: str, intent: str | None = None, audience: str | None = None, note: str | None = None
) -> ResearchPlan:
    """The intent steers the questions through a guidance line and fixes the outline's lead and tail sections in code
    (ADR-009 part C)."""
    request = LLMRequest(
        purpose="planner.plan",
        tier=ModelTier.STRONG,
        system=load_prompt("planner", today=deps.ctx.today, MAX_SUB_QUESTIONS=deps.config.max_sub_questions),
        messages=(Message("user", "\n\n".join(filter(None, [
            f"Research topic:\n{wrap_user_input('topic', topic)}", planner_brief(intent, audience, note)]))),),
        response_schema=ResearchPlan,
        max_output_tokens=PLANNER_MAX_OUTPUT_TOKENS,
        route=deps.config.planner_route,
    )
    plan, _ = await deps.gateway.structured(request, ResearchPlan, deps.ctx)
    return with_intent_outline(normalize_plan(plan, deps.config.max_sub_questions), intent)


def with_intent_outline(plan: ResearchPlan, intent: str | None) -> ResearchPlan:
    return plan.model_copy(update={"report_outline": apply_outline(plan.report_outline, intent)})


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


@dataclass(frozen=True)
class PlanChanges:
    """What a revision changed, by the ids of the revised plan (`q1`, ...). Feeds the `plan_revised` event and the
    "Updated by planner" marks on the review card."""

    added: list[str] = field(default_factory=list)
    reworded: list[str] = field(default_factory=list)  # same question, new wording or new searches
    dropped: int = 0
    outline_changed: bool = False

    @property
    def updated(self) -> list[str]:
        return sorted(self.added + self.reworded, key=lambda qid: int(qid[1:]))


def _render_plan(plan: ResearchPlan) -> str:
    lines = [f"{sq.id}: {sq.question} | searches: {'; '.join(sq.search_queries)}" for sq in plan.sub_questions]
    lines.append("Outline: " + " / ".join(plan.report_outline))
    return "\n".join(lines)


def _revision_message(
    topic: str, current: ResearchPlan, edits: ResearchPlan | None, feedback: str | None, brief: str
) -> str:
    """Person-written text (the edited plan, the note) is wrapped as user input; the guidance lines are ours."""
    parts = [f"Research topic:\n{wrap_user_input('topic', topic)}", *([brief] if brief else []),
             f"The plan you wrote earlier:\n{_render_plan(current)}"]
    if edits is not None:
        before = {sq.id: sq for sq in current.sub_questions}
        kept = [sq for sq in edits.sub_questions if sq.id in before]
        added = [sq.id for sq in edits.sub_questions if sq.id not in before]
        removed = [qid for qid in before if qid not in {sq.id for sq in edits.sub_questions}]
        # Computed in code, so a reworded question gets fresh searches even if the person left the old ones in place.
        stale = [sq.id for sq in kept
                 if sq.question != before[sq.id].question and sq.search_queries == before[sq.id].search_queries]
        parts.append(f"The person's edited plan:\n{wrap_user_input('plan_edit', _render_plan(edits))}")
        parts.append(f"Questions the person added (keep them): {', '.join(added) or 'none'}")
        parts.append(f"Questions the person removed (do not bring them back): {', '.join(removed) or 'none'}")
        parts.append(f"Questions reworded without new searches (write fresh searches): {', '.join(stale) or 'none'}")
    if feedback:
        parts.append(f"The person's note:\n{wrap_user_input('note', feedback)}")
    return "\n\n".join(parts)


async def revise_plan(
    deps: AgentDeps, topic: str, current: ResearchPlan, edits: ResearchPlan | None, feedback: str | None,
    intent: str | None = None, audience: str | None = None, note: str | None = None,
) -> tuple[ResearchPlan, PlanChanges]:
    """One planner round: the person's edits and note go back to the planner, and code makes sure the person wins."""
    request = LLMRequest(
        purpose="planner.revise",
        tier=ModelTier.STRONG,
        system=load_prompt("planner_revise", today=deps.ctx.today, MAX_SUB_QUESTIONS=deps.config.max_sub_questions),
        messages=(Message("user", _revision_message(topic, current, edits, feedback,
                                                    planner_brief(intent, audience, note))),),
        response_schema=ResearchPlan,
        max_output_tokens=PLANNER_MAX_OUTPUT_TOKENS,
        route=deps.config.planner_route,
    )
    proposed, _ = await deps.gateway.structured(request, ResearchPlan, deps.ctx)
    if edits is not None:
        proposed = keep_person_edits(proposed, current, edits, deps.config.max_sub_questions)
    revised = with_intent_outline(normalize_plan(proposed, deps.config.max_sub_questions), intent)
    return revised, describe_changes(current, proposed, revised)


def keep_person_edits(
    proposed: ResearchPlan, current: ResearchPlan, edits: ResearchPlan, max_sub_questions: int
) -> ResearchPlan:
    """The person decides what is researched (ADR-008): a question they removed stays out, a question they added
    stays in (their version, if the planner dropped it), and the planner's own additions go first when over the cap."""
    before = {sq.id for sq in current.sub_questions}
    wanted = {sq.id for sq in edits.sub_questions}
    questions = [sq for sq in proposed.sub_questions if not (sq.id in before and sq.id not in wanted)]
    present = {sq.id for sq in questions}
    questions += [sq for sq in edits.sub_questions if sq.id not in before and sq.id not in present]
    while len(questions) > max_sub_questions:
        extra = next((i for i in range(len(questions) - 1, -1, -1) if questions[i].id not in wanted), None)
        questions.pop(len(questions) - 1 if extra is None else extra)
    return ResearchPlan(sub_questions=questions, report_outline=proposed.report_outline)


def describe_changes(current: ResearchPlan, proposed: ResearchPlan, revised: ResearchPlan) -> PlanChanges:
    """Compare by the ids the planner was given (before renumbering), report by the ids of the revised plan."""
    before = {sq.id: sq for sq in current.sub_questions}
    added: list[str] = []
    reworded: list[str] = []
    for old, new in zip(proposed.sub_questions, revised.sub_questions, strict=False):
        previous = before.get(old.id)
        if previous is None:
            added.append(new.id)
        elif (previous.question, previous.search_queries) != (new.question, new.search_queries):
            reworded.append(new.id)
    kept = {old.id for old in proposed.sub_questions[: len(revised.sub_questions)]}
    return PlanChanges(added, reworded, len(before.keys() - kept), revised.report_outline != current.report_outline)
