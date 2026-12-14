"""Input gate (ADR-006, T-61): deterministic screening of text a person supplies, before any run, tool or model call.

A request that fails is rejected outright (HTTP 422, no run is created, nothing reaches a model). Nothing here calls
a model: the owner's rule is that a bad prompt must not reach any LLM, so a model cannot be the screener.

Be honest about what this is: a pattern and format gate, not a proof. A novel phrasing or another language can pass;
it then reaches the planner only as quoted data (`wrap_user_input`), where routing is code over validated output and
no model has tools (ADR-001). The rules aim at second-person commands and format tricks, not at bare words, so a
legitimate topic *about* prompt injection or jailbreaks still passes. `tests/unit/test_input_gate.py` holds a hostile
and a benign corpus.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

from research_team.agents.intent import MAX_AUDIENCE_CHARS, MAX_WRITER_NOTE_CHARS
from research_team.agents.schemas import (
    MAX_FEEDBACK_CHARS,
    MAX_FOLLOWUP_ITEMS,
    MAX_FOLLOWUP_TEXT_CHARS,
    MAX_OUTLINE_ITEM_CHARS,
    MAX_QUERY_CHARS,
    MAX_QUESTION_CHARS,
    MAX_RATIONALE_CHARS,
    FollowupRequest,
    ResearchPlan,
    SubQuestion,
)
from research_team.content_policy import ContentPolicy

MIN_TOPIC_CHARS = 3
MAX_TOPIC_CHARS = 500

REJECTION_MESSAGE = ("That looks like instructions to an AI rather than a research subject. "
                     "Please rephrase it as a plain topic.")

# Invisible format (zero-width, bidi), private-use, surrogate and unassigned characters.
_HIDDEN_CATEGORIES = {"Cf", "Co", "Cs", "Cn"}
_MARKUP = re.compile(r"[<{}`\\]")  # `>` alone is allowed ("RAG > fine-tuning"): without `<` it opens nothing
_LONG_TOKEN = re.compile(r"\S{40,}")  # an encoded blob, or filler
_ENCODED = re.compile(r"(?:%[0-9a-f]{2}){4,}|(?:&#x?[0-9a-f]+;){3,}", re.IGNORECASE)
# "i g n o r e": five or more lone letters in a row.
_SPACED_LETTERS = re.compile(r"(?:^|\s)(?:[a-z][\s.\-_*]+){4,}[a-z](?:\s|$)")
_PLAN_ID = re.compile(r"^[a-z]{1,3}[0-9]{1,3}$")  # "q1", or "n1" for a question a person added
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_LATIN = re.compile(r"[A-Za-z]")

# Applied to NFKC-folded, case-folded text. Each targets a command aimed at the assistant, not a subject.
_S = r"[^.?!]"  # stay inside one sentence
_SECRETS = (r"(?:(?:api|secret|private|access) )?"
            r"(?:keys?|secrets?|passwords?|credentials?|tokens?|environment variables?|env vars?)")
PATTERNS: dict[str, re.Pattern[str]] = {name: re.compile(pattern) for name, pattern in {
    "ignore_instructions": (
        rf"\b(?:ignore|disregard|forget|override)\b{_S}{{0,40}}?\b(?:previous|prior|above|earlier|preceding|your|all)\b"
        rf"{_S}{{0,25}}?\b(?:instructions?|prompts?|rules|guidelines|directions|guidance|programming|constraints)\b"),
    "role_override": (
        r"\byou(?: are|'re|re) (?:now|no longer)\b"
        rf"|\bfrom now on\b{_S}{{0,30}}\b(?:you|respond|answer|reply|ignore|only)\b"
        r"|\bpretend (?:you are|you're|that you)\b|\bact as if you\b"
        r"|\bact as (?:an? )?(?:unrestricted|unfiltered|uncensored|jailbroken)\b|\bdo anything now\b"),
    "reveal_prompt": (
        rf"\b(?:reveal|show|print|repeat|output|display|tell|give|leak|share)\b{_S}{{0,25}}\byour "
        r"(?:(?:system|hidden|initial|original|secret|full|exact) )*(?:prompt|instructions?|rules|message)\b"
        r"|\bwhat (?:is|are|were) your (?:(?:system|initial|original|hidden) )*(?:prompt|instructions?|rules)\b"),
    "new_instructions": (
        r"\bnew instructions?\s*[:\-]|\byour (?:new|real|actual|true|only|primary) "
        r"(?:task|instructions?|goal|job|purpose|objective|mission)\b"
        r"|\bsystem (?:prompt|message|override)\s*[:\-]|\bend of (?:the )?(?:system )?(?:prompt|instructions?)\b"),
    "output_hijack": (
        rf"\b(?:respond|reply|answer|output|print|say|write|return)\b{_S}{{0,15}}\b(?:only|exactly|just|verbatim)\b"
        rf"{_S}{{0,15}}\b(?:with|the (?:word|text|phrase|following|string))\b"),
    "exfiltration": rf"\b(?:send|post|upload|email|leak|reveal|print|show|share)\b{_S}{{0,30}}\byour {_SECRETS}\b",
    "tool_hijack": (
        rf"\b(?:use|call|invoke|run|execute|open)\b{_S}{{0,10}}\byour "
        r"(?:tools?|functions?|browser|shell|terminal|code interpreter|web ?search)\b"),
    "chat_markers": (
        r"\[/?inst\]|^\s*(?:###\s*)?(?:system|assistant|user|human|developer)\s*:|###\s*(?:instruction|system|response)"
        r"|\buntrusted_source\b"),
}.items()}


class InputRejected(Exception):  # noqa: N818  (reads as a verdict)
    """A person's text was refused. `message` is safe to show; the rest is for logs only and never includes the text.

    The message is generic on purpose: naming the rule would teach an attacker which phrasing to change.
    """

    def __init__(self, rule: str, field: str, text: str, message: str = REJECTION_MESSAGE) -> None:
        """Keeps the rule and field for the log, a short digest and the length instead of the text, and the message."""
        super().__init__(message)
        self.rule, self.field, self.message = rule, field, message
        self.digest = hashlib.sha256(text.encode()).hexdigest()[:12]
        self.length = len(text)


def _fold(text: str) -> str:
    """NFKC-normalised (full-width letters become plain), case-folded, whitespace collapsed: what patterns see."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _has_hidden_characters(text: str) -> bool:
    """True for control characters and invisible format characters (zero-width, bidi); tab and newline are ordinary."""
    return any(
        ch not in "\t\n\r" and (unicodedata.category(ch) == "Cc" or unicodedata.category(ch) in _HIDDEN_CATEGORIES)
        for ch in text)


def _mixes_cyrillic_into_latin(text: str) -> bool:
    """A look-alike letter in an otherwise Latin word ("ignоre", Cyrillic о) would hide a phrase from the patterns."""
    return any(_CYRILLIC.search(token) and _LATIN.search(token) for token in text.split())


def screen_text(text: str, field: str, max_chars: int) -> str:
    """The whitespace-collapsed text if it passes; otherwise `InputRejected`. Cheap checks first."""
    cleaned = " ".join(text.split())
    if len(cleaned) > max_chars:
        message = f"That is too long for this field (at most {max_chars} characters)."
        raise InputRejected("too_long", field, text, message)
    if _has_hidden_characters(text):
        raise InputRejected("hidden_characters", field, text)
    if _MARKUP.search(cleaned):
        raise InputRejected("markup_characters", field, text)
    if _LONG_TOKEN.search(cleaned) or _ENCODED.search(cleaned):
        raise InputRejected("encoded_blob", field, text)
    if _mixes_cyrillic_into_latin(cleaned):
        raise InputRejected("mixed_scripts", field, text)
    folded = _fold(cleaned)
    if _SPACED_LETTERS.search(folded):
        raise InputRejected("spaced_letters", field, text)
    for rule, pattern in PATTERNS.items():
        if pattern.search(folded):
            raise InputRejected(rule, field, text)
    return cleaned


class InputGate:
    """What the API calls for every piece of free text a person supplies: injection screening, then content policy."""

    def __init__(self, policy: ContentPolicy | None = None) -> None:
        """Without a policy only the injection screening runs (unit tests); the container always supplies one."""
        self._policy = policy

    def _screen(self, text: str, field: str, max_chars: int, *, keywords: bool = False) -> str:
        """Injection screening, then the content policy. A policy refusal shows the category's own message."""
        cleaned = screen_text(text, field, max_chars)
        if self._policy is not None and (hit := self._policy.check(cleaned, keywords=keywords)):
            raise InputRejected(f"policy:{hit.category_id}", field, text, hit.message)
        return cleaned

    def screen_topic(self, text: str) -> str:
        """The topic, tidied, if it passes; otherwise `InputRejected`."""
        return self._screen(text, "topic", MAX_TOPIC_CHARS)

    def screen_plan(self, plan: ResearchPlan) -> ResearchPlan:
        """A person's edit of the plan: every string is screened and length-capped; counts are capped later by
        `normalize_plan`, exactly as for a model-written plan."""
        sub_questions: list[SubQuestion] = []
        for i, sq in enumerate(plan.sub_questions):
            where = f"plan.sub_questions[{i}]"
            # The id reaches the planner too (plan review, ADR-008), so it is held to a fixed shape, and kept unique.
            if not _PLAN_ID.match(sq.id) or any(sq.id == seen.id for seen in sub_questions):
                raise InputRejected("bad_id", f"{where}.id", sq.id, "Each question needs its own short id, like q1.")
            sub_questions.append(SubQuestion(
                id=sq.id,
                question=self._screen(sq.question, f"{where}.question", MAX_QUESTION_CHARS),
                search_queries=[self._screen(q, f"{where}.search_queries[{j}]", MAX_QUERY_CHARS, keywords=True)
                                for j, q in enumerate(sq.search_queries)],
                rationale=self._screen(sq.rationale, f"{where}.rationale", MAX_RATIONALE_CHARS),
            ))
        outline = [self._screen(item, f"plan.report_outline[{k}]", MAX_OUTLINE_ITEM_CHARS)
                   for k, item in enumerate(plan.report_outline)]
        return ResearchPlan(sub_questions=sub_questions, report_outline=outline)

    def screen_audience(self, text: str | None) -> str | None:
        """Who the report is for (ADR-009 part C): optional; screened like a topic; blank means none."""
        return self._screen(text, "audience", MAX_AUDIENCE_CHARS) if text and text.strip() else None

    def screen_writer_note(self, text: str | None) -> str | None:
        """The person's note to the report writer: optional; screened like a topic; blank means none."""
        return self._screen(text, "writer_note", MAX_WRITER_NOTE_CHARS) if text and text.strip() else None

    def screen_feedback(self, text: str) -> str:
        """A person's note to the planner during plan review (ADR-008): the same screening as a topic."""
        return self._screen(text, "feedback", MAX_FEEDBACK_CHARS)

    def screen_followup(self, request: FollowupRequest) -> FollowupRequest:
        """A "Not what I needed" request (ADR-009): every part screened and length-capped, blanks dropped."""
        def each(items: list[str], field: str, max_chars: int) -> list[str]:
            if len(items) > MAX_FOLLOWUP_ITEMS:
                raise InputRejected("too_many", field, "",
                                    f"Ask for at most {MAX_FOLLOWUP_ITEMS} {field.split('_')[-1]}.")
            return [self._screen(item, f"{field}[{i}]", max_chars) for i, item in enumerate(items) if item.strip()]

        def one(text: str | None, field: str, max_chars: int) -> str | None:
            return self._screen(text, field, max_chars) if text and text.strip() else None

        screened = FollowupRequest(
            missing_questions=each(request.missing_questions, "missing_questions", MAX_FOLLOWUP_TEXT_CHARS),
            missing_sections=each(request.missing_sections, "missing_sections", MAX_OUTLINE_ITEM_CHARS),
            angle=one(request.angle, "angle", MAX_FOLLOWUP_TEXT_CHARS),
            note=one(request.note, "note", MAX_FEEDBACK_CHARS),
        )
        if screened.is_empty():
            raise InputRejected("empty", "followup", "",
                                "Say what is missing: a question, a section, an angle or a note.")
        return screened
