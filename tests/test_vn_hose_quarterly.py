"""Tests for Official HOSE Live Client (`HoseLiveClient`), Quarterly Filename Parsing, and 4-Column B02a-DN/HN."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.ingestion.vn_hose_client import (
    HoseLiveClient,
    infer_vn_sector_from_name,
    parse_hose_financial_filename,
)
from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrPageResult, parse_vietnamese_number
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.ingestion.vn_table_extractor import parse_and_verify_scanned_income_statement_page
from src.runtime.vietnam_provider import (
    VietnamVasProvider,
    _extract_vn_requested_period,
    _period_matches_request,
)


class _StubCropEngine:
    def __init__(self, boxes: list[VnOcrBox]) -> None:
        self._boxes = boxes

    def read_region_from_image(
        self,
        pil_img: Any,
        *,
        page_1based: int,
        page_width_pt: float,
        page_height_pt: float,
        bbox: tuple[float, float, float, float],
        unit_label: str = "VND",
        period_label: str = "",
    ) -> Any:
        from src.ingestion.vn_pdf_parser import VnOcrCellHypothesis

        x0, y0, x1, y1 = bbox
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        for b in self._boxes:
            bx0, by0, bx1, by1 = b.bbox_pdf
            if by0 - 4 <= cy <= by1 + 4 and bx0 - 4 <= cx <= bx1 + 4:
                parsed = parse_vietnamese_number(b.text.strip(), convention="vi_dot_thousands")
                return VnOcrCellHypothesis(
                    engine_id="stub",
                    raw_text=b.text.strip(),
                    parsed_value=parsed.value,
                    unit_label=unit_label,
                    period_label=period_label,
                    page_1based=page_1based,
                    bbox=bbox,
                    confidence=0.99,
                    blurred_or_occluded=False,
                )
        return VnOcrCellHypothesis(
            engine_id="stub",
            raw_text="",
            parsed_value=None,
            unit_label=unit_label,
            period_label=period_label,
            page_1based=page_1based,
            bbox=bbox,
            confidence=0.0,
            blurred_or_occluded=True,
        )


def test_parse_hose_financial_filename_quarters_scopes_and_exclusions() -> None:
    q3 = parse_hose_financial_filename(
        "20261028 - FPT - BCTC hop nhat Quy 3 nam 2026.pdf",
        "~/Uploads/UploadDocuments/2508914/20261028 - FPT - BCTC hop nhat Quy 3 nam 2026.pdf",
        ticker="FPT",
        hose_id=2129,
        company_name="Công ty Cổ phần FPT",
        sector="corporate",
    )
    assert q3 is not None
    assert q3.fiscal_period == "Q3 FY2026"
    assert q3.period_kind == "quarter"
    assert q3.period_end == "2026-09-30"
    assert q3.scope == "consolidated"
    assert q3.published_on_vn == "2026-10-28"
    assert q3.pdf_url.startswith("https://staticfile.hsx.vn/Uploads/UploadDocuments/2508914/")

    parent_q3 = parse_hose_financial_filename(
        "20261028 - FPT - BCTC rieng Quy 3 nam 2026.pdf",
        "~/Uploads/UploadDocuments/2508914/20261028 - FPT - BCTC rieng Quy 3 nam 2026.pdf",
        ticker="FPT",
        hose_id=2129,
        company_name="Công ty Cổ phần FPT",
        sector="corporate",
    )
    assert parent_q3 is not None and parent_q3.scope == "parent" and parent_q3.fiscal_period == "Q3 FY2026"

    h1 = parse_hose_financial_filename(
        "20260821 - FPT - BCTC hop nhat ban nien da soat xet nam 2026.pdf",
        "~/Uploads/UploadDocuments/2491299/x.pdf",
        ticker="FPT",
        hose_id=2129,
        company_name="Công ty Cổ phần FPT",
        sector="corporate",
    )
    assert h1 is not None and h1.fiscal_period == "6M FY2026" and h1.assurance_status == "reviewed"

    # Correction notices / CBTT / non-PDFs must be excluded
    assert (
        parse_hose_financial_filename(
            "20261029 - MWG - CBTT Dinh Chinh BCTC Hop Nhat Quy 3 Nam 2026.pdf",
            "~/Uploads/x.pdf",
            ticker="MWG",
            hose_id=2465,
            company_name="MWG",
            sector="corporate",
        )
        is None
    )
    assert infer_vn_sector_from_name("VCB", "Ngân hàng TMCP Ngoại thương Việt Nam") == "banking"
    assert infer_vn_sector_from_name("VCI", "Công ty Cổ phần Chứng khoán Vietcap") == "securities"


def test_period_extraction_and_strict_quarter_vs_ytd_separation() -> None:
    assert _extract_vn_requested_period("Doanh thu thuần quý 3 năm 2026 của FPT?") == "Q3 FY2026"
    assert _extract_vn_requested_period("Doanh thu thuần quý III/2026 của FPT?") == "Q3 FY2026"
    assert _extract_vn_requested_period("Doanh thu thuần lũy kế 9 tháng năm 2026 của FPT?") == "9M FY2026"

    # Q3 standalone MUST NOT satisfy 9M YTD and vice versa
    assert _period_matches_request("Q3 FY2026", "2026-09-30", {"Q3 FY2026"}) is True
    assert _period_matches_request("Q3 FY2026", "2026-09-30", {"9M FY2026"}) is False
    assert _period_matches_request("9M FY2026", "2026-09-30", {"9M FY2026"}) is True
    assert _period_matches_request("9M FY2026", "2026-09-30", {"Q3 FY2026"}) is False


def test_four_column_landscape_quarterly_b02a_parser() -> None:
    boxes = [
        VnOcrBox("Cho kỳ hoạt động từ ngày 01 tháng 01 năm 2026 đến ngày 30 tháng 09 năm 2026", (500, 90, 816, 100), (500, 90, 816, 100), 0.98),
        VnOcrBox("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT", (315, 125, 586, 136), (315, 125, 586, 136), 0.99),
        VnOcrBox("MẪU SỐ B 02a-DN/HN", (722, 155, 812, 166), (722, 155, 812, 166), 0.99),
        VnOcrBox("Đơn vị: VND", (763, 169, 814, 179), (763, 169, 814, 179), 0.99),
        VnOcrBox("Quý III", (483, 185, 513, 195), (483, 185, 513, 195), 0.99),
        VnOcrBox("Lũy kế", (694, 185, 724, 195), (694, 185, 724, 195), 0.99),
        VnOcrBox("Năm 2026", (424, 197, 467, 207), (424, 197, 467, 207), 0.99),
        VnOcrBox("Năm 2025", (529, 197, 572, 207), (529, 197, 572, 207), 0.99),
        VnOcrBox("Năm 2026", (665, 197, 708, 207), (665, 197, 708, 207), 0.99),
        VnOcrBox("Năm 2025", (770, 197, 813, 207), (770, 197, 813, 207), 0.99),
        # Rows 01, 02, 10, 11, 20 across all 4 columns (0 VND residual)
        VnOcrBox("01", (337, 210, 352, 220), (337, 210, 352, 220), 0.99),
        VnOcrBox("10.000.000.000", (417, 210, 495, 220), (417, 210, 495, 220), 0.99),
        VnOcrBox("9.000.000.000", (522, 210, 601, 220), (522, 210, 601, 220), 0.99),
        VnOcrBox("30.000.000.000", (628, 210, 707, 220), (628, 210, 707, 220), 0.99),
        VnOcrBox("27.000.000.000", (734, 210, 813, 220), (734, 210, 813, 220), 0.99),
        VnOcrBox("02", (337, 225, 352, 235), (337, 225, 352, 235), 0.99),
        VnOcrBox("500.000.000", (433, 225, 495, 235), (433, 225, 495, 235), 0.99),
        VnOcrBox("200.000.000", (538, 225, 601, 235), (538, 225, 601, 235), 0.99),
        VnOcrBox("1.000.000.000", (643, 225, 707, 235), (643, 225, 707, 235), 0.99),
        VnOcrBox("600.000.000", (750, 225, 813, 235), (750, 225, 813, 235), 0.99),
        VnOcrBox("10", (337, 240, 352, 250), (337, 240, 352, 250), 0.99),
        VnOcrBox("9.500.000.000", (417, 240, 495, 250), (417, 240, 495, 250), 0.99),
        VnOcrBox("8.800.000.000", (522, 240, 601, 250), (522, 240, 601, 250), 0.99),
        VnOcrBox("29.000.000.000", (628, 240, 707, 250), (628, 240, 707, 250), 0.99),
        VnOcrBox("26.400.000.000", (734, 240, 813, 250), (734, 240, 813, 250), 0.99),
        VnOcrBox("11", (337, 255, 352, 265), (337, 255, 352, 265), 0.99),
        VnOcrBox("6.000.000.000", (421, 255, 495, 265), (421, 255, 495, 265), 0.99),
        VnOcrBox("5.500.000.000", (522, 255, 601, 265), (522, 255, 601, 265), 0.99),
        VnOcrBox("18.000.000.000", (628, 255, 707, 265), (628, 255, 707, 265), 0.99),
        VnOcrBox("16.400.000.000", (734, 255, 813, 265), (734, 255, 813, 265), 0.99),
        VnOcrBox("20", (337, 270, 352, 280), (337, 270, 352, 280), 0.99),
        VnOcrBox("3.500.000.000", (420, 270, 495, 280), (420, 270, 495, 280), 0.99),
        VnOcrBox("3.300.000.000", (527, 270, 601, 280), (527, 270, 601, 280), 0.99),
        VnOcrBox("11.000.000.000", (628, 270, 707, 280), (628, 270, 707, 280), 0.99),
        VnOcrBox("10.000.000.000", (734, 270, 813, 280), (734, 270, 813, 280), 0.99),
    ]
    page_res = VnOcrPageResult(
        engine_id="stub",
        page_1based=7,
        page_width_pt=842.0,
        page_height_pt=595.0,
        rotation=0,
        image_width=2105,
        image_height=1488,
        dpi=180.0,
        boxes=tuple(boxes),
        model_fingerprint="stub_fp",
    )
    recs, eqs = parse_and_verify_scanned_income_statement_page(
        page_res,
        full_pil_img=None,
        ocr_engine=_StubCropEngine(boxes),
        content_sha256="d" * 64,
    )
    assert len(recs) == 20 and all(r.verification_status == "VERIFIED" for r in recs)
    assert len(eqs) == 8 and all(eq.passed is True and eq.residual == "0" for eq in eqs)
    periods = {r.period_label for r in recs}
    assert periods == {"Q3 FY2026", "Q3 FY2025", "9M FY2026", "9M FY2025"}
    q3_rev = next(r for r in recs if r.line_code == "10" and r.period_label == "Q3 FY2026")
    m9_rev = next(r for r in recs if r.line_code == "10" and r.period_label == "9M FY2026")
    assert q3_rev.decimal_value == "9500000000" and q3_rev.period_kind == "quarter"
    assert m9_rev.decimal_value == "29000000000" and m9_rev.period_kind == "ytd_9m"

    # A standalone filing must never receive consolidated cells from an explicit /HN header.
    from dataclasses import replace

    def parse_parent(page):
        return parse_and_verify_scanned_income_statement_page(
            page, full_pil_img=None, ocr_engine=_StubCropEngine(boxes),
            content_sha256="d" * 64, official_scope="parent",
        )[0]

    assert not parse_parent(page_res)
    # OCR missed the title and form code. Preserve the scope of the selected report.
    without_scope = replace(page_res, boxes=tuple([boxes[0], *boxes[3:]]))
    parent_cells = parse_parent(without_scope)
    assert len(parent_cells) == 20 and all(c.scope == "parent" for c in parent_cells)


def test_real_cached_fpt_q3_2026_and_9m_2026_verified() -> None:
    cache = VnPilotCache(root=DEFAULT_VN_CACHE_ROOT)
    ver = cache.get_version_by_source_id("FPT_Q3_FY2026_CONSOL_FILED_HOSE")
    if ver is None or cache.cached_pdf_path(ver) is None:
        pytest.skip("FPT Q3 2026 HOSE PDF not present in local cache")

    prov = VietnamVasProvider(cache=cache, auto_fetch_top50=False, auto_fetch_hose=False)
    r_q3 = prov.answer_question("Doanh thu thuần hợp nhất quý 3 năm 2026 của FPT là bao nhiêu?", knowledge_as_of="2026-12-01")
    r_9m = prov.answer_question("Doanh thu thuần hợp nhất lũy kế 9 tháng năm 2026 của FPT là bao nhiêu?", knowledge_as_of="2026-12-01")
    assert r_q3["status"] == "VERIFIED" and r_q3["cells"][0]["value"] == "13754159003395"
    assert r_9m["status"] == "VERIFIED" and r_9m["cells"][0]["value"] == "40022659671369"
