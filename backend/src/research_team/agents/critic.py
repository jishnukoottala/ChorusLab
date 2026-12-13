"""Critic agent (FR-04): deterministic grounding first, then LLM entailment on excerpts."""

from __future__ import annotations

from dataclasses import dataclass

from research_team.agents.deps import AgentDeps, Source
from research_team.agents.prompts import load_prompt
from research_team.agents.schemas import ClaimVerdict, CriticAssessment, CriticVerdict, DraftReport, VerdictCode
from research_team.agents.verification import GroundingResult, ground_claim
from research_team.core.context import TraceEvent
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_untrusted

MAX_FOLLOWUP_QUERIES = 3


@dataclass(frozen=True)
class CriticResult:
    verdicts: list[ClaimVerdict]  # one per claim, in report order
    followup_queries: list[str]
    deterministic_failures: int

    @property
    def failing(self) -> list[ClaimVerdict]:
        return [v for v in self.verdicts if v.verdict != "supported"]


def grounding_verdicts(draft: DraftReport, sources: dict[str, Source]) -> dict[str, GroundingResult]:
    texts = {sid: s.text for sid, s in sources.items()}
    return {c.id: ground_claim(c.id, c.quote, c.citations, texts) for c in draft.all_claims()}


def _grounding_code(grounding: GroundingResult) -> VerdictCode:
    return grounding.code or "quote_not_found"


def with_code(verdict: CriticVerdict) -> ClaimVerdict:
    """The cause of a model verdict, in code (ADR-009 part B): the model never writes `code`."""
    code: VerdictCode | None = None
    if verdict.verdict == "unsupported":
        code = "not_supported"
    elif verdict.verdict == "insufficient_evidence":
        code = "insufficient_evidence"
    return ClaimVerdict(claim_id=verdict.claim_id, verdict=verdict.verdict, reason=verdict.reason, code=code)


async def critique(deps: AgentDeps, draft: DraftReport, sources: dict[str, Source]) -> CriticResult:
    claims = draft.all_claims()
    grounding = grounding_verdicts(draft, sources)
    verdicts: dict[str, ClaimVerdict] = {
        cid: ClaimVerdict(claim_id=cid, verdict="unsupported", reason=g.reason, code=_grounding_code(g))
        for cid, g in grounding.items() if not g.grounded
    }
    to_check = [c for c in claims if grounding[c.id].grounded]
    followups: list[str] = []
    if to_check:
        blocks = [
            f'<claim id="{c.id}">{c.text}</claim>\n'
            + wrap_untrusted(grounding[c.id].source_id or "?", grounding[c.id].context)
            for c in to_check
        ]
        request = LLMRequest(
            purpose="critic.verify",
            tier=ModelTier.STRONG,
            system=load_prompt("critic", today=deps.ctx.today),
            messages=(Message("user", "Claims to verify:\n\n" + "\n\n".join(blocks)),),
            response_schema=CriticAssessment,
            max_output_tokens=2_500,
            route=deps.config.critic_route,
        )
        assessment, _ = await deps.gateway.structured(request, CriticAssessment, deps.ctx)
        checked_ids = {c.id for c in to_check}
        verdicts.update({v.claim_id: with_code(v) for v in assessment.verdicts if v.claim_id in checked_ids})
        followups = [q.strip() for q in assessment.followup_queries if q.strip()][:MAX_FOLLOWUP_QUERIES]
    for claim in claims:  # conservative default when the model skipped a claim
        verdicts.setdefault(claim.id, ClaimVerdict(
            claim_id=claim.id, verdict="unsupported", reason="critic returned no verdict", code="not_supported"))

    result = CriticResult(
        verdicts=[verdicts[c.id] for c in claims],
        followup_queries=followups,
        deterministic_failures=sum(not g.grounded for g in grounding.values()),
    )
    await deps.ctx.emit(TraceEvent(
        type="critic_verdicts", agent="critic",
        payload={
            "total": len(claims),
            "supported": sum(v.verdict == "supported" for v in result.verdicts),
            "unsupported": sum(v.verdict == "unsupported" for v in result.verdicts),
            "insufficient_evidence": sum(v.verdict == "insufficient_evidence" for v in result.verdicts),
            "deterministic_failures": result.deterministic_failures,
            "followup_queries": followups,
        },
    ))
    return result
