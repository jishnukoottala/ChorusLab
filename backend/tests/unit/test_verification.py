"""Deterministic quote grounding (FR-04a, ADR-005): what counts as 'the quote is in the source'.

Two groups: baseline behaviour that must never change (fabricated quotes are rejected), and quotes stitched
together with an ellipsis (T-45), which are accepted only under strict conditions.
"""

from __future__ import annotations

import pytest

from research_team.agents.verification import CONTEXT_WINDOW_CHARS, find_quote, ground_claim

SOURCE = (
    "Cold climate heat pumps maintain high efficiency down to minus 15 degrees Celsius. "
    "Manufacturers report that the coefficient of performance stays above two at those temperatures. "
    "Installation costs remain higher than for gas furnaces, although running costs are lower in most regions. "
    "Heat pumps do not work well when poorly sized for the home."
)


# --- baseline: unchanged by T-45 ---------------------------------------------------------


def test_exact_quote_is_found_with_surrounding_context() -> None:
    match = find_quote("the coefficient of performance stays above two", SOURCE)
    assert match.found and match.score == 100.0
    assert "manufacturers report" in match.context


def test_case_and_punctuation_drift_is_tolerated() -> None:
    assert find_quote("COLD CLIMATE heat-pumps maintain high efficiency!", SOURCE).found


def test_fabricated_quote_is_rejected() -> None:
    assert not find_quote("Heat pumps always pay for themselves within two years of installation", SOURCE).found


def test_too_short_quote_is_rejected() -> None:
    assert not find_quote("heat pumps", SOURCE).found


@pytest.mark.xfail(
    strict=True,
    reason="Known gap (ADR-005, T-35): the fuzzy fallback (partial_ratio >= 90) tolerates a dropped negation in a "
           "plain quote. Only the LLM critic catches it today. Remove this marker when the matcher is tightened.",
)
def test_known_gap_a_plain_quote_that_drops_a_negation_is_accepted_by_the_fuzzy_fallback() -> None:
    assert not find_quote("Heat pumps do work well when poorly sized for the home", SOURCE).found


def test_ground_claim_requires_a_citation_and_a_known_source() -> None:
    assert ground_claim("c1", "x" * 30, [], {"s1": SOURCE}).reason.startswith("no citation")
    assert "unknown source" in ground_claim("c1", "x" * 30, ["s9"], {"s1": SOURCE}).reason


def test_ground_claim_finds_the_quote_in_any_cited_source() -> None:
    sources = {"s1": "unrelated text " * 5, "s2": SOURCE}
    result = ground_claim("c1", "stays above two at those temperatures", ["s1", "s2"], sources)
    assert result.grounded and result.source_id == "s2"


# --- T-45: quotes stitched with an ellipsis ---------------------------------------------

STITCHED = "Cold climate heat pumps maintain high efficiency {} the coefficient of performance stays above two"


@pytest.mark.parametrize("marker", ["...", "[...]", "[ ... ]", "\u2026", "[\u2026]", " . . . ", "....."])
def test_ellipsis_stitched_quote_from_one_passage_is_found(marker: str) -> None:
    assert find_quote(STITCHED.format(marker), SOURCE).found


def test_leading_and_trailing_ellipses_are_just_elision_at_the_ends() -> None:
    assert find_quote("... the coefficient of performance stays above two at those temperatures ...", SOURCE).found


def test_stitched_context_covers_the_whole_span_for_the_entailment_check() -> None:
    match = find_quote(STITCHED.format("..."), SOURCE)
    assert "minus 15 degrees celsius" in match.context, "the elided middle must be visible to the critic"


def test_fragments_must_appear_in_the_source_order() -> None:
    reversed_quote = ("the coefficient of performance stays above two ... "
                      "Cold climate heat pumps maintain high efficiency")
    assert not find_quote(reversed_quote, SOURCE).found


def test_a_fabricated_fragment_anywhere_rejects_the_whole_quote() -> None:
    fabricated = ("Cold climate heat pumps maintain high efficiency ... guarantee savings of ninety percent ... "
                  "stays above two at those temperatures")
    assert not find_quote(fabricated, SOURCE).found


def test_fragments_from_distant_passages_cannot_be_stitched_into_a_new_claim() -> None:
    first = "Cold climate heat pumps maintain high efficiency"
    second = "Installation costs remain higher than for gas furnaces"
    filler = "Unrelated paragraph about something else entirely. " * (CONTEXT_WINDOW_CHARS // 40)
    far_apart = f"{first}. {filler} {second}."
    quote = f"{first} ... {second}"
    assert find_quote(quote, far_apart.replace(filler, "")).found, "sanity: adjacent passages do stitch"
    assert not find_quote(quote, far_apart).found


# The elided span is long on purpose: a short gap is also matched by the older whole-quote fuzzy fallback (which
# tolerates a dropped negation, see the xfail above), so only a long gap exercises the stitched rules themselves.
NEGATION_SOURCE = (
    "Heat pumps do not, according to several independent field studies carried out across northern Europe "
    "over a full decade, work well when poorly sized for the home."
)
CONTRACTION_SOURCE = (
    "The device doesn't, as far as the independent laboratory could tell after weeks of testing in cold rooms, "
    "work reliably when the battery is cold."
)


def test_eliding_a_negation_is_rejected_but_quoting_it_is_not() -> None:
    hides = "Heat pumps do ... work well when poorly sized for the home"
    shows = "Heat pumps do not ... work well when poorly sized for the home"
    assert not find_quote(hides, NEGATION_SOURCE).found
    assert find_quote(shows, NEGATION_SOURCE).found


def test_a_negation_hidden_by_a_contraction_is_also_caught() -> None:
    assert not find_quote("The device does ... work reliably when the battery is cold", CONTRACTION_SOURCE).found
    assert find_quote("The device doesn't ... work reliably when the battery is cold", CONTRACTION_SOURCE).found


def test_ground_claim_explains_a_hidden_negation() -> None:
    quote = "Heat pumps do ... work well when poorly sized for the home"
    result = ground_claim("c1", quote, ["s1"], {"s1": NEGATION_SOURCE})
    assert not result.grounded and "negation" in result.reason


def test_a_fragment_too_short_to_anchor_is_refused_with_an_explanation() -> None:
    quote = "Installation costs remain higher ... regions"  # "regions" is 7 characters
    assert not find_quote(quote, SOURCE).found
    assert "too short" in ground_claim("c1", quote, ["s1"], {"s1": SOURCE}).reason
    assert find_quote("Installation costs remain higher ... in most regions", SOURCE).found


def test_short_fragments_must_match_exactly_not_fuzzily() -> None:
    exact = "Installation costs remain higher ... lower in most regions"
    off_by_a_letter = "Installation costs remain higher ... lowor in most regions"
    assert find_quote(exact, SOURCE).found
    assert not find_quote(off_by_a_letter, SOURCE).found


def test_long_fragments_still_tolerate_minor_drift() -> None:
    drifted = "Cold climate heat pumps maintain high efficiency, down to minus 15 degrees Celsius ... stays above two"
    assert find_quote(drifted, SOURCE).found


def test_quotes_the_whole_quote_matcher_already_accepted_are_still_accepted() -> None:
    """Regression from replaying a recorded run: a list quote with a short trailing fragment ("StoreDot")."""
    source = "Key players include Bollore Group, Toyota Motor Corporation, Ionic Materials Inc., StoreDot, and others."
    quote = "Toyota Motor Corporation, Ionic Materials Inc., ... StoreDot, ..."
    assert find_quote(quote, source).found

