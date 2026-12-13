"""The report check's one model call (ADR-009 part B, T-85, FR-18 B-5).

Cheap tier, on its own route (`VERIFIER_ROUTE`, a different vendor from the writer by default). The input is small and
never holds page text: the topic, the questions, and each section's heading with its verified claims. The caller treats
any failure as "not checked": the report is published without relevance labels and says so.
"""

from __future__ import annotations

from research_team.agents.deps import AgentDeps
from research_team.agents.prompts import load_prompt
from research_team.agents.schemas import ClaimVerdict, DraftReport, RelevanceJudgment, SubQuestion
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_user_input

MAX_CLAIMS_PER_SECTION = 12
VERIFIER_MAX_OUTPUT_TOKENS = 1_200


def render_report_outline(draft: DraftReport, verdicts: dict[str, ClaimVerdict]) -> str:
    """Sections with ids and their supported claims only: the check judges verified content."""
    blocks = []
    for index, section in enumerate(draft.sections, start=1):
        claims = [c.text for c in section.claims
                  if (v := verdicts.get(c.id)) is not None and v.verdict == "supported"][:MAX_CLAIMS_PER_SECTION]
        lines = [f"s{index}: {section.heading}"] + [f"  - {text}" for text in claims or ["(no verified claims)"]]
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


async def judge_relevance(
    deps: AgentDeps, topic: str, questions: list[SubQuestion], draft: DraftReport, verdicts: dict[str, ClaimVerdict],
    brief: str | None = None,
) -> RelevanceJudgment:
    """`brief` is the intent guidance: relevance is judged against the question and the intent (C-4)."""
    question_lines = "\n".join(f"{q.id}: {q.question}" for q in questions) or "(none)"
    message = "\n\n".join([
        f"Topic: {wrap_user_input('topic', topic)}",
        *([brief] if brief else []),
        f"Questions:\n{wrap_user_input('questions', question_lines)}",
        f"Report sections:\n{wrap_user_input('report', render_report_outline(draft, verdicts))}",
    ])
    request = LLMRequest(
        purpose="verifier.relevance",
        tier=ModelTier.FAST,
        system=load_prompt("verifier", today=deps.ctx.today),
        messages=(Message("user", message),),
        response_schema=RelevanceJudgment,
        max_output_tokens=VERIFIER_MAX_OUTPUT_TOKENS,
        route=deps.config.verifier_route,
    )
    judgment, _ = await deps.gateway.structured(request, RelevanceJudgment, deps.ctx)
    return judgment
