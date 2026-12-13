"""Writer agent (FR-03): evidence -> structured report of atomic, cited claims."""

from __future__ import annotations

import json

from research_team.agents.deps import AgentDeps, Source
from research_team.agents.prompts import load_prompt
from research_team.agents.schemas import ClaimVerdict, DraftReport, ResearchNotes, SubQuestion
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_untrusted, wrap_user_input


def render_evidence(notes: list[ResearchNotes], sources: dict[str, Source]) -> str:
    """Evidence grouped by source. Quotes came from the web: still untrusted."""
    by_source: dict[str, list[str]] = {}
    for note in notes:
        for item in note.evidence:
            if item.source_id in sources:
                by_source.setdefault(item.source_id, []).append(
                    f'- "{item.quote}" (relevance: {item.relevance})')
    blocks = []
    for source_id, lines in by_source.items():
        source = sources[source_id]
        blocks.append(wrap_untrusted(source_id, f"Title: {source.title}\nURL: {source.url}\n" + "\n".join(lines)))
    return "\n\n".join(blocks) or "(no evidence was found)"


def render_questions(questions: list[SubQuestion]) -> str:
    """The plan's questions, so the writer can tag each claim with the ones it answers (ADR-009 part B). Planner
    output, possibly edited by the person: wrapped as user input."""
    lines = "\n".join(f"{sq.id}: {sq.question}" for sq in questions)
    return "Questions (tag each claim's answers with their ids):\n" + wrap_user_input("questions", lines)


async def write_report(
    deps: AgentDeps,
    topic: str,
    outline: list[str],
    evidence_block: str,
    previous: DraftReport | None = None,
    feedback: list[ClaimVerdict] | None = None,
    questions: list[SubQuestion] | None = None,
    brief: str | None = None,
) -> DraftReport:
    """`brief` is the intent guidance (ADR-009 part C, `intent.writer_brief`); None for the single-question paths."""
    outline_text = "; ".join(outline or ["(choose sensible sections)"])
    parts = [f"Topic: {wrap_user_input('topic', topic)}", f"Outline: {wrap_user_input('outline', outline_text)}"]
    if brief:
        parts.append(brief)
    if questions:
        parts.append(render_questions(questions))
    parts.append(f"Evidence:\n{evidence_block}")
    if previous is not None:
        parts.append("Previous draft (JSON):\n" + previous.model_dump_json())
        parts.append("Revision feedback (fix or remove these claims):\n" + json.dumps(
            [v.model_dump() for v in feedback or []], indent=1))
    request = LLMRequest(
        purpose="writer.revise" if previous else "writer.draft",
        tier=ModelTier.STRONG,
        system=load_prompt("writer", today=deps.ctx.today),
        messages=(Message("user", "\n\n".join(parts)),),
        response_schema=DraftReport,
        max_output_tokens=4_000,
    )
    draft, _ = await deps.gateway.structured(request, DraftReport, deps.ctx)
    return renumber_claims(draft)


def renumber_claims(draft: DraftReport) -> DraftReport:
    """Guarantee unique claim ids: verdicts are keyed on them."""
    counter = 0
    sections = []
    for section in draft.sections:
        claims = []
        for claim in section.claims:
            counter += 1
            claims.append(claim.model_copy(update={"id": f"c{counter}"}))
        sections.append(section.model_copy(update={"claims": claims}))
    return draft.model_copy(update={"sections": sections})
