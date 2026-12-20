"""Tests for Top-50 Vietnam HOSE Catalog, On-Demand SHA-256 Cache, and Scanned Big-4 B02 Extraction."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrPageResult, detect_vn_table_unit, parse_vietnamese_number
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
from src.ingestion.vn_sector_ocr_extractors import (
    parse_and_verify_scanned_banking_b03_page,
    parse_and_verify_scanned_securities_b02_pages,
)
from src.ingestion.vn_table_extractor import parse_and_verify_scanned_income_statement_page
from src.ingestion.vn_top50_catalog import (
    DEFAULT_VN_TOP50_CATALOG_PATH,
    ensure_top50_filing_cached,
    find_top50_filing,
    load_vn_top50_catalog,
)
from src.runtime.vietnam_provider import VietnamVasProvider


def _make_minimal_pdf_bytes() -> bytes:
    """Create a tiny valid 1-page %PDF payload for isolated cache/fetch tests."""
    from pypdf import PdfWriter
    import io

    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


class _FakeHttpResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        return None


class _FakeHttpSession:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.urls: list[str] = []

    def get(self, url: str, **_: Any) -> _FakeHttpResponse:
        self.urls.append(url)
        return _FakeHttpResponse(self.payload)


class _StubCropOcrEngine:
    """Deterministic crop re-OCR stub returning the exact numeric string inside the requested bbox."""

    def __init__(self, boxes: list[VnOcrBox] | dict[int, list[VnOcrBox]]) -> None:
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
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        page_boxes = self._boxes.get(page_1based, []) if isinstance(self._boxes, dict) else self._boxes
        # Match overlapping box or half of a merged two-column box
        for b in page_boxes:
            bx0, by0, bx1, by1 = b.bbox_pdf
            if by0 - 4 <= cy <= by1 + 4 and bx0 - 4 <= cx <= bx1 + 4:
                toks = b.text.split()
                if len(toks) == 2 and (bx1 - bx0) > 120:
                    chosen = toks[0] if cx < (bx0 + bx1) / 2.0 else toks[1]
                else:
                    chosen = b.text.strip()
                parsed = parse_vietnamese_number(chosen, convention="vi_dot_thousands")
                return VnOcrCellHypothesis(
                    engine_id="stub_crop_ocr",
                    raw_text=chosen,
                    parsed_value=parsed.value,
                    unit_label=unit_label,
                    period_label=period_label,
                    page_1based=page_1based,
                    bbox=bbox,
                    confidence=0.99,
                    blurred_or_occluded=False,
                )
        return VnOcrCellHypothesis(
            engine_id="stub_crop_ocr",
            raw_text="",
            parsed_value=None,
            unit_label=unit_label,
            period_label=period_label,
            page_1based=page_1based,
            bbox=bbox,
            confidence=0.0,
            blurred_or_occluded=True,
        )


def test_top50_catalog_integrity_and_coverage() -> None:
    companies = load_vn_top50_catalog(DEFAULT_VN_TOP50_CATALOG_PATH)
    assert len(companies) == 50
    tickers = {c.ticker for c in companies}
    assert len(tickers) == 50
    # Core V1–V3 companies and major VN30 leaders must be present
    for expected in ("FPT", "HPG", "VNM", "MWG", "PNJ", "VCB", "TCB", "MBB", "SSI", "VCI", "VHM", "VIC"):
        assert expected in tickers
    # All 50 companies have official 2024 audited HOSE filings
    for co in companies:
        f24 = find_top50_filing(co.ticker, fiscal_year=2024)
        assert f24 is not None, f"Missing 2024 filing for {co.ticker}"
        assert f24.pdf_url.startswith("https://")
        assert f24.period_end == "2024-12-31"
        assert f24.scope == "consolidated"


def test_top50_issuer_resolution_and_currency_city_guards(tmp_path: Path) -> None:
    prov = VietnamVasProvider(root=tmp_path / "vn_cache", enable_pdf_extraction=False)

    # Alias resolution across VN30 + 20 leaders
    assert prov.resolve_issuer("Hòa Phát").ticker == "HPG"
    assert prov.resolve_issuer("Thế Giới Di Động").ticker == "MWG"
    assert prov.resolve_issuer("Vinhomes").ticker == "VHM"
    assert prov.resolve_issuer("Techcombank").ticker == "TCB"
    assert prov.resolve_issuer("Phú Nhuận").ticker == "PNJ"
    assert prov.resolve_issuer("Long Châu").ticker == "FRT"

    # Currency 'VND' and city 'TP. HCM' MUST NOT falsely match VNDIRECT or HSC
    issuers_vnd = prov.extract_issuers_from_question("Doanh thu thuần FPT năm 2024 (triệu VND) tại TP. HCM là bao nhiêu?")
    assert [i.ticker for i in issuers_vnd] == ["FPT"]

    # Explicit mentions of VNDIRECT / HSC DO resolve cleanly
    issuers_vndirect = prov.extract_issuers_from_question("Tổng tài sản của VNDIRECT năm 2024 là bao nhiêu?")
    assert [i.ticker for i in issuers_vndirect] == ["VND"]
    issuers_hsc = prov.extract_issuers_from_question("Doanh thu môi giới của cổ phiếu HCM (HSC) năm 2024?")
    assert [i.ticker for i in issuers_hsc] == ["HCM"]


def test_top50_rejects_unreadable_download_before_cache_write(tmp_path: Path) -> None:
    provider = VietnamVasProvider(root=tmp_path, enable_pdf_extraction=False)
    with pytest.raises(ValueError, match="PDF could not be read"):
        provider.fetch_top50_filing("HPG", fiscal_year=2024, session=_FakeHttpSession(b"%PDF-1.7 broken"))
    assert not list(provider.cache.raw_dir.glob("*.pdf"))


def test_top50_on_demand_fetch_atomic_sha256_cache(tmp_path: Path) -> None:
    cache = VnPilotCache(root=tmp_path / "vn_cache")
    prov = VietnamVasProvider(cache=cache, enable_pdf_extraction=False)
    pdf_bytes = _make_minimal_pdf_bytes()
    fake_session = _FakeHttpSession(pdf_bytes)

    ev, ver, path = prov.fetch_top50_filing("HPG", fiscal_year=2024, session=fake_session)
    assert ev.issuer == "HPG"
    assert ev.source_type == "hose_portal"
    assert ver.source_id == "HPG_FY2024_HOSE_AUDITED"
    assert path.is_file() and path.read_bytes() == pdf_bytes
    assert len(fake_session.urls) == 1

    # Second fetch must reuse local SHA-256 cache with 0 network calls
    ev2, ver2, path2 = prov.fetch_top50_filing("HPG", fiscal_year=2024, session=fake_session)
    assert len(fake_session.urls) == 1
    assert ver2.content_sha256 == ver.content_sha256 and path2 == path

    # Catalog listing reflects cached_locally=True
    cat = prov.list_top50_catalog()
    hpg_entry = next(c for c in cat if c["ticker"] == "HPG")
    f24 = next(f for f in hpg_entry["filings"] if f["fiscal_year"] == 2024)
    assert f24["cached_locally"] is True
    assert f24["local_pdf_url"] == "/api/vn/pdf/HPG_FY2024_HOSE_AUDITED.pdf"


def test_detect_vn_table_unit_ignores_signature_nguoi_lap() -> None:
    unit, mult, _ = detect_vn_table_unit("Lợi nhuận sau thuế ... Người lập biểu: Nguyễn Văn A")
    assert unit == "VND" and mult == Decimal("1")

    unit_hr, _, _ = detect_vn_table_unit("Tổng số nhân sự cuối năm: 54.687 người")
    assert unit_hr == "people"


def test_scanned_b02_parser_handles_both_kpmg_and_ey_layouts() -> None:
    # EY layout: Mã số on far left (x=85..105), 'Năm nay' / 'Năm trước', parenthesized negative COGS & deductions
    ey_boxes = [
        VnOcrBox("B02-DN/HN", (470, 40, 530, 52), (470, 40, 530, 52), 0.99),
        VnOcrBox("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG KINH DOANH HỢP NHẤT", (76, 65, 360, 77), (76, 65, 360, 77), 0.98),
        VnOcrBox("cho năm tài chính kết thúc ngày 31 tháng 12 năm 2024", (76, 78, 330, 90), (76, 78, 330, 90), 0.98),
        VnOcrBox("VND", (504, 100, 531, 112), (504, 100, 531, 112), 0.99),
        VnOcrBox("Năm nay", (371, 130, 419, 143), (371, 130, 419, 143), 0.99),
        VnOcrBox("Năm trước", (474, 130, 527, 143), (474, 130, 527, 143), 0.99),
        # Wrapped 2-line row 01 (numbers 9pt below code!)
        VnOcrBox("01", (84, 159, 104, 170), (84, 159, 104, 170), 0.99),
        VnOcrBox("135.225.101.298.992", (318, 168, 418, 178), (318, 168, 418, 178), 0.99),
        VnOcrBox("119.234.184.825.086", (426, 168, 526, 178), (426, 168, 526, 178), 0.99),
        VnOcrBox("02", (85, 187, 103, 198), (85, 187, 103, 198), 0.99),
        VnOcrBox("(883.948.450.190)", (331, 187, 418, 198), (331, 187, 418, 198), 0.99),
        VnOcrBox("(954.396.369.644)", (440, 187, 526, 198), (440, 187, 526, 198), 0.99),
        VnOcrBox("10", (84, 207, 104, 218), (84, 207, 104, 218), 0.99),
        VnOcrBox("134.341.152.848.802", (319, 216, 417, 226), (319, 216, 417, 226), 0.99),
        VnOcrBox("118.279.788.455.442", (427, 216, 526, 226), (427, 216, 526, 226), 0.99),
        VnOcrBox("11", (85, 237, 104, 248), (85, 237, 104, 248), 0.99),
        VnOcrBox("(106.841.942.771.781)", (315, 246, 418, 257), (315, 246, 418, 257), 0.99),
        VnOcrBox("(95.759.175.291.712)", (427, 246, 527, 257), (427, 246, 527, 257), 0.99),
        VnOcrBox("20", (86, 267, 104, 278), (86, 267, 104, 278), 0.99),
        VnOcrBox("27.499.210.077.021", (324, 276, 419, 286), (324, 276, 419, 286), 0.99),
        VnOcrBox("22.520.613.163.730", (433, 276, 528, 286), (433, 276, 528, 286), 0.99),
    ]
    page_res = VnOcrPageResult(
        engine_id="stub",
        page_1based=9,
        page_width_pt=595.0,
        page_height_pt=842.0,
        rotation=0,
        image_width=1488,
        image_height=2105,
        dpi=180.0,
        boxes=tuple(ey_boxes),
        model_fingerprint="stub_fp",
    )
    recs, eqs = parse_and_verify_scanned_income_statement_page(
        page_res,
        full_pil_img=None,
        ocr_engine=_StubCropOcrEngine(ey_boxes),
        content_sha256="a" * 64,
    )
    assert len(recs) == 10
    assert all(r.verification_status == "VERIFIED" for r in recs)
    assert all(eq.passed is True and eq.residual == "0" for eq in eqs)
    rev24 = next(r for r in recs if r.line_code == "10" and r.period_label == "FY2024")
    assert rev24.decimal_value == "134341152848802"


def test_real_cached_v1_five_companies_verified_exact_vnd() -> None:
    """When real official HOSE 2024 PDFs are cached locally, verify exact VND across all 5 V1 companies."""
    cache = VnPilotCache(root=DEFAULT_VN_CACHE_ROOT)
    expected_v1 = {
        "FPT": ("62848794351367", "37.71%", "9427422530444"),
        "HPG": ("138855112131387", "13.32%", "12020023621271"),
        "VNM": ("61782609528445", "41.42%", "9452892989948"),
        "MWG": ("134341152848802", "20.47%", "3733288228720"),
        "PNJ": ("37822837171385", "17.64%", "2112916282946"),
    }
    needed_sids = [
        "FPT_FY2024_ANNUAL",
        "HPG_FY2024_HOSE_AUDITED",
        "VNM_FY2024_HOSE_AUDITED",
        "MWG_FY2024_HOSE_AUDITED",
        "PNJ_FY2024_HOSE_AUDITED",
    ]
    if any(
        cache.get_version_by_source_id(sid) is None
        or cache.cached_pdf_path(cache.get_version_by_source_id(sid)) is None  # type: ignore[arg-type]
        for sid in needed_sids
    ):
        pytest.skip("Real cached V1 HOSE PDFs not present in local cache")

    prov = VietnamVasProvider(cache=cache, auto_fetch_top50=False)
    for tk, (exp_rev, exp_gm, exp_ni) in expected_v1.items():
        r_rev = prov.answer_question(f"Doanh thu thuần hợp nhất năm 2024 của {tk} là bao nhiêu?", knowledge_as_of="2025-12-31")
        r_gm = prov.answer_question(f"Biên lợi nhuận gộp năm 2024 của {tk} là bao nhiêu?", knowledge_as_of="2025-12-31")
        r_ni = prov.answer_question(f"Lợi nhuận sau thuế năm 2024 của {tk} là bao nhiêu?", knowledge_as_of="2025-12-31")
        assert r_rev["status"] == "VERIFIED" and r_rev["cells"][0]["value"] == exp_rev
        assert r_gm["status"] == "VERIFIED" and r_gm["cells"][0]["display_value"] == exp_gm
        assert r_ni["status"] == "VERIFIED" and r_ni["cells"][0]["value"] == exp_ni
        assert r_rev["sources"][0]["bbox"] is not None
        assert r_ni["cells"][0]["unit"] == "VND"


def test_bank_label_variants_and_incomplete_cache_retry():
    from src.ingestion.vn_sector_ocr_extractors import _classify_bank_b03_label, _fold
    from src.ingestion.vn_table_extractor import OCR_PROBE_REVISION, needs_ocr_refresh

    for label, expected in (
        ("Chi phí lãi và các khoản chi phí tương tự", "INT_EXP"),
        ("IX. Li nhun thun tr hot đng kinh doanh trưe chi phí d phòng ri ro tín dng", "B03_IX"),
        ("X. Chi phí d phng ri ro tín đng", "B03_X"),
    ):
        assert _classify_bank_b03_label(_fold(label))[0] == expected
    assert _classify_bank_b03_label(_fold("Lợi nhuận trước trích lập chi phí dự phòng rủi ro")) is None
    payload = {"cells": [{"statement_kind": "B03_TCTD", "checks": ["eq_incomplete_operands"]}]}
    assert needs_ocr_refresh(payload)
    assert not needs_ocr_refresh(dict(payload, discovery={"empty_probe": OCR_PROBE_REVISION}))
    assert not needs_ocr_refresh({"cells": [*payload["cells"], {"verification_status": "VERIFIED"}]})


def test_ocr_missing_vowels_in_titles_and_year_columns():
    from src.ingestion.vn_sector_ocr_extractors import _detect_two_year_columns
    from src.ingestion.vn_table_extractor import _detect_statement_kind_from_header as detect

    assert detect("Bng cân đi k toán hp nht") == "B01"
    assert detect("Báo cáo kt qu ht đng kinh dnh hp nht") == "B02"
    assert detect("Thuyết minh báo cáo tài chính Bng cân đi k toán") is None
    assert detect("B02/TCTD-HN Kết quả hoạt động kinh doanh") is None
    boxes = [
        VnOcrBox("Nām 2022", (400, 110, 440, 122), (400, 110, 440, 122), 0.99),
        VnOcrBox("Năm 2021", (490, 110, 530, 122), (490, 110, 530, 122), 0.99),
    ]
    cols = _detect_two_year_columns(boxes, w_pt=595, h_pt=842, header_text="")
    assert [c[3] for c in cols] == ["FY2022", "FY2021"]


def test_scanned_banking_b03_and_securities_b02_unit_verification() -> None:
    # 1. Scanned Banking B03/TCTD-HN (million VND, 5 exact banking equations)
    bank_boxes = [
        VnOcrBox("B03/TCTD-HN", (460, 40, 526, 52), (460, 40, 526, 52), 0.99),
        VnOcrBox("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG HỢP NHẤT", (78, 65, 295, 77), (78, 65, 295, 77), 0.98),
        VnOcrBox("2024", (410, 110, 440, 122), (410, 110, 440, 122), 0.99),
        VnOcrBox("2023", (495, 110, 526, 122), (495, 110, 526, 122), 0.99),
        VnOcrBox("triệu đồng", (390, 124, 440, 134), (390, 124, 440, 134), 0.98),
        VnOcrBox("Thu nhập lãi và các khoản thu nhập tương tự", (78, 160, 280, 170), (78, 160, 280, 170), 0.98),
        VnOcrBox("60.089.462", (385, 160, 439, 170), (385, 160, 439, 170), 0.99),
        VnOcrBox("56.707.759", (470, 160, 524, 170), (470, 160, 524, 170), 0.99),
        VnOcrBox("Chi phí lãi và các chi phí tương tự", (78, 176, 230, 186), (78, 176, 230, 186), 0.98),
        VnOcrBox("(24.581.499)", (380, 176, 439, 186), (380, 176, 439, 186), 0.99),
        VnOcrBox("(29.016.639)", (464, 176, 524, 186), (464, 176, 524, 186), 0.99),
        VnOcrBox("Thu nhập lãi thuần", (78, 194, 170, 204), (78, 194, 170, 204), 0.99),
        VnOcrBox("35.507.963", (385, 194, 439, 204), (385, 194, 439, 204), 0.99),
        VnOcrBox("27.691.120", (470, 194, 524, 204), (470, 194, 524, 204), 0.99),
        VnOcrBox("Lãi thuần từ hoạt động dịch vụ", (78, 220, 225, 230), (78, 220, 225, 230), 0.98),
        VnOcrBox("11.482.434", (385, 220, 439, 230), (385, 220, 439, 230), 0.99),
        VnOcrBox("12.369.972", (470, 220, 524, 230), (470, 220, 524, 230), 0.99),
        VnOcrBox("Tổng thu nhập hoạt động", (78, 250, 200, 260), (78, 250, 200, 260), 0.99),
        VnOcrBox("46.990.397", (385, 250, 439, 260), (385, 250, 439, 260), 0.99),
        VnOcrBox("40.061.092", (470, 250, 524, 260), (470, 250, 524, 260), 0.99),
        VnOcrBox("Chi phí hoạt động", (78, 276, 165, 286), (78, 276, 165, 286), 0.99),
        VnOcrBox("(15.369.735)", (380, 276, 439, 286), (380, 276, 439, 286), 0.99),
        VnOcrBox("(13.251.796)", (464, 276, 524, 286), (464, 276, 524, 286), 0.99),
        VnOcrBox("trước chi phí dự phòng rủi ro tín dụng", (78, 304, 260, 314), (78, 304, 260, 314), 0.98),
        VnOcrBox("31.620.662", (385, 304, 439, 314), (385, 304, 439, 314), 0.99),
        VnOcrBox("26.809.296", (470, 304, 524, 314), (470, 304, 524, 314), 0.99),
        VnOcrBox("Chi phí dự phòng rủi ro tín dụng", (78, 330, 233, 340), (78, 330, 233, 340), 0.98),
        VnOcrBox("(4.082.294)", (383, 330, 439, 340), (383, 330, 439, 340), 0.99),
        VnOcrBox("(3.921.068)", (469, 330, 524, 340), (469, 330, 524, 340), 0.99),
        VnOcrBox("Tổng lợi nhuận trước thuế", (78, 356, 205, 366), (78, 356, 205, 366), 0.99),
        VnOcrBox("27.538.368", (385, 356, 439, 366), (385, 356, 439, 366), 0.99),
        VnOcrBox("22.888.228", (470, 356, 524, 366), (470, 356, 524, 366), 0.99),
        VnOcrBox("Tổng chi phí thuế TNDN", (78, 382, 220, 392), (78, 382, 220, 392), 0.98),
        VnOcrBox("(5.778.264)", (383, 382, 439, 392), (383, 382, 439, 392), 0.99),
        VnOcrBox("(4.697.362)", (469, 382, 524, 392), (469, 382, 524, 392), 0.99),
        VnOcrBox("Lợi nhuận sau thuế", (78, 408, 171, 418), (78, 408, 171, 418), 0.99),
        VnOcrBox("21.760.104", (385, 408, 439, 418), (385, 408, 439, 418), 0.99),
        VnOcrBox("18.190.866", (470, 408, 524, 418), (470, 408, 524, 418), 0.99),
    ]
    bank_res = VnOcrPageResult(
        engine_id="stub", page_1based=13, page_width_pt=595.0, page_height_pt=842.0,
        rotation=0, image_width=1488, image_height=2105, dpi=180.0, boxes=tuple(bank_boxes), model_fingerprint="stub_fp",
    )
    b_recs, b_eqs = parse_and_verify_scanned_banking_b03_page(
        bank_res, full_pil_img=None, ocr_engine=_StubCropOcrEngine(bank_boxes), content_sha256="b" * 64,
    )
    assert len(b_recs) == 10 and all(r.verification_status == "VERIFIED" for r in b_recs)
    assert len(b_eqs) == 10 and all(eq.passed is True and eq.residual == "0" for eq in b_eqs)

    # 2. Scanned Securities B02-CTCK (2-page continuation with cross-page equation 70 = 20+40+50+60+62)
    sec_p1_boxes = [
        VnOcrBox("Mẫu số B02 - CTCK", (445, 95, 554, 108), (445, 95, 554, 108), 0.99),
        VnOcrBox("BÁO CÁO KẾT QUẢ HOẠT ĐỘNG HỢP NHẤT", (78, 110, 340, 122), (78, 110, 340, 122), 0.99),
        VnOcrBox("Đơn vị tính: VND", (445, 126, 554, 138), (445, 126, 554, 138), 0.99),
        VnOcrBox("31.12.2024", (404, 158, 460, 170), (404, 158, 460, 170), 0.99),
        VnOcrBox("31.12.2023", (499, 158, 553, 170), (499, 158, 553, 170), 0.99),
        VnOcrBox("01", (84, 210, 100, 220), (84, 210, 100, 220), 0.99),
        VnOcrBox("1.000.000.000", (380, 210, 458, 220), (380, 210, 458, 220), 0.99),
        VnOcrBox("800.000.000", (476, 210, 553, 220), (476, 210, 553, 220), 0.99),
        VnOcrBox("06", (84, 236, 100, 246), (84, 236, 100, 246), 0.99),
        VnOcrBox("500.000.000", (380, 236, 458, 246), (380, 236, 458, 246), 0.99),
        VnOcrBox("400.000.000", (476, 236, 553, 246), (476, 236, 553, 246), 0.99),
        VnOcrBox("20", (84, 264, 100, 274), (84, 264, 100, 274), 0.99),
        VnOcrBox("1.500.000.000", (380, 264, 458, 274), (380, 264, 458, 274), 0.99),
        VnOcrBox("1.200.000.000", (476, 264, 553, 274), (476, 264, 553, 274), 0.99),
        VnOcrBox("21", (84, 294, 100, 304), (84, 294, 100, 304), 0.99),
        VnOcrBox("(400.000.000)", (380, 294, 458, 304), (380, 294, 458, 304), 0.99),
        VnOcrBox("(300.000.000)", (476, 294, 553, 304), (476, 294, 553, 304), 0.99),
        VnOcrBox("27", (84, 320, 100, 330), (84, 320, 100, 330), 0.99),
        VnOcrBox("(200.000.000)", (380, 320, 458, 330), (380, 320, 458, 330), 0.99),
        VnOcrBox("(150.000.000)", (476, 320, 553, 330), (476, 320, 553, 330), 0.99),
        VnOcrBox("40", (84, 348, 100, 358), (84, 348, 100, 358), 0.99),
        VnOcrBox("(600.000.000)", (380, 348, 458, 358), (380, 348, 458, 358), 0.99),
        VnOcrBox("(450.000.000)", (476, 348, 553, 358), (476, 348, 553, 358), 0.99),
    ]
    sec_p2_boxes = [
        VnOcrBox("Mẫu số B02 - CTCK", (445, 95, 554, 108), (445, 95, 554, 108), 0.99),
        VnOcrBox("31.12.2024", (404, 158, 460, 170), (404, 158, 460, 170), 0.99),
        VnOcrBox("31.12.2023", (499, 158, 553, 170), (499, 158, 553, 170), 0.99),
        VnOcrBox("62", (84, 210, 100, 220), (84, 210, 100, 220), 0.99),
        VnOcrBox("(100.000.000)", (380, 210, 458, 220), (380, 210, 458, 220), 0.99),
        VnOcrBox("(100.000.000)", (476, 210, 553, 220), (476, 210, 553, 220), 0.99),
        VnOcrBox("70", (84, 240, 100, 250), (84, 240, 100, 250), 0.99),
        VnOcrBox("800.000.000", (380, 240, 458, 250), (380, 240, 458, 250), 0.99),
        VnOcrBox("650.000.000", (476, 240, 553, 250), (476, 240, 553, 250), 0.99),
        VnOcrBox("80", (84, 268, 100, 278), (84, 268, 100, 278), 0.99),
        VnOcrBox("10.000.000", (380, 268, 458, 278), (380, 268, 458, 278), 0.99),
        VnOcrBox("5.000.000", (476, 268, 553, 278), (476, 268, 553, 278), 0.99),
        VnOcrBox("90", (84, 296, 100, 306), (84, 296, 100, 306), 0.99),
        VnOcrBox("810.000.000", (380, 296, 458, 306), (380, 296, 458, 306), 0.99),
        VnOcrBox("655.000.000", (476, 296, 553, 306), (476, 296, 553, 306), 0.99),
        VnOcrBox("100", (84, 324, 106, 334), (84, 324, 106, 334), 0.99),
        VnOcrBox("(160.000.000)", (380, 324, 458, 334), (380, 324, 458, 334), 0.99),
        VnOcrBox("(130.000.000)", (476, 324, 553, 334), (476, 324, 553, 334), 0.99),
        VnOcrBox("200", (84, 352, 106, 362), (84, 352, 106, 362), 0.99),
        VnOcrBox("650.000.000", (380, 352, 458, 362), (380, 352, 458, 362), 0.99),
        VnOcrBox("525.000.000", (476, 352, 553, 362), (476, 352, 553, 362), 0.99),
    ]
    sp1 = VnOcrPageResult(
        engine_id="stub", page_1based=13, page_width_pt=595.0, page_height_pt=842.0,
        rotation=0, image_width=1488, image_height=2105, dpi=180.0, boxes=tuple(sec_p1_boxes), model_fingerprint="stub_fp",
    )
    sp2 = VnOcrPageResult(
        engine_id="stub", page_1based=14, page_width_pt=595.0, page_height_pt=842.0,
        rotation=0, image_width=1488, image_height=2105, dpi=180.0, boxes=tuple(sec_p2_boxes), model_fingerprint="stub_fp",
    )
    s_recs, s_eqs = parse_and_verify_scanned_securities_b02_pages(
        [(sp1, None), (sp2, None)],
        ocr_engine=_StubCropOcrEngine({13: sec_p1_boxes, 14: sec_p2_boxes}),
        content_sha256="c" * 64,
    )
    assert len(s_recs) == 12 and all(r.verification_status == "VERIFIED" for r in s_recs)
    assert len(s_eqs) == 10 and all(eq.passed is True and eq.residual == "0" for eq in s_eqs)
    ni24 = next(r for r in s_recs if r.line_code == "200" and r.period_label == "FY2024")
    assert ni24.decimal_value == "650000000" and ni24.page_1based == 14
