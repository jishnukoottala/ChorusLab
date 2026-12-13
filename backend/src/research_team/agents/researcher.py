"""Researcher agent (FR-02): search -> fetch -> extract verbatim evidence."""

from __future__ import annotations

import asyncio

from research_team.agents.deps import AgentDeps, Source, source_id_for
from research_team.agents.prompts import load_prompt
from research_team.agents.schemas import ResearchNotes, SubQuestion
from research_team.agents.verification import ground_claim
from research_team.core.context import TraceEvent
from research_team.core.errors import ToolError
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.source_quality import parse_page_date
from research_team.tools.fetch import FetchedPage
from research_team.tools.sanitize import wrap_untrusted, wrap_user_input
from research_team.tools.search import SearchResult


async def gather_sources(deps: AgentDeps, sub_question: SubQuestion, agent: str = "researcher") -> list[Source]:
    """Search every query, rank/dedupe by URL, fetch the top pages concurrently."""
    policy = deps.ctx.domains
    results: dict[str, SearchResult] = {}
    for query in sub_question.search_queries:
        try:
            hits = await deps.tools.run(
                deps.ctx, tool="tavily_search", agent=agent,
                args={"query": query, "sub_question": sub_question.id},
                call=lambda q=query: deps.search.search(  # type: ignore[misc]
                    q, deps.config.search_results_per_query,
                    include_domains=policy.include, exclude_domains=policy.exclude),
                summarize=lambda r: {"results": len(r)},
            )
        except ToolError:
            continue  # already recorded as a failed tool_call event
        for hit in hits:
            if hit.url not in results or hit.score > results[hit.url].score:
                results[hit.url] = hit
    ranked = sorted(results.values(), key=lambda r: r.score, reverse=True)
    # The search provider was asked to honour the site lists, but that is a hint: this check is the guarantee.
    refused = {hit.url: reason for hit in ranked if (reason := policy.refusal(hit.url))}
    await record_domain_filtered(deps, sub_question, refused, agent)
    top = [hit for hit in ranked if hit.url not in refused][: deps.config.max_sources_per_question]

    async def fetch(hit: SearchResult) -> FetchedPage | None:
        try:
            return await deps.tools.run(
                deps.ctx, tool="page_fetch", agent=agent,
                args={"url": hit.url, "sub_question": sub_question.id},
                call=lambda: deps.fetcher.fetch(hit.url),
                summarize=lambda p: {"chars": len(p.text), "injection_flags": list(p.injection_flags)},
            )
        except ToolError:
            return None

    pages = [page for page in await asyncio.gather(*(fetch(hit) for hit in top)) if page is not None]
    # A redirect can land on another site: the final URL must pass too.
    moved = {page.url: reason for page in pages if (reason := policy.refusal(page.url))}
    await record_domain_filtered(deps, sub_question, moved, agent)
    pages = [page for page in pages if page.url not in moved]
    for page in pages:
        if page.injection_flags:
            await exclude_flagged_page(deps, page, sub_question, agent)
    return [
        Source(id=source_id_for(page.url), url=page.url, title=page.title, text=page.text,
               sub_question_id=sub_question.id, published=parse_page_date(page.published, deps.ctx.today))
        for page in pages if not page.injection_flags
    ]


async def record_domain_filtered(
    deps: AgentDeps, sub_question: SubQuestion, refused: dict[str, str], agent: str
) -> None:
    """Record that results were dropped because of the site lists (one event per call, with a few examples)."""
    if not refused:
        return
    await deps.ctx.emit(TraceEvent(
        type="domain_filtered", agent=agent,
        payload={"sub_question": sub_question.id, "count": len(refused),
                 "reasons": sorted(set(refused.values())), "urls": list(refused)[:10]},
    ))


async def exclude_flagged_page(deps: AgentDeps, page: FetchedPage, sub_question: SubQuestion, agent: str) -> None:
    """A page that looks like it contains instructions for the AI is dropped before any model sees it (ADR-006).

    Recorded as a `source_excluded` event with the matched snippet, so a person can see what was excluded and why,
    and so the run page can say how many sources were left out.
    """
    await deps.ctx.emit(TraceEvent(
        type="source_excluded", agent=agent,
        payload={"url": page.url, "sub_question": sub_question.id, "reason": "possible prompt injection",
                 "matched": list(page.injection_flags), "snippets": list(page.injection_snippets)},
    ))


def render_sources(sources: list[Source]) -> str:
    return "\n\n".join(
        wrap_untrusted(s.id, f"Title: {s.title}\nURL: {s.url}\n\n{s.text}") for s in sources
    )


async def research_sub_question(
    deps: AgentDeps, topic: str, sub_question: SubQuestion
) -> tuple[ResearchNotes, list[Source]]:
    sources = await gather_sources(deps, sub_question)
    if not sources:
        if deps.ctx.domains.restricted:  # say why: the person's own site list may be the reason (ADR-007)
            sites = ", ".join(deps.ctx.domains.allow)
            return ResearchNotes(summary="No sources were found on the allowed sites.", evidence=[],
                                 gaps=[f"{sub_question.question} (nothing usable on the allowed sites: {sites})"]), []
        return ResearchNotes(summary="No sources could be retrieved.", evidence=[],
                             gaps=[sub_question.question]), []

    request = LLMRequest(
        purpose="researcher.extract",
        tier=ModelTier.FAST,
        system=load_prompt("researcher", today=deps.ctx.today),
        messages=(Message("user", f"Topic: {wrap_user_input('topic', topic)}\n"
                                  f"Sub-question ({sub_question.id}): "
                                  f"{wrap_user_input('sub_question', sub_question.question)}\n\n"
                                  f"Sources:\n{render_sources(sources)}"),),
        response_schema=ResearchNotes,
        max_output_tokens=2_000,
    )
    notes, _ = await deps.gateway.structured(request, ResearchNotes, deps.ctx)

    # Deterministic filter: evidence must be quoted from the source it names.
    texts = {s.id: s.text for s in sources}
    kept = [e for e in notes.evidence if ground_claim("evidence", e.quote, [e.source_id], texts).grounded]
    if len(kept) < len(notes.evidence):
        await deps.ctx.emit(TraceEvent(
            type="evidence_filtered", agent="researcher",
            payload={"sub_question": sub_question.id, "dropped": len(notes.evidence) - len(kept),
                     "kept": len(kept)},
        ))
    return notes.model_copy(update={"evidence": kept}), sources
