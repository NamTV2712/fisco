"""Auto Table Discovery, Normalization, Cell-Level Verification & Caching for Vietnam PDFs.

Handles BOTH:
1. Digital native-text Vietnam financial tables (e.g. FPT FY2024 Annual Report B02-DN/HN)
   using PDFium native text bounding boxes.
2. Scanned or hybrid Vietnam financial tables (e.g. SSI Q2 & H1 Reviewed 2024 B01-CTCK/HN)
   using header-strip OCR discovery, full-page PaddleOCR, merged multi-column splitting,
   single-cell crop cross-verification, and exact-VND accounting equation checks.

Zero page numbers are hardcoded in runtime discovery: the extractor locates statements
dynamically from document headers, form codes, and column labels, and caches verified
`VnCellOrSpanRecord` results by `(pdf_sha256, parser_version, model_fingerprint, rules_version)`.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from src.ingestion.vn_pdf_parser import (
    VAS_TT200_CODE_TO_METRIC,
    VasEquationCheck,
    VnOcrBox,
    VnOcrPageResult,
    detect_vn_table_unit,
    normalize_ws,
    parse_vietnamese_number,
    strip_vietnamese_diacritics,
    verify_vas_six_equations,
)
from src.ingestion.vn_pdf_store import (
    VN_OCR_MODEL_FINGERPRINT,
    VnCellOrSpanRecord,
    VnDocumentVersion,
    VnPilotCache,
    sha256_hex_file,
)

PARSER_VERSION = "vn-table-extractor-v1"
RULES_VERSION = "vas-exact-eq-v1"

# Target VAS codes per statement kind
B02_TARGET_CODES = ("01", "02", "10", "11", "20", "21", "22", "23", "25", "26", "30", "40", "50", "60", "61", "62")
B01_TARGET_CODES = ("100", "200", "270", "300", "400", "440")

_FORMATTED_LARGE_NUM_RE = re.compile(r"\(?\s*-?\d{1,3}(?:[.,]\d{3}){2,}\s*\)?")
_SINGLE_NUM_RE = re.compile(r"^\(?\s*-?\d{1,3}(?:[.,]\d{3})+\s*\)?$")
_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_VI_DATE_RE = re.compile(
    r"(?:ng[aà]y|t[aạ]?i\s+ng[aà]y)\s*(\d{1,2})\s*th[aá]ng\s*(\d{1,2})\s*n[aă]m\s*(20\d{2})",
    re.I,
)
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](20\d{2})\b")


def _balance_column_label(text: str) -> str:
    """Exclude monetary cells captured below a printed date in the OCR header band."""
    date_match = _SLASH_DATE_RE.match(text)
    if date_match:
        tail = text[date_match.end():].split()
        if (len(tail) >= 2 and tail[0].upper() in {"VND", "VNĐ"}
                and all(re.fullmatch(r"\(?-?\d[\d.,]*\)?", s) and not _SLASH_DATE_RE.fullmatch(s) for s in tail[1:])):
            return date_match[0]
    return text


@dataclass(frozen=True)
class ExtractedTableDocument:
    """Complete verified extraction output for one Vietnam PDF version."""

    cache_key: str
    content_sha256: str
    parser_version: str
    model_fingerprint: str
    rules_version: str
    from_cache: bool
    elapsed_ms: float
    pages_probed: int
    pages_ocred: int
    region_reocrs: int
    cells: tuple[VnCellOrSpanRecord, ...]
    equations: tuple[dict[str, Any], ...]
    debug_overlays: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "fisco-vn-extracted-doc-v1",
            "cache_key": self.cache_key,
            "content_sha256": self.content_sha256,
            "parser_version": self.parser_version,
            "model_fingerprint": self.model_fingerprint,
            "rules_version": self.rules_version,
            "from_cache": self.from_cache,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "pages_probed": self.pages_probed,
            "pages_ocred": self.pages_ocred,
            "region_reocrs": self.region_reocrs,
            "cells": [c.to_dict() for c in self.cells],
            "equations": list(self.equations),
            "debug_overlays": list(self.debug_overlays),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, from_cache: bool = True, elapsed_ms: float = 0.0) -> ExtractedTableDocument:
        cells: list[VnCellOrSpanRecord] = []
        for raw in data.get("cells", []):
            bbox = tuple(float(v) for v in raw["bbox"]) if raw.get("bbox") is not None else None
            multiplier = str(raw.get("unit_multiplier") or "1")
            unit = str(raw.get("unit_label") or "VND")
            if unit == "VND":
                # Older cached rows stored the currency in the display-unit field.
                unit = {"1000": "nghìn đồng", "1000000": "triệu đồng", "1000000000": "tỷ đồng"}.get(multiplier, unit)
            cells.append(
                VnCellOrSpanRecord(
                    record_id=str(raw["record_id"]),
                    content_sha256=str(raw["content_sha256"]),
                    page_index0=int(raw["page_index0"]),
                    page_1based=int(raw["page_1based"]),
                    page_width=float(raw["page_width"]) if raw.get("page_width") is not None else None,
                    page_height=float(raw["page_height"]) if raw.get("page_height") is not None else None,
                    rotation=int(raw.get("rotation", 0)),
                    bbox=bbox,  # type: ignore[arg-type]
                    statement_kind=str(raw["statement_kind"]),
                    table_row=raw.get("table_row"),
                    table_col=raw.get("table_col"),
                    column_header=(_balance_column_label(raw["column_header"])
                                   if raw["statement_kind"] == "B01" and raw.get("column_header")
                                   else raw.get("column_header")),
                    line_code=raw.get("line_code"),
                    row_label=str(raw.get("row_label") or ""),
                    raw_text=str(raw["raw_text"]),
                    decimal_value=raw.get("decimal_value"),
                    unit_multiplier=multiplier,
                    unit_label=unit,
                    period_kind=str(raw.get("period_kind") or "annual"),
                    period_label=str(raw.get("period_label") or ""),
                    scope=str(raw.get("scope") or "consolidated"),
                    extraction_method=str(raw.get("extraction_method") or "native_pdf_text"),
                    confidence=float(raw.get("confidence", 1.0)),
                    checks=tuple(str(x) for x in raw.get("checks", ())),
                    period_end=raw.get("period_end"),
                    verification_status=str(raw.get("verification_status") or "VERIFIED"),
                    reocr_checked=bool(raw.get("reocr_checked", False)),
                    reocr_raw_text=raw.get("reocr_raw_text"),
                    equation_ids=tuple(str(x) for x in raw.get("equation_ids", ())),
                    model_fingerprint=raw.get("model_fingerprint"),
                )
            )
        return cls(
            cache_key=str(data["cache_key"]),
            content_sha256=str(data["content_sha256"]),
            parser_version=str(data.get("parser_version") or PARSER_VERSION),
            model_fingerprint=str(data.get("model_fingerprint") or VN_OCR_MODEL_FINGERPRINT),
            rules_version=str(data.get("rules_version") or RULES_VERSION),
            from_cache=from_cache,
            elapsed_ms=elapsed_ms,
            pages_probed=int(data.get("pages_probed", 0)),
            pages_ocred=int(data.get("pages_ocred", 0)),
            region_reocrs=int(data.get("region_reocrs", 0)),
            cells=tuple(cells),
            equations=tuple(data.get("equations", ())),
            debug_overlays=tuple(data.get("debug_overlays", ())),
        )


def compute_extraction_cache_key(
    content_sha256: str,
    *,
    parser_version: str = PARSER_VERSION,
    model_fingerprint: str = VN_OCR_MODEL_FINGERPRINT,
    rules_version: str = RULES_VERSION,
) -> str:
    raw = f"{content_sha256}|{parser_version}|{model_fingerprint}|{rules_version}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _fold_upper(text: str) -> str:
    return strip_vietnamese_diacritics(normalize_ws(text)).upper()


def _detect_scope_from_header(header_text: str, official_scope: str | None = None) -> str | None:
    """Use filing metadata for missing OCR labels. Never reconcile conflicting scopes by guessing."""
    folded = _fold_upper(header_text)
    if "HOP NHAT" in folded or "/HN" in folded or re.search(r"H.?P\s*NH.?T", folded):
        detected = "consolidated"
    elif "RIENG" in folded or "CONG TY ME" in folded:
        detected = "parent"
    else:
        return official_scope if official_scope in {"parent", "consolidated"} else "consolidated"
    if official_scope in {"parent", "consolidated"} and detected != official_scope:
        return None
    return detected


def _detect_statement_kind_from_header(header_text: str) -> str | None:
    folded = _fold_upper(header_text)
    # Exclude off-balance-sheet pages and footnote/disclosure pages ("THUYẾT MINH BÁO CÁO TÀI CHÍNH")
    if "NGOAI BAO CAO" in folded or "NGOAI BANG" in folded or "THUYET MINH BAO CAO TAI CHINH" in folded:
        return None
    # Banking (TT49 / TT27): B03/TCTD is Income Statement; B02/TCTD is Balance Sheet (not corporate B02!)
    if re.search(r"\bB\s*[0O]?3\s*[-–/]\s*TCTD", folded):
        return "B03_TCTD"
    if re.search(r"\bB\s*[0O]?[24]\s*[-–/]\s*TCTD", folded):
        return None
    # Securities (TT210 / TT334): B02-CTCK uses separate codes (20=rev, 90=PBT, 200=NI)
    if re.search(r"\bB\s*[0O]?2\s*[-–]?\s*CTCK", folded):
        return "B02_CTCK"
    if (
        re.search(r"\bB\s*[0O]?2[AB]?\s*[-–]?\s*DN", folded)
        or "KET QUA HOAT DONG KINH DOANH" in folded
        or "KET QUA KINH DOANH" in folded
        or re.search(r"\bKE?T\s+QUA?\s+HO?A?T\s+DO?NG\s+KINH\s+DO?A?NH\b", folded)
    ):
        return "B02"
    if (
        re.search(r"\bB\s*[0O]?1[AB]?\s*[-–]?\s*(?:DN|CTCK)", folded)
        or "TINH HINH TAI CHINH" in folded
        or "TNH HINH TAI CHINH" in folded
        or "CAN DOI KE TOAN" in folded
        or re.search(r"\bCA?N\s+DO?I\s+KE?\s+TOA?N\b", folded)
    ):
        return "B01"
    return None


def _parse_statement_as_of_date(header_text: str) -> str | None:
    m = _VI_DATE_RE.search(strip_vietnamese_diacritics(header_text))
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    m2 = _SLASH_DATE_RE.search(header_text)
    if m2:
        d, mo, y = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return None


def _detect_unit_from_header(header_text: str) -> tuple[Decimal, str]:
    currency, multiplier, display_label = detect_vn_table_unit(header_text)
    if currency == "people":
        # Financial statements B01/B02/B03 are monetary; never misclassify signature text ("Người lập") as headcount
        return Decimal("1"), "VND"
    if currency == "VND" and multiplier == 1 and re.search(r"\bVND\b", _fold_upper(header_text)):
        return Decimal("1"), "VND"
    return multiplier, display_label


# --- Digital PDF Native Text + BBox Extraction (FPT B02-DN/HN & general B01/B02) ---


def _extract_pdfium_text_boxes(pdf_page: Any) -> list[VnOcrBox]:
    """Extract individual native text rects from a PDFium page in canonical top-left PDF points."""
    w_pt, h_pt = pdf_page.get_size()
    tp = pdf_page.get_textpage()
    n_rects = tp.count_rects()
    out: list[VnOcrBox] = []
    for i in range(n_rects):
        left, bottom, right, top = tp.get_rect(i)
        txt = normalize_ws(tp.get_text_bounded(left=left, bottom=bottom, right=right, top=top))
        if not txt:
            continue
        # Convert PDF bottom-left origin -> canonical top-left origin (x0, y0, x1, y1)
        x0 = max(0.0, min(float(w_pt), float(left)))
        y0 = max(0.0, min(float(h_pt), float(h_pt) - float(top)))
        x1 = max(0.0, min(float(w_pt), float(right)))
        y1 = max(0.0, min(float(h_pt), float(h_pt) - float(bottom)))
        bbox = (round(min(x0, x1), 2), round(min(y0, y1), 2), round(max(x0, x1), 2), round(max(y0, y1), 2))
        out.append(VnOcrBox(text=txt, bbox_px=bbox, bbox_pdf=bbox, confidence=1.0))
    return out


def _extract_digital_statement_from_boxes(
    boxes: Sequence[VnOcrBox],
    *,
    content_sha256: str,
    page_1based: int,
    page_width: float,
    page_height: float,
    rotation: int,
    stmt_kind: str,
    scope: str,
    unit_mult: Decimal,
    unit_label: str,
) -> tuple[list[VnCellOrSpanRecord], list[VasEquationCheck]]:
    """Parse a digital native-text VAS statement page into verified `VnCellOrSpanRecord` rows."""
    # Find column header boxes (year headers like "2024", "2023" on the right half of the page)
    header_limit_y = page_height * 0.30
    year_cols: list[tuple[float, float, str, str, str]] = []  # (x_left, x_right, header_label, period_label, period_end)
    for b in boxes:
        if b.bbox_pdf[1] > header_limit_y or b.bbox_pdf[0] < page_width * 0.45:
            continue
        m_yr = re.fullmatch(r"(20\d{2})", b.text.strip())
        if m_yr:
            yr = m_yr.group(1)
            year_cols.append((b.bbox_pdf[0], b.bbox_pdf[2], yr, f"FY{yr}", f"{yr}-12-31"))

    year_cols.sort(key=lambda item: item[0])
    # Deduplicate close column headers
    dedup_cols: list[tuple[float, float, str, str, str]] = []
    for col in year_cols:
        if dedup_cols and abs(col[0] - dedup_cols[-1][0]) < page_width * 0.05:
            continue
        dedup_cols.append(col)
    if not dedup_cols:
        return [], []

    # Locate the "Mã số" x-column (or left-most column holding VAS line codes)
    maso_x = None
    for b in boxes:
        if b.bbox_pdf[1] <= header_limit_y and "MA SO" in _fold_upper(b.text):
            maso_x = (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0
            break

    target_codes = set(B02_TARGET_CODES if stmt_kind == "B02" else B01_TARGET_CODES)
    code_boxes: list[VnOcrBox] = []
    for b in boxes:
        if b.bbox_pdf[1] <= header_limit_y * 0.65:
            continue
        tok = b.text.strip()
        if tok not in target_codes:
            continue
        cx = (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0
        if maso_x is not None:
            if abs(cx - maso_x) > page_width * 0.08:
                continue
        elif cx > page_width * 0.35:
            continue
        code_boxes.append(b)
    code_boxes.sort(key=lambda b: b.bbox_pdf[1])
    if not code_boxes:
        return [], []

    # Map each column's numeric boxes by right-edge proximity (numbers in Vietnamese statements are right-aligned!)
    col_right_anchors = [c[1] for c in dedup_cols]
    col_mid_splits = [
        (col_right_anchors[i] + col_right_anchors[i + 1]) / 2.0
        for i in range(len(col_right_anchors) - 1)
    ]

    def _assign_col_index(box: VnOcrBox) -> int | None:
        # Must sit in the numeric region (to the right of 50% of page or near column anchors)
        if box.bbox_pdf[2] < col_right_anchors[0] - page_width * 0.22:
            return None
        rx = box.bbox_pdf[2]
        best_idx = min(range(len(col_right_anchors)), key=lambda i: abs(rx - col_right_anchors[i]))
        if abs(rx - col_right_anchors[best_idx]) > page_width * 0.14:
            return None
        return best_idx

    raw_cells: list[dict[str, Any]] = []
    cells_by_col: dict[int, dict[tuple[str, str], Decimal]] = {i: {} for i in range(len(dedup_cols))}

    for row_idx, cb in enumerate(code_boxes):
        code = cb.text.strip()
        code_y0, code_y1 = cb.bbox_pdf[1], cb.bbox_pdf[3]
        row_h = max(10.0, code_y1 - code_y0)
        next_y0 = code_boxes[row_idx + 1].bbox_pdf[1] if row_idx + 1 < len(code_boxes) else (code_y1 + row_h * 3.0)
        band_top = code_y0 - row_h * 0.65
        band_bot = min(next_y0 - row_h * 0.2, code_y1 + row_h * 2.2)

        # Row label = text boxes to the right of code and left of the numeric area
        label_parts = [
            b.text
            for b in boxes
            if band_top <= (b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0 <= band_bot
            and b.bbox_pdf[0] > cb.bbox_pdf[2] + 2.0
            and b.bbox_pdf[2] < col_right_anchors[0] - page_width * 0.12
            and not _SINGLE_NUM_RE.fullmatch(b.text.strip())
        ]
        row_label = normalize_ws(" ".join(label_parts)) or f"Mã số {code}"

        # Find numeric cells in this row band — pick at most ONE vertically closest cell per column!
        code_mid_y = (code_y0 + code_y1) / 2.0
        best_per_col: dict[int, tuple[float, VnOcrBox]] = {}
        for b in boxes:
            cy = (b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0
            if not (band_top <= cy <= band_bot):
                continue
            if not _SINGLE_NUM_RE.fullmatch(b.text.strip()):
                continue
            col_idx = _assign_col_index(b)
            if col_idx is None:
                continue
            dist = abs(cy - code_mid_y)
            prev = best_per_col.get(col_idx)
            if prev is None or dist < prev[0]:
                best_per_col[col_idx] = (dist, b)

        for col_idx, (_, b) in sorted(best_per_col.items()):
            parsed = parse_vietnamese_number(b.text, convention="vi_dot_thousands")
            if parsed.value is None:
                continue
            val = parsed.value * unit_mult
            cells_by_col[col_idx][(stmt_kind, code)] = val
            raw_cells.append(
                {
                    "row_idx": row_idx,
                    "col_idx": col_idx,
                    "code": code,
                    "row_label": row_label,
                    "raw_text": b.text.strip(),
                    "value": val,
                    "bbox": b.bbox_pdf,
                    "confidence": b.confidence,
                }
            )

    # Verify exact VND equations per column independently
    all_eqs: list[VasEquationCheck] = []
    eq_status_by_col_code: dict[tuple[int, str], list[VasEquationCheck]] = {}
    for col_idx, col_map in cells_by_col.items():
        if not col_map:
            continue
        eqs = verify_vas_six_equations(
            col_map,
            display_unit_multiplier=unit_mult,
            exact_vnd=(unit_mult == Decimal("1")),
        )
        for eq in eqs:
            if eq.passed is not None:
                all_eqs.append(eq)
                for code in (eq.lhs_code, *eq.rhs_codes):
                    eq_status_by_col_code.setdefault((col_idx, code), []).append(eq)

    records: list[VnCellOrSpanRecord] = []
    for item in raw_cells:
        col_idx = item["col_idx"]
        code = item["code"]
        _, _, col_header, period_label, period_end = dedup_cols[col_idx]
        rel_eqs = eq_status_by_col_code.get((col_idx, code), [])
        failed_eqs = [eq.equation_id for eq in rel_eqs if eq.passed is False]
        passed_eqs = [eq.equation_id for eq in rel_eqs if eq.passed is True]

        checks = ["native_pdf_text_bbox", "column_aligned"]
        if passed_eqs:
            checks.extend(f"eq_pass:{eid}" for eid in passed_eqs)
        if failed_eqs:
            checks.extend(f"eq_fail:{eid}" for eid in failed_eqs)

        ver_status = "VERIFIED" if not failed_eqs else "ABSTAIN"
        records.append(
            VnCellOrSpanRecord(
                record_id=f"vn_cell:{content_sha256[:12]}:p{page_1based}:{stmt_kind}:{code}:{period_end}",
                content_sha256=content_sha256,
                page_index0=page_1based - 1,
                page_1based=page_1based,
                page_width=round(page_width, 2),
                page_height=round(page_height, 2),
                rotation=rotation,
                bbox=item["bbox"],
                statement_kind=stmt_kind,
                table_row=item["row_idx"],
                table_col=col_idx,
                column_header=col_header,
                line_code=code,
                row_label=item["row_label"],
                raw_text=item["raw_text"],
                decimal_value=str(item["value"]),
                unit_multiplier=str(unit_mult),
                unit_label=unit_label,
                period_kind="annual" if stmt_kind == "B02" else "instant",
                period_label=period_label,
                scope=scope,
                extraction_method="native_pdf_text",
                confidence=1.0,
                checks=tuple(checks),
                period_end=period_end,
                verification_status=ver_status,
                reocr_checked=False,
                equation_ids=tuple(passed_eqs or failed_eqs),
                model_fingerprint="native_pdfium",
            )
        )
    return records, all_eqs


# --- Scanned & Hybrid PDF OCR Table Discovery, Column Splitting & Cell Verification ---


def _infer_scanned_column_headers(
    boxes: Sequence[VnOcrBox],
    *,
    page_width: float,
    page_height: float,
    statement_as_of: str | None,
) -> list[tuple[float, float, str, str, str]]:
    """Infer 2 numeric date columns `(x0, x1, header_label, period_label, period_end)` from scanned table headers."""
    # Step 1: infer crisp numeric column x-bounds from well-separated single-number cells on the page
    single_num_boxes = [
        b
        for b in boxes
        if b.bbox_pdf[0] >= page_width * 0.45
        and _SINGLE_NUM_RE.fullmatch(b.text.strip())
    ]
    if len(single_num_boxes) < 2:
        return []

    # Cluster right edges (x1) into 2 columns (Vietnamese financial statements are strictly right-aligned)
    rxs = sorted(b.bbox_pdf[2] for b in single_num_boxes)
    # Find largest gap among sorted right-edges
    best_gap = 0.0
    split_x = None
    for a, b_val in zip(rxs, rxs[1:]):
        gap = b_val - a
        if gap > best_gap:
            best_gap = gap
            split_x = (a + b_val) / 2.0

    if split_x is None or best_gap < page_width * 0.04:
        return []

    col0_boxes = [b for b in single_num_boxes if b.bbox_pdf[2] <= split_x]
    col1_boxes = [b for b in single_num_boxes if b.bbox_pdf[2] > split_x]
    if not col0_boxes or not col1_boxes:
        return []

    c0_x0 = min(b.bbox_pdf[0] for b in col0_boxes)
    c0_x1 = max(b.bbox_pdf[2] for b in col0_boxes)
    c1_x0 = min(b.bbox_pdf[0] for b in col1_boxes)
    c1_x1 = max(b.bbox_pdf[2] for b in col1_boxes)

    # Step 2: collect header text above each numeric column
    header_y_max = page_height * 0.25
    c0_hdr_parts = [
        b.text
        for b in sorted(boxes, key=lambda x: (x.bbox_pdf[1], x.bbox_pdf[0]))
        if b.bbox_pdf[1] <= header_y_max and b.bbox_pdf[2] <= (c0_x1 + c1_x0) / 2.0 and b.bbox_pdf[0] >= c0_x0 - 25.0
    ]
    c1_hdr_parts = [
        b.text
        for b in sorted(boxes, key=lambda x: (x.bbox_pdf[1], x.bbox_pdf[0]))
        if b.bbox_pdf[1] <= header_y_max and b.bbox_pdf[0] >= (c0_x1 + c1_x0) / 2.0 - 15.0
    ]
    c0_hdr_text = normalize_ws(" ".join(c0_hdr_parts))
    c1_hdr_text = normalize_ws(" ".join(c1_hdr_parts))

    def _resolve_col_date(hdr: str, *, is_closing: bool) -> tuple[str, str, str]:
        hdr = _balance_column_label(hdr)
        as_of = _parse_statement_as_of_date(hdr)
        if as_of:
            yr = as_of[:4]
            mo = int(as_of[5:7])
            if mo == 6:
                return hdr, f"H1 FY{yr}", as_of
            if mo == 12:
                return hdr, f"FY{yr}", as_of
            return hdr, f"AS_OF_{as_of}", as_of
        folded = _fold_upper(hdr)
        # Fallback: standalone fiscal year in column header (e.g. '2024 VND ...' or '2023 VND ...')
        m_yr = re.search(r"\b(20\d{2})\b", hdr)
        if is_closing or "CUOI" in folded or "CUI" in folded:
            if not statement_as_of:
                if m_yr:
                    yr = m_yr.group(1)
                    return (hdr or yr), f"FY{yr}", f"{yr}-12-31"
                return (hdr or "Số cuối kỳ"), "UNRESOLVED_PERIOD", ""
            end_d = statement_as_of
            yr = end_d[:4]
            mo = int(end_d[5:7])
            pl = f"H1 FY{yr}" if mo == 6 else (f"FY{yr}" if mo == 12 else f"AS_OF_{end_d}")
            return (hdr or "Số cuối kỳ"), pl, end_d
        # Opening / prior year balance
        if not statement_as_of:
            if m_yr:
                yr = m_yr.group(1)
                return (hdr or yr), f"FY{yr}", f"{yr}-12-31"
            return (hdr or "Số đầu năm"), "UNRESOLVED_PERIOD", ""
        base_yr = int(statement_as_of[:4])
        if "DAU NAM" in folded or "DU NAM" in folded or "DAU" in folded:
            return (hdr or "Số đầu năm"), f"OPENING FY{base_yr}", f"{base_yr}-01-01"
        return (hdr or f"31/12/{base_yr - 1}"), f"FY{base_yr - 1}", f"{base_yr - 1}-12-31"

    c0_label, c0_period, c0_end = _resolve_col_date(c0_hdr_text, is_closing=True)
    c1_label, c1_period, c1_end = _resolve_col_date(c1_hdr_text, is_closing=False)

    return [
        (c0_x0, c0_x1, c0_label, c0_period, c0_end),
        (c1_x0, c1_x1, c1_label, c1_period, c1_end),
    ]


_B01_ANCHOR_CODES = frozenset({
    "100", "110", "120", "130", "140", "150", "200", "210", "220", "240", "250", "260",
    "270", "300", "310", "330", "400", "410", "440",
})


def _crop_agrees_with_full(full_val: Decimal | None, crop_hyp: Any) -> tuple[bool, str]:
    """Compare full-page OCR value vs padded single-cell crop re-OCR, handling adjacent-column edge digit bleed."""
    if full_val is None:
        return False, "ocr_unparseable_value"
    if crop_hyp.parsed_value is not None and crop_hyp.parsed_value == full_val:
        return True, "ocr_full_vs_crop_agree"
    # Handle padded crop clipping 1-2 stray space-separated digits from a neighboring column
    # (e.g. '61.823.889.921.880 6' or '8 17.910.675.072.988') or OCR dot/comma confusion in crop text
    raw_crop = str(getattr(crop_hyp, "raw_text", "") or "")
    if raw_crop and not getattr(crop_hyp, "blurred_or_occluded", False):
        if full_val == full_val.to_integral_value() and _vnd_display(raw_crop) != raw_crop:
            normalized = parse_vietnamese_number(_vnd_display(raw_crop), convention="vi_dot_thousands")
            if normalized.value == full_val:
                return True, "ocr_full_vs_crop_agree_grouping"
        for tok in re.findall(r"\(?-?\d{1,3}(?:[.,]\d{3})+\)?", raw_crop):
            parsed_tok = parse_vietnamese_number(tok, convention="vi_dot_thousands")
            if parsed_tok.value is not None and parsed_tok.value == full_val:
                return True, "ocr_full_vs_crop_agree_edge_trimmed"
    if crop_hyp.parsed_value is not None:
        return False, f"ocr_full_vs_crop_mismatch:{full_val}!={crop_hyp.parsed_value}"
    return False, "ocr_unparseable_value"


def _verify_balance_sheet_cells(
    records: list[VnCellOrSpanRecord],
) -> tuple[list[VnCellOrSpanRecord], list[VasEquationCheck]]:
    """Check B01 identities across continuation pages without mixing reporting columns."""
    groups: dict[tuple, list[int]] = {}
    checked = list(records)
    equations: list[VasEquationCheck] = []
    for i, cell in enumerate(records):
        key = (cell.content_sha256, cell.scope, cell.period_end, cell.period_label, cell.table_col,
               cell.unit_multiplier, cell.unit_label, cell.model_fingerprint)
        groups.setdefault(key, []).append(i)
    for indices in groups.values():
        first = records[indices[0]]
        cells = [records[i] for i in indices]
        codes = [c.line_code for c in cells]
        # Repeated rows can indicate another table or a second revision.
        ambiguous = {code for code in codes if codes.count(code) > 1}
        values = {
            ("B01", c.line_code): Decimal(c.decimal_value) for c in cells
            if c.line_code and c.line_code not in ambiguous and c.decimal_value is not None
            and "ocr_cell_ok" in c.checks and c.reocr_checked
        }
        scale = Decimal(first.unit_multiplier)
        checks = [eq for eq in verify_vas_six_equations(
            values, display_unit_multiplier=scale, exact_vnd=scale == 1,
        ) if eq.passed is not None]
        equations.extend(checks)
        # A conflicting identity must not let a different total from the
        # same column become a substitute for the disputed balance.
        consistent = all(eq.passed for eq in checks)
        for i in indices:
            cell = records[i]
            related = [eq for eq in checks if cell.line_code in (eq.lhs_code, *eq.rhs_codes)]
            verified = bool(related) and consistent
            notes = tuple(note for note in cell.checks if not note.startswith("eq_"))
            notes += tuple(f"eq_{'pass' if eq.passed else 'fail'}:{eq.equation_id}" for eq in related)
            if not consistent:
                notes += ("eq_inconsistent_column",)
            if not related:
                notes += ("eq_ambiguous_operands" if cell.line_code in ambiguous else "eq_incomplete_operands",)
            checked[i] = replace(
                cell, checks=notes, equation_ids=tuple(eq.equation_id for eq in related),
                extraction_method="re_ocr_verified" if verified else "paddle_ocr",
                verification_status="VERIFIED" if verified else "ABSTAIN",
            )
    return checked, equations


def _split_scanned_codes(page: VnOcrPageResult, statement: str) -> list[VnOcrBox]:
    """Separate left-hand codes merged with row labels only in a repeated, aligned column."""
    balance = statement == "B01"
    pattern = (
        r"^(\d{3})[ _]*(?=(?:\d{1,2}\.|[A-Z]+\.|[^\W\d_]{2}))"
        if balance
        else r"^(\d{1,2})[ _]*(?=\d{1,2}\.\s*[^\W\d_])"
    )
    anchors = _B01_ANCHOR_CODES if balance else _B02_CORE_ANCHOR_CODES
    matches = {}
    for box in page.boxes:
        x, y, right, _ = box.bbox_pdf
        if (
            x > page.page_width_pt * 0.25
            or y < page.page_height_pt * 0.14
            or right - x < 35
        ):
            continue
        match = re.match(pattern, box.text.strip())
        if match:
            code = match[1].zfill(2)
            if balance or code in _B02_ALL_VALID_CODES:
                matches[box] = (code, box.text.strip()[match.end() :])
    if not matches:
        return list(page.boxes)
    xs = sorted(b.bbox_pdf[0] for b in matches)
    matches = {
        b: v for b, v in matches.items() if abs(b.bbox_pdf[0] - xs[len(xs) // 2]) <= 9
    }
    aligned = {
        b.text.strip() for b in page.boxes if abs(b.bbox_pdf[0] - xs[len(xs) // 2]) <= 9
    }
    if (
        len(matches) < 3
        or len(({v[0] for v in matches.values()} | aligned) & anchors) < 2
    ):
        return list(page.boxes)
    out = []
    for box in page.boxes:
        if box not in matches:
            out.append(box)
            continue
        code, label = matches[box]
        x, y, right, bottom = box.bbox_pdf
        edge = x + len(code) * 5.5
        out.append(replace(box, text=code, bbox_pdf=(x, y, edge, bottom)))
        out.append(replace(box, text=label, bbox_pdf=(edge + 3, y, right, bottom)))
    return out


def _vnd_display(text: str) -> str:
    # Scanned whole-dong amounts often alternate comma and dot group separators.
    if re.fullmatch(r"\(?-?\d{1,3}(?:[.,]\d{3}){2,}\)?", text.strip()):
        return text.replace(",", ".")
    return text


def parse_and_verify_scanned_balance_sheet_page(
    page_result: VnOcrPageResult,
    *,
    full_pil_img: Any,
    ocr_engine: Any,
    content_sha256: str,
    official_scope: str | None = None,
    target_codes: Sequence[str] = ("100", "200", "270", "300", "400", "440"),
    min_confidence: float = 0.90,
) -> tuple[list[VnCellOrSpanRecord], list[VasEquationCheck]]:
    """Parse a scanned balance sheet OCR page (left OR middle Mã số column), split merged multi-column boxes, cross-verify every cell via crop re-OCR, and check exact VND equations (`270 = 100 + 200`, `440 = 300 + 400`)."""
    boxes = _split_scanned_codes(page_result, "B01")
    w_pt = page_result.page_width_pt
    h_pt = page_result.page_height_pt
    p1 = page_result.page_1based

    header_text = " ".join(b.text for b in boxes if b.bbox_pdf[1] <= h_pt * 0.26)
    scope = _detect_scope_from_header(header_text, official_scope)
    if scope is None:
        return [], []
    unit_mult, unit_label = _detect_unit_from_header(header_text)
    stmt_as_of = _parse_statement_as_of_date(header_text)

    cols = _infer_scanned_column_headers(
        boxes,
        page_width=w_pt,
        page_height=h_pt,
        statement_as_of=stmt_as_of,
    )
    if len(cols) < 2:
        return [], []

    c0_x0, c0_x1, c0_hdr, c0_period, c0_end = cols[0]
    c1_x0, c1_x1, c1_hdr, c1_period, c1_end = cols[1]
    col_mid_x = (c0_x1 + c1_x0) / 2.0

    # Dynamically locate the vertical `Mã số` column cluster (left for EY, middle for KPMG/PwC/Deloitte)
    code_candidates = [
        b
        for b in boxes
        if b.bbox_pdf[0] < min(w_pt * 0.64, c0_x0 - 8.0)
        and b.bbox_pdf[1] > h_pt * 0.14
        and re.fullmatch(r"\d{3}(?:\.\d[a-z]?)?", b.text.strip())
    ]
    clusters: list[list[VnOcrBox]] = []
    for cb in sorted(code_candidates, key=lambda b: (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0):
        cx = (cb.bbox_pdf[0] + cb.bbox_pdf[2]) / 2.0
        placed = False
        for cl in clusters:
            cl_x = sum((x.bbox_pdf[0] + x.bbox_pdf[2]) / 2.0 for x in cl) / len(cl)
            if abs(cx - cl_x) <= 18.0:
                cl.append(cb)
                placed = True
                break
        if not placed:
            clusters.append([cb])

    best_cluster: list[VnOcrBox] = []
    best_score = (-1, -1)
    for cl in clusters:
        distinct = {b.text.strip() for b in cl}
        anchor_hits = len(distinct & _B01_ANCHOR_CODES)
        sc = (anchor_hits, len(distinct))
        if sc > best_score:
            best_score = sc
            best_cluster = cl
    all_code_boxes = sorted(best_cluster, key=lambda b: b.bbox_pdf[1])
    code_is_middle = bool(all_code_boxes and (sum((b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 for b in all_code_boxes) / len(all_code_boxes)) > w_pt * 0.25)
    target_set = set(target_codes)
    extracted_raw: list[dict[str, Any]] = []

    for idx, cb in enumerate(all_code_boxes):
        code = cb.text.strip()
        if code not in target_set:
            continue
        code_y0, code_y1 = cb.bbox_pdf[1], cb.bbox_pdf[3]
        row_h = max(8.0, code_y1 - code_y0)
        next_y0 = all_code_boxes[idx + 1].bbox_pdf[1] if idx + 1 < len(all_code_boxes) else (code_y1 + row_h * 3.0)
        band_top = code_y0 - row_h * 0.55
        band_bot = min(next_y0 - row_h * 0.20, code_y1 + row_h * 2.8)

        # Row label (to the left of Mã số for KPMG/PwC/Deloitte middle-column, or right of Mã số for EY left-column)
        label_parts = [
            b.text
            for b in sorted(boxes, key=lambda x: (x.bbox_pdf[1], x.bbox_pdf[0]))
            if band_top <= (b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0 <= band_bot
            and (
                (b.bbox_pdf[2] < cb.bbox_pdf[0] - 2.0)
                if code_is_middle
                else (b.bbox_pdf[0] > cb.bbox_pdf[2] + 2.0 and b.bbox_pdf[2] < c0_x0 - 15.0)
            )
        ]
        row_label = normalize_ws(" ".join(label_parts)) or f"Mã số {code}"

        # Candidate numeric boxes inside this row band
        row_num_boxes = [
            b
            for b in boxes
            if band_top <= (b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0 <= band_bot
            and b.bbox_pdf[2] >= c0_x0 - 10.0
            and _FORMATTED_LARGE_NUM_RE.search(b.text)
        ]

        # Handle merged multi-column box (e.g. '71.107.553.198.713 69.241.327.102.648') by splitting at col_mid_x
        # and re-OCR'ing each split cell from the original rendered image!
        col_candidates: dict[int, tuple[str, tuple[float, float, float, float], float, bool]] = {}
        for nb in row_num_boxes:
            nums_in_box = _FORMATTED_LARGE_NUM_RE.findall(nb.text)
            spans_both = (nb.bbox_pdf[0] < col_mid_x - 10.0) and (nb.bbox_pdf[2] > col_mid_x + 10.0)
            if len(nums_in_box) >= 2 or spans_both:
                # Split along column boundary and re-OCR each column slice from original image
                left_bbox = (
                    min(nb.bbox_pdf[0], c0_x0),
                    nb.bbox_pdf[1],
                    min(col_mid_x - 2.0, max(c0_x1 + 2.0, col_mid_x - 2.0)),
                    nb.bbox_pdf[3],
                )
                right_bbox = (
                    max(col_mid_x + 2.0, min(c1_x0 - 2.0, col_mid_x + 2.0)),
                    nb.bbox_pdf[1],
                    max(nb.bbox_pdf[2], c1_x1),
                    nb.bbox_pdf[3],
                )
                for c_idx, split_bbox, expected_tok in (
                    (0, left_bbox, nums_in_box[0] if len(nums_in_box) >= 1 else ""),
                    (1, right_bbox, nums_in_box[1] if len(nums_in_box) >= 2 else ""),
                ):
                    hyp = ocr_engine.read_region_from_image(
                        full_pil_img,
                        page_1based=p1,
                        page_width_pt=w_pt,
                        page_height_pt=h_pt,
                        bbox=split_bbox,
                        unit_label=unit_label,
                        period_label=cols[c_idx][3],
                    )
                    # Record full-page expected token vs split crop
                    col_candidates[c_idx] = (
                        expected_tok.strip() or hyp.raw_text,
                        split_bbox,
                        min(nb.confidence, hyp.confidence),
                        True,
                    )
            else:
                cx = (nb.bbox_pdf[0] + nb.bbox_pdf[2]) / 2.0
                c_idx = 0 if cx < col_mid_x else 1
                previous = col_candidates.get(c_idx)
                if previous is None or abs(sum(nb.bbox_pdf[1::2])-code_y0-code_y1) < abs(sum(previous[1][1::2])-code_y0-code_y1):
                    col_candidates[c_idx] = (nb.text.strip(), nb.bbox_pdf, nb.confidence, False)

        # Now run mandatory single-cell crop cross-verification on EVERY extracted scanned cell
        for c_idx in (0, 1):
            if c_idx not in col_candidates:
                continue
            full_raw, cell_bbox, full_conf, was_split = col_candidates[c_idx]
            full_parsed = parse_vietnamese_number(_vnd_display(full_raw) if unit_mult == 1 else full_raw, convention="vi_dot_thousands")

            crop_hyp = ocr_engine.read_region_from_image(
                full_pil_img,
                page_1based=p1,
                page_width_pt=w_pt,
                page_height_pt=h_pt,
                bbox=cell_bbox,
                unit_label=unit_label,
                period_label=cols[c_idx][3],
            )
            checks: list[str] = ["paddle_ocr_full_page", "single_cell_crop_reocr"]
            if was_split:
                checks.append("merged_multicolumn_split_reocr")

            agree, agree_check = _crop_agrees_with_full(full_parsed.value, crop_hyp)
            checks.append(agree_check)
            disagree = not agree

            if crop_hyp.blurred_or_occluded:
                checks.append("ocr_occluded_or_blurred")
                disagree = True
            if full_conf < min_confidence or crop_hyp.confidence < min_confidence:
                checks.append(f"ocr_low_confidence:{min(full_conf, crop_hyp.confidence):.3f}")
                disagree = True

            final_val = (full_parsed.value * unit_mult) if full_parsed.value is not None else None
            if not disagree:
                checks.append("ocr_cell_ok")

            extracted_raw.append(
                {
                    "row_idx": idx,
                    "col_idx": c_idx,
                    "code": code,
                    "row_label": row_label,
                    "raw_text": full_raw,
                    "reocr_raw_text": crop_hyp.raw_text,
                    "value": final_val,
                    "bbox": cell_bbox,
                    "confidence": min(full_conf, crop_hyp.confidence),
                    "checks": checks,
                }
            )

    records: list[VnCellOrSpanRecord] = []
    for item in extracted_raw:
        c_idx = item["col_idx"]
        code = item["code"]
        _, _, col_hdr, period_label, period_end = cols[c_idx]
        records.append(
            VnCellOrSpanRecord(
                record_id=f"vn_cell:{content_sha256[:12]}:p{p1}:B01:{code}:{period_end}",
                content_sha256=content_sha256,
                page_index0=p1 - 1,
                page_1based=p1,
                page_width=round(w_pt, 2),
                page_height=round(h_pt, 2),
                rotation=page_result.rotation,
                bbox=item["bbox"],
                statement_kind="B01",
                table_row=item["row_idx"],
                table_col=c_idx,
                column_header=col_hdr,
                line_code=code,
                row_label=item["row_label"],
                raw_text=item["raw_text"],
                decimal_value=str(item["value"]) if item["value"] is not None else None,
                unit_multiplier=str(unit_mult),
                unit_label=unit_label,
                period_kind="instant",
                period_label=period_label,
                scope=scope,
                extraction_method="paddle_ocr",
                confidence=round(float(item["confidence"]), 4),
                checks=tuple(item["checks"]),
                period_end=period_end,
                verification_status="ABSTAIN",
                reocr_checked=True,
                reocr_raw_text=item["reocr_raw_text"],
                model_fingerprint=page_result.model_fingerprint,
            )
        )
    return _verify_balance_sheet_cells(records)


_B02_ALL_VALID_CODES: frozenset[str] = frozenset(
    {"01", "02", "10", "11", "20", "21", "22", "23", "24", "25", "26", "30", "31", "32", "40", "50", "51", "52", "60", "61", "62"}
)
_B02_CORE_ANCHOR_CODES: frozenset[str] = frozenset({"01", "02", "10", "11", "20", "30", "50", "60"})
_B02_SCANNED_TARGET_CODES: tuple[str, ...] = ("01", "02", "10", "11", "20", "30", "40", "50", "51", "52", "60", "61", "62")


def _infer_quarter_from_header(header_text: str, stmt_date: str | None) -> int | None:
    folded = _fold_upper(header_text)
    if re.search(r"QUY\s*(?:IV|4)\b", folded):
        return 4
    if re.search(r"QUY\s*(?:III|3)\b", folded):
        return 3
    if re.search(r"QUY\s*(?:II|2)\b", folded):
        return 2
    if re.search(r"QUY\s*(?:I|1)\b", folded):
        return 1
    if stmt_date and len(stmt_date) >= 7:
        mo = stmt_date[5:7]
        return {"03": 1, "06": 2, "09": 3, "12": 4}.get(mo)
    return None


def _detect_scanned_b02_columns(
    boxes: Sequence[VnOcrBox],
    *,
    w_pt: float,
    h_pt: float,
    code_col_x: float,
    header_text: str,
) -> list[tuple[float, float, str, str, str, str]]:
    """Detect 2 (annual/6M) or 4 (quarterly + YTD cumulative) numeric columns on a scanned B02/B02a-DN/HN page.

    Returns tuples `(x0, x1, col_header, period_label, period_end, period_kind)`.
    """
    hdr_max_y = h_pt * (0.38 if w_pt > h_pt else 0.28)
    top_boxes = [b for b in boxes if b.bbox_pdf[1] < hdr_max_y and b.bbox_pdf[0] > max(code_col_x + 15.0, w_pt * 0.42)]
    stmt_date = _parse_statement_as_of_date(header_text)
    stmt_year = int(stmt_date[:4]) if stmt_date else None
    if stmt_year is None:
        yrs = [int(m.group(1)) for m in _YEAR_RE.finditer(header_text) if 2015 <= int(m.group(1)) <= 2035]
        stmt_year = max(yrs) if yrs else None

    q_num = _infer_quarter_from_header(header_text, stmt_date)
    q_end_md = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}.get(q_num or 4, "12-31")
    folded_hdr = _fold_upper(header_text)
    is_6m_only = bool(re.search(r"6\s*THANG|BAN\s+NIEN", folded_hdr)) and (stmt_date is None or stmt_date[5:7] == "06")

    # Method 1: explicit 4-digit year headers in numeric column region (`2024`, `Năm 2026`, `31/12/2024`)
    year_hdrs: list[tuple[float, float, str, int]] = []
    min_hdr_y = h_pt * 0.11
    for b in top_boxes:
        if b.bbox_pdf[1] <= min_hdr_y:
            continue
        m = re.fullmatch(r"(?:N[aăâ]m\s+)?(20\d{2})", b.text.strip(), re.I)
        if m:
            yr = int(m.group(1))
            if 2015 <= yr <= 2035:
                year_hdrs.append((b.bbox_pdf[0], b.bbox_pdf[2], b.text.strip(), yr))
    year_hdrs.sort(key=lambda item: item[0])
    dedup_yrs: list[tuple[float, float, str, int]] = []
    for item in year_hdrs:
        if not dedup_yrs or abs(item[0] - dedup_yrs[-1][0]) > 40.0:
            dedup_yrs.append(item)

    # 4-column quarterly + YTD cumulative layout (`Quý III: 2026 | 2025` + `Lũy kế: 2026 | 2025`)
    if len(dedup_yrs) >= 4:
        c0, c1, c2, c3 = dedup_yrs[-4:]
        q = q_num or 3
        end_md = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[q]
        ytd_m = q * 3
        return [
            (c0[0], c0[1], f"Quý {q} {c0[2]}", f"Q{q} FY{c0[3]}", f"{c0[3]}-{end_md}", "quarter"),
            (c1[0], c1[1], f"Quý {q} {c1[2]}", f"Q{q} FY{c1[3]}", f"{c1[3]}-{end_md}", "quarter"),
            (c2[0], c2[1], f"Lũy kế {ytd_m}T {c2[2]}", f"{ytd_m}M FY{c2[3]}", f"{c2[3]}-{end_md}", f"ytd_{ytd_m}m"),
            (c3[0], c3[1], f"Lũy kế {ytd_m}T {c3[2]}", f"{ytd_m}M FY{c3[3]}", f"{c3[3]}-{end_md}", f"ytd_{ytd_m}m"),
        ]

    if len(dedup_yrs) >= 2:
        c0, c1 = dedup_yrs[-2], dedup_yrs[-1]
        if is_6m_only:
            return [
                (c0[0], c0[1], c0[2], f"6M FY{c0[3]}", f"{c0[3]}-06-30", "ytd_6m"),
                (c1[0], c1[1], c1[2], f"6M FY{c1[3]}", f"{c1[3]}-06-30", "ytd_6m"),
            ]
        return [
            (c0[0], c0[1], c0[2], f"FY{c0[3]}", f"{c0[3]}-12-31", "annual"),
            (c1[0], c1[1], c1[2], f"FY{c1[3]}", f"{c1[3]}-12-31", "annual"),
        ]

    # Method 2: relative headers (`Năm nay` / `Năm trước`, `Kỳ này` / `Kỳ trước`) — supports 2 or 4 columns!
    rel_hdrs: list[tuple[float, float, str, int]] = []
    for b in top_boxes:
        f = _fold_upper(b.text)
        if re.search(r"NAM\s+NAY|KY\s+NAY|CURRENT\s+YEAR", f):
            rel_hdrs.append((b.bbox_pdf[0], b.bbox_pdf[2], b.text.strip(), 0))
        elif re.search(r"(?:NAM|KY)\s+TRU?O?[CE]\b|PREVIOUS\s+YEAR|PRIOR\s+YEAR", f):
            rel_hdrs.append((b.bbox_pdf[0], b.bbox_pdf[2], b.text.strip(), -1))
    rel_hdrs.sort(key=lambda item: item[0])
    dedup_rel: list[tuple[float, float, str, int]] = []
    for item in rel_hdrs:
        if not dedup_rel or abs(item[0] - dedup_rel[-1][0]) > 35.0:
            dedup_rel.append(item)

    if len(dedup_rel) >= 4 and stmt_year is not None:
        c0, c1, c2, c3 = dedup_rel[-4:]
        q = q_num or 3
        end_md = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[q]
        ytd_m = q * 3
        return [
            (c0[0], c0[1], f"Quý {q} {c0[2]}", f"Q{q} FY{stmt_year + c0[3]}", f"{stmt_year + c0[3]}-{end_md}", "quarter"),
            (c1[0], c1[1], f"Quý {q} {c1[2]}", f"Q{q} FY{stmt_year + c1[3]}", f"{stmt_year + c1[3]}-{end_md}", "quarter"),
            (c2[0], c2[1], f"Lũy kế {ytd_m}T {c2[2]}", f"{ytd_m}M FY{stmt_year + c2[3]}", f"{stmt_year + c2[3]}-{end_md}", f"ytd_{ytd_m}m"),
            (c3[0], c3[1], f"Lũy kế {ytd_m}T {c3[2]}", f"{ytd_m}M FY{stmt_year + c3[3]}", f"{stmt_year + c3[3]}-{end_md}", f"ytd_{ytd_m}m"),
        ]

    if len(dedup_rel) >= 2 and stmt_year is not None:
        c0, c1 = dedup_rel[-2], dedup_rel[-1]
        if is_6m_only:
            return [
                (c0[0], c0[1], c0[2], f"6M FY{stmt_year + c0[3]}", f"{stmt_year + c0[3]}-06-30", "ytd_6m"),
                (c1[0], c1[1], c1[2], f"6M FY{stmt_year + c1[3]}", f"{stmt_year + c1[3]}-06-30", "ytd_6m"),
            ]
        return [
            (c0[0], c0[1], c0[2], f"FY{stmt_year + c0[3]}", f"{stmt_year + c0[3]}-12-31", "annual"),
            (c1[0], c1[1], c1[2], f"FY{stmt_year + c1[3]}", f"{stmt_year + c1[3]}-12-31", "annual"),
        ]

    if stmt_year is not None:
        return [
            (w_pt * 0.56, w_pt * 0.74, f"FY{stmt_year}", f"FY{stmt_year}", f"{stmt_year}-{q_end_md}", "annual"),
            (w_pt * 0.75, w_pt * 0.94, f"FY{stmt_year - 1}", f"FY{stmt_year - 1}", f"{stmt_year - 1}-{q_end_md}", "annual"),
        ]
    return []


def parse_and_verify_scanned_income_statement_page(
    page_result: VnOcrPageResult,
    *,
    full_pil_img: Any,
    ocr_engine: Any,
    content_sha256: str,
    official_scope: str | None = None,
    target_codes: Sequence[str] = _B02_SCANNED_TARGET_CODES,
    min_confidence: float = 0.75,
) -> tuple[list[VnCellOrSpanRecord], list[VasEquationCheck]]:
    """Parse a scanned Vietnam B02/B02a-DN/HN Income Statement page (2-column annual/6M OR 4-column quarterly+YTD).

    Handles KPMG/PwC/Deloitte/EY layouts, landscape 4-column interim statements (`Quý X` + `Lũy kế`),
    2-line wrapped labels, merged multi-column boxes, mandatory single-cell crop re-OCR, and exact 0-VND VAS equations.
    """
    boxes = _split_scanned_codes(page_result, "B02")
    w_pt = page_result.page_width_pt
    h_pt = page_result.page_height_pt
    p1 = page_result.page_1based

    hdr_cut_y = h_pt * (0.36 if w_pt > h_pt else 0.25)
    header_boxes = [b for b in boxes if b.bbox_pdf[1] < hdr_cut_y]
    header_text = " ".join(b.text for b in sorted(header_boxes, key=lambda b: (b.bbox_pdf[1], b.bbox_pdf[0])))
    scope = _detect_scope_from_header(header_text, official_scope)
    if scope is None:
        return [], []
    unit_mult, unit_label = _detect_unit_from_header(header_text)

    # Dynamically locate the vertical `Mã số` column cluster (left for EY, middle for KPMG/PwC/Deloitte/FPT)
    code_candidates = [
        b
        for b in boxes
        if b.bbox_pdf[0] < w_pt * 0.62
        and h_pt * 0.14 < b.bbox_pdf[1] < h_pt * 0.92
        and b.text.strip() in _B02_ALL_VALID_CODES
    ]
    clusters: list[list[VnOcrBox]] = []
    for cb in sorted(code_candidates, key=lambda b: (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0):
        cx = (cb.bbox_pdf[0] + cb.bbox_pdf[2]) / 2.0
        placed = False
        for cl in clusters:
            cl_x = sum((x.bbox_pdf[0] + x.bbox_pdf[2]) / 2.0 for x in cl) / len(cl)
            if abs(cx - cl_x) <= 16.0:
                cl.append(cb)
                placed = True
                break
        if not placed:
            clusters.append([cb])

    best_cluster: list[VnOcrBox] = []
    best_score = (-1, -1)
    for cl in clusters:
        distinct = {b.text.strip() for b in cl}
        core_hits = len(distinct & _B02_CORE_ANCHOR_CODES)
        score = (core_hits, len(distinct))
        if score > best_score:
            best_score = score
            best_cluster = cl

    if best_score[0] < 3 or len(best_cluster) < 4:
        return [], []

    all_code_boxes: list[VnOcrBox] = []
    seen_codes: set[str] = set()
    for cb in sorted(best_cluster, key=lambda b: b.bbox_pdf[1]):
        c_txt = cb.text.strip()
        if c_txt not in seen_codes:
            seen_codes.add(c_txt)
            all_code_boxes.append(cb)

    code_col_x = sum((b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 for b in all_code_boxes) / len(all_code_boxes)
    cols = _detect_scanned_b02_columns(
        boxes,
        w_pt=w_pt,
        h_pt=h_pt,
        code_col_x=code_col_x,
        header_text=header_text,
    )
    n_cols = len(cols)
    if n_cols < 2:
        return [], []

    # Compute initial column x-bounds & refine per column from actual single-number boxes
    col_bounds: list[list[float]] = [[c[0], c[1]] for c in cols]
    init_centers = [(b[0] + b[1]) / 2.0 for b in col_bounds]
    num_zone_min_x = max(code_col_x + 25.0, min(b[0] for b in col_bounds) - 35.0)
    first_code_y = all_code_boxes[0].bbox_pdf[1]
    last_code_y = all_code_boxes[-1].bbox_pdf[3]

    single_num_boxes = [
        b
        for b in boxes
        if b.bbox_pdf[2] >= num_zone_min_x
        and (first_code_y - 14.0) <= ((b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0) <= (last_code_y + 18.0)
        and len(_FORMATTED_LARGE_NUM_RE.findall(b.text)) == 1
    ]
    buckets: dict[int, list[VnOcrBox]] = {i: [] for i in range(n_cols)}
    for b in single_num_boxes:
        cx = (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0
        nearest = min(range(n_cols), key=lambda i: abs(cx - init_centers[i]))
        buckets[nearest].append(b)
    for i in range(n_cols):
        if buckets[i]:
            col_bounds[i][0] = min(b.bbox_pdf[0] for b in buckets[i])
            col_bounds[i][1] = max(b.bbox_pdf[2] for b in buckets[i])

    col_centers = [(b[0] + b[1]) / 2.0 for b in col_bounds]
    col_mids = [(col_bounds[i][1] + col_bounds[i + 1][0]) / 2.0 for i in range(n_cols - 1)]

    # Assign every numeric box in the table body to its nearest code row within +-13.5 pt (handles wrapped lines!)
    code_y_centers = [((cb.bbox_pdf[1] + cb.bbox_pdf[3]) / 2.0) for cb in all_code_boxes]
    nums_by_row: dict[int, list[VnOcrBox]] = {i: [] for i in range(len(all_code_boxes))}
    for nb in boxes:
        if nb.bbox_pdf[2] < col_bounds[0][0] - 10.0:
            continue
        if not (_FORMATTED_LARGE_NUM_RE.search(nb.text) or _SINGLE_NUM_RE.search(nb.text.strip())):
            continue
        nyc = (nb.bbox_pdf[1] + nb.bbox_pdf[3]) / 2.0
        if nyc < first_code_y - 14.0 or nyc > last_code_y + 18.0:
            continue
        best_idx = min(range(len(all_code_boxes)), key=lambda i: abs(nyc - code_y_centers[i]))
        if abs(nyc - code_y_centers[best_idx]) <= 13.5:
            nums_by_row[best_idx].append(nb)

    target_set = set(target_codes)
    extracted_raw: list[dict[str, Any]] = []
    cells_by_col: dict[int, dict[tuple[str, str], Decimal]] = {i: {} for i in range(n_cols)}

    for idx, cb in enumerate(all_code_boxes):
        code = cb.text.strip()
        if code not in target_set:
            continue
        meta = VAS_TT200_CODE_TO_METRIC.get(("B02", code))
        row_label = meta[1] if meta else f"Mã số {code}"

        row_num_boxes = nums_by_row.get(idx, [])
        col_candidates: dict[int, tuple[str, tuple[float, float, float, float], float, bool]] = {}
        for nb in row_num_boxes:
            nums_in_box = _FORMATTED_LARGE_NUM_RE.findall(nb.text)
            spanned_cols = [
                i
                for i in range(n_cols)
                if nb.bbox_pdf[0] < (col_mids[i] if i < n_cols - 1 else w_pt) - 8.0
                and nb.bbox_pdf[2] > (col_mids[i - 1] if i > 0 else 0.0) + 8.0
            ]
            if len(nums_in_box) >= 2 or len(spanned_cols) >= 2:
                covered = spanned_cols if len(spanned_cols) >= 2 else list(range(min(len(nums_in_box), n_cols)))
                for tok_i, c_idx in enumerate(covered):
                    bx0 = max(nb.bbox_pdf[0], col_mids[c_idx - 1] + 2.0) if c_idx > 0 else min(nb.bbox_pdf[0], col_bounds[c_idx][0])
                    bx1 = min(nb.bbox_pdf[2], col_mids[c_idx] - 2.0) if c_idx < n_cols - 1 else max(nb.bbox_pdf[2], col_bounds[c_idx][1])
                    split_bbox = (min(bx0, bx1), nb.bbox_pdf[1], max(bx0, bx1), nb.bbox_pdf[3])
                    expected_tok = nums_in_box[tok_i] if tok_i < len(nums_in_box) else ""
                    hyp = ocr_engine.read_region_from_image(
                        full_pil_img,
                        page_1based=p1,
                        page_width_pt=w_pt,
                        page_height_pt=h_pt,
                        bbox=split_bbox,
                        unit_label=unit_label,
                        period_label=cols[c_idx][3],
                    )
                    col_candidates[c_idx] = (
                        expected_tok.strip() or hyp.raw_text,
                        split_bbox,
                        min(nb.confidence, hyp.confidence),
                        True,
                    )
            else:
                cx = (nb.bbox_pdf[0] + nb.bbox_pdf[2]) / 2.0
                c_idx = min(range(n_cols), key=lambda i: abs(cx - col_centers[i]))
                if c_idx not in col_candidates:
                    col_candidates[c_idx] = (nb.text.strip(), nb.bbox_pdf, nb.confidence, False)

        for c_idx in range(n_cols):
            if c_idx not in col_candidates:
                continue
            full_raw, cell_bbox, full_conf, was_split = col_candidates[c_idx]
            full_parsed = parse_vietnamese_number(_vnd_display(full_raw) if unit_mult == 1 else full_raw, convention="vi_dot_thousands")

            crop_hyp = ocr_engine.read_region_from_image(
                full_pil_img,
                page_1based=p1,
                page_width_pt=w_pt,
                page_height_pt=h_pt,
                bbox=cell_bbox,
                unit_label=unit_label,
                period_label=cols[c_idx][3],
            )
            checks: list[str] = ["paddle_ocr_full_page", "single_cell_crop_reocr"]
            if was_split:
                checks.append("merged_multicolumn_split_reocr")

            agree, agree_check = _crop_agrees_with_full(full_parsed.value, crop_hyp)
            checks.append(agree_check)
            disagree = not agree

            if crop_hyp.blurred_or_occluded:
                checks.append("ocr_occluded_or_blurred")
                disagree = True
            if full_conf < min_confidence or crop_hyp.confidence < min_confidence:
                checks.append(f"ocr_low_confidence:{min(full_conf, crop_hyp.confidence):.3f}")
                disagree = True

            final_val = (full_parsed.value * unit_mult) if full_parsed.value is not None else None
            if final_val is not None:
                cells_by_col[c_idx][("B02", code)] = final_val

            extracted_raw.append(
                {
                    "row_idx": idx,
                    "col_idx": c_idx,
                    "code": code,
                    "row_label": row_label,
                    "raw_text": full_raw,
                    "reocr_raw_text": crop_hyp.raw_text,
                    "value": final_val,
                    "bbox": cell_bbox,
                    "confidence": min(full_conf, crop_hyp.confidence),
                    "checks": checks,
                    "cell_ok": not disagree,
                }
            )

    all_eqs: list[VasEquationCheck] = []
    eq_by_col_code: dict[tuple[int, str], list[VasEquationCheck]] = {}
    for c_idx, col_map in cells_by_col.items():
        if not col_map:
            continue
        eqs = verify_vas_six_equations(
            col_map,
            display_unit_multiplier=unit_mult,
            exact_vnd=(unit_mult == Decimal("1")),
        )
        for eq in eqs:
            if eq.passed is not None:
                all_eqs.append(eq)
                for code in (eq.lhs_code, *eq.rhs_codes):
                    eq_by_col_code.setdefault((c_idx, code), []).append(eq)

    records: list[VnCellOrSpanRecord] = []
    for item in extracted_raw:
        c_idx = item["col_idx"]
        code = item["code"]
        _, _, col_hdr, period_label, period_end, period_kind = cols[c_idx]
        rel_eqs = eq_by_col_code.get((c_idx, code), [])
        failed_eqs = [eq.equation_id for eq in rel_eqs if eq.passed is False]
        passed_eqs = [eq.equation_id for eq in rel_eqs if eq.passed is True]

        checks = list(item["checks"])
        if passed_eqs:
            checks.extend(f"eq_pass:{eid}" for eid in passed_eqs)
        if failed_eqs:
            checks.extend(f"eq_fail:{eid}" for eid in failed_eqs)
        if not rel_eqs:
            checks.append("eq_incomplete_operands")

        is_verified = bool(item["cell_ok"] and passed_eqs and not failed_eqs)
        p_slug = period_label.replace(" ", "_")
        records.append(
            VnCellOrSpanRecord(
                record_id=f"vn_cell:{content_sha256[:12]}:p{p1}:B02:{code}:{p_slug}",
                content_sha256=content_sha256,
                page_index0=p1 - 1,
                page_1based=p1,
                page_width=round(w_pt, 2),
                page_height=round(h_pt, 2),
                rotation=page_result.rotation,
                bbox=item["bbox"],
                statement_kind="B02",
                table_row=item["row_idx"],
                table_col=c_idx,
                column_header=col_hdr,
                line_code=code,
                row_label=item["row_label"],
                raw_text=item["raw_text"],
                decimal_value=str(item["value"]) if item["value"] is not None else None,
                unit_multiplier=str(unit_mult),
                unit_label=unit_label,
                period_kind=period_kind,
                period_label=period_label,
                scope=scope,
                extraction_method="re_ocr_verified" if is_verified else "paddle_ocr",
                confidence=round(float(item["confidence"]), 4),
                checks=tuple(checks),
                period_end=period_end,
                verification_status="VERIFIED" if is_verified else "ABSTAIN",
                reocr_checked=True,
                reocr_raw_text=item["reocr_raw_text"],
                equation_ids=tuple(passed_eqs or failed_eqs),
                model_fingerprint=page_result.model_fingerprint,
            )
        )
    return records, all_eqs


def _sparse_or_garbled_layer(text: str) -> bool:
    """A short e-signature footer alone does not make a scanned page searchable."""
    if len(text.strip()) < 180 and not _FORMATTED_LARGE_NUM_RE.search(text):
        return True
    return bool(re.search(r"[A-Za-z][~'][A-Za-z]|[A-Za-z]~[a-z]", text))


OCR_PROBE_REVISION = 3


def needs_ocr_refresh(payload: dict[str, Any]) -> bool:
    """Retry unsuccessful table discovery once after the OCR header rules change."""
    if payload.get("discovery", {}).get("empty_probe") == OCR_PROBE_REVISION:
        return False
    cells = payload.get("cells", ())
    return not cells or (
        not any(cell.get("verification_status") == "VERIFIED" for cell in cells)
        and any("eq_incomplete_operands" in cell.get("checks", ()) for cell in cells)
    )


def extract_and_verify_pdf_tables(
    pdf_path: Path,
    *,
    cache: VnPilotCache,
    ocr_engine: Any | None = None,
    content_sha256: str | None = None,
    save_debug_overlays: bool = True,
    max_scanned_probe_pages: int = 24,
    require_attribution: bool = False,
    official_scope: str | None = None,
) -> ExtractedTableDocument:
    """Auto-discover financial statement tables in a Vietnam PDF, extract & verify cells, and persist to cache.

    Thread-safe and content-addressed: two concurrent calls for the same PDF share a single extraction pass,
    and subsequent calls (including across process restarts) return immediately from cache with 0 OCR calls.
    """
    import pypdfium2 as pdfium

    t0 = time.perf_counter()
    save_debug_overlays = save_debug_overlays and not cache.read_only
    pdf_sha = content_sha256 or sha256_hex_file(pdf_path)
    model_fp = getattr(ocr_engine, "model_fingerprint", VN_OCR_MODEL_FINGERPRINT)
    cache_key = compute_extraction_cache_key(
        pdf_sha,
        parser_version=PARSER_VERSION,
        model_fingerprint=model_fp,
        rules_version=RULES_VERSION,
    )

    discovery = {"version": 3, "empty_probe": OCR_PROBE_REVISION, "max_probes": max_scanned_probe_pages, "scope": official_scope, "has_ocr": ocr_engine is not None}
    def reusable(result):
        if result is None:
            return False
        cells = result.get("cells", [])
        if not cells:
            return result.get("discovery") == discovery
        if (require_attribution and ocr_engine is not None
                and result.get("scanned_codes") != list(_B02_SCANNED_TARGET_CODES)
                and any(c["statement_kind"] == "B02" and c.get("reocr_checked") for c in cells)):
            return False
        if ocr_engine is not None and needs_ocr_refresh(result):
            return False
        if result.get("discovery", {}).get("scope", official_scope) != official_scope:
            return False
        if ocr_engine is not None and result.get("discovery", {}).get("version") != discovery["version"]:
            if any(c["statement_kind"] == "B01" and c.get("reocr_checked") for c in cells):
                return False
        # Older caches could default an unreadable standalone heading to consolidated.
        if official_scope in {"parent", "consolidated"} and any(
            c.get("statement_kind") in {"B01", "B02"} and c.get("scope") != official_scope for c in cells
        ):
            return False
        has_native_b02 = any(c["statement_kind"] == "B02" and c["extraction_method"].startswith("native") for c in cells)
        return not has_native_b02 or result.get("native_codes") == list(B02_TARGET_CODES)

    cached = cache.load_extracted_cache(cache_key)
    if reusable(cached):
        return ExtractedTableDocument.from_dict(
            cached,
            from_cache=True,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    lock = cache.extraction_lock(cache_key)
    with lock:
        # Double-check cache after acquiring lock (concurrent caller may have just completed!)
        cached = cache.load_extracted_cache(cache_key)
        if reusable(cached):
            return ExtractedTableDocument.from_dict(
                cached,
                from_cache=True,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

        pdf = pdfium.PdfDocument(str(pdf_path))
        n_pages = len(pdf)
        all_records: list[VnCellOrSpanRecord] = []
        all_equations: list[dict[str, Any]] = []
        debug_overlays: list[str] = []
        pages_probed = 0
        pages_ocred = 0
        region_reocrs = 0
        scanned_pages: list[int] = []
        hybrid_statement_pages: list[int] = []
        unreliable_page_count = 0

        try:
            # Pass 1: fast digital native-text scan across all pages (~0.1s even on 213-page annual reports)
            for idx0 in range(n_pages):
                page = pdf[idx0]
                tp = page.get_textpage()
                raw_txt = tp.get_text_bounded() or ""
                stripped_len = len(raw_txt.strip())
                if idx0 < max_scanned_probe_pages and stripped_len >= 40 and _sparse_or_garbled_layer(raw_txt):
                    unreliable_page_count += 1

                if stripped_len < 40:
                    scanned_pages.append(idx0 + 1)
                    continue

                stmt_kind = _detect_statement_kind_from_header(raw_txt[:1500])
                if stmt_kind is None:
                    continue

                # Hybrid guard: page has text header, check whether numeric table body is actually text or scanned image!
                num_hits = _FORMATTED_LARGE_NUM_RE.findall(raw_txt)
                if len(num_hits) < 4:
                    hybrid_statement_pages.append(idx0 + 1)
                    continue

                w_pt, h_pt = page.get_size()
                rot = int(page.get_rotation())
                scope = _detect_scope_from_header(raw_txt[:1500], official_scope)
                if scope is None:
                    continue
                unit_mult, unit_label = _detect_unit_from_header(raw_txt[:1500])
                text_boxes = _extract_pdfium_text_boxes(page)
                recs, eqs = _extract_digital_statement_from_boxes(
                    text_boxes,
                    content_sha256=pdf_sha,
                    page_1based=idx0 + 1,
                    page_width=float(w_pt),
                    page_height=float(h_pt),
                    rotation=rot,
                    stmt_kind=stmt_kind,
                    scope=scope,
                    unit_mult=unit_mult,
                    unit_label=unit_label,
                )
                if recs:
                    all_records.extend(recs)
                    all_equations.extend(eq.to_dict() for eq in eqs)
        finally:
            pdf.close()

        # Tier-2 Digital Banking B03/TCTD-HN fallback (e.g. VCB p.67 with no TT200 Mã số column!)
        if not all_records and len(scanned_pages) < n_pages * 0.5:
            from src.ingestion.vn_note_table_parser import extract_banking_b03_tctd_cells

            bank_recs, bank_eqs = extract_banking_b03_tctd_cells(pdf_path, content_sha256=pdf_sha)
            if bank_recs:
                all_records.extend(bank_recs)
                all_equations.extend(bank_eqs)

        # Pass 2: run OCR discovery on hybrid statement pages, predominantly scanned PDFs, OR
        # scanned PDFs carrying a garbled embedded OCR layer (e.g. Acrobat OCR artifacts like `ThU'O'ng m~i`).
        ocr_candidate_pages: list[int] = []
        if hybrid_statement_pages or (n_pages > 0 and len(scanned_pages) / n_pages >= 0.5):
            ocr_candidate_pages = sorted(set(hybrid_statement_pages) | set(scanned_pages))
        # Sparse signatures or broken text may coexist with a few native headers.
        # Probe the same bounded title window even when those headers matched.
        if not all_records and unreliable_page_count >= 3:
            ocr_candidate_pages = list(range(1, min(n_pages, max_scanned_probe_pages) + 1))

        if not all_records and ocr_candidate_pages and ocr_engine is not None:
            tel_before_pages = getattr(getattr(ocr_engine, "telemetry", None), "pages_ocred", 0)
            tel_before_reocr = getattr(getattr(ocr_engine, "telemetry", None), "region_reocrs", 0)

            probe_candidates = ocr_candidate_pages[:max_scanned_probe_pages]
            balance_cells: list[VnCellOrSpanRecord] = []
            found_b02 = False
            found_bank_b03 = False
            ctck_b02_pages: list[tuple[VnOcrPageResult, Any]] = []
            for p1 in probe_candidates:
                pages_probed += 1
                # Stage A: fast top title strip at 100 DPI (34% on landscape interim reports, 22% on portrait)
                pil_title, w_pt, h_pt, rot = ocr_engine.render_page_image(pdf_path, page_1based=p1, dpi=100.0)
                tw, th = pil_title.size
                title_frac = 0.34 if w_pt > h_pt else 0.22
                title_crop = pil_title.crop((0, 0, tw, int(th * title_frac)))
                title_res = ocr_engine.read_pil_image(
                    title_crop,
                    page_1based=p1,
                    page_width_pt=w_pt,
                    page_height_pt=h_pt,
                    rotation=rot,
                    dpi=100.0,
                    full_image_size=(tw, th),
                    is_header_probe=True,
                )
                title_text = " ".join(b.text for b in title_res.boxes)
                title_folded = _fold_upper(title_text)
                stmt_kind = _detect_statement_kind_from_header(title_text)

                # If we were collecting multi-page B02-CTCK and moved past it, finalize & stop probing!
                if ctck_b02_pages and stmt_kind != "B02_CTCK":
                    break

                # Stop early once we reach B09 Notes / Cash Flow after finding primary statements
                if (balance_cells or found_b02 or found_bank_b03) and (
                    "THUYET MINH BAO CAO TAI CHINH" in title_folded
                    or re.search(r"\bB\s*[0O]?9\s*[-–]?\s*(?:DN|CTCK)", title_folded)
                    or re.search(r"\bB\s*[0O]?4\s*[-–/]\s*TCTD", title_folded)
                    or (found_b02 and re.search(r"\bB\s*[0O]?3\s*[-–]?\s*(?:DN|CTCK)", title_folded))
                ):
                    break

                if stmt_kind == "B03_TCTD" and not found_bank_b03:
                    from src.ingestion.vn_sector_ocr_extractors import parse_and_verify_scanned_banking_b03_page

                    full_pil, fw_pt, fh_pt, frot = ocr_engine.render_page_image(pdf_path, page_1based=p1, dpi=180.0)
                    overlay_path = (
                        cache.debug_dir / f"{pdf_sha[:12]}_p{p1}_b03tctd_ocr_overlay.png"
                        if save_debug_overlays
                        else None
                    )
                    page_res = ocr_engine.read_pil_image(
                        full_pil,
                        page_1based=p1,
                        page_width_pt=fw_pt,
                        page_height_pt=fh_pt,
                        rotation=frot,
                        dpi=180.0,
                        save_debug_overlay_path=overlay_path,
                        is_header_probe=False,
                    )
                    if page_res.debug_overlay_path:
                        debug_overlays.append(page_res.debug_overlay_path)

                    recs, eqs = parse_and_verify_scanned_banking_b03_page(
                        page_res,
                        full_pil_img=full_pil,
                        ocr_engine=ocr_engine,
                        content_sha256=pdf_sha,
                        official_scope=official_scope if official_scope in {"consolidated", "parent"} else None,
                    )
                    if recs:
                        all_records.extend(recs)
                        all_equations.extend(eq.to_dict() for eq in eqs)
                        found_bank_b03 = True
                        break
                elif stmt_kind == "B02_CTCK" and len(ctck_b02_pages) < 2:
                    full_pil, fw_pt, fh_pt, frot = ocr_engine.render_page_image(pdf_path, page_1based=p1, dpi=180.0)
                    overlay_path = (
                        cache.debug_dir / f"{pdf_sha[:12]}_p{p1}_b02ctck_ocr_overlay.png"
                        if save_debug_overlays
                        else None
                    )
                    page_res = ocr_engine.read_pil_image(
                        full_pil,
                        page_1based=p1,
                        page_width_pt=fw_pt,
                        page_height_pt=fh_pt,
                        rotation=frot,
                        dpi=180.0,
                        save_debug_overlay_path=overlay_path,
                        is_header_probe=False,
                    )
                    if page_res.debug_overlay_path:
                        debug_overlays.append(page_res.debug_overlay_path)
                    ctck_b02_pages.append((page_res, full_pil))
                    if len(ctck_b02_pages) >= 2:
                        break
                elif stmt_kind == "B01":
                    # Skip covers mentioning B01. A continuation, however, can
                    # begin mid-section and put the total below the probe band.
                    if not balance_cells or balance_cells[-1].page_1based != p1 - 1:
                        # Stage B: probe y=[14%..36%] band at 115 DPI to check Assets (100/200/270) vs Liabilities/Equity (300/400/440)
                        pil_probe, w_pt, h_pt, rot = ocr_engine.render_page_image(pdf_path, page_1based=p1, dpi=115.0)
                        pw, ph = pil_probe.size
                        band_y0 = int(ph * 0.14)
                        band_y1 = int(ph * 0.36)
                        band_crop = pil_probe.crop((0, band_y0, pw, band_y1))
                        probe_res = ocr_engine.read_pil_image(
                            band_crop,
                            page_1based=p1,
                            page_width_pt=w_pt,
                            page_height_pt=h_pt,
                            rotation=rot,
                            dpi=115.0,
                            crop_offset_px=(0.0, float(band_y0)),
                            full_image_size=(pw, ph),
                            is_header_probe=True,
                        )
                        probe_text = f"{title_text} " + " ".join(b.text for b in probe_res.boxes)
                        if _detect_statement_kind_from_header(probe_text) != "B01":
                            continue

                        folded_probe = _fold_upper(probe_text)
                        has_300 = any(b.text.strip() in {"300", "400", "440"} for b in probe_res.boxes) or bool(
                            re.search(r"N.?\s*PH.?I\s*TR|NGU.?N\s*V.?N", folded_probe)
                        )
                        has_100 = any(b.text.strip() in {"100", "200", "270"} for b in probe_res.boxes) or bool(
                            re.search(r"T.?I\s*S.?N\s*NG.?N\s*H.?N|T.?I\s*S.?N\s*D.?I\s*H.?N|T.?NG\s*C.?NG\s*T.?I\s*S.?N", folded_probe)
                        )
                        if not (has_100 or has_300):
                            continue

                    full_pil, fw_pt, fh_pt, frot = ocr_engine.render_page_image(pdf_path, page_1based=p1, dpi=180.0)
                    overlay_path = (
                        cache.debug_dir / f"{pdf_sha[:12]}_p{p1}_ocr_overlay.png"
                        if save_debug_overlays
                        else None
                    )
                    page_res = ocr_engine.read_pil_image(
                        full_pil,
                        page_1based=p1,
                        page_width_pt=fw_pt,
                        page_height_pt=fh_pt,
                        rotation=frot,
                        dpi=180.0,
                        save_debug_overlay_path=overlay_path,
                        is_header_probe=False,
                    )
                    if page_res.debug_overlay_path:
                        debug_overlays.append(page_res.debug_overlay_path)

                    recs, _ = parse_and_verify_scanned_balance_sheet_page(
                        page_res,
                        full_pil_img=full_pil,
                        ocr_engine=ocr_engine,
                        official_scope=official_scope,
                        content_sha256=pdf_sha,
                        target_codes=B01_TARGET_CODES,
                    )
                    balance_cells.extend(recs)
                elif stmt_kind == "B02" and not found_b02:
                    full_pil, fw_pt, fh_pt, frot = ocr_engine.render_page_image(pdf_path, page_1based=p1, dpi=180.0)
                    overlay_path = (
                        cache.debug_dir / f"{pdf_sha[:12]}_p{p1}_b02_ocr_overlay.png"
                        if save_debug_overlays
                        else None
                    )
                    page_res = ocr_engine.read_pil_image(
                        full_pil,
                        page_1based=p1,
                        page_width_pt=fw_pt,
                        page_height_pt=fh_pt,
                        rotation=frot,
                        dpi=180.0,
                        save_debug_overlay_path=overlay_path,
                        is_header_probe=False,
                    )
                    if page_res.debug_overlay_path:
                        debug_overlays.append(page_res.debug_overlay_path)

                    recs, eqs = parse_and_verify_scanned_income_statement_page(
                        page_res,
                        full_pil_img=full_pil,
                        ocr_engine=ocr_engine,
                        official_scope=official_scope,
                        content_sha256=pdf_sha,
                    )
                    if recs:
                        all_records.extend(recs)
                        all_equations.extend(eq.to_dict() for eq in eqs)
                        found_b02 = True
                        # The income statement closes a preceding B01 section.
                        # Later notes can repeat the title and row codes.
                        if balance_cells:
                            break

            if balance_cells:
                verified_balance, identities = _verify_balance_sheet_cells(balance_cells)
                all_records.extend(verified_balance)
                all_equations.extend(eq.to_dict() for eq in identities)

            if ctck_b02_pages:
                from src.ingestion.vn_sector_ocr_extractors import parse_and_verify_scanned_securities_b02_pages

                sec_recs, sec_eqs = parse_and_verify_scanned_securities_b02_pages(
                    ctck_b02_pages,
                    ocr_engine=ocr_engine,
                    content_sha256=pdf_sha,
                    official_scope=official_scope if official_scope in {"consolidated", "parent"} else None,
                )
                if sec_recs:
                    all_records.extend(sec_recs)
                    all_equations.extend(eq.to_dict() for eq in sec_eqs)

            tel_after_pages = getattr(getattr(ocr_engine, "telemetry", None), "pages_ocred", 0)
            tel_after_reocr = getattr(getattr(ocr_engine, "telemetry", None), "region_reocrs", 0)
            pages_ocred = max(0, tel_after_pages - tel_before_pages)
            region_reocrs = max(0, tel_after_reocr - tel_before_reocr)

        doc = ExtractedTableDocument(
            cache_key=cache_key,
            content_sha256=pdf_sha,
            parser_version=PARSER_VERSION,
            model_fingerprint=model_fp,
            rules_version=RULES_VERSION,
            from_cache=False,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            pages_probed=pages_probed,
            pages_ocred=pages_ocred,
            region_reocrs=region_reocrs,
            cells=tuple(all_records),
            equations=tuple(all_equations),
            debug_overlays=tuple(debug_overlays),
        )
        # Only cache non-empty extractions (or documents that finished without needing an absent OCR engine)
        if not cache.read_only and (all_records or not ocr_candidate_pages or ocr_engine is not None):
            cache.save_extracted_cache(cache_key, {
                **doc.to_dict(), "discovery": discovery, "native_codes": list(B02_TARGET_CODES),
                "scanned_codes": list(_B02_SCANNED_TARGET_CODES),
            })
        return doc
