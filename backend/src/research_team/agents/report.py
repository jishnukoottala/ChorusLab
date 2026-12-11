"""Report rendering (FR-06): numbered citations, flagged claims, source list."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from research_team.agents.deps import Source
from research_team.agents.prompts import format_date
from research_team.agents.schemas import ClaimVerdict, DraftReport

_MD_SPECIAL = re.compile(r"([\[\]\\`*_<>])")
FLAG = "*(unverified)*"


def _escape(text: str) -> str:
    return _MD_SPECIAL.sub(r"\\\1", text)


@dataclass(frozen=True)
class RenderedReport:
    markdown: str
    citation_numbers: dict[str, int]  # source_id -> [n]
    total_claims: int
    supported_claims: int

    @property
    def all_supported(self) -> bool:
        return self.total_claims > 0 and self.supported_claims == self.total_claims


def render_report(
    draft: DraftReport, verdicts: dict[str, ClaimVerdict], sources: dict[str, Source], published: date
) -> RenderedReport:
    """`published` is the server's date when the report is rendered: a reader of a saved or downloaded report can
    tell how current "latest" in it was."""
    numbers: dict[str, int] = {}
    lines = [f"# {_escape(draft.title)}", "", f"_Published {format_date(published)}_", ""]
    flagged: list[tuple[str, str]] = []
    supported = 0
    for section in draft.sections:
        if not section.claims:
            continue
        sentences = []
        for claim in section.claims:
            cites = []
            for source_id in claim.citations:
                if source_id in sources:
                    numbers.setdefault(source_id, len(numbers) + 1)
                    cites.append(f"[{numbers[source_id]}]")
            verdict = verdicts.get(claim.id)
            ok = verdict is not None and verdict.verdict == "supported"
            supported += ok
            marker = "" if ok else f" {FLAG}"
            if not ok:
                flagged.append((claim.text, verdict.reason if verdict else "not verified"))
            sentences.append(f"{_escape(claim.text)}{''.join(cites)}{marker}")
        lines += [f"## {_escape(section.heading)}", "", " ".join(sentences), ""]

    if draft.limitations.strip():
        lines += ["## Limitations", "", _escape(draft.limitations.strip()), ""]
    total = len(draft.all_claims())
    lines += ["## Verification", "",
              f"{supported} of {total} claims were verified against their cited sources by the Critic."]
    if flagged:
        lines += ["", f"Claims marked {FLAG} could not be verified:", ""]
        lines += [f"- {_escape(text)}: _{_escape(reason)}_" for text, reason in flagged]
    lines += ["", "## Sources", ""]
    for source_id, number in sorted(numbers.items(), key=lambda item: item[1]):
        source = sources[source_id]
        lines.append(f"{number}. [{_escape(source.title)}](<{source.url}>)")
    return RenderedReport("\n".join(lines).strip() + "\n", numbers, total, supported)
