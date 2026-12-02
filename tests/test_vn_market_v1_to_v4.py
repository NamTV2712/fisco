"""Comprehensive End-to-End Tests for FiSco Vietnam (V1–V4):
- V1: Atomic SHA-256 PDF store, user_upload, Vietnamese number/unit normalization, 6 VAS equations,
      blurred-digit & offsetting-error OCR guards, 50-cell OCR engine benchmark, FPT Chat -> PDF -> Excel,
      market-first routing in LiveSecService, and HTTP API roundtrip.
- V2: Point-in-time cutoff (`2024-08-01` vs `2024-08-15` on SSI), side-by-side version diff with
      two SourceLocators, Decimal subtraction, and verified-only explanation guard.
- V3: Banking (TT49/TT27 VCB & TCB), Securities (TT210/TT334 SSI & VCI), TT99/2025 transition (CII),
      parent vs consolidated separation, and B09-DN note disclosures.
- V4: Frozen 60-question x 12-issuer VN-FinBench qualification (0 false VERIFIED, 100% reopenable, >= 80%).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path

import openpyxl
import pytest
from pypdf import PdfWriter

from scripts.run_local_research import LocalResearchServer
from scripts.run_vn_qualification import DEFAULT_VN_SUITE_PATH, run_vn_qualification
from src.ingestion.vn_pdf_parser import (
    VnOcrCellHypothesis,
    classify_pdf_pages,
    detect_vn_table_unit,
    evaluate_ocr_engines_on_cells,
    extract_vn_hr_fact_from_text,
    infer_table_number_convention,
    parse_vietnamese_number,
    strip_vietnamese_diacritics,
    verify_ocr_cell_with_bounded_reocr,
    verify_vas_six_equations,
)
from src.ingestion.vn_pdf_store import DEFAULT_VN_MANIFEST_PATH, VnPilotCache, load_vn_pilot_manifest
from src.runtime.live_sec import LiveSecService
from src.runtime.market_provider import MarketProvider, SourceLocator, vietnam_accounting_regime_for_fiscal_year
from tests.fixtures.vn_pilot_corpus import (
    ACCEPTANCE_VN_ISSUERS,
    DEV_VN_ISSUERS,
    build_pinned_vn_pilot_provider,
    build_vn_50_cell_ocr_benchmark,
)


def _blank_pdf_bytes(pages: int = 2) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_v1_manifest_store_atomic_sha256_and_user_upload(tmp_path: Path) -> None:
    events, versions = load_vn_pilot_manifest(DEFAULT_VN_MANIFEST_PATH)
    assert len(events) == 4
    assert {v.source_id for v in versions} == {
        "FPT_FY2024_ANNUAL",
        "VCB_FY2024_ANNUAL",
        "SSI_2024Q2_CONSOLIDATED",
        "SSI_2024H1_REVIEWED",
    }
    # SSI H1 reviewed must automatically link to prior Q2 consolidated version
    ssi_h1 = next(v for v in versions if v.source_id == "SSI_2024H1_REVIEWED")
    assert ssi_h1.previous_version_id == "VN_DOC:SSI_2024Q2_CONSOLIDATED"
    assert ssi_h1.relation_type == "reviewed_supersedes_quarter"

    cache = VnPilotCache(root=tmp_path, manifest_path=DEFAULT_VN_MANIFEST_PATH)
    pdf_bytes = _blank_pdf_bytes(3)
    # Wrong expected hash must be rejected without activating file
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        cache.store_verified_pdf_bytes(pdf_bytes, expected_sha256="0" * 64)

    # Register user_upload PDF and verify page classification (0 native chars -> scanned_image)
    ev, ver, saved_path = cache.register_user_upload(
        pdf_bytes,
        filename="SME_BCTC_2024.pdf",
        issuer="SME01",
        period_end="2024-12-31",
        scope="consolidated",
        venue=None,
    )
    assert ev.source_type == "user_upload"
    assert ev.venue_at_period_end is None
    assert ver.pdf_pages == 3
    assert saved_path.is_file()
    probes = classify_pdf_pages(saved_path)
    assert len(probes) == 3
    assert all(p.classification == "scanned_image" and p.native_chars == 0 for p in probes)


def test_v1_vietnamese_numbers_units_six_vas_equations_and_blurred_ocr_guard(tmp_path: Path) -> None:
    # Reversible Vietnamese number & unit normalization
    assert infer_table_number_convention(["62.849.000", "(1.234,50)", "54.687"]) == "vi_dot_thousands"
    p_neg = parse_vietnamese_number("(1.234,50)", convention="vi_dot_thousands")
    assert p_neg.status == "parsed" and p_neg.value == Decimal("-1234.50")
    assert parse_vietnamese_number("54.687", convention="vi_dot_thousands").value == Decimal("54687")
    assert parse_vietnamese_number("-", convention="vi_dot_thousands").status == "dash_empty"
    assert parse_vietnamese_number("0", convention="vi_dot_thousands").status == "zero"
    assert parse_vietnamese_number("1.234", convention="auto").status == "ambiguous"
    assert detect_vn_table_unit("Đơn vị tính: triệu đồng") == ("VND", Decimal("1000000"), "triệu đồng")
    assert detect_vn_table_unit("Đơn vị: tỷ đồng") == ("VND", Decimal("1000000000"), "tỷ đồng")
    assert strip_vietnamese_diacritics("Đỗ Doanh Thu Thuần").lower() == "do doanh thu thuan"

    # HR text extractor (FPT page 123 & VCB page 58 patterns)
    fpt_hr = extract_vn_hr_fact_from_text("Tại ngày 31/12/2024, tổng số nhân sự toàn Tập đoàn đạt 54.687 nhân sự.", metric_kind="headcount")
    assert fpt_hr is not None and fpt_hr["value"] == Decimal("54687")
    vcb_hr = extract_vn_hr_fact_from_text("Mức thu nhập bình quân của cán bộ Vietcombank năm 2024 tương đương 38 triệu đồng/tháng.", metric_kind="avg_monthly_income")
    assert vcb_hr is not None and vcb_hr["value"] == Decimal("38000000")

    # All 6 gold TT200/TT99 equations balanced (Notice B02 Code 20 != B03 Code 20!)
    balanced = {
        ("B01", "100"): Decimal("42000"),
        ("B01", "200"): Decimal("30013"),
        ("B01", "270"): Decimal("72013"),
        ("B01", "300"): Decimal("36200"),
        ("B01", "400"): Decimal("35813"),
        ("B02", "01"): Decimal("63000"),
        ("B02", "02"): Decimal("151"),
        ("B02", "10"): Decimal("62849"),
        ("B02", "11"): Decimal("39160"),
        ("B02", "20"): Decimal("23689"),
        ("B03", "20"): Decimal("14200"),
        ("B03", "30"): Decimal("-8900"),
        ("B03", "40"): Decimal("-3100"),
        ("B03", "50"): Decimal("2200"),
        ("B03", "60"): Decimal("8300"),
        ("B03", "61"): Decimal("50"),
        ("B03", "70"): Decimal("10550"),
    }
    checks = verify_vas_six_equations(balanced, display_unit_multiplier=Decimal("1"))
    assert len(checks) == 6 and all(c.passed is True for c in checks)

    # Corrupt 1 digit -> equation mismatch caught!
    corrupted = dict(balanced)
    corrupted[("B02", "20")] = Decimal("28689")  # 3 misread as 8!
    checks_bad = verify_vas_six_equations(corrupted, display_unit_multiplier=Decimal("1"))
    gp_eq = next(c for c in checks_bad if c.equation_id == "B02_GROSS_PROFIT")
    assert gp_eq.passed is False and gp_eq.reason == "vas_accounting_equation_mismatch"

    # Offsetting two-digit OCR error still balances equation, BUT blurred cell guard blocks VERIFIED & triggers re-OCR!
    blurred_hyp = VnOcrCellHypothesis(
        engine_id="paddle_ocr_local",
        raw_text="23.689",
        parsed_value=Decimal("23689"),
        unit_label="triệu đồng",
        period_label="FY2024",
        page_1based=146,
        bbox=(410.0, 220.0, 520.0, 236.0),
        confidence=0.74,
        blurred_or_occluded=True,
    )

    class _DisagreeReOcr:
        engine_id = "mistral_ocr_cloud"
        is_local = False

        def read_region(self, pdf_path: Path, **kwargs):
            return VnOcrCellHypothesis(
                engine_id="mistral_ocr_cloud",
                raw_text="23.688",
                parsed_value=Decimal("23688"),
                unit_label="triệu đồng",
                period_label="FY2024",
                page_1based=146,
                bbox=(410.0, 220.0, 520.0, 236.0),
                confidence=0.95,
            )

    decision = verify_ocr_cell_with_bounded_reocr(
        blurred_hyp,
        equation_checks=checks,
        statement_kind="B02",
        line_code="20",
        reocr_engine=_DisagreeReOcr(),
        pdf_path=tmp_path / "dummy.pdf",
    )
    assert decision.status == "NEEDS_REVIEW"
    assert decision.re_ocr_attempted is True
    assert "blurred_or_low_confidence_cell" in decision.reasons
    assert "ocr_hypotheses_disagree" in decision.reasons

    # 50-cell OCR engine benchmark ranks strictly by exact cell accuracy first
    gold_50, preds_by_engine = build_vn_50_cell_ocr_benchmark()
    ranked = evaluate_ocr_engines_on_cells(gold_50, preds_by_engine)
    assert [r["engine_id"] for r in ranked] == ["mistral_ocr_cloud", "azure_doc_intel", "paddle_ocr_local"]
    assert ranked[0]["exact_cells"] == 49 and ranked[0]["total_cells"] == 50


def test_v1_v2_v3_fpt_vcb_ssi_cii_provider_market_routing_excel_and_http_api(tmp_path: Path) -> None:
    provider = build_pinned_vn_pilot_provider(tmp_path / "vn")
    assert isinstance(provider, MarketProvider)

    # 1. Market-first routing inside LiveSecService BEFORE SEC logic!
    svc = LiveSecService(root=tmp_path / "sec", client=None, vn_provider=provider)
    fpt_rev = svc.answer_live_question(
        "Doanh thu thuần hợp nhất năm 2024 của FPT là bao nhiêu?",
        knowledge_as_of="2025-05-01",
        market="VN",
    )
    assert fpt_rev["status"] == "VERIFIED"
    assert fpt_rev["cells"][0]["value"] == "62848794351367"
    assert fpt_rev["sources"][0]["page"] == 151
    assert fpt_rev["sources"][0]["bbox"] is not None
    assert fpt_rev.get("chart_spec") is not None

    # FPT HR page 123 (54.687 nhân sự)
    fpt_hr = svc.answer_live_question(
        "Cuối năm 2024, toàn Tập đoàn FPT có bao nhiêu nhân sự?",
        knowledge_as_of="2025-05-01",
        market="VN_HOSE",
    )
    assert fpt_hr["status"] == "VERIFIED"
    assert fpt_hr["cells"][0]["value"] == "54687"
    assert fpt_hr["sources"][0]["page"] == 123

    # Open cited evidence directly with page & bbox
    ev_open = provider.open_cited_evidence(
        "FPT",
        "VN_DOC:FPT_FY2024_ANNUAL",
        locator=SourceLocator(locator_type="pdf_page", filing_id="VN_DOC:FPT_FY2024_ANNUAL", page=123),
    )
    assert ev_open["official_page_url"].endswith("#page=123")

    # Export Excel workbook with real formulas for FPT & HPG!
    xlsx_bytes = provider.export_xlsx(["FPT", "HPG"], knowledge_as_of="2025-05-01")
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    assert "Peer Grid" in wb.sheetnames
    sheet_text = " ".join(str(cell.value or "") for ws in wb.worksheets for row in ws.iter_rows() for cell in row)
    assert "FPT" in sheet_text and "HPG" in sheet_text and "=" in sheet_text

    # 2. V2: SSI version diff (cutoff 2024-08-01 -> Q2 only; 2024-08-15 -> H1 reviewed + Decimal diff + 2 locators!)
    ssi_diff = provider.compare_versions(
        "SSI",
        period="6M FY2024",
        cutoff_early="2024-08-01",
        cutoff_late="2024-08-15",
        metrics=["revenue", "pretax_income"],
    )
    assert ssi_diff["early_filings_visible"] == ["VN_DOC:SSI_2024Q2_CONSOLIDATED"]
    assert "VN_DOC:SSI_2024H1_REVIEWED" in ssi_diff["late_filings_visible"]
    pbt_diff = next(d for d in ssi_diff["diffs"] if d["metric_id"] == "pretax_income")
    assert pbt_diff["delta_value"] == "3400000000"  # +3.4 tỷ đồng exact Decimal diff
    assert pbt_diff["early_locator"]["page"] == 8 and pbt_diff["late_locator"]["page"] == 10
    assert pbt_diff["explanation_status"] == "verified_disclosure"

    # VCI has NO explanatory filing -> MUST NOT fabricate explanation!
    vci_diff = provider.compare_versions(
        "VCI",
        period="6M FY2024",
        cutoff_early="2024-08-01",
        cutoff_late="2024-08-20",
        metrics=["revenue"],
    )
    assert vci_diff["diffs"][0]["explanation_status"] == "arithmetic_diff_only_no_explanatory_filing"
    assert vci_diff["diffs"][0]["verified_explanation"] is None

    # 3. V3: Banking LLR/NIM show definition + both operands; CII 2026 uses VAS-TT99; VCB HR refuses role salary
    vcb_llr = provider.answer_question("Tỷ lệ bao phủ nợ xấu (LLR) năm 2024 của Vietcombank là bao nhiêu?", knowledge_as_of="2025-05-01")
    assert vcb_llr["status"] == "VERIFIED"
    assert len(vcb_llr["cells"][0]["operands"]) == 2
    assert "Dự phòng rủi ro" in vcb_llr["cells"][0]["definition"]

    cii_tt99 = provider.answer_question("Doanh thu thuần hợp nhất 6 tháng đầu năm 2026 của CII là bao nhiêu?", knowledge_as_of="2026-09-01")
    assert cii_tt99["status"] == "VERIFIED"
    assert cii_tt99["cells"][0]["accounting_basis"] == "VAS-TT99"
    assert vietnam_accounting_regime_for_fiscal_year(2026, fiscal_start="2026-01-01") == "VAS-TT99"

    # 4. HTTP API roundtrip (LocalResearchServer with vn_provider)
    import threading

    class _DummyGraph:
        retriever = None

    with LocalResearchServer(0, _DummyGraph(), vn_provider=provider) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = server.url.removeprefix("http://")
        conn = HTTPConnection(host, timeout=10)
        try:
            # GET /api/vn/sources
            conn.request("GET", "/api/vn/sources", headers={"Host": host, "Origin": server.url})
            r1 = conn.getresponse()
            body1 = json.loads(r1.read().decode("utf-8"))
            assert r1.status == 200 and body1["enabled"] is True and len(body1["sources"]) >= 4

            # POST /api/vn/upload + GET /api/vn/pdf/<id>.pdf
            up_pdf = _blank_pdf_bytes(1)
            conn.request(
                "POST",
                "/api/vn/upload",
                body=json.dumps({
                    "filename": "test_vn.pdf",
                    "pdf_base64": base64.b64encode(up_pdf).decode("ascii"),
                    "issuer": "TESTVN",
                    "period_end": "2024-12-31",
                }),
                headers={"Host": host, "Origin": server.url, "Content-Type": "application/json"},
            )
            r2 = conn.getresponse()
            body2 = json.loads(r2.read().decode("utf-8"))
            assert r2.status == 201 and body2["event"]["source_type"] == "user_upload"

            conn.request("GET", body2["local_pdf_url"], headers={"Host": host, "Origin": server.url})
            r3 = conn.getresponse()
            pdf_back = r3.read()
            assert r3.status == 200 and pdf_back == up_pdf

            # POST /api/research with source_mode="vn_filings"
            conn.request(
                "POST",
                "/api/research",
                body=json.dumps({
                    "question": "Cuối năm 2024, toàn Tập đoàn FPT có bao nhiêu nhân sự?",
                    "source_mode": "vn_filings",
                    "knowledge_as_of": "2025-05-01",
                }),
                headers={"Host": host, "Origin": server.url, "Content-Type": "application/json"},
            )
            r4 = conn.getresponse()
            lines = [json.loads(line) for line in r4.read().decode("utf-8").splitlines() if line.strip()]
            assert r4.status == 200 and lines[-1]["result"]["status"] == "VERIFIED"
            assert lines[-1]["result"]["cells"][0]["value"] == "54687"
        finally:
            conn.close()
            server.shutdown()
            thread.join(timeout=5)


def test_v4_frozen_60_question_vn_finbench_independent_qualification() -> None:
    assert DEFAULT_VN_SUITE_PATH.is_file()
    suite = json.loads(DEFAULT_VN_SUITE_PATH.read_text(encoding="utf-8"))
    saved_sha = suite["suite_sha256"]
    computed = "sha256:" + hashlib.sha256(
        json.dumps({k: v for k, v in suite.items() if k != "suite_sha256"}, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    assert saved_sha == computed
    assert suite["total_questions"] == 60
    assert set(DEV_VN_ISSUERS).isdisjoint(set(ACCEPTANCE_VN_ISSUERS))
    assert len(DEV_VN_ISSUERS) == 7 and len(ACCEPTANCE_VN_ISSUERS) == 5

    report = run_vn_qualification(DEFAULT_VN_SUITE_PATH)
    assert report["pilot_gate_passed"] is True
    assert report["acceptance"]["false_verified"] == 0
    assert report["acceptance"]["reopenable_rate"] == 1.0
    assert report["acceptance"]["answerable_accuracy"] >= 0.80
    assert report["overall"]["false_verified"] == 0
