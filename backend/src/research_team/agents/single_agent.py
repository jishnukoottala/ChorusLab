"""Single-agent baseline (FR-10, build-plan step 1).

One strong model loops search -> read until it decides to finish, then writes the report
with the same Writer prompt/schema. No planner, no parallelism, no critic loop: claims are
only checked deterministically. Used by the eval harness as the comparison baseline.
"""

from __future__ import annotations

from research_team.agents.critic import grounding_verdicts
from research_team.agents.deps import AgentDeps, Source
from research_team.agents.prompts import load_prompt
from research_team.agents.researcher import gather_sources, render_sources
from research_team.agents.schemas import AgentStep, ClaimVerdict, DraftReport, SubQuestion
from research_team.agents.writer import write_report
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_user_input


async def run_single_agent(
    deps: AgentDeps, topic: str, brief: str | None = None
) -> tuple[DraftReport, dict[str, Source], dict[str, ClaimVerdict]]:
    sources: dict[str, Source] = {}
    max_searches = deps.config.single_agent_max_searches
    for step_number in range(1, max_searches + 1):
        deps.ctx.budget.record_step()
        gathered = "\n".join(f"- [{s.id}] {s.title}" for s in sources.values()) or "(nothing yet)"
        request = LLMRequest(
            purpose="single_agent.step",
            tier=ModelTier.STRONG,
            system=load_prompt("single_agent", today=deps.ctx.today, MAX_SEARCHES=max_searches),
            messages=(Message("user", f"Topic: {wrap_user_input('topic', topic)}\n"
                                      f"Searches used: {step_number - 1}/{max_searches}\n"
                                      f"Sources gathered so far:\n{gathered}"),),
            response_schema=AgentStep,
            max_output_tokens=400,
        )
        step, _ = await deps.gateway.structured(request, AgentStep, deps.ctx)
        if step.action == "finish" and sources:
            break
        query = step.query.strip() or topic
        sub_question = SubQuestion(id=f"s{step_number}", question=query, search_queries=[query],
                                   rationale=step.thought)
        for source in await gather_sources(deps, sub_question, agent="single_agent"):
            sources.setdefault(source.id, source)

    deps.ctx.budget.record_step()
    draft = await write_report(deps, topic, outline=[], evidence_block=render_sources(list(sources.values())),
                               brief=brief)
    verdicts = {
        cid: ClaimVerdict(
            claim_id=cid,
            verdict="supported" if g.grounded else "unsupported",
            reason=f"{g.reason} (deterministic check only: no critic in single-agent mode)",
            code=None if g.grounded else (g.code or "quote_not_found"),
        )
        for cid, g in grounding_verdicts(draft, sources).items()
    }
    return draft, sources, verdicts
