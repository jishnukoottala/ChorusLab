"""Report intent and audience (ADR-009 part C, FR-19, T-89/T-90).

The intent is picked on the new-run form (optional, default `general`) and is fixed once the run starts. It steers
three things, all from this one table:
  * the planner, through a short guidance line (what kind of sub-questions to ask);
  * the report outline, in code: lead and tail sections are placed around the planner's topic sections, so the
    structure per intent is deterministic and testable (the writer may still drop a section it has no evidence for);
  * the writer and the relevance check, through the same guidance line.

Every sentence of every intent is still a cited claim: no intent adds unsourced recommendation text (C-3).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

from research_team.agents.schemas import MAX_OUTLINE_ITEM_CHARS, MAX_OUTLINE_ITEMS
from research_team.tools.sanitize import wrap_user_input

Intent = Literal["general", "presentation", "data_analysis", "learning", "decision_brief"]
INTENTS: tuple[Intent, ...] = get_args(Intent)
DEFAULT_INTENT: Intent = "general"
MAX_AUDIENCE_CHARS = 200


@dataclass(frozen=True)
class IntentProfile:
    label: str
    planner: str  # what the planner should ask for
    writer: str  # how the writer orders and phrases claims
    lead: tuple[str, ...] = ()  # sections placed before the topic sections
    tail: tuple[str, ...] = ()  # sections placed after them


PROFILES: dict[Intent, IntentProfile] = {
    "general": IntentProfile(
        label="General report",
        planner="A balanced report: context, the key facts and comparisons, and recent developments.",
        writer="Write a balanced report that follows the outline.",
    ),
    "presentation": IntentProfile(
        label="Presentation",
        planner="Material for slides: a few strong, quotable findings, each easy to state in one line.",
        writer="Keep claims short and self-contained, one idea each, so each can stand on a slide. Put the strongest "
               "findings under 'Key messages' and restate the most important ones under 'Takeaways'.",
        lead=("Key messages",), tail=("Takeaways",),
    ),
    "data_analysis": IntentProfile(
        label="Data analysis",
        planner="Figures: ask for numbers, units, dates and sources of statistics, and for how they were measured.",
        writer="Prefer claims that state a figure with its unit and the date or period it refers to. Put the headline "
               "numbers under 'Key figures' and measurement limits under 'Data gaps and caveats'.",
        lead=("Key figures",), tail=("Data gaps and caveats",),
    ),
    "learning": IntentProfile(
        label="Learning",
        planner="Learning the subject: start with definitions and basics, then how it works, then advanced points.",
        writer="Explain from the basics up: definitions first under 'Basics', then build on them. Use plain words.",
        lead=("Basics",),
    ),
    "decision_brief": IntentProfile(
        label="Decision brief",
        planner="A decision: ask for the options, their trade-offs, costs and risks, and what is still uncertain.",
        writer="Order the evidence as Answer, Options, the evidence sections, Risks, Open questions. 'Answer' holds "
               "the cited findings that most directly bear on the decision; do not write an unsourced "
               "recommendation.",
        lead=("Answer", "Options"), tail=("Risks", "Open questions"),
    ),
}


def profile(intent: str | None) -> IntentProfile:
    """Unknown or missing intents (old checkpoints, old runs) read as general."""
    for name, found in PROFILES.items():
        if name == intent:
            return found
    return PROFILES[DEFAULT_INTENT]


def apply_outline(outline: list[str], intent: str | None) -> list[str]:
    """Place the intent's lead and tail sections around the planner's topic sections, in code (T-90).

    Idempotent: a heading the outline already has (any case) is not repeated, and the topic sections are trimmed so
    the outline stays within MAX_OUTLINE_ITEMS. Leads and tails always survive the trim."""
    p = profile(intent)
    fixed = {h.casefold() for h in p.lead + p.tail}
    middle: list[str] = []
    for heading in outline:
        key = heading.strip().casefold()
        if key and key not in fixed and key not in {m.casefold() for m in middle}:
            middle.append(heading.strip()[:MAX_OUTLINE_ITEM_CHARS])
    room = max(MAX_OUTLINE_ITEMS - len(p.lead) - len(p.tail), 1)
    return [*p.lead, *middle[:room], *p.tail]


def intent_brief(intent: str | None, audience: str | None) -> str:
    """The guidance block added to the planner, writer and relevance messages. The intent text is ours; the
    audience is the person's text and is wrapped as user input (ADR-006).

    Empty for a general report with no audience, so runs that pick nothing (and the evaluation harness) send exactly
    the prompts they sent before intents existed."""
    p = profile(intent)
    if p is PROFILES[DEFAULT_INTENT] and not audience:
        return ""
    lines = [f"Report purpose: {p.label}."]
    if p.lead or p.tail:
        lines.append(f"Required sections around the topic sections: first {', '.join(p.lead) or '(none)'}; "
                     f"last {', '.join(p.tail) or '(none)'}.")
    if audience:
        lines.append(f"Audience: {wrap_user_input('audience', audience)}")
    return "\n".join(lines)


def planner_brief(intent: str | None, audience: str | None) -> str:
    base = intent_brief(intent, audience)
    return f"{base}\nPlanning guidance: {profile(intent).planner}" if base else ""


def writer_brief(intent: str | None, audience: str | None) -> str:
    base = intent_brief(intent, audience)
    return f"{base}\nWriting guidance: {profile(intent).writer}" if base else ""
