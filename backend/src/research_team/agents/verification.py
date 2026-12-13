"""Deterministic grounding checks: the zero-token first line of claim verification (FR-04a).

A claim's quote must actually occur in the text of a source it cites. This catches
fabricated quotes and invented citations without asking an LLM to grade an LLM.

A quote may be stitched from several passages with an ellipsis ("...", "[...]", the ellipsis character).
That is how people quote honestly, so rejecting it wastes revisions (T-45). It is accepted only when:
  * every fragment is present, in order, and close together (within one context window), so two distant
    real passages cannot be joined into a sentence the source never says;
  * the source text that was skipped contains no negation, so "do ... work" cannot hide "do not work";
  * every fragment is long enough to anchor it, and short ones must match exactly (no fuzzy matching).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

QUOTE_MATCH_THRESHOLD = 90.0  # partial_ratio; tolerates whitespace/punctuation drift
MIN_QUOTE_CHARS = 12
CONTEXT_WINDOW_CHARS = 600
MIN_FRAGMENT_CHARS = 10  # every fragment of a stitched quote must carry at least this much text
FUZZY_MIN_FRAGMENT_CHARS = 25  # shorter fragments must match exactly: fuzzy matching is meaningless on a few words
MAX_ELISION_GAP_CHARS = CONTEXT_WINDOW_CHARS  # how much source text a "..." may skip
_NON_WORD = re.compile(r"[^\w]+")
_ELLIPSIS = re.compile(r"\[\s*(?:\.{3,}|\u2026)\s*\]|\.{3,}|\u2026|(?:\.\s){2,}\.")
# Applied to NORMALISED text, where "don't" has become "don t": the `n t` branch catches contractions.
_NEGATION = re.compile(r"\b(?:not|no|never|cannot|without|neither|nor|none)\b|\b\w*n t\b")


def _normalise(text: str) -> str:
    return _NON_WORD.sub(" ", text.lower()).strip()


@dataclass(frozen=True)
class QuoteMatch:
    found: bool
    score: float
    context: str = ""  # source text around the match, used for the LLM entailment check
    note: str = ""  # why a near miss was refused, when that is more useful than a score


@dataclass(frozen=True)
class _Hit:
    start: int
    end: int
    score: float


def find_quote(quote: str, source_text: str) -> QuoteMatch:
    haystack = _normalise(source_text)
    fragments = [f for f in (_normalise(part) for part in _ELLIPSIS.split(quote)) if f]
    if not haystack or not fragments:
        return QuoteMatch(False, 0.0)
    if len(fragments) == 1:
        return _find_plain(fragments[0], haystack)
    # Monotone by construction: whatever the whole-quote match (ellipses read as spaces) accepted before T-45 is
    # still accepted; the stitched rules below can only ADD acceptances, never remove one.
    plain = _find_plain(" ".join(fragments), haystack)
    return plain if plain.found else _find_stitched(fragments, haystack)


def _locate(fragment: str, haystack: str, start: int, end: int, fuzzy_min_chars: int) -> _Hit | None:
    """First exact occurrence of `fragment` in haystack[start:end], else a fuzzy alignment if allowed."""
    region = haystack[start:end]
    index = region.find(fragment)
    if index >= 0:
        return _Hit(start + index, start + index + len(fragment), 100.0)
    if len(fragment) < fuzzy_min_chars:
        return None
    alignment = fuzz.partial_ratio_alignment(fragment, region, score_cutoff=QUOTE_MATCH_THRESHOLD)
    if alignment is None:
        return None
    return _Hit(start + alignment.dest_start, start + alignment.dest_end, alignment.score)


def _find_plain(needle: str, haystack: str) -> QuoteMatch:
    if len(needle) < MIN_QUOTE_CHARS:
        return QuoteMatch(False, 0.0)
    hit = _locate(needle, haystack, 0, len(haystack), fuzzy_min_chars=0)
    if hit is None:
        return QuoteMatch(False, fuzz.partial_ratio(needle, haystack))
    return QuoteMatch(True, hit.score, _window(haystack, hit.start, hit.end))


def _find_stitched(fragments: list[str], haystack: str) -> QuoteMatch:
    if any(len(f) < MIN_FRAGMENT_CHARS for f in fragments):
        return QuoteMatch(False, 0.0, note="a fragment between ellipses is too short to verify")
    first = _locate(fragments[0], haystack, 0, len(haystack), FUZZY_MIN_FRAGMENT_CHARS)
    if first is None:
        return QuoteMatch(False, 0.0)
    span_start, cursor, score = first.start, first.end, first.score
    for fragment in fragments[1:]:
        window_end = min(len(haystack), cursor + MAX_ELISION_GAP_CHARS + len(fragment))
        hit = _locate(fragment, haystack, cursor, window_end, FUZZY_MIN_FRAGMENT_CHARS)
        if hit is None:
            return QuoteMatch(False, 0.0)
        if _NEGATION.search(haystack[cursor:hit.start]):
            return QuoteMatch(False, hit.score, note="the elided source text contains a negation")
        cursor, score = hit.end, min(score, hit.score)
    return QuoteMatch(True, score, _window(haystack, span_start, cursor))


def _window(text: str, start: int, end: int) -> str:
    return text[max(0, start - CONTEXT_WINDOW_CHARS): end + CONTEXT_WINDOW_CHARS]


@dataclass(frozen=True)
class GroundingResult:
    claim_id: str
    grounded: bool
    reason: str
    source_id: str | None = None
    context: str = ""
    code: Literal["no_citation", "quote_not_found"] | None = None  # why it failed (ADR-009 part B); None if grounded


def ground_claim(
    claim_id: str, quote: str, citations: list[str], sources: dict[str, str]
) -> GroundingResult:
    """`sources` maps source_id -> full source text fetched in THIS run (BR-02)."""
    if not citations:
        return GroundingResult(claim_id, False, "no citation (BR-01)", code="no_citation")
    unknown = [c for c in citations if c not in sources]
    if unknown:
        return GroundingResult(claim_id, False, f"cites unknown source(s) {unknown} (BR-02)", code="no_citation")
    best: QuoteMatch | None = None
    best_source = None
    for source_id in citations:
        match = find_quote(quote, sources[source_id])
        if match.found:
            return GroundingResult(claim_id, True, f"quote found ({match.score:.0f})", source_id, match.context)
        if best is None or (match.note, match.score) > (best.note, best.score):  # a stated refusal outranks a score
            best, best_source = match, source_id
    if best is not None and best.note:
        return GroundingResult(claim_id, False, f"quote not accepted: {best.note} (quote it in full)", best_source,
                               code="quote_not_found")
    score = best.score if best else 0.0
    return GroundingResult(claim_id, False, f"quote not found in cited source(s) (best {score:.0f})", best_source,
                           code="quote_not_found")
