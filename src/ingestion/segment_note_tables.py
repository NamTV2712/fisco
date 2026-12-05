"""Column groups and sparse reconciliation rows from filing notes."""

from __future__ import annotations

import re
from dataclasses import replace

from src.ingestion.financial_note_tables import (
    FinancialNoteTable,
    NoteCell,
    NoteColumn,
    NoteRow,
    _AMOUNT,
    _cell,
    _row,
    _unit,
)


_DURATION = re.compile(r"\b(three|six|nine|twelve) months ended\b", re.I)
_BASIS = {"three": "quarter", "six": "ytd", "nine": "ytd", "twelve": "annual"}
_YEAR = re.compile(r"(?<!\w)(?:19|20)\d{2}(?!\w)")
_YEAR_OR_CHANGE = re.compile(r"\b(?:(?:19|20)\d{2}|Change)\b", re.I)
_SUPPLEMENT = re.compile(r"^\s*supplemental data\s*[—–-]\s*(net revenues?|adjusted (?:property )?ebitdar[^\n]*)", re.I)
_GEOGRAPHIC = re.compile(r"^\s*(?:[A-Z]\.\s*)?geographic information\s*$", re.I)
_ORGANIC = re.compile(r"^\s*worldwide sales change\s*$", re.I)
_RECONCILIATION = re.compile(r"^\s*adjusted EBITDA, EBIT, Net income(?:,)? and EPS\s+", re.I | re.M)
_EBITDA_HEADER = re.compile(r"\bEBITDA\b", re.I)


def segment_note_page(text: str) -> bool:
    if _RECONCILIATION.search(text):
        return True
    return any(pattern.search(line) for line in text.splitlines() for pattern in (_SUPPLEMENT, _GEOGRAPHIC, _ORGANIC))


def _layout_rows(lines: list[str], page: int, start: int, width: int) -> tuple[NoteRow, ...]:
    """Read one contiguous table. Sparse cells keep the index of their physical column."""
    candidates = lines[start:start + 48]
    sample = next((line for line in candidates[:5] if _row(line, page, 0, width) is not None), None)
    if sample is None:
        return ()
    anchors = [m.end() for m in list(_AMOUNT.finditer(sample))[-width:]]
    spacing = min(right - left for left, right in zip(anchors, anchors[1:]))
    tolerance = min(10, spacing // 3)
    if tolerance < 2:
        return ()
    result = []
    for j, line in enumerate(candidates, start):
        matches = [m for m in _AMOUNT.finditer(line) if m.end() >= anchors[0] - tolerance]
        if not matches or line[matches[-1].end():].strip():
            wraps_interest = bool(re.search(r"non-controlling\s*$", line, re.I)
                                  and j + 1 < len(lines) and re.match(r"\s*interests\s", lines[j + 1], re.I))
            if result and not wraps_interest:
                break
            continue
        if any(line[l.end():r.start()].strip(" $€£\t") for l, r in zip(matches, matches[1:])):
            break
        row_cells: dict[int, NoteCell] = {}
        for match in matches:
            col = min(range(width), key=lambda i: abs(anchors[i] - match.end()))
            if abs(anchors[col] - match.end()) > tolerance or col in row_cells:
                break
            row_cells[col] = _cell(match[0])
        if len(row_cells) != len(matches):
            break
        prefix = line[:matches[0].start()].rstrip("$€£ \t")
        label = re.sub(r"\s*\([\da-z]+\)\s*$", "", prefix.strip(), flags=re.I)
        if label and not re.search(r"[A-Za-z]", label):
            break
        if label.casefold() == "interests" and j > 0:
            label = lines[j - 1].strip() + " " + label
        result.append(NoteRow(page, j, label, line, tuple(row_cells.get(i, NoteCell("", None)) for i in range(width))))
        if not label or re.fullmatch(r"(?:total(?:\s+.+)?|revenues|total company)", label, re.I):
            break
    return tuple(result)


def _breaking_years(lines: list[str], start: int) -> tuple[int, tuple[NoteColumn, ...]] | None:
    """Read year labels under explicit duration headers, including repeated years."""
    for index in range(start + 1, min(start + 12, len(lines))):
        groups = _DURATION.findall(lines[index])
        if len(groups) != 2:
            continue
        for header in range(index + 1, min(index + 5, len(lines))):
            marks = list(_YEAR_OR_CHANGE.finditer(lines[header]))
            if len(marks) not in {4, 6}:
                continue
            width = len(marks) // 2
            groups_of_marks = [marks[:width], marks[width:]]
            if any(any(not m[0].isdigit() for m in group[:2]) for group in groups_of_marks):
                continue
            cols = []
            for name, group in zip(groups, groups_of_marks, strict=True):
                basis = _BASIS[name.casefold()]
                if len({m[0] for m in group[:2]}) != 2:
                    break
                cols.extend(NoteColumn(f"{name} months ended {m[0]}", int(m[0] if m[0].isdigit() else group[0][0]),
                                       basis, measure="% change" if m[0].casefold() == "change" else "value")
                            for m in group)
            if len(cols) == len(marks):
                return header, tuple(cols)
    return None


def _reported_segments(document: str, page: int, lines: list[str], start: int, title: str, family: str):
    bound = _breaking_years(lines, start)
    if bound is None:
        return None
    header, columns = bound
    rows = _layout_rows(lines, page, header + 1, len(columns))
    unit = _unit(" ".join(lines[start:header + 1]), [row.printed for row in rows])
    if unit is None or len(rows) < 2:
        return None
    return FinancialNoteTable(document, title, title, family, *unit, columns, rows)


def _organic_sales(document: str, page: int, lines: list[str], start: int):
    header = next((i for i in range(start + 1, min(start + 6, len(lines)))
                   if re.search(r"\bby business segment\b.*\borganic sales\b", lines[i], re.I)), None)
    date_line = " ".join(lines[max(0, start - 2):start + 1])
    years = _YEAR.findall(date_line)
    names = ("Organic sales", "Acquisitions", "Divestitures", "Translation", "Total sales change")
    if header is None or len(years) != 1 or any(name.casefold() not in lines[header].casefold() for name in names):
        return None
    columns = tuple(NoteColumn(f"Year ended {years[0]} — {name}", int(years[0]), "annual", measure=name) for name in names)
    rows = _layout_rows(lines, page, header + 1, len(columns))
    if len(rows) < 3 or rows[-1].label.casefold() != "total company":
        return None
    return FinancialNoteTable(document, "Worldwide sales change by business segment", "MD&A",
                              "organic_sales", "%", "units", columns, rows)


def _reconciliation(document: str, page: int, lines: list[str]):
    for index, line in enumerate(lines[:15]):
        years = _YEAR.findall(line)
        groups = _DURATION.findall(line)
        if len(years) != 2 or len(groups) != 2 or groups[0].casefold() != groups[1].casefold():
            continue
        for header in range(index + 1, min(index + 6, len(lines))):
            header_text = lines[header]
            if len(_EBITDA_HEADER.findall(header_text)) != 2 or len(re.findall(r"\bEBIT\b", header_text)) != 2:
                continue
            ordered = re.split(r"\bEBITDA\b", header_text, flags=re.I)[1:]
            if any(not re.search(r"\bEBIT\b.*\bIncome\b", text, re.I) for text in ordered):
                continue
            rows = _layout_rows(lines, page, header + 1, 8)
            unit = _unit(header_text, [row.printed for row in rows])
            end = next((i for i, row in enumerate(rows) if _RECONCILIATION.match(row.label + " ")), None)
            if unit is None or end is None:
                continue
            names = ("EBITDA", "EBIT", "Net income", "Diluted EPS")
            columns = tuple(NoteColumn(f"{groups[0]} months ended {year} — {name}", int(year),
                                       _BASIS[groups[0].casefold()], measure=name) for year in years for name in names)
            return FinancialNoteTable(document, "Adjusted EBITDA, EBIT, Net income and EPS",
                                      "Non-GAAP reconciliation", "adjusted_measures", *unit, columns, rows[:end + 1])
    return None


def read_segment_note_tables(document: str, page: int, text: str) -> tuple[FinancialNoteTable, ...]:
    lines = text.splitlines()
    tables = []
    for index, line in enumerate(lines):
        if match := _SUPPLEMENT.search(line):
            family = "segment_ebitdar" if "ebitdar" in match[1].casefold() else "segment_revenue"
            table = _reported_segments(document, page, lines, index, match[1], family)
        elif _GEOGRAPHIC.search(line):
            table = _reported_segments(document, page, lines, index, line.strip(), "geographic_revenue")
        elif _ORGANIC.search(line):
            table = _organic_sales(document, page, lines, index)
        else:
            continue
        if table:
            tables.append(table)
    if _RECONCILIATION.search(text) and (table := _reconciliation(document, page, lines)):
        tables.append(table)
    return tuple(tables)


def join_note_continuations(tables: list[FinancialNoteTable]) -> list[FinancialNoteTable]:
    """Join adjacent physical pages only when an explicit continuation repeats the same header."""
    result: list[FinancialNoteTable] = []
    for table in sorted(tables, key=lambda tab: (tab.document, tab.rows[0].page, tab.rows[0].index)):
        previous = result[-1] if result else None
        title = re.sub(r"\s*\(?continued\)?\s*$", "", table.title, flags=re.I).strip()
        if (previous and title != table.title and previous.document == table.document
                and previous.title.casefold() == title.casefold() and previous.family == table.family
                and previous.columns == table.columns and previous.currency == table.currency and previous.scale == table.scale
                and previous.rows[-1].page + 1 == table.rows[0].page
                and not {row.label for row in previous.rows}.intersection(row.label for row in table.rows)):
            result[-1] = replace(previous, rows=previous.rows + table.rows)
        else:
            result.append(table)
    return result
