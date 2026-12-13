"""Downloads (T-91, T-92): untrusted text can never become a formula, a tag or a link to a non-web address."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

from openpyxl import load_workbook
from pypdf import PdfReader

from research_team.agents.schemas import Claim, DraftReport, ReportSection
from research_team.exports.pdf import markdown_to_html, to_pdf
from research_team.exports.tables import build_tables, safe_csv_cell, to_csv, to_xlsx

HOSTILE = "=HYPERLINK(\"http://evil.example\",\"click\")"


def _result(text: str = HOSTILE) -> dict[str, Any]:
    draft = DraftReport(title="T", sections=[ReportSection(heading="-Sec", claims=[
        Claim(id="c1", text=text, citations=["s1"], quote="+1 quote", answers=["q1"])])])
    return {
        "draft": draft.model_dump(),
        "sources": [{"id": "s1", "url": "https://example.org/a", "title": "@title", "citation": 1},
                    {"id": "s2", "url": "https://example.org/b", "title": "never cited", "citation": None}],
        "verdicts": [{"claim_id": "c1", "verdict": "unsupported", "reason": "r", "code": "not_supported"}],
        "assessment": {
            "questions": [{"id": "q1", "question": "Q?", "status": "partial", "reason": "one source",
                           "claim_ids": []}],
            "claims": [{"claim_id": "c1", "answers": ["q1"], "flags": ["not_supported"], "severity": "unsupported"}],
            "sources": [{"id": "s1", "domain": "example.org", "type": "other", "type_label": "Other",
                         "rating": "unknown", "published": None, "age": "unknown"}],
        },
    }


def test_rows_carry_verdict_cause_flags_citation_and_only_cited_sources() -> None:
    tables = build_tables(_result())
    assert tables.questions == [("q1", "Q?", "Partly answered", "one source", "")]
    (claim,) = tables.claims
    assert claim[3:9] == ("unsupported", "not_supported", "not_supported", "unsupported", "q1", "[1]")
    assert [row[2] for row in tables.sources] == ["https://example.org/a"]
    assert tables.sources[0][6] == "unknown"


def test_xlsx_cells_that_look_like_formulas_stay_text() -> None:
    book = load_workbook(io.BytesIO(to_xlsx(_result(), "topic", None)))
    claim_row = list(book["Claims"].iter_rows(min_row=2))[0]
    assert all(cell.data_type == "s" for cell in claim_row)
    assert claim_row[2].value == HOSTILE  # verbatim, not evaluated
    assert book["Sources"]["B2"].data_type == "s"


def test_csv_neutralises_formula_starts_and_keeps_other_text() -> None:
    assert safe_csv_cell("=1+1") == "'=1+1" and safe_csv_cell("@x") == "'@x" and safe_csv_cell("-2") == "'-2"
    assert safe_csv_cell("plain") == "plain"
    rows = list(csv.reader(io.StringIO(to_csv(_result()).lstrip("﻿"))))
    assert rows[1][2] == "'" + HOSTILE and rows[1][1] == "'-Sec" and rows[1][10] == "'+1 quote"


def test_a_report_without_a_draft_gives_empty_sheets() -> None:
    assert build_tables({}).claims == [] and build_tables({"draft": None}).sources == []


def test_markdown_is_escaped_before_it_becomes_html() -> None:
    html = markdown_to_html('# A <img src="http://x/y.png"> title\n\nText \\_kept\\_ and _italic_ [1] *(unverified)*')
    assert "<img" not in html and "&lt;img" in html
    assert "_kept_" in html and "<i>italic</i>" in html and "<i>(unverified)</i>" in html


def test_only_web_links_become_links() -> None:
    html = markdown_to_html("1. [Good](<https://example.org/a?b=1&c=2>)\n2. [Bad](<javascript:alert(1)>)")
    assert '<a href="https://example.org/a?b=1&amp;c=2">Good</a>' in html
    assert "javascript" in html and 'href="javascript' not in html


def test_pdf_parses_back_with_unicode_text_and_its_footer() -> None:
    markdown = "# Heat pumps\n\n## Answer\n\nCO₂ fell by 50% — “quoted” é[1]\n\n## Sources\n\n" \
               "1. [Gov](<https://example.gov/a>)\n"
    pdf = to_pdf(markdown, run_id="abcdef123456", intent="decision_brief", generated=date(2026, 12, 13))
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text() or ""
    assert "Heat pumps" in text and "“quoted”" in text and "é" in text
    assert "decision brief" in text and "run abcdef12" in text and "13 December 2026" in text
