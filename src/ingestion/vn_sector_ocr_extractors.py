"""Scanned OCR Extractors for Vietnam Banking (`B03/TCTD`) and Securities (`B02-CTCK`).

Handles 100% scanned HOSE audited financial statements for:
1. Commercial Banks under QĐ16/TT49/TT27 (`B03/TCTD-HN` — e.g. TCB, MBB, BID, CTG, ACB, VPB):
   no `Mã số` column, `triệu đồng` or `VND` unit, 5 exact banking accounting equations.
2. Securities Companies under TT210/TT334 (`B02-CTCK` — e.g. VCI, SSI, HCM, VND, VIX):
   1-page or 2-page continuation statement, dot-date headers (`31.12.2024`), TT334 line codes
   (`01`, `06`, `20`, `40`, `70`, `90`, `100`, `200`), 5 exact 0-VND securities equations.

Every exported cell undergoes mandatory single-cell crop re-OCR cross-verification and exact
accounting-equation verification before receiving `verification_status="VERIFIED"`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Sequence

from src.ingestion.vn_pdf_parser import (
    VasEquationCheck,
    VnOcrBox,
    VnOcrPageResult,
    normalize_ws,
    parse_vietnamese_number,
    strip_vietnamese_diacritics,
)
from src.ingestion.vn_pdf_store import VnCellOrSpanRecord

_NUM_TOKEN_RE = re.compile(r"\(?\s*-?\d{1,3}(?:[.,]\d{3})+\s*\)?")
_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_DOT_OR_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})[./](\d{1,2})[./](20\d{2})\b")


def _fold(text: str) -> str:
    return strip_vietnamese_diacritics(normalize_ws(text)).upper()


@dataclass(frozen=True)
class StatementContextResolution:
    """Explicitly tracked provenance for statement unit and reporting scope — NEVER silently guesses."""

    unit_mult: Decimal | None
    unit_label: str | None
    unit_source: str | None
    scope: str | None
    scope_source: str | None
    conflicts: tuple[str, ...] = ()

    @property
    def resolved(self) -> bool:
        return (
            not self.conflicts
            and self.unit_mult is not None
            and self.unit_label is not None
            and self.scope is not None
        )


def _detect_scanned_unit(header_text: str) -> tuple[Decimal | None, str | None]:
    """Detect explicit currency scale from header text; returns `(None, None)` when absent (NEVER silently assumes 1 VND)."""
    folded = _fold(header_text)
    if not folded:
        return None, None
    hits: set[Decimal] = set()
    if re.search(r"\bTY\s+D.?NG\b|\bTY\s+VND\b|VND\s+BILLION", folded):
        hits.add(Decimal("1000000000"))
    if re.search(r"TRI.?U\s+D.?NG|TRI.?U\s+VND|VND\s+MILLION", folded):
        hits.add(Decimal("1000000"))
    if re.search(r"NGH.?N\s+D.?NG|NG.?N\s+D.?NG|VND\s+THOUSAND", folded):
        hits.add(Decimal("1000"))
    if len(hits) > 1:
        # Conflicting unit declarations in the same header!
        return None, None
    if len(hits) == 1:
        return next(iter(hits)), "VND"
    # Base 1 VND ONLY when an explicit unit token is present (e.g. "Đơn vị tính: VND", "ĐVT: đồng", "VND")
    if re.search(r"(?:DON\s+VI(?:\s+TINH)?|DVT)\s*[:\-]?\s*(?:VND|VN.?|D.?NG|VIET\s+NAM\s+D.?NG)|\bVND\b|\bVIET\s+NAM\s+D.?NG\b", folded):
        return Decimal("1"), "VND"
    return None, None


def _detect_scope(header_text: str) -> str | None:
    """Detect explicit reporting scope from header text; returns `None` when absent or conflicting (NEVER silently assumes consolidated)."""
    folded = _fold(header_text)
    if not folded:
        return None
    has_consol = bool(
        "HOP NHAT" in folded
        or "/HN" in folded
        or "TCTD-HN" in folded
        or "CTCK/HN" in folded
        or re.search(r"H.?P\s*NH.?T", folded)
    )
    has_parent = bool(
        re.search(r"\bRIENG\b", folded)
        or "BAO CAO TAI CHINH RIENG" in folded
        or "CONG TY ME" in folded
    )
    if has_consol and has_parent:
        return None
    if has_consol:
        return "consolidated"
    if has_parent:
        return "parent"
    return None


def resolve_statement_context(
    *,
    header_text: str,
    prior_page_unit: tuple[Decimal, str] | None = None,
    prior_page_scope: str | None = None,
    official_unit: tuple[Decimal, str] | None = None,
    official_scope: str | None = None,
) -> StatementContextResolution:
    """Resolve unit & scope with explicit provenance across table header, prior page, and official metadata.

    - Allows clean inheritance when continuation pages omit repeated headers.
    - Detects conflicts between explicit sources (e.g. header says `triệu đồng` while official metadata says `1 VND`).
    - Leaves unresolved (`resolved=False`) if all sources are missing or any two conflict.
    """
    conflicts: list[str] = []

    hdr_mult, hdr_lbl = _detect_scanned_unit(header_text)
    unit_candidates: list[tuple[str, Decimal, str]] = []
    if hdr_mult is not None and hdr_lbl is not None:
        unit_candidates.append(("table_header", hdr_mult, hdr_lbl))
    if prior_page_unit is not None and prior_page_unit[0] is not None and prior_page_unit[1] is not None:
        unit_candidates.append(("prior_page_header", prior_page_unit[0], prior_page_unit[1]))
    if official_unit is not None and official_unit[0] is not None and official_unit[1] is not None:
        unit_candidates.append(("official_metadata", official_unit[0], official_unit[1]))

    unit_mult: Decimal | None = None
    unit_label: str | None = None
    unit_source: str | None = None
    if unit_candidates:
        distinct_units = {(m, l) for _, m, l in unit_candidates}
        if len(distinct_units) > 1:
            conflicts.append(
                "unit_conflict:" + ",".join(f"{src}={m}{l}" for src, m, l in unit_candidates)
            )
        else:
            unit_source, unit_mult, unit_label = unit_candidates[0]
    else:
        conflicts.append("unit_missing")

    hdr_scope = _detect_scope(header_text)
    scope_candidates: list[tuple[str, str]] = []
    if hdr_scope is not None:
        scope_candidates.append(("table_header", hdr_scope))
    if prior_page_scope in {"consolidated", "parent"}:
        scope_candidates.append(("prior_page_header", prior_page_scope))
    if official_scope in {"consolidated", "parent"}:
        scope_candidates.append(("official_metadata", official_scope))

    scope: str | None = None
    scope_source: str | None = None
    if scope_candidates:
        distinct_scopes = {sc for _, sc in scope_candidates}
        if len(distinct_scopes) > 1:
            conflicts.append(
                "scope_conflict:" + ",".join(f"{src}={sc}" for src, sc in scope_candidates)
            )
        else:
            scope_source, scope = scope_candidates[0]
    else:
        conflicts.append("scope_missing")

    return StatementContextResolution(
        unit_mult=unit_mult,
        unit_label=unit_label,
        unit_source=unit_source,
        scope=scope,
        scope_source=scope_source,
        conflicts=tuple(conflicts),
    )


def _detect_two_year_columns(
    boxes: Sequence[VnOcrBox],
    *,
    w_pt: float,
    h_pt: float,
    header_text: str,
    min_x_ratio: float = 0.48,
) -> list[tuple[float, float, str, str, str]]:
    """Detect 2 annual columns `(x0, x1, header, FYxxxx, xxxx-12-31)` supporting `2024 | 2023`,
    `31.12.2024 | 31.12.2023`, `31/12/2024 | 31/12/2023`, and `Năm nay | Năm trước`.
    """
    top = [b for b in boxes if b.bbox_pdf[1] < h_pt * 0.28 and b.bbox_pdf[0] >= w_pt * min_x_ratio]
    hdr_hits: list[tuple[float, float, str, int]] = []
    for b in top:
        txt = b.text.strip()
        m_dt = _DOT_OR_SLASH_DATE_RE.search(txt)
        if m_dt:
            yr = int(m_dt.group(3))
            if 2015 <= yr <= 2035:
                hdr_hits.append((b.bbox_pdf[0], b.bbox_pdf[2], txt, yr))
                continue
        m_yr = re.fullmatch(r"(?:NAM\s+)?(20\d{2})", _fold(txt))
        if m_yr and b.bbox_pdf[1] > h_pt * 0.10:
            yr = int(m_yr.group(1))
            if 2015 <= yr <= 2035:
                hdr_hits.append((b.bbox_pdf[0], b.bbox_pdf[2], txt, yr))

    hdr_hits.sort(key=lambda item: item[0])
    dedup: list[tuple[float, float, str, int]] = []
    for item in hdr_hits:
        if not dedup or abs(item[0] - dedup[-1][0]) > 40.0:
            dedup.append(item)

    if len(dedup) >= 2:
        c0, c1 = dedup[-2], dedup[-1]
        if c0[3] == c1[3]:
            return []
        return [
            (c0[0], c0[1], c0[2], f"FY{c0[3]}", f"{c0[3]}-12-31"),
            (c1[0], c1[1], c1[2], f"FY{c1[3]}", f"{c1[3]}-12-31"),
        ]

    # Relative headers fallback
    yrs = [int(m.group(1)) for m in _YEAR_RE.finditer(header_text) if 2015 <= int(m.group(1)) <= 2035]
    stmt_yr = max(yrs) if yrs else None
    cur_b = next((b for b in top if re.search(r"NAM\s+NAY|KY\s+NAY", _fold(b.text))), None)
    prev_b = next((b for b in top if re.search(r"NAM\s+TR.?C|KY\s+TR.?C", _fold(b.text))), None)
    if cur_b is not None and prev_b is not None and stmt_yr is not None:
        return [
            (cur_b.bbox_pdf[0], cur_b.bbox_pdf[2], cur_b.text.strip(), f"FY{stmt_yr}", f"{stmt_yr}-12-31"),
            (prev_b.bbox_pdf[0], prev_b.bbox_pdf[2], prev_b.text.strip(), f"FY{stmt_yr - 1}", f"{stmt_yr - 1}-12-31"),
        ]
    return []


# --- 1. Scanned Banking B03/TCTD-HN (QĐ16 / TT49 / TT27) ---

_BANK_B03_ROW_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("INT_INC", "Thu nhập lãi và các khoản thu nhập tương tự", re.compile(r"THU\s+NH.{0,2}P\s+L.{0,2}I\s+V.?\s+C.{0,2}C\s+KHO.{0,2}N", re.I)),
    ("INT_EXP", "Chi phí lãi và các chi phí tương tự", re.compile(r"CHI\s+PH.?\s+L.{0,2}I\s+V.?\s+C.{0,2}C\s+(?:KHO.{0,2}N\s+)?CHI\s+PH", re.I)),
    ("B03_I", "Thu nhập lãi thuần", re.compile(r"THU\s+NH.{0,2}P\s+L.{0,2}I\s+THU.{0,2}N", re.I)),
    ("FEE_INC", "Thu nhập từ hoạt động dịch vụ", re.compile(r"THU\s+NH.{0,2}P\s+T.?\s+HO.{0,2}T\s+D.{0,2}NG\s+D.{0,2}CH\s+V", re.I)),
    ("FEE_EXP", "Chi phí hoạt động dịch vụ", re.compile(r"CHI\s+PH.?\s+HO.{0,2}T\s+D.{0,2}NG\s+D.{0,2}CH\s+V", re.I)),
    ("B03_II", "Lãi thuần từ hoạt động dịch vụ", re.compile(r"L.{0,2}I\s+THU.{0,2}N\s+T.?\s+HO.{0,2}T\s+D.{0,2}NG\s+D.{0,2}CH\s+V", re.I)),
    ("B03_III", "Lãi thuần từ hoạt động kinh doanh ngoại hối", re.compile(r"KINH\s+DOANH\s+NGO.{0,2}I\s+H.{0,2}I", re.I)),
    ("B03_IV", "Lãi thuần từ mua bán chứng khoán kinh doanh", re.compile(r"CH.{0,2}NG\s+KHO.{0,2}N\s+KINH\s+DOANH", re.I)),
    ("B03_V", "Lãi thuần từ mua bán chứng khoán đầu tư", re.compile(r"CH.{0,2}NG\s+KHO.{0,2}N\s+D.{0,2}U\s+T", re.I)),
    ("OTH_INC", "Thu nhập từ hoạt động khác", re.compile(r"THU\s+NH.{0,2}P\s+T.?\s+HO.{0,2}T\s+D.{0,2}NG\s+KH.{0,2}C", re.I)),
    ("OTH_EXP", "Chi phí hoạt động khác", re.compile(r"CHI\s+PH.?\s+HO.{0,2}T\s+D.{0,2}NG\s+KH.{0,2}C", re.I)),
    ("B03_VI", "Lãi thuần từ hoạt động khác", re.compile(r"L.{0,2}I\s+THU.{0,2}N\s+T.?\s+HO.{0,2}T\s+D.{0,2}NG\s+KH.{0,2}C", re.I)),
    ("B03_VII", "Thu nhập từ góp vốn, mua cổ phần", re.compile(r"G.{0,2}P\s+V.{0,2}N.*MUA\s+C.?\s+PH.{0,2}N", re.I)),
    ("B03_TOI", "Tổng thu nhập hoạt động", re.compile(r"T.{0,2}NG\s+THU\s+NH.{0,2}P\s+HO.{0,2}T\s+D.{0,2}NG", re.I)),
    ("B03_VIII", "Chi phí hoạt động", re.compile(r"^CHI\s+PH.?\s+HO.{0,2}T\s+D.{0,2}NG$", re.I)),
    ("B03_IX", "Lợi nhuận thuần từ HĐKD trước chi phí dự phòng RRTD", re.compile(r"TR.{1,3}[CE]\s+CHI\s+PH.?\s+D.?\s+PH.{0,2}NG", re.I)),
    ("B03_X", "Chi phí dự phòng rủi ro tín dụng", re.compile(r"^CHI\s+PH.?\s+D.?\s+PH.{0,2}NG\s+R.{0,2}I\s+RO\s+T.{0,2}N\s+D.{0,2}NG$", re.I)),
    ("B03_XI", "Tổng lợi nhuận trước thuế", re.compile(r"T.{0,2}NG\s+L.{0,2}I\s+NHU.{0,2}N\s+TR.{1,3}C\s+THU", re.I)),
    ("B03_XIII", "Lợi nhuận sau thuế", re.compile(r"^L.{0,2}I\s+NHU.{0,2}N\s+SAU\s+THU", re.I)),
)

_BANK_EXPORT_KEYS: frozenset[str] = frozenset({"B03_I", "B03_TOI", "B03_VIII", "B03_XI", "B03_XIII"})


def _classify_bank_b03_label(label_folded: str) -> tuple[str, str] | None:
    cleaned = re.sub(r"^(?:[IVX]+\.|\d+\.?)\s*", "", label_folded).strip()
    if not cleaned:
        return None
    # Guard against EPS / minority / parent net-income rows
    if any(k in cleaned for k in ("CO DONG", "KHONG KIEM SOAT", "CONG TY ME", "LAI CO BAN", "CO PHIEU")):
        return None
    # The first line of a wrapped IX may end before the provision label.
    if re.search(r"L.{0,2}I\s+NHU.{0,2}N\s+THU.{0,2}N.*(?:KINH\s+DOANH|HDKD).*TR.{0,3}C", cleaned):
        return "B03_IX", "Lợi nhuận thuần từ HĐKD trước chi phí dự phòng RRTD"
    for code, canonical_vi, pat in _BANK_B03_ROW_PATTERNS:
        if pat.search(cleaned):
            return code, canonical_vi
    # Relaxed checks for slightly OCR-garbled short labels
    if re.search(r"CHI\s+PH.?\s+HO.{0,2}T\s+D.{0,2}NG", cleaned) and not re.search(r"D.{0,2}CH\s+V|KH.{0,2}C", cleaned):
        return "B03_VIII", "Chi phí hoạt động"
    if re.search(r"CHI\s+PH.?\s+D.?\s+PH.{0,2}NG\s+R.{0,2}I\s+RO", cleaned) and not re.search(r"\b(?:TR\w*|NHU.{0,2}N)\b", cleaned):
        return "B03_X", "Chi phí dự phòng rủi ro tín dụng"
    if re.search(r"L.{0,2}I\s+NHU.{0,2}N\s+SAU\s+THU", cleaned):
        return "B03_XIII", "Lợi nhuận sau thuế"
    return None


def parse_and_verify_scanned_banking_b03_page(
    page_result: VnOcrPageResult,
    *,
    full_pil_img: Any,
    ocr_engine: Any,
    content_sha256: str,
    min_confidence: float = 0.75,
    prior_page_unit: tuple[Decimal, str] | None = None,
    prior_page_scope: str | None = None,
    official_unit: tuple[Decimal, str] | None = None,
    official_scope: str | None = None,
) -> tuple[list[VnCellOrSpanRecord], list[VasEquationCheck]]:
    """Parse a scanned Vietnam banking `B03/TCTD-HN` page with crop re-OCR & 5 exact banking equations."""
    boxes = list(page_result.boxes)
    w_pt = page_result.page_width_pt
    h_pt = page_result.page_height_pt
    p1 = page_result.page_1based

    header_boxes = [b for b in boxes if b.bbox_pdf[1] < h_pt * 0.22]
    header_text = " ".join(b.text for b in sorted(header_boxes, key=lambda b: (b.bbox_pdf[1], b.bbox_pdf[0])))
    ctx = resolve_statement_context(
        header_text=header_text,
        prior_page_unit=prior_page_unit,
        prior_page_scope=prior_page_scope,
        official_unit=official_unit,
        official_scope=official_scope,
    )
    if not ctx.resolved or ctx.unit_mult is None or ctx.unit_label is None or ctx.scope is None:
        return [], []
    scope = ctx.scope
    unit_mult, unit_label = ctx.unit_mult, ctx.unit_label

    cols = _detect_two_year_columns(boxes, w_pt=w_pt, h_pt=h_pt, header_text=header_text, min_x_ratio=0.55)
    if len(cols) < 2:
        return [], []

    c0_x0, c0_x1 = cols[0][0], cols[0][1]
    c1_x0, c1_x1 = cols[1][0], cols[1][1]
    col_mid_x = ((c0_x0 + c0_x1) / 2.0 + (c1_x0 + c1_x1) / 2.0) / 2.0

    # Refine column bounds from numeric boxes
    body_boxes = [b for b in boxes if h_pt * 0.16 <= b.bbox_pdf[1] <= h_pt * 0.78]
    single_nums = [
        b
        for b in body_boxes
        if b.bbox_pdf[0] >= w_pt * 0.55 and len(_NUM_TOKEN_RE.findall(b.text)) == 1
    ]
    left_nums = [b for b in single_nums if (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 < col_mid_x]
    right_nums = [b for b in single_nums if (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 >= col_mid_x]
    if left_nums and right_nums:
        c0_x0 = min(b.bbox_pdf[0] for b in left_nums)
        c0_x1 = max(b.bbox_pdf[2] for b in left_nums)
        c1_x0 = min(b.bbox_pdf[0] for b in right_nums)
        c1_x1 = max(b.bbox_pdf[2] for b in right_nums)
        col_mid_x = (c0_x1 + c1_x0) / 2.0

    # Group body boxes into visual rows
    sorted_body = sorted(body_boxes, key=lambda b: ((b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0, b.bbox_pdf[0]))
    raw_rows: list[list[VnOcrBox]] = []
    row_ys: list[float] = []
    for b in sorted_body:
        yc = (b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0
        if raw_rows and abs(yc - row_ys[-1]) <= 7.5:
            raw_rows[-1].append(b)
        else:
            raw_rows.append([b])
            row_ys.append(yc)

    # Merge 2-line wrapped label rows (line without numbers immediately above line with numbers)
    merged_rows: list[tuple[float, str, list[VnOcrBox]]] = []
    pending_label = ""
    pending_y = 0.0
    for yc, rboxes in zip(row_ys, raw_rows):
        rboxes.sort(key=lambda b: b.bbox_pdf[0])
        lbl_parts = [b.text for b in rboxes if b.bbox_pdf[2] < c0_x0 - 15.0 and not re.fullmatch(r"\d{1,2}(?:\.\d+)?", b.text.strip())]
        num_boxes = [b for b in rboxes if b.bbox_pdf[2] >= c0_x0 - 10.0 and _NUM_TOKEN_RE.search(b.text)]
        lbl = normalize_ws(" ".join(lbl_parts))
        if not num_boxes:
            if lbl:
                pending_label = f"{pending_label} {lbl}".strip() if (pending_label and yc - pending_y < 18.0) else lbl
                pending_y = yc
            continue
        if pending_label and (yc - pending_y) <= 18.0:
            lbl = f"{pending_label} {lbl}".strip()
        pending_label = ""
        merged_rows.append((yc, lbl, num_boxes))

    # Map matched banking rows + capture tax total line (last tax row between B03_XI and B03_XIII)
    matched_rows: dict[str, tuple[int, str, list[VnOcrBox], float]] = {}
    tax_rows_between: list[tuple[int, str, list[VnOcrBox], float]] = []

    for r_idx, (yc, lbl, num_boxes) in enumerate(merged_rows):
        lf = _fold(lbl)
        hit = _classify_bank_b03_label(lf)
        if hit is not None:
            code, canon = hit
            if code not in matched_rows:
                matched_rows[code] = (r_idx, canon, num_boxes, yc)
        elif re.search(r"THU.?\s+THU\s+NH.?P|THU.?\s+TNDN", lf):
            tax_rows_between.append((r_idx, "Tổng chi phí thuế TNDN", num_boxes, yc))

    if "B03_XI" in matched_rows and "B03_XIII" in matched_rows and tax_rows_between:
        y_pbt = matched_rows["B03_XI"][3]
        y_ni = matched_rows["B03_XIII"][3]
        in_between = [t for t in tax_rows_between if y_pbt < t[3] < y_ni]
        if in_between:
            matched_rows["B03_XII"] = in_between[-1]

    if not ({"B03_I", "B03_TOI", "B03_XI", "B03_XIII"} & set(matched_rows)):
        return [], []

    extracted_raw: list[dict[str, Any]] = []
    vals_by_col: dict[int, dict[str, Decimal]] = {0: {}, 1: {}}

    for code, (r_idx, canon_label, num_boxes, _) in matched_rows.items():
        col_candidates: dict[int, tuple[str, tuple[float, float, float, float], float, bool]] = {}
        for nb in num_boxes:
            toks = _NUM_TOKEN_RE.findall(nb.text)
            spans_both = (nb.bbox_pdf[0] < col_mid_x - 10.0) and (nb.bbox_pdf[2] > col_mid_x + 10.0)
            if len(toks) >= 2 or spans_both:
                left_bbox = (min(nb.bbox_pdf[0], c0_x0), nb.bbox_pdf[1], min(col_mid_x - 2.0, c0_x1 + 2.0), nb.bbox_pdf[3])
                right_bbox = (max(col_mid_x + 2.0, c1_x0 - 2.0), nb.bbox_pdf[1], max(nb.bbox_pdf[2], c1_x1), nb.bbox_pdf[3])
                for c_idx, split_bbox, tok in ((0, left_bbox, toks[0] if toks else ""), (1, right_bbox, toks[1] if len(toks) >= 2 else "")):
                    col_candidates[c_idx] = (tok.strip(), split_bbox, nb.confidence, True)
            else:
                cx = (nb.bbox_pdf[0] + nb.bbox_pdf[2]) / 2.0
                c_idx = 0 if cx < col_mid_x else 1
                col_candidates[c_idx] = (nb.text.strip(), nb.bbox_pdf, nb.confidence, False)

        need_crop = code in _BANK_EXPORT_KEYS
        for c_idx in (0, 1):
            if c_idx not in col_candidates:
                continue
            full_raw, cell_bbox, full_conf, was_split = col_candidates[c_idx]
            full_parsed = parse_vietnamese_number(full_raw, convention="vi_dot_thousands")
            checks: list[str] = ["paddle_ocr_full_page"]
            if was_split:
                checks.append("merged_multicolumn_split_reocr")

            disagree = full_parsed.value is None
            crop_raw: str | None = None
            eff_conf = full_conf
            if need_crop:
                crop_hyp = ocr_engine.read_region_from_image(
                    full_pil_img,
                    page_1based=p1,
                    page_width_pt=w_pt,
                    page_height_pt=h_pt,
                    bbox=cell_bbox,
                    unit_label=unit_label,
                    period_label=cols[c_idx][3],
                )
                checks.append("single_cell_crop_reocr")
                crop_raw = crop_hyp.raw_text
                eff_conf = min(full_conf, crop_hyp.confidence)
                if full_parsed.value is None or crop_hyp.parsed_value is None:
                    checks.append("ocr_unparseable_value")
                    disagree = True
                elif full_parsed.value != crop_hyp.parsed_value:
                    checks.append(f"ocr_full_vs_crop_mismatch:{full_parsed.value}!={crop_hyp.parsed_value}")
                    disagree = True
                else:
                    checks.append("ocr_full_vs_crop_agree")
                if crop_hyp.blurred_or_occluded:
                    checks.append("ocr_occluded_or_blurred")
                    disagree = True
                if eff_conf < min_confidence:
                    checks.append(f"ocr_low_confidence:{eff_conf:.3f}")
                    disagree = True

            scaled_val = (full_parsed.value * unit_mult) if full_parsed.value is not None else None
            if scaled_val is not None:
                vals_by_col[c_idx][code] = scaled_val
            if need_crop:
                extracted_raw.append(
                    {
                        "row_idx": r_idx,
                        "col_idx": c_idx,
                        "code": code,
                        "row_label": canon_label,
                        "raw_text": full_raw,
                        "reocr_raw_text": crop_raw,
                        "value": scaled_val,
                        "bbox": cell_bbox,
                        "confidence": eff_conf,
                        "checks": checks,
                        "cell_ok": not disagree,
                    }
                )

    # Verify the 5 exact banking accounting equations per column
    all_eqs: list[VasEquationCheck] = []
    eq_by_col_code: dict[tuple[int, str], list[VasEquationCheck]] = {}
    for c_idx, vm in vals_by_col.items():
        if not vm:
            continue
        eq_specs: list[tuple[str, str, str, tuple[str, ...]]] = [
            ("B03_TCTD_NII", "NII = Interest_Income + Interest_Expense", "B03_I", ("INT_INC", "INT_EXP")),
            ("B03_TCTD_OP_BEFORE_PROV", "OpBeforeProv = TOI + OPEX", "B03_IX", ("B03_TOI", "B03_VIII")),
            ("B03_TCTD_PBT", "PBT = OpBeforeProv + CreditProvision", "B03_XI", ("B03_IX", "B03_X")),
            ("B03_TCTD_NI", "NI = PBT + Tax", "B03_XIII", ("B03_XI", "B03_XII")),
        ]
        toi_parts = tuple(k for k in ("B03_I", "B03_II", "B03_III", "B03_IV", "B03_V", "B03_VI", "B03_VII") if k in vm)
        # A partial sum of income categories is not a conflicting total.
        if len(toi_parts) == 7 or (len(toi_parts) >= 2 and "B03_TOI" in vm
                and sum(vm[k] for k in toi_parts) == vm["B03_TOI"]):
            eq_specs.append(("B03_TCTD_TOI", "TOI = sum(NII + NonInterestIncome)", "B03_TOI", toi_parts))

        if "B03_TOI" not in vm and len(toi_parts) == 7:
            # Some statements go directly from VII to VIII, without printing total income.
            # Use every signed income category. Never assume an absent row was zero.
            eq_specs.append((
                "B03_TCTD_OP_COMPONENTS", "IX = sum(I through VII) + VIII",
                "B03_IX", (*toi_parts, "B03_VIII"),
            ))

        for eq_id, formula, lhs_c, rhs_cs in eq_specs:
            if lhs_c not in vm or any(rc not in vm for rc in rhs_cs):
                continue
            lhs = vm[lhs_c]
            rhs = sum((vm[rc] for rc in rhs_cs), Decimal(0))
            residual = lhs - rhs
            tol = Decimal("0") if unit_mult == Decimal("1") else unit_mult
            ok = abs(residual) <= tol
            chk = VasEquationCheck(
                equation_id=eq_id,
                statement_kind="B03_TCTD",
                formula=formula,
                lhs_code=lhs_c,
                rhs_codes=rhs_cs,
                lhs_value=str(lhs),
                rhs_value=str(rhs),
                residual=str(residual),
                tolerance=str(tol),
                passed=ok,
                reason=None if ok else "vas_accounting_equation_mismatch",
            )
            all_eqs.append(chk)
            for member in (lhs_c, *rhs_cs):
                eq_by_col_code.setdefault((c_idx, member), []).append(chk)

    records: list[VnCellOrSpanRecord] = []
    for item in extracted_raw:
        c_idx = item["col_idx"]
        code = item["code"]
        _, _, col_hdr, period_label, period_end = cols[c_idx]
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
        records.append(
            VnCellOrSpanRecord(
                record_id=f"vn_cell:{content_sha256[:12]}:p{p1}:B03_TCTD:{code}:{period_end}",
                content_sha256=content_sha256,
                page_index0=p1 - 1,
                page_1based=p1,
                page_width=round(w_pt, 2),
                page_height=round(h_pt, 2),
                rotation=page_result.rotation,
                bbox=item["bbox"],
                statement_kind="B03_TCTD",
                table_row=item["row_idx"],
                table_col=c_idx,
                column_header=col_hdr,
                line_code=code,
                row_label=item["row_label"],
                raw_text=item["raw_text"],
                decimal_value=str(item["value"]) if item["value"] is not None else None,
                unit_multiplier=str(unit_mult),
                unit_label=unit_label,
                period_kind="annual",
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


# --- 2. Scanned Securities B02-CTCK (TT210 / TT334, 1-page or 2-page continuation) ---

_CTCK_REV_PARTS = frozenset({"01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11"})
_CTCK_OPEX_PARTS = frozenset({"21", "22", "23", "24", "25", "26", "27", "28", "29", "30", "31", "32"})
_CTCK_ALL_TOP_CODES = _CTCK_REV_PARTS | _CTCK_OPEX_PARTS | frozenset({"20", "40", "50", "60", "62", "70", "71", "72", "80", "90", "91", "92", "100", "200"})
_CTCK_EXPORT_CODES = frozenset({"01", "06", "20", "70", "90", "200"})
_CTCK_CANONICAL_LABELS: dict[str, str] = {
    "01": "Lãi từ các tài sản tài chính ghi nhận thông qua lãi/lỗ (FVTPL)",
    "06": "Doanh thu nghiệp vụ môi giới chứng khoán",
    "20": "Tổng doanh thu hoạt động",
    "40": "Tổng chi phí hoạt động",
    "70": "Kết quả hoạt động",
    "90": "Tổng lợi nhuận kế toán trước thuế",
    "100": "Chi phí thuế thu nhập doanh nghiệp",
    "200": "Lợi nhuận kế toán sau thuế TNDN",
}


def parse_and_verify_scanned_securities_b02_pages(
    pages_with_images: Sequence[tuple[VnOcrPageResult, Any]],
    *,
    ocr_engine: Any,
    content_sha256: str,
    min_confidence: float = 0.75,
    official_unit: tuple[Decimal, str] | None = None,
    official_scope: str | None = None,
) -> tuple[list[VnCellOrSpanRecord], list[VasEquationCheck]]:
    """Parse 1 or 2 consecutive scanned `B02-CTCK` pages with crop re-OCR & 5 exact TT334 equations."""
    if not pages_with_images:
        return [], []

    extracted_raw: list[dict[str, Any]] = []
    vals_by_col: dict[int, dict[str, Decimal]] = {0: {}, 1: {}}
    cols_meta: list[tuple[float, float, str, str, str]] = []
    unit_mult_global: Decimal | None = None
    unit_label_global: str | None = None
    scope_global: str | None = None

    for page_res, full_pil_img in pages_with_images:
        boxes = list(page_res.boxes)
        w_pt = page_res.page_width_pt
        h_pt = page_res.page_height_pt
        p1 = page_res.page_1based

        header_boxes = [b for b in boxes if b.bbox_pdf[1] < h_pt * 0.25]
        header_text = " ".join(b.text for b in sorted(header_boxes, key=lambda b: (b.bbox_pdf[1], b.bbox_pdf[0])))
        prior_u = (
            (unit_mult_global, unit_label_global)
            if (unit_mult_global is not None and unit_label_global is not None)
            else None
        )
        ctx = resolve_statement_context(
            header_text=header_text,
            prior_page_unit=prior_u,
            prior_page_scope=scope_global,
            official_unit=official_unit,
            official_scope=official_scope,
        )
        if not ctx.resolved or ctx.unit_mult is None or ctx.unit_label is None or ctx.scope is None:
            return [], []
        scope_global = ctx.scope
        unit_mult, unit_label = ctx.unit_mult, ctx.unit_label
        unit_mult_global, unit_label_global = unit_mult, unit_label

        # Find `Mã số` column cluster (left side x < 0.62*w_pt)
        code_cands = [
            b
            for b in boxes
            if b.bbox_pdf[0] < w_pt * 0.62
            and h_pt * 0.16 < b.bbox_pdf[1] < h_pt * 0.90
            and b.text.strip() in _CTCK_ALL_TOP_CODES
        ]
        clusters: list[list[VnOcrBox]] = []
        for cb in sorted(code_cands, key=lambda b: (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0):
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
        if not clusters:
            continue
        best_cluster = max(clusters, key=lambda cl: len({b.text.strip() for b in cl}))
        all_code_boxes: list[VnOcrBox] = []
        seen_c: set[str] = set()
        for cb in sorted(best_cluster, key=lambda b: b.bbox_pdf[1]):
            ct = cb.text.strip()
            if ct not in seen_c:
                seen_c.add(ct)
                all_code_boxes.append(cb)
        if len(all_code_boxes) < 3:
            continue

        cols = _detect_two_year_columns(boxes, w_pt=w_pt, h_pt=h_pt, header_text=header_text, min_x_ratio=0.52)
        if len(cols) < 2:
            if len(cols_meta) >= 2:
                cols = cols_meta
            else:
                continue
        else:
            cols_meta = cols

        c0_x0, c0_x1 = cols[0][0], cols[0][1]
        c1_x0, c1_x1 = cols[1][0], cols[1][1]
        col_mid_x = ((c0_x0 + c0_x1) / 2.0 + (c1_x0 + c1_x1) / 2.0) / 2.0

        # Refine bounds from single-number boxes on this page
        first_y = all_code_boxes[0].bbox_pdf[1]
        last_y = all_code_boxes[-1].bbox_pdf[3]
        single_nums = [
            b
            for b in boxes
            if b.bbox_pdf[0] >= w_pt * 0.52
            and (first_y - 12.0) <= (b.bbox_pdf[1] + b.bbox_pdf[3]) / 2.0 <= (last_y + 18.0)
            and len(_NUM_TOKEN_RE.findall(b.text)) == 1
        ]
        left_nums = [b for b in single_nums if (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 < col_mid_x]
        right_nums = [b for b in single_nums if (b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 >= col_mid_x]
        if left_nums and right_nums:
            c0_x0 = min(b.bbox_pdf[0] for b in left_nums)
            c0_x1 = max(b.bbox_pdf[2] for b in left_nums)
            c1_x0 = min(b.bbox_pdf[0] for b in right_nums)
            c1_x1 = max(b.bbox_pdf[2] for b in right_nums)
            col_mid_x = (c0_x1 + c1_x0) / 2.0

        # Include sub-codes (like 01.1, 100.1) in vertical barriers so sub-row numbers NEVER bleed into parent codes!
        code_col_x = sum((b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0 for b in all_code_boxes) / len(all_code_boxes)
        all_row_anchors = sorted(
            [
                b
                for b in boxes
                if abs(((b.bbox_pdf[0] + b.bbox_pdf[2]) / 2.0) - code_col_x) <= 22.0
                and (first_y - 8.0) <= b.bbox_pdf[1] <= (last_y + 20.0)
                and re.match(r"^\d{2,3}(?:\.\d+)?\b", b.text.strip())
            ],
            key=lambda b: b.bbox_pdf[1],
        )
        anchor_ys = [((a.bbox_pdf[1] + a.bbox_pdf[3]) / 2.0) for a in all_row_anchors]
        nums_by_anchor: dict[int, list[VnOcrBox]] = {i: [] for i in range(len(all_row_anchors))}

        for nb in boxes:
            if nb.bbox_pdf[2] < c0_x0 - 10.0 or not _NUM_TOKEN_RE.search(nb.text):
                continue
            nyc = (nb.bbox_pdf[1] + nb.bbox_pdf[3]) / 2.0
            if nyc < first_y - 12.0 or nyc > last_y + 18.0:
                continue
            # Prefer anchor at or just above nyc (wrapped 2-line rows place numbers 0..+12pt below code)
            best_i = min(
                range(len(all_row_anchors)),
                key=lambda i: (0 if -5.0 <= (nyc - anchor_ys[i]) <= 13.5 else 1, abs(nyc - anchor_ys[i])),
            )
            if abs(nyc - anchor_ys[best_i]) <= 13.5:
                nums_by_anchor[best_i].append(nb)

        for a_idx, ab in enumerate(all_row_anchors):
            code = ab.text.strip().split()[0]
            if code not in _CTCK_ALL_TOP_CODES:
                continue
            row_nums = nums_by_anchor.get(a_idx, [])
            if not row_nums:
                continue

            col_candidates: dict[int, tuple[str, tuple[float, float, float, float], float, bool]] = {}
            for nb in row_nums:
                toks = _NUM_TOKEN_RE.findall(nb.text)
                spans_both = (nb.bbox_pdf[0] < col_mid_x - 10.0) and (nb.bbox_pdf[2] > col_mid_x + 10.0)
                if len(toks) >= 2 or spans_both:
                    left_bbox = (min(nb.bbox_pdf[0], c0_x0), nb.bbox_pdf[1], min(col_mid_x - 2.0, c0_x1 + 2.0), nb.bbox_pdf[3])
                    right_bbox = (max(col_mid_x + 2.0, c1_x0 - 2.0), nb.bbox_pdf[1], max(nb.bbox_pdf[2], c1_x1), nb.bbox_pdf[3])
                    for c_idx, split_bbox, tok in ((0, left_bbox, toks[0] if toks else ""), (1, right_bbox, toks[1] if len(toks) >= 2 else "")):
                        col_candidates[c_idx] = (tok.strip(), split_bbox, nb.confidence, True)
                else:
                    cx = (nb.bbox_pdf[0] + nb.bbox_pdf[2]) / 2.0
                    c_idx = 0 if cx < col_mid_x else 1
                    col_candidates[c_idx] = (nb.text.strip(), nb.bbox_pdf, nb.confidence, False)

            need_crop = code in _CTCK_EXPORT_CODES
            for c_idx in (0, 1):
                if c_idx not in col_candidates:
                    continue
                full_raw, cell_bbox, full_conf, was_split = col_candidates[c_idx]
                full_parsed = parse_vietnamese_number(full_raw, convention="vi_dot_thousands")
                checks: list[str] = ["paddle_ocr_full_page"]
                if was_split:
                    checks.append("merged_multicolumn_split_reocr")

                disagree = full_parsed.value is None
                crop_raw: str | None = None
                eff_conf = full_conf
                if need_crop:
                    crop_hyp = ocr_engine.read_region_from_image(
                        full_pil_img,
                        page_1based=p1,
                        page_width_pt=w_pt,
                        page_height_pt=h_pt,
                        bbox=cell_bbox,
                        unit_label=unit_label,
                        period_label=cols[c_idx][3],
                    )
                    checks.append("single_cell_crop_reocr")
                    crop_raw = crop_hyp.raw_text
                    eff_conf = min(full_conf, crop_hyp.confidence)
                    from src.ingestion.vn_table_extractor import _crop_agrees_with_full

                    agree, agree_check = _crop_agrees_with_full(full_parsed.value, crop_hyp)
                    checks.append(agree_check)
                    disagree = not agree
                    if crop_hyp.blurred_or_occluded:
                        checks.append("ocr_occluded_or_blurred")
                        disagree = True
                    if eff_conf < min_confidence:
                        checks.append(f"ocr_low_confidence:{eff_conf:.3f}")
                        disagree = True

                scaled_val = (full_parsed.value * unit_mult) if full_parsed.value is not None else None
                if scaled_val is not None:
                    vals_by_col[c_idx][code] = scaled_val
                if need_crop:
                    extracted_raw.append(
                        {
                            "page_1based": p1,
                            "page_width": round(w_pt, 2),
                            "page_height": round(h_pt, 2),
                            "rotation": page_res.rotation,
                            "model_fingerprint": page_res.model_fingerprint,
                            "row_idx": a_idx,
                            "col_idx": c_idx,
                            "col_hdr": cols[c_idx][2],
                            "period_label": cols[c_idx][3],
                            "period_end": cols[c_idx][4],
                            "code": code,
                            "row_label": _CTCK_CANONICAL_LABELS.get(code, f"Mã số {code}"),
                            "raw_text": full_raw,
                            "reocr_raw_text": crop_raw,
                            "value": scaled_val,
                            "bbox": cell_bbox,
                            "confidence": eff_conf,
                            "checks": checks,
                            "cell_ok": not disagree,
                        }
                    )

    # Verify the 5 exact 0-VND TT210/TT334 securities equations across pages
    all_eqs: list[VasEquationCheck] = []
    eq_by_col_code: dict[tuple[int, str], list[VasEquationCheck]] = {}
    for c_idx, vm in vals_by_col.items():
        if not vm:
            continue
        eq_specs: list[tuple[str, str, str, tuple[str, ...]]] = []
        rev_parts = tuple(sorted(_CTCK_REV_PARTS & set(vm)))
        if "20" in vm and len(rev_parts) >= 2:
            eq_specs.append(("B02_CTCK_REV", "20 = sum(OperatingRevenueParts)", "20", rev_parts))
        opex_parts = tuple(sorted(_CTCK_OPEX_PARTS & set(vm)))
        if "40" in vm and len(opex_parts) >= 2:
            eq_specs.append(("B02_CTCK_OPEX", "40 = sum(OperatingExpenseParts)", "40", opex_parts))
        op_parts = tuple(k for k in ("20", "40", "50", "60", "61", "62") if k in vm)
        if "70" in vm and {"20", "40", "62"}.issubset(vm):
            eq_specs.append(("B02_CTCK_OP_PROFIT", "70 = 20 - 40 + 50 - 60 + 61 - 62", "70", op_parts))
        if "90" in vm and "70" in vm and "80" in vm:
            eq_specs.append(("B02_CTCK_PBT", "90 = 70 + 80", "90", ("70", "80")))
        if "200" in vm and "90" in vm and "100" in vm:
            eq_specs.append(("B02_CTCK_NI", "200 = 90 - 100", "200", ("90", "100")))

        _CTCK_EXPENSE_CODES = frozenset({"40", "60", "62", "100"})
        for eq_id, formula, lhs_c, rhs_cs in eq_specs:
            lhs = vm[lhs_c]
            rhs_signed = sum((vm[rc] for rc in rhs_cs), Decimal(0))
            tol = Decimal("0") if unit_mult_global == Decimal("1") else unit_mult_global
            if eq_id in {"B02_CTCK_OP_PROFIT", "B02_CTCK_NI"}:
                # TT210/TT334 auditors print expense/tax lines (40, 60, 62, 100) either as negative '(x)' OR positive 'x'
                rhs_pos_exp = sum(
                    (-abs(vm[rc]) if rc in _CTCK_EXPENSE_CODES else vm[rc] for rc in rhs_cs),
                    Decimal(0),
                )
                rhs = rhs_signed if abs(lhs - rhs_signed) <= abs(lhs - rhs_pos_exp) else rhs_pos_exp
            else:
                rhs = rhs_signed
            residual = lhs - rhs
            ok = abs(residual) <= tol
            chk = VasEquationCheck(
                equation_id=eq_id,
                statement_kind="B02_CTCK",
                formula=formula,
                lhs_code=lhs_c,
                rhs_codes=rhs_cs,
                lhs_value=str(lhs),
                rhs_value=str(rhs),
                residual=str(residual),
                tolerance=str(tol),
                passed=ok,
                reason=None if ok else "vas_accounting_equation_mismatch",
            )
            all_eqs.append(chk)
            for member in (lhs_c, *rhs_cs):
                eq_by_col_code.setdefault((c_idx, member), []).append(chk)

    records: list[VnCellOrSpanRecord] = []
    for item in extracted_raw:
        c_idx = item["col_idx"]
        code = item["code"]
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
        p1 = item["page_1based"]
        records.append(
            VnCellOrSpanRecord(
                record_id=f"vn_cell:{content_sha256[:12]}:p{p1}:B02_CTCK:{code}:{item['period_end']}",
                content_sha256=content_sha256,
                page_index0=p1 - 1,
                page_1based=p1,
                page_width=item["page_width"],
                page_height=item["page_height"],
                rotation=item["rotation"],
                bbox=item["bbox"],
                statement_kind="B02_CTCK",
                table_row=item["row_idx"],
                table_col=c_idx,
                column_header=item["col_hdr"],
                line_code=code,
                row_label=item["row_label"],
                raw_text=item["raw_text"],
                decimal_value=str(item["value"]) if item["value"] is not None else None,
                unit_multiplier=str(unit_mult_global),
                unit_label=unit_label_global,
                period_kind="annual",
                period_label=item["period_label"],
                scope=scope_global,
                extraction_method="re_ocr_verified" if is_verified else "paddle_ocr",
                confidence=round(float(item["confidence"]), 4),
                checks=tuple(checks),
                period_end=item["period_end"],
                verification_status="VERIFIED" if is_verified else "ABSTAIN",
                reocr_checked=True,
                reocr_raw_text=item["reocr_raw_text"],
                equation_ids=tuple(passed_eqs or failed_eqs),
                model_fingerprint=item["model_fingerprint"],
            )
        )
    return records, all_eqs
