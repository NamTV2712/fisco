"""Extract the five credit-quality groups in bank notes from persisted page OCR."""

import re
from datetime import date
from pathlib import Path
from typing import Any

from src.ingestion.vn_pdf_parser import (
    VnOcrBox,
    VnOcrCellHypothesis,
    VnOcrPageResult,
    strip_vietnamese_diacritics,
)
from src.ingestion.vn_pdf_store import VnCellOrSpanRecord

# OCR can lose accented vowels on small labels. Require all five labels, in order.
_GROUPS = (
    r"no? du? tieu chua?n",
    r"no? ca?n chu y",
    r"no? duo?i tieu chua?n",
    r"no? nghi ngo?",
    r"no? co kha? nang ma?t vo?n",
)


def _text(box: VnOcrBox) -> str:
    return " ".join(strip_vietnamese_diacritics(box.text).casefold().split())


def _y(box: VnOcrBox) -> float:
    return (box.bbox_pdf[1] + box.bbox_pdf[3]) / 2


def _loan_column(page: VnOcrPageResult, header: str) -> list[VnOcrBox]:
    """Locate the VND column using the date and unit, excluding percentage columns."""
    boxes = sorted(page.boxes, key=_y)
    titles = [b for b in boxes if re.search(r"\bcha?t luo?ng\b.*\bcho vay\b", _text(b))]
    if len(titles) != 1:
        return []
    top = _y(titles[0])
    dates = [b for b in boxes if 0 < _y(b) - top < 45 and b.text.strip() == header]
    if len(dates) != 1:
        return []
    units = [
        b
        for b in boxes
        if 0 < _y(b) - _y(dates[0]) < 24
        and abs(b.bbox_pdf[2] - dates[0].bbox_pdf[2]) <= 16
        and re.fullmatch(r"trie?u (?:vnd|dong)", _text(b))
    ]
    if len(units) != 1:
        return []
    unit = units[0]
    body = [b for b in boxes if 0 < _y(b) - _y(unit) < 170]
    labels = [
        b
        for b in body
        if b.bbox_pdf[2] < unit.bbox_pdf[0]
        and any(re.fullmatch(pattern, _text(b)) for pattern in _GROUPS)
    ]
    if len(labels) != 5 or not all(
        re.fullmatch(p, _text(b)) for p, b in zip(_GROUPS, labels)
    ):
        return []
    column = [
        b
        for b in body
        if abs(b.bbox_pdf[2] - unit.bbox_pdf[2]) < 6
        and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", b.text.strip())
    ]
    if len(column) < 6 or any(abs(_y(a) - _y(b)) > 5 for a, b in zip(labels, column)):
        return []
    return column[:6]


def loan_quality_cells(
    page: VnOcrPageResult,
    *,
    pdf: Path,
    sha: str,
    period_end: str,
    scope: str,
    engine: Any,
) -> list[VnCellOrSpanRecord]:
    """Accept a unique, reconciled annual loan column with independent crop readings."""
    if scope not in ("consolidated", "parent") or not period_end.endswith("-12-31"):
        return []
    header = date.fromisoformat(period_end).strftime("%d/%m/%Y")
    column = _loan_column(page, header)
    if not column:
        return []
    vals = [int(b.text.strip().replace(".", "")) for b in column]
    if not vals[-1] or sum(vals[:5]) != vals[-1] or _y(column[5]) - _y(column[4]) > 45:
        return []
    n = page.page_1based
    image, w, h, rotation = engine.render_page_image(pdf, page_1based=n, dpi=page.dpi)
    if (
        rotation != page.rotation
        or abs(w - page.page_width_pt) > 1
        or abs(h - page.page_height_pt) > 1
    ):
        return []
    period = "FY" + period_end[:4]
    crops = []
    for box, value in zip(column, vals):
        crop = engine.read_region_from_image(
            image,
            page_1based=n,
            page_width_pt=w,
            page_height_pt=h,
            bbox=box.bbox_pdf,
            pad_px=3,
            unit_label="triệu đồng",
            period_label=period,
        )
        if (
            crop.blurred_or_occluded
            or crop.parsed_value != value
            or min(box.confidence, crop.confidence) < 0.90
        ):
            return []
        crops.append(crop)
    return _loan_records(page, sha, scope, period_end, column, crops)


def _loan_records(
    page: VnOcrPageResult,
    sha: str,
    scope: str,
    period_end: str,
    column: list[VnOcrBox],
    crops: list[VnOcrCellHypothesis],
) -> list[VnCellOrSpanRecord]:
    """Keep the addends and their joint bounding box for the computed numerator."""
    n = page.page_1based
    header = date.fromisoformat(period_end).strftime("%d/%m/%Y")
    period = "FY" + period_end[:4]
    vals = [int(b.text.strip().replace(".", "")) for b in column]
    result = []
    for code, label, start, stop in (
        ("NPL", "Nợ xấu / NPL (3 + 4 + 5)", 2, 5),
        ("LOANS", "Tổng dư nợ cho vay khách hàng / Gross customer loans", 5, 6),
    ):
        rows = column[start:stop]
        result.append(
            VnCellOrSpanRecord(
                record_id=f"vn_cell:{sha[:12]}:p{n}:B05:{code}:{period_end}",
                content_sha256=sha,
                page_index0=n - 1,
                page_1based=n,
                page_width=page.page_width_pt,
                page_height=page.page_height_pt,
                rotation=page.rotation,
                bbox=(
                    min(b.bbox_pdf[0] for b in rows),
                    rows[0].bbox_pdf[1],
                    max(b.bbox_pdf[2] for b in rows),
                    rows[-1].bbox_pdf[3],
                ),
                statement_kind="B05",
                table_row=start,
                table_col=None,
                column_header=header,
                line_code=code,
                row_label=label,
                raw_text=" + ".join(b.text for b in rows),
                decimal_value=str(sum(vals[start:stop]) * 1_000_000),
                unit_multiplier="1000000",
                unit_label="triệu đồng",
                period_kind="instant",
                period_label=period,
                period_end=period_end,
                scope=scope,
                extraction_method="re_ocr_verified",
                confidence=min(
                    min(b.confidence, c.confidence) for b, c in zip(column, crops)
                ),
                reocr_checked=True,
                reocr_raw_text=" + ".join(c.raw_text for c in crops[start:stop]),
                checks=("ocr_cell_ok", "eq_pass:loan_groups_total"),
                equation_ids=("loan_groups_total",),
                model_fingerprint=page.model_fingerprint,
            )
        )
    return result
