"""PR4 acceptance tests: persisted VnOcrPageResult JSON, garbled Acrobat detection, resumable OCR indexing, bbox linkage, and incomplete-index Chat warnings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.ingestion.vn_narrative_index import (
    detect_garbled_native_text,
    ensure_vn_fts_index,
    index_vn_pdf_narrative_with_ocr,
    load_vn_ocr_page_json,
    save_vn_ocr_page_json,
    search_and_verify_vn_narrative,
)
from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrPageResult
from src.ingestion.vn_pdf_store import VnPilotCache


def test_pr4_detects_garbled_acrobat_layer_vs_clean_vietnamese() -> None:
    garbled = (
        "Y ki~n cua ki~m toan vien Theo y kien cua chung toi, bao cao tai chinh hqp nhat "
        "da phan anh trung thl,l'c va hqp ly, tren cac khia c<;1nh trc;>ng yeu, Ngan hang ThLI'O'ng m<;1i C6 phan Quan d(>i"
    )
    clean = (
        "Ý kiến của kiểm toán viên: Theo ý kiến của chúng tôi, báo cáo tài chính hợp nhất "
        "đã phản ánh trung thực và hợp lý, trên các khía cạnh trọng yếu, tình hình tài chính hợp nhất."
    )
    assert detect_garbled_native_text(garbled) is True
    assert detect_garbled_native_text(clean) is False


def test_pr4_persists_ocr_page_json_reuses_on_resume_and_links_bboxes(tmp_path: Path) -> None:
    import pypdfium2 as pdfium

    # Create a tiny blank 2-page scanned-like PDF on disk (zero native text!)
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595.0, 842.0)
    pdf.new_page(595.0, 842.0)
    pdf_path = tmp_path / "scanned_sample.pdf"
    pdf.save(str(pdf_path))
    pdf.close()

    cache = VnPilotCache(root=tmp_path / "vn_cache")
    sha = "a" * 64
    calls: list[int] = []

    class _FakeOcrEngine:
        model_fingerprint = "fake-ppocr-v5-fp"

        def read_page(self, _pdf: Path, *, page_1based: int) -> VnOcrPageResult:
            calls.append(page_1based)
            if page_1based == 1:
                boxes = (
                    VnOcrBox(
                        text="Ý kiến của kiểm toán viên KPMG về báo cáo tài chính hợp nhất năm 2024.",
                        bbox_px=(100.0, 200.0, 900.0, 260.0),
                        bbox_pdf=(50.0, 100.0, 450.0, 130.0),
                        confidence=0.96,
                    ),
                    VnOcrBox(
                        text="Báo cáo phản ánh trung thực và hợp lý trên các khía cạnh trọng yếu.",
                        bbox_px=(100.0, 270.0, 920.0, 330.0),
                        bbox_pdf=(50.0, 135.0, 460.0, 165.0),
                        confidence=0.95,
                    ),
                )
                rot = 0
            else:
                boxes = (
                    VnOcrBox(
                        text="Thuyết minh số 18: Trái phiếu doanh nghiệp phát hành năm 2024 trị giá 5.000 tỷ đồng.",
                        bbox_px=(100.0, 200.0, 900.0, 260.0),
                        bbox_pdf=(60.0, 110.0, 480.0, 140.0),
                        confidence=0.94,
                    ),
                )
                rot = 270
            return VnOcrPageResult(
                engine_id="fake-ppocr",
                page_1based=page_1based,
                page_width_pt=595.0,
                page_height_pt=842.0,
                rotation=rot,
                image_width=1190,
                image_height=1684,
                dpi=144.0,
                boxes=boxes,
                model_fingerprint=self.model_fingerprint,
            )

    ocr = _FakeOcrEngine()

    # Pass 1: index ONLY 1 page (simulate interruption -> progress status = in_progress!)
    r1 = index_vn_pdf_narrative_with_ocr(
        pdf_path, cache=cache, content_sha256=sha, ocr_engine=ocr, max_ocr_pages=1, rebuild_index=True
    )
    assert r1["status"] == "in_progress"
    assert r1["newly_ocred_pages"] == [1]
    assert r1["pending_ocr_pages"] == [2]
    assert calls == [1]

    saved_p1 = load_vn_ocr_page_json(cache, sha, 1)
    assert saved_p1 is not None
    assert saved_p1["content_sha256"] == sha
    assert saved_p1["model_fingerprint"] == "fake-ppocr-v5-fp"
    assert len(saved_p1["boxes"]) == 2

    # Pass 2: resume! Page 1 MUST be reused (NOT re-OCRed), only page 2 OCRed -> complete!
    r2 = index_vn_pdf_narrative_with_ocr(
        pdf_path, cache=cache, content_sha256=sha, ocr_engine=ocr, rebuild_index=True
    )
    assert r2["status"] == "complete"
    assert r2["reused_ocr_pages"] == [1]
    assert r2["newly_ocred_pages"] == [2]
    assert r2["pending_ocr_pages"] == []
    assert calls == [1, 2]

    # Search FTS5 over OCR-indexed pages and verify bbox + rotation + model_fingerprint + reranker_invoked=False!
    hits_audit = search_and_verify_vn_narrative(
        pdf_path, cache=cache, content_sha256=sha, question="Ý kiến kiểm toán KPMG năm 2024 là gì?", mode="fts5", use_reranker=False
    )
    assert hits_audit
    assert hits_audit[0].page_1based == 1
    assert hits_audit[0].text_source == "paddle_ocr"
    assert hits_audit[0].bbox is not None
    assert hits_audit[0].ocr_model_fingerprint == "fake-ppocr-v5-fp"
    assert hits_audit[0].reranker_invoked is False

    hits_bond = search_and_verify_vn_narrative(
        pdf_path, cache=cache, content_sha256=sha, question="Thuyết minh trái phiếu doanh nghiệp năm 2024 nêu gì?", mode="fts5", use_reranker=False
    )
    assert hits_bond
    assert hits_bond[0].page_1based == 2
    assert hits_bond[0].rotation == 270
    assert hits_bond[0].bbox == (60.0, 110.0, 480.0, 140.0)
