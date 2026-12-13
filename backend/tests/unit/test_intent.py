"""Intent and audience (ADR-009 part C, T-89/T-90): the outline per intent is fixed in code, and the guidance reaches
the planner, writer and relevance messages only when a person picked something."""

from __future__ import annotations

import pytest

from research_team.agents.intent import (
    INTENTS,
    PROFILES,
    apply_outline,
    intent_brief,
    planner_brief,
    profile,
    writer_brief,
)
from research_team.agents.schemas import MAX_OUTLINE_ITEMS

PLANNER_OUTLINE = ["Overview", "Trade-offs", "Costs"]

EXPECTED = {
    "general": ["Overview", "Trade-offs", "Costs"],
    "presentation": ["Key messages", "Overview", "Trade-offs", "Costs", "Takeaways"],
    "data_analysis": ["Key figures", "Overview", "Trade-offs", "Costs", "Data gaps and caveats"],
    "learning": ["Basics", "Overview", "Trade-offs", "Costs"],
    "decision_brief": ["Answer", "Options", "Overview", "Trade-offs", "Risks", "Open questions"],
}


@pytest.mark.parametrize("intent", INTENTS)
def test_each_intent_gives_its_expected_outline_order(intent: str) -> None:
    assert apply_outline(PLANNER_OUTLINE, intent) == EXPECTED[intent]


@pytest.mark.parametrize("intent", INTENTS)
def test_the_outline_is_idempotent_and_within_the_cap(intent: str) -> None:
    long = [f"Topic section {i}" for i in range(10)]
    once = apply_outline(long, intent)
    assert len(once) <= MAX_OUTLINE_ITEMS
    assert apply_outline(once, intent) == once
    p = PROFILES[intent]  # type: ignore[index]
    assert once[: len(p.lead)] == list(p.lead) and once[len(once) - len(p.tail):] == list(p.tail)


def test_a_planner_heading_that_matches_a_template_section_is_not_repeated() -> None:
    assert apply_outline(["risks", "Costs", "Answer"], "decision_brief") == [
        "Answer", "Options", "Costs", "Risks", "Open questions"]


def test_an_unknown_or_missing_intent_reads_as_general() -> None:
    assert profile(None) is profile("nonsense") is PROFILES["general"]
    assert apply_outline(PLANNER_OUTLINE, None) == PLANNER_OUTLINE


def test_a_general_run_without_audience_adds_nothing_to_any_prompt() -> None:
    assert intent_brief("general", None) == planner_brief(None, None) == writer_brief("general", "") == ""


def test_the_audience_is_wrapped_as_user_input_and_the_guidance_is_ours() -> None:
    brief = writer_brief("decision_brief", "the board")
    assert "Report purpose: Decision brief." in brief
    assert "<audience>the board</audience>" in brief
    assert "do not write an unsourced recommendation" in brief
    assert "Audience" in intent_brief("general", "nurses")  # a general report for a named audience still says so
