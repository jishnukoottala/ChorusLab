"""Report rendering (FR-06): numbered citations, flagged claims, source list."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from research_team.agents.assessment import Assessment, coverage_text, mix_text
from research_team.agents.deps import Source
from research_team.agents.intent import profile
from research_team.agents.prompts import format_date
from research_team.agents.schemas import ClaimVerdict, DraftReport, ReportSection

_MD_SPECIAL = re.compile(r"([\[\]\\`*_<>])")
FLAG = "*(unverified)*"
APPENDIX_HEADING = "Appendix: related findings"
_STATUS_LABEL = {"answered": "Answered", "partial": "Partly answered", "missing": "Not answered"}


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
    draft: DraftReport, verdicts: dict[str, ClaimVerdict], sources: dict[str, Source], published: date,
    assessment: Assessment | None = None, intent: str | None = None,
) -> RenderedReport:
    """`published` is the server's date when the report is rendered: a reader of a saved or downloaded report can
    tell how current "latest" in it was. With an `assessment` (the report check, ADR-009 part B), off-target sections
    move to an appendix at the end and a "Report check" section is added. The intent's own sections (its lead and
    tail, for example "Key messages" or "Options") are rendered one claim per bullet, so they can be scanned."""
    p = profile(intent)
    listed = {h.casefold() for h in p.lead + p.tail}
    numbers: dict[str, int] = {}
    lines = [f"# {_escape(draft.title)}", "", f"_Published {format_date(published)}_", ""]
    flagged: list[tuple[str, str]] = []
    supported = 0

    def section_lines(section: ReportSection, level: str) -> list[str]:
        nonlocal supported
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
        heading = [f"{level} {_escape(section.heading)}", ""]
        if p.bullets or section.heading.strip().casefold() in listed:
            return [*heading, *(f"- {s}" for s in sentences), ""]
        size = p.paragraph or len(sentences) or 1
        paragraphs = [" ".join(sentences[i:i + size]) for i in range(0, len(sentences), size)]
        return [*heading, *(line for text in paragraphs for line in (text, ""))]

    moved = assessment.moved_sections() if assessment else set()
    for index, section in enumerate(draft.sections):
        if section.claims and index not in moved:
            lines += section_lines(section, "##")
    appendix = [s for i, s in enumerate(draft.sections) if s.claims and i in moved]
    if appendix:
        lines += [f"## {APPENDIX_HEADING}", "",
                  "_The report check judged these findings off-target for the topic. They are kept here, not deleted._",
                  ""]
        for section in appendix:
            lines += section_lines(section, "###")

    if draft.limitations.strip():
        lines += ["## Limitations", "", _escape(draft.limitations.strip()), ""]
    if assessment is not None:
        lines += render_check(assessment)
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


def render_check(assessment: Assessment) -> list[str]:
    """The "Report check" section (B-7): question status first, then flagged claims, then the source mix."""
    lines = ["## Report check", "", f"{coverage_text(assessment.coverage)}.", ""]
    for question in assessment.questions:
        lines.append(f"- **{_STATUS_LABEL[question.status]}** ({question.id}): {_escape(question.question)} "
                     f"_{_escape(question.reason)}_")
    unsupported = sum(c.severity == "unsupported" for c in assessment.claims)
    weak = sum(c.severity == "weak" for c in assessment.claims)
    old = sum("old_source" in c.flags for c in assessment.claims)
    claim_line = f"Claims: {unsupported} unsupported, {weak} resting on one low-rated source"
    if old:
        claim_line += f", {old} citing only sources older than 3 years"
    lines += ["", claim_line + ".", "", f"Sources: {mix_text(assessment.mix)}", ""]
    judge = assessment.judge
    if judge.ran:
        lines.append("_Question status and section relevance were checked by AI and are not yet calibrated against "
                     "human labels._")
    else:
        lines.append(f"_Statuses come from the code check only: {_escape(judge.skipped_reason or 'no AI check')}._")
    if judge.note:
        lines += ["", f"_{_escape(judge.note)}_"]
    return [*lines, ""]
