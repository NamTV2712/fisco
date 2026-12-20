"""M29 unit tests: cross-page derived formulas, multi-scale 1e6/1e9 grounding, verifier-guided self-repair, VN OCR bleed & middle-column B01."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from src.decision.models import QuestionRequirements
from src.ingestion.vn_pdf_parser import VnOcrBox, VnOcrCellHypothesis, VnOcrPageResult, parse_vietnamese_number
from src.ingestion.vn_table_extractor import (
    _crop_agrees_with_full,
    _infer_scanned_column_headers,
    _verify_balance_sheet_cells,
    parse_and_verify_scanned_balance_sheet_page,
)
from src.ledger.evidence_ledger import EvidenceLedger
from src.research.filing_scope import FilingScope
from src.runtime.evidence_gated_llm_reader import _number_supported, run_evidence_gated_llm_reader


@dataclass
class _StubBudget:
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class _StubRetriever:
    def __init__(self, pages: dict[tuple[str, int], str]) -> None:
        self._pages = pages
        self.chunks = [
            {
                "chunk_id": f"{doc}_p{pg}_c0",
                "document_id": doc,
                "doc_name": doc,
                "page_number": pg,
                "text": txt,
                "company": "Acme Corp",
                "doc_type": "10-K",
            }
            for (doc, pg), txt in pages.items()
        ]

    def retrieve(self, query: str, top_k: int = 10, document_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        return [c for c in self.chunks if not document_ids or c["document_id"] in document_ids][:top_k]

    def get_source_page(self, doc: str, pg: int) -> str:
        return self._pages.get((doc, pg), "")

    def get_page_chunks(self, doc: str, pg: int) -> list[dict[str, Any]]:
        return [c for c in self.chunks if c["document_id"] == doc and c["page_number"] == pg]

    def get_document_sha256(self, doc: str) -> str:
        return "sha256:" + ("a" * 64)


@dataclass
class _StubCtx:
    request_id: str
    retriever: Any
    ledger: EvidenceLedger = field(init=False)
    requirements: QuestionRequirements = field(
        default_factory=lambda: QuestionRequirements(question="test")
    )
    budget_tracker: _StubBudget = field(default_factory=_StubBudget)
    calculations: list[Any] = field(default_factory=list)
    coverage: Any = None
    decision: Any = None
    generation: Any = None
    margin_citations: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        self.ledger = EvidenceLedger(self.request_id)


def test_number_supported_handles_million_and_billion_scales() -> None:
    pool = {Decimal("562000000"), Decimal("14.5")}
    assert _number_supported(Decimal("562"), pool) is True
    assert _number_supported(Decimal("0.562"), pool) is True
    assert _number_supported(Decimal("14500000"), pool) is True
    assert _number_supported(Decimal("999999"), pool) is False


def test_cross_page_derived_formula_claim_preserved_with_reopenable_anchor() -> None:
    pages = {
        ("ACME_FY2024_10K", 0): "Consolidated Balance Sheet: Total debt was $4,000 million and Cash was $1,000 million as of December 31, 2024.",
        ("ACME_FY2024_10K", 1): "Consolidated Statements of Cash Flows: Operating cash flow was $2,000 million and Interest expense was $500 million.",
    }
    ret = _StubRetriever(pages)
    ctx = _StubCtx(request_id="req-m29-calc", retriever=ret)
    scope = FilingScope(entity="ACME", documents=("ACME_FY2024_10K",))

    def _proposer(_sys: str, _usr: str) -> str:
        return json.dumps({
            "answerable": True,
            "summary_answer": "Net debt is $3,000 million and DACF is $2,500 million, giving Net Debt / DACF of 1.20x.",
            "claims": [
                {
                    "statement": "Total debt was $4,000 million and Cash was $1,000 million.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 1,
                    "verbatim_quote": "Total debt was $4,000 million and Cash was $1,000 million",
                },
                {
                    "statement": "Operating cash flow was $2,000 million and Interest expense was $500 million.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 2,
                    "verbatim_quote": "Operating cash flow was $2,000 million and Interest expense was $500 million",
                },
                {
                    # Cross-page derived formula with synthetic non-verbatim quote -> MUST NOT be dropped!
                    "statement": "Net Debt / DACF is 1.20x.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 1,
                    "verbatim_quote": "Combined cross-page calculation",
                    "operands": [
                        {"label": "Debt", "value": "4000", "unit": "USD million"},
                        {"label": "Cash", "value": "1000", "unit": "USD million"},
                        {"label": "OCF", "value": "2000", "unit": "USD million"},
                        {"label": "Interest", "value": "500", "unit": "USD million"},
                    ],
                    "formula": "(4000 - 1000) / (2000 + 500)",
                },
            ],
        })

    _proposer.model_id = "stub"  # type: ignore[attr-defined]
    ans, ver = run_evidence_gated_llm_reader(
        question="What is ACME's Net Debt / DACF ratio?",
        context=ctx,
        scope=scope,
        llm_proposer=_proposer,
    )
    assert ver.disposition.value == "VERIFIED"
    assert "1.20x" in ans
    assert len(ctx.calculations) == 1
    assert ctx.calculations[0].result == Decimal("1.2")
    assert ctx.budget_tracker.llm_calls == 1


def test_verifier_guided_self_repair_recovers_round1_quote_error() -> None:
    pages = {
        ("ACME_FY2024_10K", 0): "Item 7 MD&A: Card member retention rate remained strong at 98.4% in FY2024.",
    }
    ret = _StubRetriever(pages)
    ctx = _StubCtx(request_id="req-m29-repair", retriever=ret)
    scope = FilingScope(entity="ACME", documents=("ACME_FY2024_10K",))
    calls = {"n": 0}

    def _proposer(_sys: str, usr: str) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps({
                "answerable": True,
                "summary_answer": "Retention was 98.4%.",
                "claims": [{
                    "statement": "Card member retention was 98.4%.",
                    "document_id": "ACME_FY2024_10K",
                    "page_1based": 1,
                    "verbatim_quote": "Paraphrased non-verbatim quote that fails exact match 98.4%",
                }],
            })
        assert "verifier_repair_feedback" in usr
        return json.dumps({
            "answerable": True,
            "summary_answer": "Card member retention rate was 98.4% in FY2024.",
            "claims": [{
                "statement": "Card member retention rate was 98.4% in FY2024.",
                "document_id": "ACME_FY2024_10K",
                "page_1based": 1,
                "verbatim_quote": "Card member retention rate remained strong at 98.4% in FY2024.",
            }],
        })

    _proposer.model_id = "stub"  # type: ignore[attr-defined]
    ans, ver = run_evidence_gated_llm_reader(
        question="What was ACME's card member retention rate in FY2024?",
        context=ctx,
        scope=scope,
        llm_proposer=_proposer,
        max_rounds=2,
    )
    assert calls["n"] == 2
    assert ver.disposition.value == "VERIFIED"
    assert "98.4%" in ans


def test_vn_crop_agrees_with_full_handles_adjacent_column_edge_bleed() -> None:
    bleed_hyp = VnOcrCellHypothesis(
        engine_id="paddle",
        raw_text="61.823.889.921.880 6",
        parsed_value=None,
        unit_label="VND",
        period_label="FY2024",
        confidence=0.98,
        bbox=(350.0, 178.0, 455.0, 192.0),
        page_1based=10,
        blurred_or_occluded=False,
    )
    ok, tag = _crop_agrees_with_full(Decimal("61823889921880"), bleed_hyp)
    assert ok is True
    assert tag == "ocr_full_vs_crop_agree_edge_trimmed"

    # Real digit mismatch must STILL be rejected!
    bad_hyp = VnOcrCellHypothesis(
        engine_id="paddle",
        raw_text="61.823.889.921.881 6",
        parsed_value=None,
        unit_label="VND",
        period_label="FY2024",
        confidence=0.98,
        bbox=(350.0, 178.0, 455.0, 192.0),
        page_1based=10,
        blurred_or_occluded=False,
    )
    ok_bad, _ = _crop_agrees_with_full(Decimal("61823889921880"), bad_hyp)
    assert ok_bad is False

    # Leading stray digit + mixed OCR dot/comma thousands separator in 14-digit VND integers
    lead_hyp = VnOcrCellHypothesis(
        engine_id="paddle",
        raw_text="8 17.910.675.072.988",
        parsed_value=Decimal("817910675072988"),
        unit_label="VND",
        period_label="FY2023",
        confidence=0.98,
        bbox=(450.0, 200.0, 550.0, 214.0),
        page_1based=8,
        blurred_or_occluded=False,
    )
    ok_lead, tag_lead = _crop_agrees_with_full(Decimal("17910675072988"), lead_hyp)
    assert ok_lead is True and tag_lead == "ocr_full_vs_crop_agree_edge_trimmed"

    assert parse_vietnamese_number("18,874.658.707.398", convention="vi_dot_thousands").value == Decimal("18874658707398")
    assert parse_vietnamese_number("1.295,564.056.727", convention="vi_dot_thousands").value == Decimal("1295564056727")
    # Real 2-digit Vietnamese decimal must remain untouched!
    assert parse_vietnamese_number("1.234,56", convention="vi_dot_thousands").value == Decimal("1234.56")


def test_vn_middle_column_b01_and_year_header_fallback() -> None:
    # Simulate KPMG/PwC/Deloitte middle-column Mã số B01-DN balance sheet with bare '2024 VND' / '2023 VND' headers
    w, h = 600.0, 840.0

    def _box(txt: str, bb: tuple[float, float, float, float]) -> VnOcrBox:
        return VnOcrBox(text=txt, bbox_px=bb, bbox_pdf=bb, confidence=0.99)

    boxes = (
        _box("BẢNG CÂN ĐỐI KẾ TOÁN HỢP NHẤT (Đơn vị: VND)", (40.0, 40.0, 400.0, 56.0)),
        _box("2024 VND", (360.0, 110.0, 440.0, 124.0)),
        _box("2023 VND", (470.0, 110.0, 550.0, 124.0)),
        # Middle-column Mã số at x=290..315 (> 25% of width!)
        _box("TÀI SẢN NGẮN HẠN", (40.0, 220.0, 220.0, 234.0)),
        _box("100", (290.0, 220.0, 315.0, 234.0)),
        _box("30.000.000.000", (360.0, 220.0, 445.0, 234.0)),
        _box("25.000.000.000", (470.0, 220.0, 555.0, 234.0)),
        _box("TÀI SẢN DÀI HẠN", (40.0, 260.0, 220.0, 274.0)),
        _box("200", (290.0, 260.0, 315.0, 274.0)),
        _box("20.000.000.000", (360.0, 260.0, 445.0, 274.0)),
        _box("15.000.000.000", (470.0, 260.0, 555.0, 274.0)),
        _box("TỔNG CỘNG TÀI SẢN", (40.0, 300.0, 220.0, 314.0)),
        _box("270", (290.0, 300.0, 315.0, 314.0)),
        _box("50.000.000.000", (360.0, 300.0, 445.0, 314.0)),
        _box("40.000.000.000", (470.0, 300.0, 555.0, 314.0)),
    )
    cols = _infer_scanned_column_headers(boxes, page_width=w, page_height=h, statement_as_of=None)
    assert len(cols) == 2
    assert cols[0][3] == "FY2024" and cols[0][4] == "2024-12-31"
    assert cols[1][3] == "FY2023" and cols[1][4] == "2023-12-31"

    class _FakeOcr:
        def read_region_from_image(self, _img, *, bbox, unit_label, period_label, page_1based, **_kw):
            for b in boxes:
                if abs(b.bbox_pdf[0] - bbox[0]) < 5 and abs(b.bbox_pdf[1] - bbox[1]) < 5:
                    return VnOcrCellHypothesis(
                        engine_id="paddle",
                        raw_text=b.text,
                        parsed_value=Decimal(b.text.replace(".", "")),
                        unit_label=unit_label,
                        period_label=period_label,
                        confidence=0.99,
                        bbox=bbox,
                        page_1based=page_1based,
                        blurred_or_occluded=False,
                    )
            return VnOcrCellHypothesis("paddle", "", None, unit_label, period_label, 0.0, bbox, page_1based, True)

    pg_res = VnOcrPageResult(
        engine_id="paddle",
        page_1based=5,
        page_width_pt=w,
        page_height_pt=h,
        image_width=int(w),
        image_height=int(h),
        dpi=180.0,
        rotation=0,
        boxes=boxes,
    )
    recs, eqs = parse_and_verify_scanned_balance_sheet_page(
        pg_res,
        full_pil_img=None,
        ocr_engine=_FakeOcr(),
        content_sha256="b" * 64,
    )
    ver_270 = [r for r in recs if r.line_code == "270" and r.verification_status == "VERIFIED"]
    assert len(ver_270) == 2
    assert {r.period_label: r.decimal_value for r in ver_270} == {"FY2024": "50000000000", "FY2023": "40000000000"}
    assert any(eq.lhs_code == "270" and eq.passed for eq in eqs)

    # A continued statement has row 100 on the first page and 200/270 on the next.
    pages = []
    for number, rows in ((5, boxes[:7]), (6, boxes[:3] + boxes[7:])):
        part, _ = parse_and_verify_scanned_balance_sheet_page(
            replace(pg_res, page_1based=number, boxes=rows), full_pil_img=None,
            ocr_engine=_FakeOcr(), content_sha256="b" * 64,
        )
        assert part and all(cell.verification_status == "ABSTAIN" for cell in part)
        pages.extend(part)
    checked, equations = _verify_balance_sheet_cells(pages)
    assert len(checked) == 6 and all(c.verification_status == "VERIFIED" for c in checked)
    assert len(equations) == 2 and all(eq.passed for eq in equations)
    assert {c.page_1based for c in checked if c.line_code == "270"} == {6}

    # A missing, ambiguous or untrusted operand cannot support the total.
    current = [c for c in pages if c.period_label == "FY2024"]
    first, *rest = current
    assert first.line_code == "100"
    for other in (
        [], [first, first], [replace(first, scope="parent")], [replace(first, unit_multiplier="1000")],
        [replace(first, period_end="2023-12-31")], [replace(first, table_col=1)],
        [replace(first, content_sha256="a" * 64)], [replace(first, reocr_checked=False)],
        [replace(first, checks=("ocr_low_confidence:0.53",))], [replace(first, decimal_value="1")],
    ):
        rejected, _ = _verify_balance_sheet_cells(other + rest)
        assert all(c.verification_status == "ABSTAIN" for c in rejected)

    # A contradictory balance (270 != 300 + 400) invalidates the whole
    # reporting column even when both subtotals add up independently.
    liabilities = [replace(first, line_code=code, decimal_value=value) for code, value in (
        ("300", "10000000000"), ("400", "20000000000"), ("440", "30000000000"),
    )]
    disputed, identities = _verify_balance_sheet_cells(current + liabilities)
    assert any(eq.passed is False for eq in identities)
    assert all(c.verification_status == "ABSTAIN" for c in disputed)


def test_ocr_probe_detects_watermark_and_broken_text_but_preserves_tables():
    from src.ingestion.vn_table_extractor import _sparse_or_garbled_layer

    assert _sparse_or_garbled_layer("Văn bản này được xác thực tại https://example.org/document/abc")
    assert _sparse_or_garbled_layer("T6ng Cong ty Rm;m - Nuo'c Giai Khat " * 10)
    assert not _sparse_or_garbled_layer("Tổng tài sản 270 1.234.567.890")
    assert not _sparse_or_garbled_layer("Báo cáo tài chính hợp nhất " * 20)
