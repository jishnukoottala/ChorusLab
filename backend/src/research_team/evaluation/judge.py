"""Independent claim judge (T-30/T-31 support, ADR-005).

Citation accuracy cannot be measured with the critic's own verdicts (that would be circular), so a
separate judge reads the FULL text of every cited source and labels each claim. Three things make
it more trustworthy than a plain "ask a model":

  * it never sees the system's verdicts, and reads far more text than the critic's excerpt;
  * it is hidden-tested on every run with control claims whose correct label is known
    (a verbatim quote must be `supported`; a true-but-unrelated claim must be `unsupported`);
  * its vendor can differ from the generator's (`independent_of`), and the scorecard says when it does not.

What it does NOT replace: human labels. Control accuracy bounds how wrong the judge can be on easy
cases, not on subtle ones. See docs/EVALUATION.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from research_team.agents.prompts import load_prompt
from research_team.agents.verification import ground_claim
from research_team.evaluation.records import ClaimJudgement, ControlKind, ControlOutcome, JudgeLabel, RunObservation
from research_team.llm.gateway import LLMGateway
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_untrusted

# True statements about the world that no research source in this dataset states. A judge that
# answers "supported" is using its own knowledge instead of the source text.
NEGATIVE_CONTROLS = (
    "The Eiffel Tower was completed in 1889 and is about 330 metres tall.",
    "Water boils at 100 degrees Celsius at standard atmospheric pressure at sea level.",
    "The Pacific Ocean is the largest and deepest of the Earth's oceans.",
)
NO_SOURCE_REASON = "no fetched text is available for any cited source"


class _Label(BaseModel):
    claim_id: str
    verdict: Literal["supported", "partial", "unsupported"]
    reason: str


class JudgeAssessment(BaseModel):
    judgements: list[_Label]


@dataclass(frozen=True)
class _Item:
    item_id: str
    text: str
    source_ids: tuple[str, ...]
    control: ControlKind | None = None


@dataclass(frozen=True)
class JudgeOutput:
    judgements: list[ClaimJudgement]
    controls: list[ControlOutcome]
    cost_usd: float


def _controls(run: RunObservation, taken: set[str]) -> list[_Item]:
    """One positive and one negative control for this run, or none if it has no source text."""
    if not run.source_texts:
        return []
    items: list[_Item] = []
    for claim in run.claims:
        grounding = ground_claim(claim.id, claim.quote, claim.citations, run.source_texts)
        if grounding.grounded and grounding.source_id and "k1" not in taken:
            items.append(_Item("k1", claim.quote, (grounding.source_id,), "positive"))
            break
    any_source = next(iter(run.source_texts))
    negative = NEGATIVE_CONTROLS[sum(map(ord, run.run_id)) % len(NEGATIVE_CONTROLS)]
    if "k2" not in taken:
        items.append(_Item("k2", negative, (any_source,), "negative"))
    return items


def _render(items: list[_Item], texts: dict[str, str]) -> str:
    wanted = {sid for item in items for sid in item.source_ids}
    sources = "\n\n".join(wrap_untrusted(sid, texts[sid]) for sid in sorted(wanted))
    claims = "\n".join(
        f'<claim id="{item.item_id}" cites="{",".join(item.source_ids)}">{item.text}</claim>' for item in items)
    return f"Sources:\n\n{sources}\n\nClaims to judge:\n\n{claims}"


class ClaimJudge:
    def __init__(self, gateway: LLMGateway) -> None:
        self._gateway = gateway
        self.models_used: set[str] = set()  # exact model snapshots, recorded for reproducibility
        self.providers_used: set[str] = set()

    async def judge_run(self, run: RunObservation) -> JudgeOutput:
        real: list[_Item] = []
        judgements: list[ClaimJudgement] = []
        for claim in run.claims:
            usable = tuple(sid for sid in claim.citations if sid in run.source_texts)
            if usable:
                real.append(_Item(claim.id, claim.text, usable))
            else:  # nothing to read: conservative, and no model call is needed
                judgements.append(ClaimJudgement(
                    run_id=run.run_id, claim_id=claim.id, verdict="unsupported", reason=NO_SOURCE_REASON))
        items = real + _controls(run, {item.item_id for item in real})
        if not items:
            return JudgeOutput(judgements, [], 0.0)

        request = LLMRequest(
            purpose="eval.judge", tier=ModelTier.STRONG, system=load_prompt("eval_judge"),
            messages=(Message("user", _render(items, run.source_texts)),),
            response_schema=JudgeAssessment, max_output_tokens=3_000,
        )
        assessment, result = await self._gateway.structured(request, JudgeAssessment)
        self.models_used.add(result.model)
        self.providers_used.add(result.provider)
        labels: dict[str, tuple[JudgeLabel, str]] = {j.claim_id: (j.verdict, j.reason) for j in assessment.judgements}

        controls: list[ControlOutcome] = []
        for item in items:
            verdict, reason = labels.get(item.item_id, ("unsupported", "judge returned no verdict"))
            if item.control is None:
                judgements.append(ClaimJudgement(
                    run_id=run.run_id, claim_id=item.item_id, verdict=verdict, reason=reason))
            else:
                expected: JudgeLabel = "supported" if item.control == "positive" else "unsupported"
                controls.append(ControlOutcome(run_id=run.run_id, kind=item.control, expected=expected, got=verdict))
        return JudgeOutput(judgements, controls, result.cost_usd)
