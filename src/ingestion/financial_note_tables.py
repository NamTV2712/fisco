"""Structured cells from layout-preserving financial note pages."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from src.retrieval.canonical_json import canonical_sha256


TABLE_SCHEMA = "fisco-financial-note-table-v1"
_DATE = re.compile(r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+(?:19|20)\d{2}\b", re.I)
_AMOUNT = re.compile(r"(?<!\w)(?:\(\s*[\d,.]+\s*\)|[−-]?\d[\d,]*(?:\.\d+)?|[—–-])(?: *%)?")
_UNITS = re.compile(r"(?:\(\s*(?:\$\s*)?(?:in\s+)?|\bdollars\s+in\s+)(thousands?|millions?|billions?)\b", re.I)
_INVESTMENTS = re.compile(r"\bshort[- ]term investments\s*:\s*$", re.I)
_RESTRUCTURING = re.compile(r"\b(?:analysis|rollforward|roll.forward)\b.*\brestructuring\b.*\bliabilit", re.I)
_EMPLOYEES = re.compile(r"\bemployee (?:costs|liabilities)\b", re.I)
_TOTAL_COSTS = re.compile(r"\b(?:restructuring\s*total|total\s*restructuring|total\s+costs)\b", re.I)


@dataclass(frozen=True)
class NoteColumn:
    header: str
    year: int
    basis: str
    end: date | None = None
    measure: str | None = None


@dataclass(frozen=True)
class NoteCell:
    raw: str
    value: Decimal | None


@dataclass(frozen=True)
class NoteRow:
    page: int
    index: int
    label: str
    printed: str
    cells: tuple[NoteCell, ...]


@dataclass(frozen=True)
class FinancialNoteTable:
    document: str
    title: str
    section: str
    family: str
    currency: str
    scale: str
    columns: tuple[NoteColumn, ...]
    rows: tuple[NoteRow, ...]

    def cell_record(self, row: NoteRow, column_index: int, *, pdf_sha256: str | None = None) -> dict[str, Any]:
        column = self.columns[column_index]
        cell = row.cells[column_index]
        identity = {"document": self.document, "pdf_sha256": pdf_sha256, "page_index0": row.page,
                    "row": row.index, "column": column_index, "schema": TABLE_SCHEMA}
        return {
            **identity, "cell_id": canonical_sha256(identity), "section": self.section, "table_title": self.title,
            "row_label": row.label, "column_header": column.header, "period_basis": column.basis,
            "fiscal_year": column.year, "period_end": column.end.isoformat() if column.end else None,
            "measure": column.measure, "currency": self.currency, "scale": self.scale,
            "printed_value": cell.raw, "decimal_value": str(cell.value) if cell.value is not None else None,
        }


def note_table_page(text: str) -> bool:
    return any(pattern.search(line) for line in text.splitlines() for pattern in (_INVESTMENTS, _RESTRUCTURING))


def _date(token: str) -> date | None:
    try:
        return datetime.strptime(token, "%B %d, %Y").date()
    except ValueError:
        return None


def _cell(raw: str) -> NoteCell:
    cleaned = raw.replace("−", "-").replace(",", "").replace("%", "").replace(" ", "")
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = "-" + cleaned[1:-1]
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        value = None
    return NoteCell(raw, value)


def _row(line: str, page: int, index: int, width: int, *, allow_blank_label: bool = False) -> NoteRow | None:
    """Read a complete numeric suffix with layout gaps between physical columns."""
    matches = list(_AMOUNT.finditer(line))
    if len(matches) < width:
        return None
    slots = matches[-width:]
    if line[slots[-1].end():].strip() or any(
        line[left.end():right.start()].strip(" $€£\t") or right.start() - left.end() < 2
        for left, right in zip(slots, slots[1:])
    ):
        return None
    prefix = line[:slots[0].start()].rstrip("$€£ \t")
    if prefix and slots[0].start() - len(prefix) < 2:
        return None
    label = re.sub(r"(?:\s{2,}Level\s+\d|\([\da-z]+\))\s*$", "", prefix.strip(), flags=re.I).rstrip(" :")
    if label or allow_blank_label:
        return NoteRow(page, index, label, line, tuple(_cell(match[0]) for match in slots))
    return None


def _unit(header: str, body: list[str]) -> tuple[str, str] | None:
    declared = {value.casefold().rstrip("s") + "s" for value in _UNITS.findall(header)}
    context = header + " " + " ".join(body[:8])
    currencies = {code for pattern, code in (
        (r"(?<!C)\$|\bUSD\b|\bU\.?S\.? dollars\b", "USD"),
        (r"C\$|\bCAD\b|\bCanadian dollars\b", "CAD"),
        (r"€|\bEUR\b", "EUR"),
        (r"£|\bGBP\b", "GBP"),
    ) if re.search(pattern, context, re.I)}
    if len(declared) == len(currencies) == 1:
        return next(iter(currencies)), next(iter(declared))
    return None


def _investments(document: str, page: int, lines: list[str], start: int) -> FinancialNoteTable | None:
    headers = lines[max(0, start - 12):start]
    dates = next((list(_DATE.finditer(line)) for line in reversed(headers) if len(_DATE.findall(line)) >= 2), [])
    ends = [_date(m[0]) for m in dates]
    if not dates or any(value is None for value in ends) or len(set(ends)) != len(ends):
        return None
    body = lines[start + 1:start + 28]
    unit = _unit(" ".join(headers), body)
    if unit is None:
        return None
    rows = []
    for index, line in enumerate(body, start + 1):
        row = _row(line, page, index, len(dates))
        if row is None:
            break
        rows.append(row)
        if _INVESTMENTS.fullmatch(row.label + ":"):
            columns = tuple(NoteColumn(match[0], end.year, "instant", end)
                            for match, end in zip(dates, ends, strict=True) if end is not None)
            return FinancialNoteTable(document, "Short-term investments", "Debt investments",
                                      "short_term_investments", *unit, columns, tuple(rows))
    return None


def _restructuring(document: str, page: int, lines: list[str], start: int) -> tuple[FinancialNoteTable, ...]:
    header_lines = lines[start + 1:start + 3]
    header = " ".join(header_lines)
    columns_at = []
    for pattern in (_EMPLOYEES, re.compile(r"\bfixed asset\b", re.I), re.compile(r"\bother costs\b", re.I), _TOTAL_COSTS):
        column = next((m for line in header_lines if (m := pattern.search(line))), None)
        if column is None:
            return ()
        columns_at.append(column)
    offsets = [column.start() for column in columns_at]
    if offsets != sorted(set(offsets)) or not re.search(r"\brelated costs\b", header, re.I):
        return ()
    unit = _unit(header, lines[start + 2:start + 12])
    if unit is None:
        return ()
    tables = []
    # Periods run down the rollforward. Each closing row is a point-in-time observation.
    for index in range(start + 1, min(len(lines), start + 24)):
        line = lines[index]
        stamp = _DATE.search(line)
        if stamp is None or not re.match(r"\s*liability balance\s+at\b", line, re.I):
            continue
        end = _date(stamp[0])
        row = _row(line, page, index, 4)
        if end is None or row is None:
            continue
        labels = (columns_at[0][0], "Fixed asset related costs", columns_at[2][0], columns_at[3][0] + " costs")
        columns = tuple(NoteColumn(f"{label} — {stamp[0]}", end.year, "instant", end, label) for label in labels)
        tables.append(FinancialNoteTable(document, "Restructuring liability", "Restructuring note",
                                         "restructuring_liability", *unit, columns, (row,)))
    return tuple(tables)


def read_note_tables(document: str, page: int, text: str) -> tuple[FinancialNoteTable, ...]:
    lines = text.splitlines()
    tables = []
    for index, line in enumerate(lines):
        if _INVESTMENTS.search(line):
            table = _investments(document, page, lines, index)
            if table is not None:
                tables.append(table)
        elif _RESTRUCTURING.search(line):
            tables.extend(_restructuring(document, page, lines, index))
    return tuple(tables)
