"""Fit to purpose (ADR-009 part C, T-90): does a report written for an intent read like one?

Two measures per run, recorded side by side:
  * structure (code, free): which of the intent's required lead and tail sections appear as headings, and whether
    they are in the expected order. The writer may drop a section it has no evidence for, so a missing one is a fact
    to report, not a failure on its own;
  * a 1 to 5 rating by the independent judge model, which also says whether the report carries unsourced
    recommendation text (C-3 forbids it).
The judge rates fit only, never truth: citation accuracy has its own judge.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from research_team.agents.intent import profile, writer_brief
from research_team.agents.prompts import load_prompt
from research_team.evaluation.records import IntentFit, RunObservation
from research_team.llm.gateway import LLMGateway
from research_team.llm.types import LLMRequest, Message, ModelTier
from research_team.tools.sanitize import wrap_untrusted, wrap_user_input

_HEADING = re.compile(r"^#{2,3} (.+)$", re.MULTILINE)
MAX_REPORT_CHARS = 30_000


class FitAssessment(BaseModel):
    rating: int = Field(ge=1, le=5, description="1 (unusable for this purpose) to 5 (clearly written for it)")
    unsourced_text: bool = Field(description="True if the report recommends, concludes or opines without a citation")
    reason: str


def structure(markdown: str, intent: str) -> tuple[list[str], list[str], bool]:
    """Expected lead and tail headings, those present, and whether the present ones keep the expected order."""
    p = profile(intent)
    expected = [*p.lead, *p.tail]
    headings = [h.strip().casefold() for h in _HEADING.findall(markdown)]
    positions = {name: headings.index(name.casefold()) for name in expected if name.casefold() in headings}
    present = [name for name in expected if name in positions]
    order = [positions[name] for name in present]
    return expected, present, order == sorted(order)


class IntentJudge:
    def __init__(self, gateway: LLMGateway) -> None:
        self._gateway = gateway
        self.models_used: set[str] = set()

    async def rate(self, run: RunObservation, audience: str | None = None) -> tuple[IntentFit, float]:
        assert run.report_markdown
        expected, present, in_order = structure(run.report_markdown, run.intent)
        message = "\n\n".join([
            f"Topic: {wrap_user_input('topic', run.topic)}",
            writer_brief(run.intent, audience) or "Report purpose: General report.",
            "Report:\n" + wrap_untrusted("report", run.report_markdown[:MAX_REPORT_CHARS]),
        ])
        request = LLMRequest(
            purpose="eval.intent_fit", tier=ModelTier.STRONG, system=load_prompt("eval_intent_judge"),
            messages=(Message("user", message),), response_schema=FitAssessment, max_output_tokens=600,
        )
        assessment, result = await self._gateway.structured(request, FitAssessment)
        self.models_used.add(result.model)
        return IntentFit(
            run_id=run.run_id, topic_id=run.topic_id, intent=run.intent, expected_sections=expected,
            present_sections=present, in_order=in_order, rating=assessment.rating,
            unsourced_text=assessment.unsourced_text, reason=assessment.reason[:500],
        ), result.cost_usd
