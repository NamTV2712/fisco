"""Tier-2 Vietnam Non-Code Note & Banking Table Parser (Geometric PDFium Grid Extraction).

Parses financial and disclosure tables that do NOT use standard TT200 3-digit `Mã số` codes:
1. Banking Income Statement (`Mẫu B03/TCTD-HN`, TT49/2014/TT-NHNN — e.g. VCB FY2024 p.67):
   handles 2-page wide spreads, `STT` Roman/Arabic rows, shifted subtotal columns, and
   verifies exact banking equations (`NII = interest_income - interest_expense`,
   `PBT = TOI - OPEX - provisions`, `NI = PBT - tax`).
2. General Multi-Column B09-DN Note Tables (e.g. FPT FY2024 p.195 `34 BÁO CÁO BỘ PHẬN`
   with 7 segment columns and multi-line headers): reconstructs `(row, col)` grids purely
   from PDFium `(x, y)` coordinates, detects units (`triệu đồng` / `tỷ đồng` / `VND`),
   and checks horizontal `Tổng cộng` sum equations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from src.ingestion.vn_pdf_parser import (
    VnOcrBox,
    detect_vn_table_unit,
    normalize_ws,
    parse_vietnamese_number,
    strip_vietnamese_diacritics,
)
from src.ingestion.vn_pdf_store import VnCellOrSpanRecord
from src.ingestion.vn_table_extractor import _extract_pdfium_text_boxes

_NUM_CELL_RE = re.compile(r"^\(?\s*-?\d{1,3}(?:[.,]\d{3})+\s*\)?$")
_YEAR_HDR_RE = re.compile(r"^(20\d{2})$")

# Banking B03/TCTD-HN row-label patterns (folded uppercase) -> (canonical_metric_id, line_tag)
_BANK_B03_ROW_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("interest_income", "B03_1", re.compile(r"THU\s+NHAP\s+LAI\s+VA\s+CAC\s+KHOAN\s+THU\s+NHAP\s+TUONG\s+TU")),
    ("interest_expense", "B03_2", re.compile(r"CHI\s+PHI\s+LAI\s+VA\s+CAC\s+CHI\s+PHI\s+TUONG\s+TU")),
    ("net_interest_income", "B03_I", re.compile(r"^THU\s+NHAP\s+LAI\s+THUAN$")),
    ("total_operating_income", "B03_TOI", re.compile(r"TONG\s+THU\s+NHAP\s+HOAT\s+DONG")),
    ("operating_expenses_bank", "B03_VIII", re.compile(r"^CHI\s+PHI\s+HOAT\s+DONG$")),
    ("credit_risk_provisions", "B03_X", re.compile(r"CHI\s+PHI\s+DU\s+PHONG\s+RUI\s+RO\s+TIN\s+DUNG")),
    ("pretax_income", "B03_XI", re.compile(r"TONG\s+LOI\s+NHUAN\s+TRUOC\s+THUE")),
    ("income_tax_expense", "B03_XII", re.compile(r"^CHI\s+PHI\s+THUE\s+THU\s+NHAP\s+DOANH\s+NGHIEP$")),
    ("net_income", "B03_XIII", re.compile(r"^LOI\s+NHUAN\s+SAU\s+THUE$")),
)


@dataclass(frozen=True)
class VnNoteTableCell:
    """One verified numeric cell inside a non-code Vietnamese note or segment table."""

    page_1based: int
    table_title: str
    row_label: str
    column_header: str
    raw_text: str
    decimal_value: str
    unit_multiplier: str
    unit_label: str
    period_label: str
    period_end: str
    scope: str
    bbox: tuple[float, float, float, float]
    page_width: float
    page_height: float
    horizontal_sum_verified: bool = False
    checks: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_1based": self.page_1based,
            "table_title": self.table_title,
            "row_label": self.row_label,
            "column_header": self.column_header,
            "raw_text": self.raw_text,
            "decimal_value": self.decimal_value,
            "unit_multiplier": self.unit_multiplier,
            "unit_label": self.unit_label,
            "period_label": self.period_label,
            "period_end": self.period_end,
            "scope": self.scope,
            "bbox": list(self.bbox),
            "page_width": self.page_width,
            "page_height": self.page_height,
            "horizontal_sum_verified": self.horizontal_sum_verified,
            "checks": list(self.checks),
        }


def _fold_upper(text: str) -> str:
    return strip_vietnamese_diacritics(normalize_ws(text)).upper()


def _detect_unit(text: str) -> tuple[Decimal, str]:
    label, mult, _ = detect_vn_table_unit(text)
    if mult != Decimal("1"):
        return mult, "triệu đồng" if mult == Decimal("1000000") else ("tỷ đồng" if mult == Decimal("1000000000") else label)
    if re.search(r"TRIEU\s*(?:VND|DONG)", _fold_upper(text)):
        return Decimal("1000000"), "triệu đồng"
    if re.search(r"TY\s*(?:VND|DONG)", _fold_upper(text)):
        return Decimal("1000000000"), "tỷ đồng"
    return Decimal("1"), "VND"


def _cluster_rows(boxes: Sequence[VnOcrBox], y_tol: float = 6.0) -> list[list[VnOcrBox]]:
    """Group PDFium boxes into horizontal visual lines sorted top-to-bottom, left-to-right."""
    if not boxes:
        return []
    ordered = sorted(boxes, key=lambda b: ((b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0, b.bbox_pdf[0]))
    rows: list[list[VnOcrBox]] = []
    row_ys: list[float] = []
    for b in ordered:
        cy = (b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0
        if rows and abs(cy - row_ys[-1]) <= y_tol:
            rows[-1].append(b)
            row_ys[-1] = sum((x.bbox_pdf[1] + x.bbox_pdf[3]) / 2.0 for x in rows[-1]) / len(rows[-1])
        else:
            rows.append([b])
            row_ys.append(cy)
    for r in rows:
        r.sort(key=lambda x: x.bbox_pdf[0])
    return rows


def extract_banking_b03_tctd_cells(
    pdf_path: Path,
    *,
    content_sha256: str,
) -> tuple[list[VnCellOrSpanRecord], list[dict[str, Any]]]:
    """Auto-discover and extract Vietnamese Banking B03/TCTD-HN income statement cells with exact equations."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    records: list[VnCellOrSpanRecord] = []
    equations: list[dict[str, Any]] = []

    try:
        for idx0 in range(len(pdf)):
            page = pdf[idx0]
            raw_txt = page.get_textpage().get_text_bounded() or ""
            folded = _fold_upper(raw_txt)
            if "B03/TCTD" not in folded and "B 03/TCTD" not in folded:
                continue
            if "THU NHAP LAI THUAN" not in folded or "TONG THU NHAP HOAT DONG" not in folded:
                continue

            w_pt, h_pt = page.get_size()
            rot = int(page.get_rotation())
            all_boxes = _extract_pdfium_text_boxes(page)

            # Isolate the half-panel containing `B03/TCTD` on 2-page wide spreads (e.g. VCB p.67)!
            marker_box = next((b for b in all_boxes if "B03/TCTD" in _fold_upper(b.text)), None)
            panel_x0, panel_x1 = 0.0, float(w_pt)
            if w_pt > h_pt * 1.15 and marker_box is not None:
                mid_x = float(w_pt) / 2.0
                if marker_box.bbox_pdf[0] >= mid_x:
                    panel_x0, panel_x1 = mid_x, float(w_pt)
                else:
                    panel_x0, panel_x1 = 0.0, mid_x

            panel_boxes = [
                b for b in all_boxes if panel_x0 - 5.0 <= (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 <= panel_x1 + 5.0
            ]
            panel_text = " ".join(b.text for b in panel_boxes)
            scope = "consolidated" if ("HOP NHAT" in _fold_upper(panel_text) or "-HN" in _fold_upper(panel_text)) else "parent"
            unit_mult, unit_label = _detect_unit(panel_text[:1500])

            # Locate year headers inside panel (e.g. "2024", "2023")
            year_boxes = sorted(
                [
                    b
                    for b in panel_boxes
                    if b.bbox_pdf[1] <= h_pt * 0.30
                    and b.bbox_pdf[0] >= panel_x0 + (panel_x1 - panel_x0) * 0.55
                    and _YEAR_HDR_RE.fullmatch(b.text.strip())
                ],
                key=lambda b: b.bbox_pdf[0],
            )
            years: list[str] = []
            for yb in year_boxes:
                yr = yb.text.strip()
                if yr not in years:
                    years.append(yr)
            if not years:
                continue

            # Cluster boxes into visual rows (tolerance ~6pt for 8–10pt banking tables)
            rows = _cluster_rows(
                [b for b in panel_boxes if b.bbox_pdf[1] > (year_boxes[0].bbox_pdf[3] + 2.0) and b.bbox_pdf[1] < h_pt * 0.88],
                y_tol=6.0,
            )

            matched_by_yr: dict[int, dict[str, Decimal]] = {i: {} for i in range(len(years))}
            raw_hits: list[dict[str, Any]] = []

            for r_idx, row in enumerate(rows):
                num_boxes = [b for b in row if _NUM_CELL_RE.fullmatch(b.text.strip())]
                if not num_boxes:
                    continue
                # Row label = non-numeric text boxes excluding leading STT/Roman/Note numbers
                first_num_x = min(b.bbox_pdf[0] for b in num_boxes)
                label_boxes = [
                    b
                    for b in row
                    if b.bbox_pdf[2] < first_num_x - 2.0
                    and not re.fullmatch(r"[IVX]{1,4}|\d{1,2}(?:\([a-z]\))?", b.text.strip())
                ]
                label_text = normalize_ws(" ".join(b.text for b in label_boxes))
                label_folded = _fold_upper(label_text)

                matched_metric: tuple[str, str] | None = None
                for mid, line_tag, pat in _BANK_B03_ROW_PATTERNS:
                    if pat.search(label_folded):
                        matched_metric = (mid, line_tag)
                        break
                if matched_metric is None:
                    continue

                mid, line_tag = matched_metric
                # Assign left-to-right numeric cells to years (handles InDesign-shifted bold total rows!)
                num_boxes.sort(key=lambda b: b.bbox_pdf[0])
                for c_idx, nb in enumerate(num_boxes[: len(years)]):
                    parsed = parse_vietnamese_number(nb.text, convention="vi_dot_thousands")
                    if parsed.value is None:
                        continue
                    # Bank expense rows are printed in parentheses `(23.027.363)` -> store positive magnitude for CIR/OPEX
                    val_signed = parsed.value * unit_mult
                    val_metric = abs(val_signed) if mid == "operating_expenses_bank" else val_signed
                    matched_by_yr[c_idx][mid] = val_signed
                    raw_hits.append(
                        {
                            "row_idx": r_idx,
                            "col_idx": c_idx,
                            "metric_id": mid,
                            "line_tag": line_tag,
                            "row_label": label_text,
                            "raw_text": nb.text.strip(),
                            "value": val_metric,
                            "bbox": nb.bbox_pdf,
                        }
                    )

            # Verify exact banking equations per year column!
            eq_status: dict[tuple[int, str], list[tuple[str, bool]]] = {}
            for c_idx, vals in matched_by_yr.items():
                yr = years[c_idx]
                bank_eq_specs = [
                    ("BANK_B03_NII", "net_interest_income", ("interest_income", "interest_expense"), lambda v: v["interest_income"] - abs(v["interest_expense"])),
                    ("BANK_B03_PBT", "pretax_income", ("total_operating_income", "operating_expenses_bank", "credit_risk_provisions"), lambda v: v["total_operating_income"] - abs(v["operating_expenses_bank"]) - abs(v["credit_risk_provisions"])),
                    ("BANK_B03_NI", "net_income", ("pretax_income", "income_tax_expense"), lambda v: v["pretax_income"] - abs(v["income_tax_expense"])),
                ]
                for eq_id, lhs_m, rhs_ms, fn in bank_eq_specs:
                    if lhs_m in vals and all(rm in vals for rm in rhs_ms):
                        lhs = vals[lhs_m]
                        rhs = fn(vals)
                        res = lhs - rhs
                        ok = abs(res) <= unit_mult  # exact to 1 displayed unit (0 residual on VCB!)
                        equations.append(
                            {
                                "equation_id": f"{eq_id}_{yr}",
                                "statement_kind": "B03_TCTD",
                                "lhs_metric": lhs_m,
                                "rhs_metrics": list(rhs_ms),
                                "lhs_value": str(lhs),
                                "rhs_value": str(rhs),
                                "residual": str(res),
                                "passed": ok,
                            }
                        )
                        for m in (lhs_m, *rhs_ms):
                            eq_status.setdefault((c_idx, m), []).append((f"{eq_id}_{yr}", ok))

            for item in raw_hits:
                c_idx = item["col_idx"]
                mid = item["metric_id"]
                yr = years[c_idx]
                rel = eq_status.get((c_idx, mid), [])
                failed = [eid for eid, ok in rel if not ok]
                passed = [eid for eid, ok in rel if ok]
                checks = ["tier2_banking_b03_tctd", "native_pdf_text_bbox"]
                checks.extend(f"eq_pass:{e}" for e in passed)
                checks.extend(f"eq_fail:{e}" for e in failed)
                records.append(
                    VnCellOrSpanRecord(
                        record_id=f"vn_bank:{content_sha256[:12]}:p{idx0+1}:{item['line_tag']}:{yr}",
                        content_sha256=content_sha256,
                        page_index0=idx0,
                        page_1based=idx0 + 1,
                        page_width=round(float(w_pt), 2),
                        page_height=round(float(h_pt), 2),
                        rotation=rot,
                        bbox=item["bbox"],
                        statement_kind="B03_TCTD",
                        table_row=item["row_idx"],
                        table_col=c_idx,
                        column_header=yr,
                        line_code=item["line_tag"],
                        row_label=item["row_label"],
                        raw_text=item["raw_text"],
                        decimal_value=str(item["value"]),
                        unit_multiplier=str(unit_mult),
                        unit_label=unit_label,
                        period_kind="annual",
                        period_label=f"FY{yr}",
                        scope=scope,
                        extraction_method="native_pdf_text",
                        confidence=1.0,
                        checks=tuple(checks),
                        period_end=f"{yr}-12-31",
                        verification_status="VERIFIED" if not failed else "ABSTAIN",
                        reocr_checked=False,
                        equation_ids=tuple(passed or failed),
                        model_fingerprint="native_pdfium_tier2",
                    )
                )
    finally:
        pdf.close()

    return records, equations


def extract_noncode_note_tables(
    pdf_path: Path,
    *,
    content_sha256: str,
    max_pages_with_tables: int = 25,
) -> list[VnNoteTableCell]:
    """Extract multi-column non-code note tables (e.g. segment revenue B09-DN) from a digital PDF."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    out: list[VnNoteTableCell] = []
    pages_extracted = 0

    try:
        for idx0 in range(len(pdf)):
            if pages_extracted >= max_pages_with_tables:
                break
            page = pdf[idx0]
            raw_txt = page.get_textpage().get_text_bounded() or ""
            folded = _fold_upper(raw_txt)
            # Focus on B09-DN / segment / bond / related-party / loan-quality note tables
            if not any(
                k in folded
                for k in (
                    "BAO CAO BO PHAN",
                    "DOANH THU THUAN THEO BO PHAN",
                    "GIAO DICH VOI CAC BEN LIEN QUAN",
                    "TRAI PHIEU",
                    "NO XAU",
                    "PHAN LOAI NO",
                    "HANG TON KHO",
                )
            ):
                continue

            w_pt, h_pt = page.get_size()
            boxes = _extract_pdfium_text_boxes(page)
            # Exclude left navigation chrome on landscape annual reports (e.g. FPT sidebar x < 380 on 1920pt width)
            body_x0 = 380.0 if w_pt >= 1600.0 else 0.0
            body_boxes = [b for b in boxes if b.bbox_pdf[0] >= body_x0]
            rows = _cluster_rows(body_boxes, y_tol=9.0)

            # Find data rows containing >= 3 numeric cells (signature of a multi-column note/segment table)
            multi_num_rows: list[tuple[int, list[VnOcrBox], list[VnOcrBox]]] = []
            for r_idx, row in enumerate(rows):
                nums = [b for b in row if _NUM_CELL_RE.fullmatch(b.text.strip())]
                if len(nums) >= 3:
                    multi_num_rows.append((r_idx, row, nums))
            if not multi_num_rows:
                continue

            pages_extracted += 1
            unit_mult, unit_label = _detect_unit(raw_txt[:2000])
            scope = "consolidated" if ("HOP NHAT" in folded or "DN/HN" in folded) else "parent"
            m_yr = re.search(r"NAM\s*(20\d{2})", folded)
            yr = m_yr.group(1) if m_yr else "2024"
            period_label = f"FY{yr}"
            period_end = f"{yr}-12-31"

            # Table title = first heading line above the first data row
            first_data_r_idx = multi_num_rows[0][0]
            first_data_y = multi_num_rows[0][1][0].bbox_pdf[1]
            title_lines = [
                normalize_ws(" ".join(b.text for b in rows[i]))
                for i in range(max(0, first_data_r_idx - 10), first_data_r_idx)
                if any(k in _fold_upper(" ".join(b.text for b in rows[i])) for k in ("BAO CAO", "BO PHAN", "TRAI PHIEU", "BEN LIEN QUAN", "TON KHO", "NO XAU", "CHO VAY"))
            ]
            table_title = title_lines[0][:140] if title_lines else f"Bảng thuyết minh trang {idx0 + 1}"

            # Infer column x-centers from the widest numeric row
            template_nums = max((nums for _, _, nums in multi_num_rows), key=len)
            template_nums = sorted(template_nums, key=lambda b: b.bbox_pdf[0])
            col_bounds: list[tuple[float, float]] = [(b.bbox_pdf[0], b.bbox_pdf[2]) for b in template_nums]
            col_mids = [(x0 + x1) / 2.0 for x0, x1 in col_bounds]

            # Reconstruct multi-line column headers strictly above `first_data_y` within ~170pt vertical band
            hdr_band_top = max(0.0, first_data_y - 175.0)
            hdr_boxes = [
                b
                for b in body_boxes
                if hdr_band_top <= b.bbox_pdf[3] < first_data_y - 4.0
                and not _NUM_CELL_RE.fullmatch(b.text.strip())
                and not re.match(r"^\d{1,2}\s+[A-ZĐÀÁẢÃẠÂĂÊÔƠƯ]{3,}", b.text.strip())
                and "THUYET MINH" not in _fold_upper(b.text)
                and "CHO NAM TAI CHINH" not in _fold_upper(b.text)
                and "DON VI" not in _fold_upper(b.text)
                and "BAO CAO BO PHAN" not in _fold_upper(b.text)
            ]
            col_headers: list[str] = []
            for c_i, (cx0, cx1) in enumerate(col_bounds):
                col_w = max(40.0, cx1 - cx0)
                left_lim = (col_mids[c_i - 1] + col_mids[c_i]) / 2.0 if c_i > 0 else (cx0 - 60.0)
                right_lim = (col_mids[c_i] + col_mids[c_i + 1]) / 2.0 if c_i + 1 < len(col_mids) else (cx1 + 40.0)
                parts = [
                    b.text
                    for b in sorted(hdr_boxes, key=lambda x: (x.bbox_pdf[1], x.bbox_pdf[0]))
                    if left_lim <= (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 <= right_lim
                    and (b.bbox_pdf[2] - b.bbox_pdf[0]) <= max(col_w * 1.45, (right_lim - left_lim) * 1.15)
                ]
                col_headers.append(normalize_ws(" ".join(parts)) or f"Cột {c_i + 1}")

            # Extract each data row & verify horizontal `Tổng cộng` sum when present!
            total_col_idx = next(
                (i for i, h in enumerate(col_headers) if "TONG CONG" in _fold_upper(h) or _fold_upper(h) == "TONG"),
                None,
            )

            for _, row, nums in multi_num_rows:
                nums_sorted = sorted(nums, key=lambda b: b.bbox_pdf[0])
                first_nx = nums_sorted[0].bbox_pdf[0]
                row_label = normalize_ws(" ".join(b.text for b in row if b.bbox_pdf[2] < first_nx - 4.0))
                if not row_label:
                    continue

                # Map each numeric box to nearest column anchor
                col_vals: dict[int, tuple[VnOcrBox, Decimal]] = {}
                for nb in nums_sorted:
                    cx = (nb.bbox_pdf[0] + nb.bbox_pdf[2]) / 2.0
                    best_c = min(range(len(col_mids)), key=lambda i: abs(cx - col_mids[i]))
                    parsed = parse_vietnamese_number(nb.text, convention="vi_dot_thousands")
                    if parsed.value is not None:
                        col_vals[best_c] = (nb, parsed.value * unit_mult)

                horiz_ok = False
                if total_col_idx is not None and total_col_idx in col_vals and len(col_vals) >= 3:
                    others_sum = sum(
                        (v for ci, (_, v) in col_vals.items() if ci != total_col_idx),
                        Decimal("0"),
                    )
                    total_v = col_vals[total_col_idx][1]
                    if abs(total_v - others_sum) <= unit_mult:
                        horiz_ok = True

                for ci, (nb, val) in sorted(col_vals.items()):
                    checks = ["tier2_note_table_bbox"]
                    if horiz_ok:
                        checks.append("horizontal_total_sum_verified")
                    out.append(
                        VnNoteTableCell(
                            page_1based=idx0 + 1,
                            table_title=table_title,
                            row_label=row_label,
                            column_header=col_headers[ci],
                            raw_text=nb.text.strip(),
                            decimal_value=str(val),
                            unit_multiplier=str(unit_mult),
                            unit_label=unit_label,
                            period_label=period_label,
                            period_end=period_end,
                            scope=scope,
                            bbox=nb.bbox_pdf,
                            page_width=round(float(w_pt), 2),
                            page_height=round(float(h_pt), 2),
                            horizontal_sum_verified=horiz_ok,
                            checks=tuple(checks),
                        )
                    )
    finally:
        pdf.close()

    return out


def query_noncode_note_tables(
    cells: Sequence[VnNoteTableCell],
    question: str,
) -> VnNoteTableCell | None:
    """Find the highest-confidence verified non-code note table cell matching a Vietnamese query."""
    if not cells:
        return None
    q_folded = _fold_upper(question)
    # Only answer numeric/table-breakdown questions via Tier 2 (never hijack qualitative strategy/narrative questions!)
    if not re.search(
        r"BAO\s+NHIEU|DOANH\s+THU|LOI\s+NHUAN|CHI\s+PHI|TAI\s+SAN|NO\s+PHAI\s+TRA|DU\s+NO|TY\s+LE|HOW\s+MUCH|REVENUE|PROFIT",
        q_folded,
    ):
        return None

    m_req_yr = re.search(r"\b(20\d{2})\b", q_folded)
    req_yr = m_req_yr.group(1) if m_req_yr else None

    stop = {
        "LA", "BAO", "NHIEU", "CUA", "NAM", "TAI", "CO", "VE", "THEO", "CHO", "TIEN", "TONG", "CONG",
        "HOP", "NHAT", "CONG", "TY", "TAP", "DOAN", "FPT", "VCB", "SSI", "MANG", "BO", "PHAN",
        "2024", "2023", "2025", "DONG", "TRIEU", "VND", "SO", "VA",
    }
    q_tokens = [t for t in re.findall(r"[A-Z0-9]{2,}", q_folded) if t not in stop]
    if len(q_tokens) < 2:
        return None

    best: tuple[float, VnNoteTableCell] | None = None
    for cell in cells:
        row_f = _fold_upper(cell.row_label)
        col_f = _fold_upper(cell.column_header)
        title_f = _fold_upper(cell.table_title)

        # Year guard: if user requested 2024, NEVER match a column explicitly labeled 2023 (or vice versa)
        if req_yr is not None:
            col_yrs = set(re.findall(r"\b20\d{2}\b", col_f))
            if col_yrs and req_yr not in col_yrs:
                continue

        row_matched = {t for t in q_tokens if re.search(rf"\b{re.escape(t)}\b", row_f)}
        col_matched = {t for t in q_tokens if re.search(rf"\b{re.escape(t)}\b", col_f)}
        distinct_col_matched = {t for t in (col_matched - row_matched) if len(t) >= 3}
        title_hits = sum(1 for t in q_tokens if re.search(rf"\b{re.escape(t)}\b", title_f))

        # Require matching BOTH row context AND at least one non-trivial distinct column-header token!
        if not row_matched or not distinct_col_matched:
            continue
        col_toks = re.findall(r"[A-Z0-9]{2,}", col_f)
        col_precision = len(distinct_col_matched) / max(1, len(col_toks))
        score = (
            len(row_matched) * 1.5
            + len(distinct_col_matched) * 3.0
            + col_precision * 2.0
            + title_hits * 0.5
            + (1.5 if cell.horizontal_sum_verified else 0.0)
        )
        if score < 5.5:
            continue
        if best is None or score > best[0]:
            best = (score, cell)
    return best[1] if best is not None else None
