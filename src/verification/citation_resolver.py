"""Unified product-side CitationResolver (WP9 Problem D).

Reconciles raw spans, whitespace-normalized spans, verified table-cell row
spans, native PDFium extraction, and OCR cover recovery under one deterministic
reopening contract so worker provenance flags match physical filings.
"""

from __future__ import annotations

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
        folded_body = _fold(physical)
        span = source.get("page_text_span")

        # 1. Exact raw text span
        if isinstance(span, (list, tuple)) and len(span) == 2:
            left, right = int(span[0]), int(span[1])
            if 0 <= left < right <= len(physical):
                raw_slice = physical[left:right]
                if (raw_val and (raw_slice == raw_val or (table_cell_id and folded_val in _fold(raw_slice)))) or (
                    not raw_val and raw_slice.strip()
                ):
                    return CitationResolution(
                        source_id=source_id,
                        document=doc,
                        page_1based=page,
                        reopened=True,
                        match_method=f"{extraction_method}:exact_raw_span",
                        pdf_sha256=pdf_sha,
                        resolved_span=(left, right),
                        table_cell_id=table_cell_id,
                        calculation_id=calc_id,
                    )
            # 2. Whitespace-normalized span (including table-cell values inside verified row spans)
            if 0 <= left < right <= len(folded_body):
                norm_slice = folded_body[left:right]
                if (folded_val and (norm_slice == folded_val or (table_cell_id and folded_val in norm_slice))) or (
                    not folded_val and norm_slice.strip()
                ):
                    return CitationResolution(
                        source_id=source_id,
                        document=doc,
                        page_1based=page,
                        reopened=True,
                        match_method=f"{extraction_method}:normalized_span",
                        pdf_sha256=pdf_sha,
                        resolved_span=(left, right),
                        table_cell_id=table_cell_id,
                        calculation_id=calc_id,
                    )

        # 3. Direct substring match on whitespace-normalized page (for table cells or values without offsets)
        if folded_val:
            pos = folded_body.find(folded_val)
            if pos >= 0:
                return CitationResolution(
                    source_id=source_id,
                    document=doc,
                    page_1based=page,
                    reopened=True,
                    match_method=f"{extraction_method}:normalized_value_match",
                    pdf_sha256=pdf_sha,
                    resolved_span=(pos, pos + len(folded_val)),
                    table_cell_id=table_cell_id,
                    calculation_id=calc_id,
                )

        # 4. Chunk-backed evidence pointer with verified non-empty physical page
        if not folded_val and str(source.get("type") or "") in {"TEXT_EVIDENCE", "TABLE_EVIDENCE"} and folded_body:
            return CitationResolution(
                source_id=source_id,
                document=doc,
                page_1based=page,
                reopened=True,
                match_method=f"{extraction_method}:chunk_page_verified",
                pdf_sha256=pdf_sha,
                table_cell_id=table_cell_id,
                calculation_id=calc_id,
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
