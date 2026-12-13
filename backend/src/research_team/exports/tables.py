"""Spreadsheet downloads (T-92): an XLSX with three sheets (questions, claims, sources) and a CSV of the claims sheet.

Built from a run's stored `result` (draft, verdicts, sources, report check). Every cell is text from the web, a model
or a person, so none of it may become a formula: XLSX cells are typed as strings explicitly, and CSV cells that a
spreadsheet would read as a formula get a leading apostrophe (OWASP "CSV injection").
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from research_team.agents.intent import profile
from research_team.agents.schemas import DraftReport

QUESTION_HEADERS = ("Question id", "Question", "Status", "Reason", "Answering claims")
CLAIM_HEADERS = ("Claim id", "Section", "Claim", "Verdict", "Cause", "Flags", "Severity", "Answers", "Citations",
                 "Source URLs", "Quote")
SOURCE_HEADERS = ("Citation", "Title", "URL", "Domain", "Type", "Rating", "Published", "Age")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_STATUS = {"answered": "Answered", "partial": "Partly answered", "missing": "Not answered"}
MAX_COLUMN_WIDTH = 80
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class Tables:
    questions: list[tuple[str, ...]]
    claims: list[tuple[str, ...]]
    sources: list[tuple[str, ...]]


def build_tables(result: dict[str, Any]) -> Tables:
    """Rows for the three sheets. A run without a report check (single mode, older runs) has no question rows and
    blank flag columns; the claims and sources are still complete."""
    assessment = result.get("assessment") or {}
    sources = result.get("sources") or []
    by_id = {s["id"]: s for s in sources}
    checks = {s["id"]: s for s in assessment.get("sources", [])}
    verdicts = {v["claim_id"]: v for v in result.get("verdicts", [])}
    claim_checks = {c["claim_id"]: c for c in assessment.get("claims", [])}

    questions: list[tuple[str, ...]] = [
        (q["id"], q["question"], _STATUS.get(q["status"], q["status"]), q.get("reason", ""),
         ", ".join(q.get("claim_ids", []))) for q in assessment.get("questions", [])]

    claims: list[tuple[str, ...]] = []
    draft = DraftReport.model_validate(result["draft"]) if result.get("draft") else None
    for section in draft.sections if draft else []:
        for claim in section.claims:
            verdict = verdicts.get(claim.id, {})
            check = claim_checks.get(claim.id, {})
            cited = [by_id[sid] for sid in claim.citations if sid in by_id]
            claims.append((
                claim.id, section.heading, claim.text, verdict.get("verdict", "not checked"), verdict.get("code") or "",
                ", ".join(check.get("flags", [])), check.get("severity", ""),
                ", ".join(check.get("answers", claim.answers)),
                " ".join(f"[{s['citation']}]" for s in cited if s.get("citation")),
                " ".join(s["url"] for s in cited), claim.quote,
            ))

    source_rows: list[tuple[str, ...]] = []
    for source in sources:
        if not source.get("citation"):
            continue  # found but never cited: not part of the report
        check = checks.get(source["id"], {})
        source_rows.append((
            str(source["citation"]), source.get("title", ""), source["url"], check.get("domain", ""),
            check.get("type_label", ""), check.get("rating", ""), check.get("published") or "unknown",
            check.get("age", ""),
        ))
    return Tables(questions, claims, source_rows)


def to_xlsx(result: dict[str, Any], topic: str, intent: str | None) -> bytes:
    tables = build_tables(result)
    book = Workbook()
    sheets = [("Questions", QUESTION_HEADERS, tables.questions), ("Claims", CLAIM_HEADERS, tables.claims),
              ("Sources", SOURCE_HEADERS, tables.sources)]
    if profile(intent) is profile("data_analysis"):
        sheets = [sheets[1], sheets[2], sheets[0]]  # analysts want the claims (figures) first
    first = book.active
    assert first is not None
    book.remove(first)
    for title, headers, rows in sheets:
        sheet = book.create_sheet(title)
        _write_rows(sheet, [headers, *rows])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        if not rows and title == "Questions":
            sheet.cell(row=2, column=1, value="No report check for this run.")
    book.properties.title = topic[:200]
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _write_rows(sheet: Any, rows: Sequence[tuple[str, ...]]) -> None:
    widths: dict[int, int] = {}
    for r, row in enumerate(rows, start=1):
        for c, value in enumerate(row, start=1):
            cell = sheet.cell(row=r, column=c)
            cell.value = value
            cell.data_type = "s"  # never a formula, whatever the text starts with
            widths[c] = max(widths.get(c, 0), min(len(value), MAX_COLUMN_WIDTH))
    for c, width in widths.items():
        sheet.column_dimensions[get_column_letter(c)].width = max(width + 2, 10)


def safe_csv_cell(value: str) -> str:
    return f"'{value}" if value.startswith(_FORMULA_START) else value


def to_csv(result: dict[str, Any]) -> str:
    """The claims sheet as CSV, UTF-8 with a byte-order mark so spreadsheet apps read non-ASCII text correctly."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CLAIM_HEADERS)
    for row in build_tables(result).claims:
        writer.writerow([safe_csv_cell(v) for v in row])
    return "﻿" + buffer.getvalue()
