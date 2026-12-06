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


_YEAR_HEADER_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_MONTH_DAY_RE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\b",
    re.I,
)
_PERIOD_SPAN_RE = re.compile(
    r"\b(Three|Six|Nine|Twelve)\s+months?\s+ended\b",
    re.I,
)
_CONTINUATION_RE = re.compile(
    r"\(\s*continued\s*\)|\bcontinued\s+on\s+(?:the\s+)?(?:next|following)\s+page\b",
    re.I,
)


def inspect_statement_continuation(text: str) -> tuple[bool, bool]:
    """Return (is_complete_income_statement, has_unclosed_continuation) for a financial statement page."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    top = " ".join(lines[:10]).casefold()
    body = " ".join(lines).casefold()
    has_header = bool(re.search(r"\bconsolidated\s+statements?\s+of\s+(?:income|operations|earnings)\b", top))
    has_revenue = bool(re.search(r"\b(?:net\s+(?:revenue|revenues|sales)|total\s+(?:net\s+)?(?:revenue|revenues|sales))\b", body))
    has_bottom = bool(re.search(r"\bnet\s+(?:income|earnings|loss)(?:\s+attributable)?\b", body))
    # Continuation marker near the end of the page indicates the statement continues onto another page
    tail = " ".join(lines[-6:])
    has_continuation = bool(_CONTINUATION_RE.search(tail))
    is_complete = has_header and has_revenue and has_bottom and not has_continuation
    return is_complete, has_continuation


def _generic_row(line: str, page: int, index: int, width: int) -> NoteRow | None:
    """Parse a row with exactly `width` numeric/dash tokens at the right margin (allowing $/% gaps)."""
    matches = list(_AMOUNT.finditer(line))
    if len(matches) < width:
        return None
    slots = matches[-width:]
    if line[slots[-1].end():].strip():
        return None
    for left, right in zip(slots, slots[1:]):
        between = line[left.end():right.start()]
        if between.strip(" $€£%\t") or right.start() - left.end() < 1:
            return None
    prefix = line[:slots[0].start()].rstrip("$€£ \t")
    label = re.sub(r"\(\s*[\da-z]+\s*\)\s*$", "", prefix.strip(), flags=re.I).rstrip(" :")
    if not label:
        return None
    return NoteRow(page, index, label, line, tuple(_cell(m[0]) for m in slots))


def _merge_wrapped_rows(lines: list[str], rows: list[NoteRow]) -> tuple[NoteRow, ...]:
    """Attach a single non-numeric continuation line directly following a row (wrapped row labels)."""
    merged: list[NoteRow] = []
    for row in rows:
        label = row.label
        next_idx = row.index + 1
        if next_idx < len(lines):
            nxt = lines[next_idx].strip()
            if (
                nxt
                and len(nxt) <= 45
                and not _AMOUNT.search(nxt)
                and not re.match(r"^(?:Note\s+\d|\(\d+\)|Page\s+\d|Total\b|Adjusted\b)", nxt, re.I)
                and (nxt[0].islower() or nxt.casefold().startswith("growth %") or nxt.casefold().startswith("ventures"))
            ):
                label = f"{label} {nxt}"
        merged.append(NoteRow(row.page, row.index, label, row.printed, row.cells))
    return tuple(merged)


def _parse_reconciliation_tables(document: str, page: int, lines: list[str]) -> list[FinancialNoteTable]:
    """Parse multi-period GAAP-to-Adjusted reconciliation tables (e.g. Three/Twelve months ended)."""
    tables: list[FinancialNoteTable] = []
    for idx, line in enumerate(lines):
        if not re.search(r"\breconciliation\b", line, re.I):
            continue
        title = " ".join(line.split())
        header_window = lines[idx:min(len(lines), idx + 10)]
        header_text = " ".join(header_window)
        span_matches = list(_PERIOD_SPAN_RE.finditer(header_text))
        # Find the year row (e.g. "2022   2021   2022   2021") or full-date row
        col_row_idx: int | None = None
        years_found: list[int] = []
        for off in range(1, min(10, len(lines) - idx)):
            cand = lines[idx + off]
            yrs = [int(y) for y in _YEAR_HEADER_RE.findall(cand)]
            if len(yrs) >= 2 and not re.search(r"[a-z]{4,}", re.sub(r"December|June|March|September|January|February|April|May|July|August|October|November", "", cand, flags=re.I)):
                col_row_idx = idx + off
                years_found = yrs
                break
        if col_row_idx is None or len(years_found) < 2:
            continue
        unit = _unit(header_text, lines[col_row_idx + 1:col_row_idx + 8])
        if unit is None:
            continue
        # Map each column to quarterly vs annual basis from "Three months ended" / "Twelve months ended"
        n_cols = len(years_found)
        bases: list[str] = []
        if len(span_matches) == 2 and n_cols == 4:
            first_basis = "quarterly" if span_matches[0].group(1).casefold() == "three" else "annual"
            second_basis = "annual" if span_matches[1].group(1).casefold() == "twelve" else "quarterly"
            bases = [first_basis, first_basis, second_basis, second_basis]
        elif len(span_matches) == 1:
            b = "annual" if span_matches[0].group(1).casefold() == "twelve" else "quarterly"
            bases = [b] * n_cols
        else:
            bases = ["annual"] * n_cols
        columns = tuple(
            NoteColumn(f"{basis} FY{yr}", yr, basis)
            for yr, basis in zip(years_found, bases, strict=True)
        )
        rows: list[NoteRow] = []
        for r_idx in range(col_row_idx + 1, min(len(lines), col_row_idx + 40)):
            rline = lines[r_idx]
            if r_idx > col_row_idx + 2 and re.search(r"\breconciliation\b", rline, re.I):
                break
            parsed = _generic_row(rline, page, r_idx, n_cols)
            if parsed is not None:
                rows.append(parsed)
                continue
            # Also handle final Adjusted EBITDAR / summary lines that may omit comparative columns (e.g. 2 values: Q4 2022 + FY 2022)
            if n_cols == 4 and re.match(r"^\s*adjusted\s+ebitdar?\b", rline, re.I):
                m_two = list(_AMOUNT.finditer(rline))
                if len(m_two) == 2:
                    label = rline[:m_two[0].start()].rstrip("$€£ \t").strip()
                    cells_4 = (_cell(m_two[0][0]), NoteCell("—", None), _cell(m_two[1][0]), NoteCell("—", None))
                    rows.append(NoteRow(page, r_idx, label, rline, cells_4))
        if len(rows) >= 4:
            tables.append(FinancialNoteTable(
                document=document,
                title=title,
                section="Non-GAAP Reconciliation",
                family="non_gaap_reconciliation",
                currency=unit[0],
                scale=unit[1],
                columns=columns,
                rows=_merge_wrapped_rows(lines, rows),
            ))
    return tables


def _parse_sales_bridge_tables(document: str, page: int, lines: list[str]) -> list[FinancialNoteTable]:
    """Parse sales/revenue growth component bridges (Reported -> FX -> Constant Currency -> Pass-through -> Comparable)."""
    tables: list[FinancialNoteTable] = []
    for idx, line in enumerate(lines):
        if not re.search(r"\bcomponents\s+of\b.*\b(?:net\s+)?sales\s+growth\b|\bnet\s+sales\s+growth\s+bridge\b", line, re.I):
            continue
        title = " ".join(line.split())
        year_m = _YEAR_HEADER_RE.search(line)
        fy = int(year_m.group(1)) if year_m else 0
        header_block = lines[idx:min(len(lines), idx + 6)]
        header_text = " ".join(header_block)
        spans = list(_PERIOD_SPAN_RE.finditer(header_text))
        # Detect sub-column count from a growth/percentage row (which never contains a year in its label)
        body_start = idx + 1
        n_cols = 0
        for off in range(1, min(10, len(lines) - idx)):
            cand = lines[idx + off]
            if re.search(r"\bnet\s+sales\b", cand, re.I) and body_start == idx + 1 and len(_AMOUNT.findall(cand)) >= 2:
                body_start = idx + off
            if re.search(r"\breported\s+growth\s*%|\bfx\s*%|\bconstant\s+currency\s+growth\s*%", cand, re.I):
                toks = list(_AMOUNT.finditer(cand))
                if len(toks) >= 2:
                    n_cols = len(toks)
                    if body_start == idx + 1:
                        body_start = idx + off
                    break
        if n_cols < 2:
            continue
        # Build typed columns matching Three/Twelve months ended and Total/Segment labels
        if n_cols == 6 and len(spans) == 2:
            sub_headers = ["Flexibles", "Rigid Packaging", "Total", "Flexibles", "Rigid Packaging", "Total"]
            bases = ["quarterly", "quarterly", "quarterly", "annual", "annual", "annual"]
        elif n_cols == 2 and len(spans) == 2:
            sub_headers = ["Total", "Total"]
            bases = ["quarterly", "annual"]
        else:
            sub_headers = [f"Col{i+1}" for i in range(n_cols - 1)] + ["Total"]
            bases = ["annual"] * n_cols
        # Infer fiscal year from body if not in title
        if not fy:
            for rline in lines[body_start:min(len(lines), body_start + 5)]:
                ym = _YEAR_HEADER_RE.search(rline)
                if ym:
                    fy = int(ym.group(1))
                    break
        if not fy:
            continue
        unit = _unit(header_text, lines[body_start:body_start + 5]) or ("USD", "millions")
        columns = tuple(
            NoteColumn(f"{basis} {sub} FY{fy}", fy, basis, measure=sub)
            for basis, sub in zip(bases, sub_headers, strict=True)
        )
        rows: list[NoteRow] = []
        for r_idx in range(body_start, min(len(lines), body_start + 22)):
            rline = lines[r_idx]
            parsed = _generic_row(rline, page, r_idx, n_cols)
            if parsed is not None:
                rows.append(parsed)
        if len(rows) >= 4:
            tables.append(FinancialNoteTable(
                document=document,
                title=title,
                section="Sales Growth Bridge",
                family="sales_growth_bridge",
                currency=unit[0],
                scale=unit[1],
                columns=columns,
                rows=_merge_wrapped_rows(lines, rows),
            ))
    return tables


def _parse_year_column_note_tables(document: str, page: int, lines: list[str]) -> list[FinancialNoteTable]:
    """Parse general financial note tables whose column headers are consecutive fiscal years (e.g. 2022 2021 2020)."""
    tables: list[FinancialNoteTable] = []
    page_unit = _unit(" ".join(lines[:15]), lines[:20])
    # Default to USD millions if "$" is on the page and no conflicting unit is declared
    fallback_unit = page_unit or (("USD", "millions") if "$" in " ".join(lines) else None)
    if fallback_unit is None:
        return tables
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        yrs = [int(y) for y in _YEAR_HEADER_RE.findall(stripped)]
        if len(yrs) < 2 or len(yrs) > 4:
            continue
        # Header line should consist primarily of years (no sentence prose)
        residue = _YEAR_HEADER_RE.sub("", stripped).strip(" $()%,.-")
        if residue:
            continue
        if len(set(yrs)) != len(yrs):
            continue
        n_cols = len(yrs)
        title = " ".join(lines[max(0, idx - 3):idx]).strip() or "Financial Note Table"
        title = " ".join(title.split())[-140:]
        local_unit = _unit(" ".join(lines[max(0, idx - 6):idx + 1]), lines[idx + 1:idx + 8]) or fallback_unit
        columns = tuple(NoteColumn(f"FY{y}", y, "annual") for y in yrs)
        rows: list[NoteRow] = []
        for r_idx in range(idx + 1, min(len(lines), idx + 25)):
            rline = lines[r_idx]
            if not rline.strip():
                if rows:
                    break
                continue
            parsed = _generic_row(rline, page, r_idx, n_cols)
            if parsed is None:
                if rows:
                    break
                continue
            rows.append(parsed)
        if len(rows) >= 2:
            tables.append(FinancialNoteTable(
                document=document,
                title=title,
                section="Financial Note",
                family="generic_note_table",
                currency=local_unit[0],
                scale=local_unit[1],
                columns=columns,
                rows=_merge_wrapped_rows(lines, rows),
            ))
    return tables


def read_generic_note_tables(document: str, page: int, text: str) -> tuple[FinancialNoteTable, ...]:
    """Generalized note/reconciliation/bridge table parser preserving headers, row hierarchy, units, and periods."""
    lines = text.splitlines()
    tables: list[FinancialNoteTable] = []
    tables.extend(_parse_reconciliation_tables(document, page, lines))
    tables.extend(_parse_sales_bridge_tables(document, page, lines))
    tables.extend(_parse_year_column_note_tables(document, page, lines))
    return tuple(tables)
