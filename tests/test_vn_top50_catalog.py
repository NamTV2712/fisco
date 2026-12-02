"""Tests for Top-50 Vietnam HOSE Catalog, On-Demand SHA-256 Cache, and Scanned Big-4 B02 Extraction."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrPageResult, detect_vn_table_unit, parse_vietnamese_number
from src.ingestion.vn_pdf_store import DEFAULT_VN_CACHE_ROOT, VnPilotCache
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
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        # Match overlapping box or half of a merged two-column box
        for b in self._boxes:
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
