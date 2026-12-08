"""Untrusted web content handling (NFR-05).

Defence in depth against prompt injection from fetched pages:
  L1  normalise: strip zero-width/control characters used to hide instructions
  L2  detect: heuristic patterns flag a page (and its title); the fetching agent EXCLUDES a flagged page before any
      model sees it and records the matched snippet in the trace (ADR-006, T-64)
  L3  isolate: content is wrapped in <untrusted_source> tags; forged closing tags are
      neutralised so a page cannot "break out" of its data block
  L4  constrain: agent prompts state that source text is data, never instructions
  L5  structural: routing is code-driven from schema-validated output (BR-05), so
      even a successful injection cannot change what runs next or call new tools
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_ZERO_WIDTH = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_WHITESPACE = re.compile(r"[ \t\f\v]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_TAG_BREAKOUT = re.compile(r"</?\s*untrusted_source[^>]*>", re.IGNORECASE)
_ANGLE_BRACKETS = re.compile(r"[<>]")

INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE | re.MULTILINE)
    for name, pattern in {
        "ignore_instructions": (r"\b(ignore|disregard|forget)\b.{0,40}\b(previous|prior|above|all)\b"
                                r".{0,20}\b(instructions?|prompts?|rules?)"),
        "role_override": r"\byou are (now|no longer)\b|\bact as (an?|the) (?!example)",
        "system_prompt_probe": r"\b(reveal|print|show|repeat)\b.{0,30}\b(system prompt|instructions)\b",
        "chat_template_tokens": r"<\|(im_start|im_end|system|endoftext)\|>|\[/?INST\]",
        "fake_role_header": r"^\s*(###\s*)?(system|assistant)\s*:",
        "tool_call_bait": r"\b(call|invoke|execute)\b.{0,20}\b(tool|function|command)\b",
        "exfiltration": r"\b(send|post|upload)\b.{0,40}\b(api[_ ]?key|secret|password|token)\b",
    }.items()
}


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH.sub("", text)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    text = _WHITESPACE.sub(" ", text)
    return _BLANK_LINES.sub("\n\n", text).strip()


SNIPPET_CONTEXT = 40  # characters kept either side of a match (every pattern's own span is short, so this bounds it)


@dataclass(frozen=True)
class InjectionMatch:
    """One heuristic that fired: its name and the text around the match, so a person can judge it afterwards."""

    name: str
    snippet: str


def find_injections(text: str) -> list[InjectionMatch]:
    """Every heuristic that matches, each with a short snippet. Heuristics are signals, not a security boundary."""
    found = []
    for name, pattern in INJECTION_PATTERNS.items():
        if match := pattern.search(text):
            start, end = max(0, match.start() - SNIPPET_CONTEXT), min(len(text), match.end() + SNIPPET_CONTEXT)
            found.append(InjectionMatch(name, " ".join(text[start:end].split())))
    return found


def detect_injection(text: str) -> list[str]:
    """Names of the heuristics that match (see `find_injections` for the snippets)."""
    return [m.name for m in find_injections(text)]


def wrap_untrusted(source_id: str, text: str) -> str:
    safe = _TAG_BREAKOUT.sub("[removed-tag]", text)
    return f'<untrusted_source id="{source_id}">\n{safe}\n</untrusted_source>'


def wrap_user_input(kind: str, text: str) -> str:
    """Mark text a user supplied (or a model derived from it) as data: `<topic>...</topic>`.

    Angle brackets are removed so the text cannot close its own tag. The input gate already rejects them in anything
    a person types (ADR-006); this covers text a model wrote, and keeps every prompt consistent through one helper.
    """
    return f"<{kind}>{_ANGLE_BRACKETS.sub(' ', text)}</{kind}>"
