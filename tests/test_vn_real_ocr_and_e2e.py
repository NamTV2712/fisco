"""Automated tests for Vietnam PDF real extraction, OCR guardrails, concurrency lock, /api/vn/crop, and offline prepare contract."""

from __future__ import annotations

import io
import json
import threading
import time
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from pypdf import PdfReader, PdfWriter

from scripts.run_local_research import LocalResearchServer
from src.ingestion.vn_pdf_parser import (
    VnOcrBox,
    VnOcrCellHypothesis,
    VnOcrPageResult,
    image_bbox_to_pdf_bbox,
    pdf_bbox_to_image_bbox,
    verify_vas_six_equations,
)
from src.ingestion.vn_pdf_store import (
    DEFAULT_VN_CACHE_ROOT,
    VN_OCR_MODEL_FINGERPRINT,
    VnPilotCache,
    prepare_vn_pilot_assets,
    verify_vn_ocr_models,
)
from src.ingestion.vn_table_extractor import (
    extract_and_verify_pdf_tables,
    parse_and_verify_scanned_balance_sheet_page,
)
from src.runtime.vietnam_provider import VietnamVasProvider


def test_offline_missing_assets_raise_clear_error(tmp_path: Path) -> None:
    empty_cache = VnPilotCache(tmp_path / "empty_vn")
    with pytest.raises(FileNotFoundError, match="--prepare"):
        prepare_vn_pilot_assets(empty_cache, download=False)
    with pytest.raises(FileNotFoundError, match="--prepare"):
        verify_vn_ocr_models(tmp_path / "no_models", fallback_paddlex_dir=tmp_path / "no_models")


def test_bbox_coordinate_roundtrip_and_exact_vnd_equations() -> None:
    pdf_box = (337.88, 151.96, 418.26, 161.16)
    px_box = pdf_bbox_to_image_bbox(pdf_box, image_width=1458, image_height=2088, page_width_pt=583.0, page_height_pt=835.0)
    back = image_bbox_to_pdf_bbox(
        tuple(float(v) for v in px_box),
        image_width=1458,
        image_height=2088,
        page_width_pt=583.0,
        page_height_pt=835.0,
    )
    for a, b in zip(pdf_box, back):
        assert abs(a - b) <= 1.0

    # Exact VND check rejects even a 1 VND error on SSI 440 = 300 + 400
    eq_ok = verify_vas_six_equations(
        {
            ("B01", "300"): Decimal("46267811302392"),
            ("B01", "400"): Decimal("24839741896321"),
            ("B01", "440"): Decimal("71107553198713"),
        },
        display_unit_multiplier=Decimal("1"),
        exact_vnd=True,
    )
    assert next(e for e in eq_ok if e.equation_id == "B01_TOTAL_RESOURCES").passed is True

    eq_bad = verify_vas_six_equations(
        {
            ("B01", "300"): Decimal("46267811302393"),  # +1 VND
            ("B01", "400"): Decimal("24839741896321"),
            ("B01", "440"): Decimal("71107553198713"),
        },
        display_unit_multiplier=Decimal("1"),
        exact_vnd=True,
    )
    assert next(e for e in eq_bad if e.equation_id == "B01_TOTAL_RESOURCES").passed is False


def test_merged_multicolumn_split_and_offsetting_error_rejection() -> None:
    """Merged row-440 box splits & re-OCRs cleanly; two offsetting OCR errors are rejected despite balanced equation."""
    from PIL import Image

    dummy_img = Image.new("RGB", (1458, 2088), (255, 255, 255))

    class _MockCropEngine:
        engine_id = "mock_ocr"
        is_local = True
        model_fingerprint = VN_OCR_MODEL_FINGERPRINT

        def __init__(self, responses: dict[tuple[int, int], tuple[str, float, bool]]):
            self._responses = responses
            self.calls = 0

        def read_region_from_image(self, full_pil_img, *, page_1based, page_width_pt, page_height_pt, bbox, unit_label="VND", period_label=""):
            self.calls += 1
            col_key = 0 if bbox[0] < 420 else 1
            row_key = 300 if bbox[1] < 300 else (400 if bbox[1] < 550 else 440)
            raw, conf, occ = self._responses[(row_key, col_key)]
            from src.ingestion.vn_pdf_parser import parse_vietnamese_number

            parsed = parse_vietnamese_number(raw, convention="vi_dot_thousands")
            return VnOcrCellHypothesis(
                engine_id=self.engine_id,
                raw_text=raw,
                parsed_value=None if occ else parsed.value,
                unit_label=unit_label,
                period_label=period_label,
                page_1based=page_1based,
                bbox=bbox,
                confidence=conf,
                blurred_or_occluded=occ,
            )

    clean_map = {
        (300, 0): ("46.267.811.302.392", 0.99, False),
        (300, 1): ("46.000.434.991.835", 0.99, False),
        (400, 0): ("24.839.741.896.321", 0.99, False),
        (400, 1): ("23.240.892.110.813", 0.99, False),
        (440, 0): ("71.107.553.198.713", 0.99, False),
        (440, 1): ("69.241.327.102.648", 0.99, False),
    }
    # Row 440 is a SINGLE merged box containing BOTH columns!
    page_res = VnOcrPageResult(
        engine_id="mock_ocr",
        page_1based=5,
        page_width_pt=583.0,
        page_height_pt=835.0,
        rotation=0,
        image_width=1458,
        image_height=2088,
        dpi=180.0,
        model_fingerprint=VN_OCR_MODEL_FINGERPRINT,
        boxes=(
            VnOcrBox("B01-CTCK/HN", (400, 30, 500, 45), (400, 30, 500, 45), 1.0),
            VnOcrBox("tại ngày 30 tháng 06 năm 2024", (80, 60, 220, 75), (80, 60, 220, 75), 1.0),
            VnOcrBox("Số cuối kỳ VND", (340, 100, 415, 130), (340, 100, 415, 130), 1.0),
            VnOcrBox("Số đầu năm VND", (430, 100, 505, 130), (430, 100, 505, 130), 1.0),
            VnOcrBox("300", (75, 150, 95, 162), (75, 150, 95, 162), 1.0),
            VnOcrBox("46.267.811.302.392", (337, 151, 418, 162), (337, 151, 418, 162), 0.99),
            VnOcrBox("46.000.434.991.835", (425, 151, 507, 162), (425, 151, 507, 162), 0.99),
            VnOcrBox("400", (75, 450, 95, 462), (75, 450, 95, 462), 1.0),
            VnOcrBox("24.839.741.896.321", (337, 451, 418, 462), (337, 451, 418, 462), 0.99),
            VnOcrBox("23.240.892.110.813", (425, 451, 507, 462), (425, 451, 507, 462), 0.99),
            VnOcrBox("440", (75, 640, 95, 652), (75, 640, 95, 652), 1.0),
            VnOcrBox("71.107.553.198.713 69.241.327.102.648", (334, 644, 508, 658), (334, 644, 508, 658), 0.99),
        ),
    )

    eng_ok = _MockCropEngine(clean_map)
    recs, eqs = parse_and_verify_scanned_balance_sheet_page(
        page_res,
        full_pil_img=dummy_img,
        ocr_engine=eng_ok,
        content_sha256="a" * 64,
    )
    assert len(recs) == 6
    assert all(r.verification_status == "VERIFIED" for r in recs)
    r440_cl = next(r for r in recs if r.line_code == "440" and r.period_end == "2024-06-30")
    assert r440_cl.decimal_value == "71107553198713"
    assert "merged_multicolumn_split_reocr" in r440_cl.checks

    # Now inject TWO OFFSETTING OCR errors (+1000 on 300, -1000 on 400): equation still sums to 440,
    # YET full-vs-crop disagreement MUST block VERIFIED!
    offset_map = dict(clean_map)
    offset_map[(300, 0)] = ("46.267.811.303.392", 0.99, False)  # disagrees with full-page!
    offset_map[(400, 0)] = ("24.839.741.895.321", 0.99, False)
    recs_bad, _ = parse_and_verify_scanned_balance_sheet_page(
        page_res,
        full_pil_img=dummy_img,
        ocr_engine=_MockCropEngine(offset_map),
        content_sha256="b" * 64,
    )
    assert next(r for r in recs_bad if r.line_code == "300" and r.period_end == "2024-06-30").verification_status == "ABSTAIN"
    assert next(r for r in recs_bad if r.line_code == "400" and r.period_end == "2024-06-30").verification_status == "ABSTAIN"


def test_concurrent_extraction_lock_shares_single_pass(tmp_path: Path) -> None:
    """Two concurrent requests for the same PDF execute extraction strictly once via per-key lock."""
    fpt_cache = VnPilotCache(DEFAULT_VN_CACHE_ROOT)
    fpt_ver = fpt_cache.get_version_by_source_id("FPT_FY2024_ANNUAL")
    fpt_pdf = fpt_cache.cached_pdf_path(fpt_ver) if fpt_ver else None
    if fpt_pdf is None or not fpt_pdf.is_file():
        pytest.skip("Real FPT PDF not prepared in .local/vn-pilot/raw")

    # Build a 1-page digital PDF containing FPT B02 (page 151) for fast concurrent extraction test
    reader = PdfReader(str(fpt_pdf))
    writer = PdfWriter()
    writer.add_blank_page(width=1920, height=1080)  # Insert blank page before table!
    writer.add_page(reader.pages[150])
    out_pdf = tmp_path / "shifted_fpt_b02.pdf"
    with out_pdf.open("wb") as fh:
        writer.write(fh)

    cache = VnPilotCache(tmp_path / "cache")
    results: list[Any] = []
    errors: list[Exception] = []

    def _worker() -> None:
        try:
            doc = extract_and_verify_pdf_tables(out_pdf, cache=cache, ocr_engine=None)
            results.append(doc)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_worker)
    t2 = threading.Thread(target=_worker)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert not errors
    assert len(results) == 2
    assert sum(1 for d in results if not d.from_cache) == 1
    assert sum(1 for d in results if d.from_cache) == 1
    assert all(any(c.line_code == "10" and c.decimal_value == "62848794351367" and c.page_1based == 2 for c in d.cells) for d in results)


def test_selected_source_id_crop_png_and_excel_formula_over_http(tmp_path: Path) -> None:
    """End-to-end HTTP test for upload -> selected_source_id Chat -> /api/vn/crop PNG -> Excel formula."""
    fpt_cache = VnPilotCache(DEFAULT_VN_CACHE_ROOT)
    fpt_ver = fpt_cache.get_version_by_source_id("FPT_FY2024_ANNUAL")
    fpt_pdf = fpt_cache.cached_pdf_path(fpt_ver) if fpt_ver else None
    if fpt_pdf is None or not fpt_pdf.is_file():
        pytest.skip("Real FPT PDF not prepared in .local/vn-pilot/raw")

    reader = PdfReader(str(fpt_pdf))
    writer = PdfWriter()
    writer.add_blank_page(width=1920, height=1080)
    writer.add_page(reader.pages[150])
    buf = io.BytesIO()
    writer.write(buf)
    pdf_bytes = buf.getvalue()

    cache = VnPilotCache(tmp_path / "http_vn")
    _, up_ver, _ = cache.register_user_upload(
        pdf_bytes,
        filename="renamed_upload.pdf",
        issuer="CUSTOMCO",
        period_end="2024-12-31",
        published_on_vn=None,
    )
    provider = VietnamVasProvider(cache=cache, ocr_engine=None)

    class _DummyGraph:
        retriever = None

    with LocalResearchServer(0, _DummyGraph(), vn_provider=provider) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = server.url.removeprefix("http://")
        conn = HTTPConnection(host, timeout=15)
        try:
            # A pin cannot supply another named issuer's value.
            conn.request(
                "POST",
                "/api/research",
                body=json.dumps({
                    "question": "Biên lợi nhuận gộp hợp nhất năm 2024 của FPT là bao nhiêu?",
                    "source_mode": "vn_filings",
                    "selected_source_id": up_ver.source_id,
                }),
                headers={"Host": host, "Origin": server.url, "Content-Type": "application/json"},
            )
            r1 = conn.getresponse()
            lines = [json.loads(ln) for ln in r1.read().decode("utf-8").splitlines() if ln.strip()]
            res = lines[-1]["result"]
            assert r1.status == 200 and res["status"] == "ABSTAIN" and not res["sources"]
            conn.request("POST", "/api/research", body=json.dumps({
                "question":"Biên lợi nhuận gộp hợp nhất năm 2024 trong tài liệu này là bao nhiêu?",
                "source_mode":"vn_filings", "selected_source_id":up_ver.source_id,
            }), headers={"Host":host, "Origin":server.url, "Content-Type":"application/json"})
            r1 = conn.getresponse()
            res = json.loads(r1.read().splitlines()[-1])["result"]
            assert r1.status == 200 and res["status"] == "VERIFIED"
            assert res["cells"][0]["display_value"] == "37.71%"
            assert res["sources"][0]["page"] == 2
            crop_url = res["sources"][0]["crop_image_url"]
            assert crop_url and crop_url.startswith("/api/vn/crop?")

            # 2. Fetch cropped cell PNG from /api/vn/crop
            conn.request("GET", crop_url, headers={"Host": host, "Origin": server.url})
            r2 = conn.getresponse()
            png_bytes = r2.read()
            assert r2.status == 200 and png_bytes.startswith(b"\x89PNG") and len(png_bytes) > 500

            # 3. Export Excel honoring selected_source_id -> verify live formula (line 10 - line 11) / line 10!
            conn.request(
                "POST",
                "/api/vn/export-xlsx",
                body=json.dumps({
                    "issuers": ["CUSTOMCO"],
                    "kpis": ["revenue", "gross_margin"],
                    "selected_source_id": up_ver.source_id,
                }),
                headers={"Host": host, "Origin": server.url, "Content-Type": "application/json"},
            )
            r3 = conn.getresponse()
            xlsx_bytes = r3.read()
            assert r3.status == 200
            wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
            formulas = [
                str(cell.value)
                for ws in wb.worksheets
                for row in ws.iter_rows()
                for cell in row
                if isinstance(cell.value, str) and cell.value.startswith("=")
            ]
            assert any("-" in f and "/" in f and "Operands!" in f for f in formulas)
        finally:
            conn.close()
            server.shutdown()
            thread.join(timeout=5)


def test_tier2_banking_b03_tctd_segment_notes_tier3_fts5_and_tier4_nlu_fallback(tmp_path: Path) -> None:
    """Verify Tier-2 banking/segment tables, Tier-3 FTS5+ALCE narrative QA, multi-issuer compare, advisory guard, and Tier-4 NLU fallback."""
    from src.runtime.neuro_symbolic import propose_vn_intent_fallback

    # 1. Unit test Tier-4 VN Neuro-Symbolic NLU compiler validation (offline deterministic mock LLM)
    def _mock_llm(_sys: str, user_msg: str) -> str:
        if "bán hàng thu về" in user_msg:
            return json.dumps({"intent_type": "direct_metric", "issuers": ["FPT"], "metric_id": "revenue", "period": "FY2024", "scope": "consolidated"})
        if "mua cổ phiếu" in user_msg:
            return json.dumps({"intent_type": "unsupported"})
        return json.dumps({"intent_type": "direct_metric", "issuers": ["FPT"], "metric_id": "invalid_hallucinated_metric"})

    ok_plan = propose_vn_intent_fallback("Năm 2024 FPT bán hàng thu về bao nhiêu?", llm_fn=_mock_llm, known_tickers=["FPT", "VCB"])
    assert ok_plan["status"] == "compiled" and ok_plan["metric_id"] == "revenue" and ok_plan["period"] == "FY2024"
    bad_metric = propose_vn_intent_fallback("test invalid metric", llm_fn=_mock_llm, known_tickers=["FPT"])
    assert bad_metric["metric_id"] is None

    # 2. Real-PDF tests on FPT + VCB when official PDFs are cached locally
    cache = VnPilotCache(DEFAULT_VN_CACHE_ROOT)
    fpt_ver = cache.get_version_by_source_id("FPT_FY2024_ANNUAL")
    vcb_ver = cache.get_version_by_source_id("VCB_FY2024_ANNUAL")
    if not (fpt_ver and cache.cached_pdf_path(fpt_ver) and vcb_ver and cache.cached_pdf_path(vcb_ver)):
        pytest.skip("Real FPT/VCB PDFs not prepared in .local/vn-pilot/raw")

    prov = VietnamVasProvider(cache=cache, ocr_engine=None, intent_fallback_llm=_mock_llm)

    # Tier-2 Banking B03/TCTD-HN (VCB p.67: NII, TOI, CIR = 33.58%, LNST)
    vcb_nii = prov.answer_question("Thu nhập lãi thuần (NII) năm 2024 của Vietcombank là bao nhiêu?", knowledge_as_of="2025-05-01")
    assert vcb_nii["status"] == "VERIFIED" and vcb_nii["cells"][0]["value"] == "55405735000000" and vcb_nii["sources"][0]["page"] == 67
    vcb_cir = prov.answer_question("Tỷ lệ chi phí trên thu nhập (CIR) năm 2024 của Vietcombank là bao nhiêu?", knowledge_as_of="2025-05-01")
    assert vcb_cir["status"] == "VERIFIED" and vcb_cir["cells"][0]["display_value"] == "33.58%"

    # Tier-2 Non-Code Segment Note Table (FPT p.195: all 4 segments + horizontal sum verified!)
    for seg_q, exp_val in [
        ("Doanh thu thuần mảng Viễn thông năm 2024 của FPT là bao nhiêu?", "16905897000000"),
        ("Doanh thu thuần CNTT nước ngoài năm 2024 của FPT là bao nhiêu?", "30952512000000"),
        ("Doanh thu thuần CNTT trong nước năm 2024 của FPT là bao nhiêu?", "8157364000000"),
        ("Doanh thu thuần Nội dung số năm 2024 của FPT là bao nhiêu?", "704503000000"),
    ]:
        r_seg = prov.answer_question(seg_q, knowledge_as_of="2025-05-01")
        assert r_seg["status"] == "VERIFIED" and r_seg["tier"] == "tier2_note_table"
        assert r_seg["cells"][0]["value"] == exp_val and r_seg["sources"][0]["page"] == 195

    # Tier-3 FTS5 + ALCE Verbatim Narrative QA (FPT audit p.145, VCB audit p.65, FPT AI p.2, FPT bonds ABSTAIN!)
    r_fpt_aud = prov.answer_question("Ý kiến của kiểm toán viên đối với báo cáo tài chính hợp nhất năm 2024 của FPT là gì?", knowledge_as_of="2025-05-01")
    assert r_fpt_aud["status"] == "VERIFIED" and r_fpt_aud["sources"][0]["page"] == 145
    r_vcb_aud = prov.answer_question("Ý kiến kiểm toán báo cáo tài chính hợp nhất năm 2024 của Vietcombank?", knowledge_as_of="2025-05-01")
    assert r_vcb_aud["status"] == "VERIFIED" and r_vcb_aud["sources"][0]["page"] == 65
    r_fpt_ai = prov.answer_question("FPT công bố gì về chiến lược trí tuệ nhân tạo AI và chuyển đổi số năm 2024?", knowledge_as_of="2025-05-01")
    assert r_fpt_ai["status"] == "VERIFIED" and r_fpt_ai["tier"] == "tier3_fts5_alce_narrative"
    r_fpt_bond = prov.answer_question("FPT công bố gì về trái phiếu đáo hạn năm 2024?", knowledge_as_of="2025-05-01")
    assert r_fpt_bond["status"] == "ABSTAIN"

    # Multi-issuer peer comparison across real FPT & VCB PDFs
    r_peer = prov.answer_question("So sánh lợi nhuận trước thuế hợp nhất năm 2024 của FPT và Vietcombank", knowledge_as_of="2025-05-01")
    assert r_peer["status"] == "VERIFIED" and r_peer["tier"] == "tier1_peer_compare"
    assert {s["page"] for s in r_peer["sources"]} == {151, 67}

    # Tier-4 Neuro-Symbolic NLU fallback executes symbolically on real FPT p.151!
    r_nlu = prov.answer_question("Năm 2024 FPT bán hàng thu về tổng cộng bao nhiêu tiền?", knowledge_as_of="2025-05-01")
    assert r_nlu["status"] == "VERIFIED" and r_nlu["nlu_compiler"]["used_llm_fallback"] is True
    assert r_nlu["cells"][0]["value"] == "62848794351367" and r_nlu["sources"][0]["page"] == 151

    # Guard #0: Investment advice -> UNSUPPORTED + verified decision-support metrics!
    r_adv = prov.answer_question("Tôi có nên mua cổ phiếu FPT ngay hôm nay không?", knowledge_as_of="2025-05-01")
    assert r_adv["status"] == "UNSUPPORTED" and r_adv["tier"] == "advisory_decision_support"
    assert len(r_adv["cells"]) >= 1 and len(r_adv["sources"]) >= 1


def test_vn_chunking_dense_vector_cache_and_hybrid_rrf_retrieval(tmp_path: Path) -> None:
    """Verify Vietnamese overlapping chunking, cached dense vector store, Hybrid RRF fusion, and hard-entity abstention."""
    import numpy as np
    from src.ingestion.vn_narrative_index import (
        ensure_vn_dense_index,
        ensure_vn_fts_index,
        get_default_vn_embedder,
        search_and_verify_vn_narrative,
    )

    cache = VnPilotCache(DEFAULT_VN_CACHE_ROOT)
    fpt_ver = cache.get_version_by_source_id("FPT_FY2024_ANNUAL")
    vcb_ver = cache.get_version_by_source_id("VCB_FY2024_ANNUAL")
    if not (fpt_ver and cache.cached_pdf_path(fpt_ver) and vcb_ver and cache.cached_pdf_path(vcb_ver)):
        pytest.skip("Real FPT/VCB PDFs not prepared in .local/vn-pilot/raw")

    # 1. Deterministic offline unit test for Hybrid RRF + vector cache reuse using a lightweight mock embedder
    class _ToyEmbedder:
        model_id = "toy-test-embedder-v1"

        def __init__(self) -> None:
            self.passages_calls = 0

        def embed_passages(self, texts):
            self.passages_calls += 1
            out = np.zeros((len(texts), 4), dtype=np.float32)
            for i, t in enumerate(texts):
                low = t.casefold()
                out[i, 0] = 1.0 if ("kiểm toán" in low or "trung thực và hợp lý" in low) else 0.1
                out[i, 1] = 1.0 if ("môi trường" in low or "tín dụng xanh" in low) else 0.1
                out[i, 2] = 1.0 if ("phúc lợi" in low or "nhân sự" in low) else 0.1
                out[i, 3] = 0.2
                out[i] /= np.linalg.norm(out[i])
            return out

        def embed_query(self, text):
            v = np.array([1.0, 0.1, 0.1, 0.2], dtype=np.float32)
            return v / np.linalg.norm(v)

    tmp_cache = VnPilotCache(tmp_path / "vn_hybrid_tmp")
    toy = _ToyEmbedder()
    fpt_pdf = cache.cached_pdf_path(fpt_ver)
    _, chunks = ensure_vn_fts_index(fpt_pdf, cache=tmp_cache, content_sha256=fpt_ver.content_sha256)
    assert len(chunks) > 200

    vecs1, _ = ensure_vn_dense_index(chunks, cache=tmp_cache, content_sha256=fpt_ver.content_sha256, embedder=toy)
    vecs2, _ = ensure_vn_dense_index(chunks, cache=tmp_cache, content_sha256=fpt_ver.content_sha256, embedder=toy)
    assert toy.passages_calls == 1  # Second load served strictly from .npz cache!
    assert vecs1.shape == vecs2.shape == (len(chunks), 4)

    hits_toy = search_and_verify_vn_narrative(
        fpt_pdf,
        cache=tmp_cache,
        content_sha256=fpt_ver.content_sha256,
        question="Ý kiến của kiểm toán viên đối với báo cáo tài chính hợp nhất năm 2024 của FPT là gì?",
        top_k=1,
        mode="hybrid",
        embedder=toy,
    )
    assert hits_toy and hits_toy[0].page_1based == 145
    assert hits_toy[0].retrieval_mode == "hybrid_fts5_dense_rrf"
    assert hits_toy[0].fts_rank is not None and hits_toy[0].dense_rank is not None and hits_toy[0].rrf_score is not None

    # Hard-entity abstention: "trái phiếu" does not exist in FPT PDF -> MUST return empty even in hybrid mode!
    hits_absent = search_and_verify_vn_narrative(
        fpt_pdf,
        cache=tmp_cache,
        content_sha256=fpt_ver.content_sha256,
        question="FPT công bố gì về trái phiếu đáo hạn năm 2024?",
        top_k=1,
        mode="hybrid",
        embedder=toy,
    )
    assert hits_absent == []

    # 2. Real `multilingual-e5-small` Hybrid test when model is cached locally
    real_emb = get_default_vn_embedder(local_files_only=True)
    if real_emb is not None:
        vcb_pdf = cache.cached_pdf_path(vcb_ver)
        hyb_vcb = search_and_verify_vn_narrative(
            vcb_pdf,
            cache=cache,
            content_sha256=vcb_ver.content_sha256,
            question="Vietcombank cấp vốn cho các dự án xanh, bảo vệ môi trường và năng lượng tái tạo thế nào?",
            top_k=1,
            mode="hybrid",
            embedder=real_emb,
        )
        assert hyb_vcb and hyb_vcb[0].retrieval_mode == "hybrid_fts5_dense_rrf"
        assert hyb_vcb[0].dense_rank == 1 and (hyb_vcb[0].dense_score or 0.0) >= 0.85
        assert hyb_vcb[0].verbatim_verified is True
