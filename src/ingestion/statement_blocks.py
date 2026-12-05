"""Column-aware views over the immutable text chunks of a frozen filing."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable


_YEAR = re.compile(r"(?<!\w)(?:19|20)\d{2}(?!\w)")
_NUMBER = re.compile(r"\(\s*[\d,]+(?:\.\d+)?\s*\)|[-−]?\d[\d,]*(?:\.\d+)?|[—–-]")
STATEMENT_TITLE = re.compile(r"^(?:consolidated )?statements? of (?:income|earnings|operations|cash flows)|^results of operations$|^consolidated balance sheets?", re.I)


@dataclass(frozen=True)
class SourceLine:
    chunk: dict[str, Any]
    index: int
    text: str

    def locator(self) -> dict[str, Any]:
        return {"chunk_id": self.chunk["chunk_id"], "document_id": self.chunk.get("document_id") or self.chunk["doc_name"],
                "page": self.chunk["page_number"], "line_index": self.index, "quoted_span": self.text}


@dataclass(frozen=True)
class StatementRow:
    line: SourceLine
    header: SourceLine
    years: tuple[int, ...]
    label: str
    tokens: tuple[str, ...]
    title: str | None = None
    amount_unit: str | None = None
    scale: str | None = None

    def cell(self, year: int) -> dict[str, Any] | None:
        if year not in self.years:
            return None
        index = self.years.index(year)
        token = self.tokens[index].strip()
        if token in {"—", "–", "-"}:
            return None
        value = Decimal(token.replace(",", "").replace("−", "-").replace("(", "-").replace(")", "").replace(" ", ""))
        return dict(self.line.locator(), header=self.header.locator(), column=index, year=year,
                    label=self.label, raw_value=token, value=str(value), table_title=self.title,
                    unit="%" if "%" in self.line.text or "percent" in self.header.text.casefold() else self.amount_unit,
                    scale=self.scale, scope="consolidated" if "consolidated" in (self.title or "").casefold() else None)


def fiscal_columns(text: str) -> tuple[int, ...]:
    years = tuple(int(v) for v in _YEAR.findall(text))
    if not 2 <= len(years) <= 6 or len(set(years)) != len(years):
        return ()
    # A prose reference to multiple years is not a table header.
    if not re.search(r"(?:19|20)\d{2}\s+(?:19|20)\d{2}", text) or len(text) > 160:
        return ()
    return years


def statement_rows(chunks: Iterable[dict[str, Any]]) -> tuple[list[SourceLine], list[StatementRow]]:
    """Read one document page in source order, retaining separate header and row locators."""
    lines, rows = [], []
    header = None
    title = amount_unit = scale = None
    years: tuple[int, ...] = ()
    seen = set()
    for chunk in sorted(chunks, key=lambda c: (c.get("chunk_index", 0), c["chunk_id"])):
        for index, raw in enumerate(chunk["text"].splitlines()):
            text = raw.strip()
            if not text:
                continue
            line = SourceLine(chunk, index, text)
            lines.append(line)
            if STATEMENT_TITLE.search(text):
                header, years = None, ()
                title, amount_unit, scale = text, None, None
            declared = re.search(r"\b(?:in |\()(thousands|millions|billions)\b", text, re.I)
            if declared:
                scale = declared[1].casefold()
            currency = re.search(r"\b(USD|CAD|EUR)\b", text)
            if currency:
                amount_unit = currency[1]
            columns = fiscal_columns(text)
            if columns:
                header, years = line, columns
                continue
            if header is None:
                continue
            # Match a complete numeric suffix, keeping placeholders in their columns.
            suffix = re.search(r"\s+(?=[($\-−—–\d])(?:[\d,.()$%\s−—–-]+)$", text)
            if suffix is None:
                continue
            label = text[:suffix.start()].strip()
            tokens = tuple(_NUMBER.findall(suffix.group()))
            if not label or len(tokens) not in {len(years), len(years) + int("change" in header.text.lower())}:
                continue
            key = (header.text, text)
            if key not in seen:
                rows.append(StatementRow(line, header, years, label, tokens, title, amount_unit, scale))
                seen.add(key)
    return lines, rows
