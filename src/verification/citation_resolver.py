"""Unified product-side CitationResolver (WP9 Problem D).

Reconciles raw spans, whitespace-normalized spans, verified table-cell row
spans, native PDFium extraction, and OCR cover recovery under one deterministic
reopening contract so worker provenance flags match physical filings.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict


class CitationResolution(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_id: str
    document: str | None = None
    page_1based: int | None = None
    reopened: bool
    match_method: str
    pdf_sha256: str | None = None
    resolved_span: tuple[int, int] | None = None
    table_cell_id: str | None = None
    calculation_id: str | None = None


def _fold(text: str) -> str:
    return " ".join((text or "").split())


def _aligned_column(physical, matches, column):
    """Use repeated right-aligned column stops, allowing blank intermediate cells."""
    if type(column) is not int or column < 0 or len(matches) < 2:
        return matches
    start = physical.rfind("\n", 0, matches[0].start()) + 1
    if "\n" in physical[start:matches[-1].end()]:
        return matches
    number = re.compile(r"(?<!\S)(?:\(?\d[\d,]*(?:\.\d+)?\)?|[-\u2013\u2014])(?=\s|$)")
    positions = {m.end()-start for m in matches}
    widths = []
    for line in physical.splitlines():
        row = [t.end() for t in number.finditer(line)]
        if len(row)<=max(column, 2):
            continue
        spacing = [b-a for a,b in zip(row,row[1:])]
        if min(spacing)<12 or max(spacing)-min(spacing)>9:
            continue
        if all(any(abs(p-stop)<=4 for stop in row) for p in positions):
            widths.append(row)
    if not widths:
        return matches
    full = max(map(len,widths))
    targets = [row[column] for row in widths if len(row)==full]
    if len(targets)<2 or max(targets)-min(targets)>4:
        return matches
    return [m for m in matches if all(abs(m.end()-start-t)<=4 for t in targets)]



class CitationResolver:
    """Single source-of-truth citation reopener for worker and verifier stages."""

    @classmethod
    def resolve(cls, source: Mapping[str, Any], pages: Any) -> CitationResolution:
        source_id = str(source.get("id") or "")
        doc = source.get("document")
        page = source.get("page")
        table_cell_id = source.get("table_cell_id")
        calc_id = source.get("calculation_id")
        if not isinstance(doc, str) or not doc or type(page) is not int or page < 1 or pages is None:
            return CitationResolution(
                source_id=source_id,
                document=doc if isinstance(doc, str) else None,
                page_1based=page if type(page) is int else None,
                reopened=False,
                match_method="missing_locator_or_pages",
                table_cell_id=table_cell_id,
                calculation_id=calc_id,
            )

        page_0 = page - 1
        physical = pages.get(doc, page_0)
        extraction_method = "cached_page"
        pdf_sha = getattr(pages, "pdf_sha256", {}).get(doc)

        if source.get("pdf_sha256") and source["pdf_sha256"] != pdf_sha:
            return CitationResolution(source_id=source_id, document=doc, page_1based=page,
                                      reopened=False, match_method="pdf_hash_mismatch", pdf_sha256=pdf_sha)

        # Native PDFium / OCR cover recovery when declared or when cached page is empty
        if source.get("pdf_extraction") and hasattr(pages, "cover_recovery"):
            rec = pages.cover_recovery(doc, page_0)
            if rec and rec.method == source.get("pdf_extraction") and rec.pdf_sha256 == source.get("pdf_sha256"):
                physical = rec.text
                extraction_method = rec.method
        if (not physical or not physical.strip()) and hasattr(pages, "recover_page_text"):
            rec_full = pages.recover_page_text(doc, page_0)
            if rec_full is not None and rec_full.text.strip():
                physical = rec_full.text
                extraction_method = rec_full.method

        if not physical:
            return CitationResolution(
                source_id=source_id,
                document=doc,
                page_1based=page,
                reopened=False,
                match_method="physical_page_unavailable",
                pdf_sha256=pdf_sha,
                table_cell_id=table_cell_id,
                calculation_id=calc_id,
            )

        raw_val = str(
            source.get("value")
            or source.get("raw_value")
            or source.get("quote")
            or source.get("row_label")
            or ""
        )
        folded_val = _fold(raw_val)
        span = source.get("page_text_span")

        if not folded_val:
            return CitationResolution(source_id=source_id, document=doc, page_1based=page,
                                      reopened=False, match_method="missing_evidence_text", pdf_sha256=pdf_sha)
        # Resolve normalized matches back to offsets in the physical source.
        literal = r"\s+".join(re.escape(word) for word in folded_val.split())
        if re.search(r"\d", folded_val):
            literal = r"(?<!\d)(?<!\d[.,])(?<!-)" + literal + r"(?!\d|[.,]\d)"
        matches = list(re.finditer(literal, physical))
        if (isinstance(span, (list, tuple)) and len(span) == 2
                and all(type(offset) is int for offset in span)):
            left, right = span
            # Legacy extractors export offsets into whitespace-folded page text.
            # Convert both endpoints to raw PDF text before checking the cell.
            tokens = list(re.finditer(r"\S+", physical))
            folded = _fold(physical)
            if 0 <= left < right <= len(folded) and folded_val in folded[left:right]:
                pos = 0
                for token in tokens:
                    stop = pos + len(token[0])
                    if pos <= left < stop:
                        raw_left = token.start() + left - pos
                        break
                    pos = stop + 1
                else:
                    raw_left = -1
                pos = 0
                for token in tokens:
                    stop = pos + len(token[0])
                    if pos < right <= stop:
                        if raw_left >= 0:
                            left, right = raw_left, token.start() + right - pos
                        break
                    pos = stop + 1
            if 0 <= left < right <= len(physical):
                scoped = [m for m in matches if m.span() == (left, right)
                          or (table_cell_id and left <= m.start() and m.end() <= right)]
                if scoped:
                    matches = _aligned_column(physical, scoped, source.get("table_column"))
        if len(matches) > 1 and source.get("row_label"):
            label = _fold(str(source["row_label"]))
            rows = [m for m in matches if label in _fold(
                physical[physical.rfind("\n",0,m.start())+1:physical.find("\n",m.end()) if "\n" in physical[m.end():] else None])]
            if len(rows) == 1:
                matches = rows
        if len(matches) == 1:
            match = matches[0]
            method = ("exact_raw_span" if isinstance(span, (tuple, list)) and tuple(span) == match.span() and match[0] == raw_val
                      else "normalized_value_match")
            return CitationResolution(
                source_id=source_id, document=doc, page_1based=page, reopened=True,
                match_method=f"{extraction_method}:{method}", pdf_sha256=pdf_sha,
                resolved_span=match.span(), table_cell_id=table_cell_id, calculation_id=calc_id,
            )

        return CitationResolution(
            source_id=source_id,
            document=doc,
            page_1based=page,
            reopened=False,
            match_method=f"{extraction_method}:span_not_found",
            pdf_sha256=pdf_sha,
            table_cell_id=table_cell_id,
            calculation_id=calc_id,
        )
