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
    resolved_normalized_span: tuple[int, int] | None = None
    normalized_span_valid: bool | None = None
    table_cell_id: str | None = None
    calculation_id: str | None = None


def canonical_fold(text: str) -> str:
    """Canonical whitespace-normalized page text matching the frozen evaluator contract."""
    return " ".join((text or "").split())


def _fold(text: str) -> str:
    return canonical_fold(text)


def map_raw_span_to_normalized(
    raw_text: str,
    raw_span: tuple[int, int],
) -> tuple[int, int] | None:
    """Map exact character offsets in raw physical text to canonical whitespace-normalized text.

    Preserves exact token boundaries across multiple spaces, tabs, CRLF/LF line endings,
    nonbreaking spaces, leading/trailing whitespace, and repeated financial values.
    """
    if not raw_text or len(raw_span) != 2:
        return None
    r_start, r_end = raw_span
    if type(r_start) is not int or type(r_end) is not int:
        return None
    if not (0 <= r_start < r_end <= len(raw_text)):
        return None
    norm_pos = 0
    norm_left: int | None = None
    norm_right: int | None = None
    for token in re.finditer(r"\S+", raw_text):
        t_start, t_end = token.start(), token.end()
        t_len = t_end - t_start
        n_start = norm_pos
        n_end = n_start + t_len
        if t_end > r_start and t_start < r_end:
            if norm_left is None:
                norm_left = n_start + max(0, r_start - t_start)
            norm_right = n_start + min(t_len, r_end - t_start)
        elif t_start >= r_end and norm_left is not None:
            break
        norm_pos = n_end + 1
    if norm_left is None or norm_right is None or not (0 <= norm_left < norm_right):
        return None
    folded_raw = canonical_fold(raw_text[r_start:r_end])
    folded_full = canonical_fold(raw_text)
    if norm_right > len(folded_full) or folded_full[norm_left:norm_right] != folded_raw:
        return None
    return (norm_left, norm_right)


def map_normalized_span_to_raw(
    raw_text: str,
    norm_span: tuple[int, int],
) -> tuple[int, int] | None:
    """Map canonical whitespace-normalized character offsets back to exact raw physical offsets."""
    if not raw_text or len(norm_span) != 2:
        return None
    n_left, n_right = norm_span
    if type(n_left) is not int or type(n_right) is not int:
        return None
    folded = canonical_fold(raw_text)
    if not (0 <= n_left < n_right <= len(folded)):
        return None
    while n_left < n_right and folded[n_left] == " ":
        n_left += 1
    while n_right > n_left and folded[n_right - 1] == " ":
        n_right -= 1
    if n_left >= n_right:
        return None
    norm_pos = 0
    raw_left: int | None = None
    raw_right: int | None = None
    for token in re.finditer(r"\S+", raw_text):
        t_start, t_end = token.start(), token.end()
        t_len = t_end - t_start
        n_start = norm_pos
        n_end = n_start + t_len
        if raw_left is None and n_start <= n_left < n_end:
            raw_left = t_start + (n_left - n_start)
        if n_start < n_right <= n_end:
            raw_right = t_start + (n_right - n_start)
            break
        norm_pos = n_end + 1
    if raw_left is None or raw_right is None or not (0 <= raw_left < raw_right <= len(raw_text)):
        return None
    if canonical_fold(raw_text[raw_left:raw_right]) != folded[n_left:n_right]:
        return None
    return (raw_left, raw_right)


def validate_normalized_span(
    raw_text: str,
    norm_span: tuple[int, int] | list[int],
    expected_value: str,
    *,
    allow_substring: bool = False,
) -> bool:
    """Validate that a serialized page_text_span points to expected_value in normalized text."""
    if not raw_text or not isinstance(norm_span, (tuple, list)) or len(norm_span) != 2:
        return False
    left, right = norm_span
    if type(left) is not int or type(right) is not int:
        return False
    folded = canonical_fold(raw_text)
    folded_val = canonical_fold(expected_value)
    if not folded_val or not (0 <= left < right <= len(folded)):
        return False
    captured = folded[left:right]
    return (folded_val in captured) if allow_substring else (captured == folded_val)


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
        raw_hint = source.get("raw_text_span")
        explicit_span = (
            isinstance(span, (list, tuple))
            and len(span) == 2
            and all(type(offset) is int for offset in span)
        )
        if explicit_span:
            left, right = int(span[0]), int(span[1])
            norm_ok = validate_normalized_span(
                physical,
                (left, right),
                raw_val,
                allow_substring=bool(table_cell_id),
            )
            if not norm_ok:
                return CitationResolution(
                    source_id=source_id,
                    document=doc,
                    page_1based=page,
                    reopened=False,
                    match_method=f"{extraction_method}:normalized_span_mismatch",
                    pdf_sha256=pdf_sha,
                    normalized_span_valid=False,
                    table_cell_id=table_cell_id,
                    calculation_id=calc_id,
                )
            raw_bounds = map_normalized_span_to_raw(physical, (left, right))
            if raw_bounds is None:
                return CitationResolution(
                    source_id=source_id,
                    document=doc,
                    page_1based=page,
                    reopened=False,
                    match_method=f"{extraction_method}:normalized_to_raw_failed",
                    pdf_sha256=pdf_sha,
                    normalized_span_valid=False,
                    table_cell_id=table_cell_id,
                    calculation_id=calc_id,
                )
            raw_left, raw_right = raw_bounds
            folded_full = canonical_fold(physical)
            if folded_full[left:right] == folded_val:
                if (
                    isinstance(raw_hint, (list, tuple))
                    and len(raw_hint) == 2
                    and all(type(o) is int for o in raw_hint)
                    and tuple(raw_hint) != raw_bounds
                ):
                    return CitationResolution(
                        source_id=source_id,
                        document=doc,
                        page_1based=page,
                        reopened=False,
                        match_method=f"{extraction_method}:raw_span_mismatch",
                        pdf_sha256=pdf_sha,
                        normalized_span_valid=False,
                        table_cell_id=table_cell_id,
                        calculation_id=calc_id,
                    )
                method = "exact_normalized_span"
                return CitationResolution(
                    source_id=source_id,
                    document=doc,
                    page_1based=page,
                    reopened=True,
                    match_method=f"{extraction_method}:{method}",
                    pdf_sha256=pdf_sha,
                    resolved_span=raw_bounds,
                    resolved_normalized_span=(left, right),
                    normalized_span_valid=True,
                    table_cell_id=table_cell_id,
                    calculation_id=calc_id,
                )
            scoped = [
                m
                for m in matches
                if raw_left <= m.start() and m.end() <= raw_right
            ]
            if (
                isinstance(raw_hint, (list, tuple))
                and len(raw_hint) == 2
                and all(type(o) is int for o in raw_hint)
            ):
                hint_left, hint_right = int(raw_hint[0]), int(raw_hint[1])
                hint_scoped = [
                    m for m in scoped if hint_left <= m.start() and m.end() <= hint_right
                ]
                if not hint_scoped:
                    return CitationResolution(
                        source_id=source_id,
                        document=doc,
                        page_1based=page,
                        reopened=False,
                        match_method=f"{extraction_method}:raw_span_mismatch",
                        pdf_sha256=pdf_sha,
                        normalized_span_valid=False,
                        table_cell_id=table_cell_id,
                        calculation_id=calc_id,
                    )
                scoped = hint_scoped
            if scoped:
                matches = _aligned_column(physical, scoped, source.get("table_column"))
            else:
                return CitationResolution(
                    source_id=source_id,
                    document=doc,
                    page_1based=page,
                    reopened=False,
                    match_method=f"{extraction_method}:value_not_in_normalized_span",
                    pdf_sha256=pdf_sha,
                    normalized_span_valid=False,
                    table_cell_id=table_cell_id,
                    calculation_id=calc_id,
                )
        if len(matches) > 1 and source.get("row_label"):
            label = _fold(str(source["row_label"]))
            rows = [m for m in matches if label in _fold(
                physical[physical.rfind("\n",0,m.start())+1:physical.find("\n",m.end()) if "\n" in physical[m.end():] else None])]
            if len(rows) == 1:
                matches = rows
        if len(matches) == 1:
            match = matches[0]
            resolved_norm = map_raw_span_to_normalized(physical, match.span())
            method = (
                "normalized_row_span_match"
                if explicit_span
                else "normalized_value_match"
            )
            return CitationResolution(
                source_id=source_id, document=doc, page_1based=page, reopened=True,
                match_method=f"{extraction_method}:{method}", pdf_sha256=pdf_sha,
                resolved_span=match.span(),
                resolved_normalized_span=resolved_norm,
                normalized_span_valid=resolved_norm is not None,
                table_cell_id=table_cell_id, calculation_id=calc_id,
            )

        return CitationResolution(
            source_id=source_id,
            document=doc,
            page_1based=page,
            reopened=False,
            match_method=f"{extraction_method}:span_not_found",
            pdf_sha256=pdf_sha,
            normalized_span_valid=False if explicit_span else None,
            table_cell_id=table_cell_id,
            calculation_id=calc_id,
        )
