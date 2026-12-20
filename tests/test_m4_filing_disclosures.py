"""M4 tests: SEC filing disclosure QA and Vietnamese dynamic causal & companion disclosure verification."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.decision.capability_registry import CAPABILITY_REGISTRY, TraceStopCategory, resolve_capability
from src.decision.models import QuestionRequirements
from src.ledger.evidence_ledger import EvidenceLedger
from src.research.filing_scope import FilingScope
from src.retrieval.frozen_page_recovery import RecoveredCover
from src.retrieval.vn_causal_passage import asks_for_cause, extract_dynamic_vn_terms
from src.runtime.sec_disclosure_reader import _PassageRef, _passages_support_required_text, _securities_cover, run_disclosure_operation
from src.runtime.variance_explainer import (
    VarianceRequest,
    _ResolvedOperand,
    execute_variance_analysis,
    verify_management_explanation_passage,
)
from src.runtime.value_contract import TypedMetricValue
from src.verification.models import ResponseDisposition


class _StubSecRetriever:
    def __init__(self, pages: dict[tuple[str, int], str]):
        self._pages = pages
        self.retrieved_queries: list[str] = []

    def retrieve(self, query: str, top_k: int = 5, document_ids: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        self.retrieved_queries.append(query)
        out: list[dict[str, Any]] = []
        for (doc, pg), text in sorted(self._pages.items()):
            if document_ids and doc not in document_ids:
                continue
            out.append({"document_id": doc, "doc_name": doc, "page": pg, "page_number": pg, "chunk_id": f"{doc}_p{pg}_c0", "text": text, "score": 0.9})
        return out[:top_k]

    def get_source_page(self, document: str, page: int) -> str | None:
        return self._pages.get((document, page))

    def get_page_chunks(self, document: str, page: int) -> list[dict[str, Any]]:
        txt = self._pages.get((document, page))
        if txt is None:
            return []
        return [{"document_id": document, "doc_name": document, "page": page, "page_number": page, "chunk_id": f"{document}_p{page}_c0", "text": txt}]


@dataclass
class _StubContext:
    retriever: Any
    request_id: str = "req_m4_test"
    ledger: EvidenceLedger = field(default_factory=lambda: EvidenceLedger("req_m4_test"))
    retrieved_chunks: list[dict[str, Any]] = field(default_factory=list)
    calculations: list[Any] = field(default_factory=list)
    stop_reasons: list[str] = field(default_factory=list)
    trace_stop_category: str | None = None
    decision: Any = None
    generation: Any = None
    verification: Any = None
    requirements: QuestionRequirements = field(default_factory=lambda: QuestionRequirements(question="test"))

    def register_plan(self) -> None:
        return None


def _scope_for(docs: tuple[str, ...], entity: str = "test_entity") -> FilingScope:
    return FilingScope(entity=entity, documents=docs)


def test_m4_capability_registry_routes_disclosures_and_rejects_forecasts() -> None:
    assert "registered_debt_securities" in CAPABILITY_REGISTRY
    assert "management_guidance_disclosure" in CAPABILITY_REGISTRY
    assert "dated_8k_agenda" in CAPABILITY_REGISTRY

    d_sec = resolve_capability("Which debt securities are registered to trade on a national securities exchange under 3M's name as of Q2 of 2023?")
    assert d_sec.supported and d_sec.match is not None and d_sec.match.operation_id == "registered_debt_securities" and d_sec.match.quarter == 2 and d_sec.match.fiscal_year == 2023

    d_guid = resolve_capability("By how many percentage points did PepsiCo raise full year guidance in respect of core constant currency EPS growth?")
    assert d_guid.supported and d_guid.match is not None and d_guid.match.operation_id == "management_guidance_disclosure" and d_guid.match.direction_query == "pp_change"

    d_8k = resolve_capability("What is the nature and purpose of Amcor's restructuring liability as reported in its Form 8-K dated July 1, 2022?")
    assert d_8k.supported and d_8k.match is not None and d_8k.match.operation_id == "dated_8k_agenda" and d_8k.match.section == "2022-07-01"

    # Must NEVER route FiSco forecast / analyst prediction requests to management_guidance_disclosure
    assert not resolve_capability("What will PepsiCo's revenue be in 2026? Please forecast next year's EPS.").supported


def test_recovered_cover_uses_ledger_evidence_without_a_chunk_id() -> None:
    class CoverRetriever(_StubSecRetriever):
        def get_document_metadata(self, document):
            return {"document_id": document, "doc_type": "10Q"}

        def get_cover_recovery(self, document, page):
            return RecoveredCover(
                "Securities registered pursuant to Section 12(b) of the Act:\n"
                "Title of each class Trading Symbol(s) Name of each exchange on which registered\n"
                "Common Stock, Par Value $.01 Per Share MMM New York Stock Exchange\n"
                "1.500% Notes due 2026 MMM26 New York Stock Exchange\n"
                "Indicate by check mark whether the registrant...",
                None, "pdfium_native", "sha256:" + "a" * 64,
            )

    ctx = _StubContext(retriever=CoverRetriever({}))
    q = "Which debt securities are registered to trade on a national securities exchange under 3M's name as of Q2 of 2023?"
    match = resolve_capability(q).match
    assert match is not None
    _, ver = run_disclosure_operation(
        match, question=q, context=ctx, scope=_scope_for(("3M_2023Q2_10Q",)),
        aliases=("3m",), company_name="3M",
    )
    assert ver.disposition == ResponseDisposition.VERIFIED
    evidence, = ctx.ledger.snapshot().evidence_records
    assert evidence.chunk_id is None
    assert ctx.coverage.findings[0].evidence_ids == (evidence.evidence_id,)


def test_m4_section_12b_positive_and_blank_cover_negative() -> None:
    cover = (
        "UNITED STATES SECURITIES AND EXCHANGE COMMISSION FORM 10-Q\n"
        "3M COMPANY\n"
        "Securities registered pursuant to Section 12(b) of the Act:\n"
        "Title of each class Trading Symbol(s) Name of each exchange on which registered\n"
        "Common Stock, Par Value $.01 Per Share MMM New York Stock Exchange\n"
        "1.500% Notes due 2026 MMM26 New York Stock Exchange\n"
        "1.750% Notes due 2030 MMM30 New York Stock Exchange\n"
        "1.500% Notes due 2031 MMM31 New York Stock Exchange\n"
        "Indicate by check mark whether the registrant..."
    )
    ctx = _StubContext(retriever=_StubSecRetriever({("3M_2023Q2_10Q", 0): cover}))
    q = "Which debt securities are registered to trade on a national securities exchange under 3M's name as of Q2 of 2023?"
    match = resolve_capability(q).match
    assert match is not None
    ans, ver = run_disclosure_operation(
        match,
        question=q,
        context=ctx,
        scope=_scope_for(("3M_2023Q2_10Q",)),
        aliases=("3m",),
        company_name="3M",
    )
    assert ver.disposition == ResponseDisposition.VERIFIED
    assert "1.500% Notes due 2026" in ans
    assert "1.750% Notes due 2030" in ans
    assert "1.500% Notes due 2031" in ans
    evidence, = ctx.ledger.snapshot().evidence_records
    assert evidence.raw_value.endswith("1.500% Notes due 2031 MMM31 New York Stock Exchange")
    assert evidence.page_text_span is not None
    assert "Common Stock" not in ans

    whole = evidence.raw_value or ""
    truncated = _PassageRef("3M_2023Q2_10Q", 0, {}, whole.split("1.500% Notes due 2031")[0], "cover")
    assert not _passages_support_required_text([truncated], ["1.500% Notes due 2031 MMM31"])
    section = (
        "Securities registered pursuant to Section 12(b) of the Act: "
        "Title of each class Trading Symbol(s) Name of each exchange on which registered "
        "Common Shares (par value $0.20 per Share) EX New York Stock Exchange "
    )
    ending = "Securities registered pursuant to Section 12(g) of the Act: None"
    assert _securities_cover(section + ending)[2]
    assert not _securities_cover(section + "Subordinated securities SERIES1 New York Stock Exchange " + ending)[2]
    assert _securities_cover(section) is None

    wrong_quarter = _StubContext(retriever=_StubSecRetriever({("3M_2023Q3_10Q", 0): cover}))
    _, wrong_ver = run_disclosure_operation(
        match, question=q, context=wrong_quarter, scope=_scope_for(("3M_2023Q3_10Q",)),
        aliases=("3m",), company_name="3M",
    )
    assert wrong_ver.disposition == ResponseDisposition.ABSTAIN
    assert not wrong_quarter.retriever.retrieved_queries

    # Negative control: blank/image cover page must abstain fail-closed
    ctx_blank = _StubContext(retriever=_StubSecRetriever({("AXP_2022_10K", 0): "   "}))
    q2 = "Which debt securities are registered to trade on a national securities exchange under American Express's name as of FY2022?"
    m2 = resolve_capability(q2).match
    assert m2 is not None
    _, ver2 = run_disclosure_operation(
        m2,
        question=q2,
        context=ctx_blank,
        scope=_scope_for(("AXP_2022_10K",)),
        aliases=("american express",),
        company_name="American Express",
    )
    assert ver2.disposition == ResponseDisposition.ABSTAIN
    assert any(TraceStopCategory.OPERAND_MISSING.value in r for r in ver2.reason_codes)


def test_m4_management_guidance_pp_change_and_driver() -> None:
    page0 = (
        "PepsiCo Reports First-Quarter 2023 Results; Raises Full-Year Guidance. "
        "Given our strong start to the year, we now expect our full-year 2023 organic revenue to increase 8 percent "
        "(previously 6 percent) and core constant currency EPS to increase 9 percent (previously 8 percent)."
    )
    ctx_pp = _StubContext(retriever=_StubSecRetriever({("PEPSICO_2023Q1_EARNINGS", 0): page0}))
    q_pp = "By how many percentage points did PepsiCo raise full year guidance in respect of core constant currency EPS growth?"
    m_pp = resolve_capability(q_pp).match
    assert m_pp is not None
    ans_pp, ver_pp = run_disclosure_operation(
        m_pp,
        question=q_pp,
        context=ctx_pp,
        scope=_scope_for(("PEPSICO_2023Q1_EARNINGS",)),
        aliases=("pepsico",),
        company_name="PepsiCo",
    )
    assert ver_pp.disposition == ResponseDisposition.VERIFIED
    assert "1 percentage point" in ans_pp
    assert "from 8% to 9%" in ans_pp
    assert len(ctx_pp.calculations) == 1
    assert Decimal(str(ctx_pp.calculations[0].result)) == Decimal("1")

    ctx_drv = _StubContext(retriever=_StubSecRetriever({("PEPSICO_2023Q1_EARNINGS", 0): page0}))
    q_drv = "Why did PepsiCo raise full year guidance?"
    m_drv = resolve_capability(q_drv).match
    assert m_drv is not None
    ans_drv, ver_drv = run_disclosure_operation(
        m_drv,
        question=q_drv,
        context=ctx_drv,
        scope=_scope_for(("PEPSICO_2023Q1_EARNINGS",)),
        aliases=("pepsico",),
        company_name="PepsiCo",
    )
    assert ver_drv.disposition == ResponseDisposition.VERIFIED
    assert "strong start to the year" in ans_drv


def test_m4_dated_8k_matches_exact_date_and_rejects_wrong_date() -> None:
    p1 = (
        "Item 8.01   Other Events.\n"
        "On June 30, 2022, Amcor Finance (USA), Inc. and Amcor Flexibles North America, Inc. "
        "entered into Supplemental Indentures relating to the Guaranteed Senior Notes due 2026 and 2028."
    )
    ctx_ok = _StubContext(retriever=_StubSecRetriever({("AMCOR_2022_8K_dated-2022-07-01", 1): p1}))
    q_ok = "What was reported in Amcor's Form 8-K dated July 1, 2022?"
    m_ok = resolve_capability(q_ok).match
    assert m_ok is not None
    ans_ok, ver_ok = run_disclosure_operation(
        m_ok,
        question=q_ok,
        context=ctx_ok,
        scope=_scope_for(("AMCOR_2022_8K_dated-2022-07-01",)),
        aliases=("amcor",),
        company_name="Amcor",
    )
    assert ver_ok.disposition == ResponseDisposition.VERIFIED
    assert "Item 8.01" in ans_ok
    assert "Supplemental Indentures" in ans_ok

    ctx_wrong = _StubContext(retriever=_StubSecRetriever({("AMCOR_2022_8K_dated-2022-07-01", 1): p1}))
    q_wrong = "What was reported in Amcor's Form 8-K dated August 15, 2022?"
    m_wrong = resolve_capability(q_wrong).match
    assert m_wrong is not None
    _, ver_wrong = run_disclosure_operation(
        m_wrong,
        question=q_wrong,
        context=ctx_wrong,
        scope=_scope_for(("AMCOR_2022_8K_dated-2022-07-01",)),
        aliases=("amcor",),
        company_name="Amcor",
    )
    assert ver_wrong.disposition == ResponseDisposition.ABSTAIN
    assert any(TraceStopCategory.ELIGIBLE_FILING_MISSING.value in r for r in ver_wrong.reason_codes)


def test_m4_item3_legal_proceedings_and_item5_dividend_policy() -> None:
    p_cover = "FORM 10-K PEPSICO, INC. Annual Report"
    p_item3 = (
        "Item 3.   Legal Proceedings.\n"
        "We and our subsidiaries are party to a variety of litigation and claims. "
        "Management believes that the final outcome will not have a material adverse effect on our financial condition.\n"
        "Item 4.   Mine Safety Disclosures."
    )
    ctx = _StubContext(retriever=_StubSecRetriever({("PEPSICO_2022_10K", 0): p_cover, ("PEPSICO_2022_10K", 25): p_item3}))
    q = "Is PepsiCo involved in any material legal proceedings in FY2022?"
    m = resolve_capability(q).match
    assert m is not None
    ans, ver = run_disclosure_operation(
        m,
        question=q,
        context=ctx,
        scope=_scope_for(("PEPSICO_2022_10K",)),
        aliases=("pepsico",),
        company_name="PepsiCo",
    )
    unqualified = p_item3.replace("Management believes that the final outcome will not have a material adverse effect on our financial condition.", "")
    missing = _StubContext(retriever=_StubSecRetriever({("PEPSICO_2022_10K", 0): p_cover, ("PEPSICO_2022_10K", 25): unqualified}))
    _, missing_verification = run_disclosure_operation(
        m, question=q, context=missing, scope=_scope_for(("PEPSICO_2022_10K",)),
        aliases=("pepsico",), company_name="PepsiCo",
    )
    assert missing_verification.disposition == ResponseDisposition.ABSTAIN
    assert ver.disposition == ResponseDisposition.VERIFIED
    assert ans.startswith("No.")

    p_div_cover = "FORM 10-K MGM RESORTS INTERNATIONAL"
    p_div = "Dividend Policy. During 2022, we maintained our annual dividend of $0.01 per share throughout 2022."
    ctx_div = _StubContext(retriever=_StubSecRetriever({("MGM_2022_10K", 0): p_div_cover, ("MGM_2022_10K", 31): p_div}))
    q_div = "Has MGM Resorts paid dividends to common shareholders in FY2022?"
    m_div = resolve_capability(q_div).match
    assert m_div is not None
    ans_div, ver_div = run_disclosure_operation(
        m_div,
        question=q_div,
        context=ctx_div,
        scope=_scope_for(("MGM_2022_10K",)),
        aliases=("mgm resorts", "mgm"),
        company_name="MGM Resorts",
    )
    assert ver_div.disposition == ResponseDisposition.VERIFIED
    assert "USD 0.01 per share" in ans_div


def test_m4_vn_dynamic_terms_outside_legacy_topics_and_ticker_exclusion() -> None:
    assert asks_for_cause("Biên lợi nhuận gộp hợp nhất của MSN thay đổi bao nhiêu, và doanh nghiệp giải thích thế nào?")

    # Metric aliases absent from legacy fixed `_TOPICS` (e.g. gross margin, NII, CIR)
    terms_gm, strict_gm, _ = extract_dynamic_vn_terms("Vì sao biên lợi nhuận gộp hợp nhất năm 2024 của MSN tăng?")
    assert "bien loi nhuan gop" in terms_gm
    assert "msn" not in strict_gm

    terms_nii, strict_nii, _ = extract_dynamic_vn_terms("Vì sao thu nhập lãi thuần hợp nhất năm 2024 của BID tăng?")
    assert "thu nhap lai thuan" in terms_nii
    assert "bid" not in strict_nii

    # Ticker symbol must never leak into strict subject terms
    terms_fpt, strict_fpt, _ = extract_dynamic_vn_terms("Điều gì thúc đẩy tăng trưởng mảng trung tâm dữ liệu của FPT?")
    assert "trung tam du lieu" in terms_fpt
    assert "fpt" not in terms_fpt
    assert "fpt" not in strict_fpt


def test_m4_vn_coref_passage_verification_and_parent_scope_rejection() -> None:
    # Multi-sentence consolidated passage with explicit coreference ("Mức tăng này...")
    msn_gm_passage = (
        "Lợi nhuận gộp năm tài chính 2024 của Tập đoàn Masan tăng 11,5% so với cùng kỳ năm trước, "
        "đạt 24.656 tỷ đồng, phản ánh biên lợi nhuận gộp cải thiện lên 29,7%, so với 28,3% trong năm 2023. "
        "Mức tăng này chủ yếu nhờ vào nâng cao hiệu suất hoạt động và quản lý chi phí hiệu quả hơn."
    )
    ok, checks, reason = verify_management_explanation_passage(
        msn_gm_passage,
        metric_id="gross_margin",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok is True, reason
    assert checks["metric"] and checks["direction"] and checks["causal"] and checks["period"] and checks["scope"]

    # Opposite direction must fail (BID standalone CIR down vs consolidated CIR up)
    bid_wrong_dir = (
        "Năm 2024, tỷ lệ chi phí quản lý kinh doanh trên tổng thu nhập ròng (CIR) là 33,5%, "
        "thấp hơn so với năm 2023 (33,6%) nhờ kiểm soát chi phí."
    )
    ok_bid, _, _ = verify_management_explanation_passage(
        bid_wrong_dir,
        metric_id="cir",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_bid is False


def test_m4_companion_disclosures_respect_cutoff_and_document_pin(tmp_path: Path) -> None:
    dummy_pdf = tmp_path / "dummy.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
    companion = [
        {
            "doc_id": "VN_DOC:TEST_AR_2024",
            "ticker": "MSN",
            "source_role": "annual_report",
            "period": "FY2024",
            "scope": "consolidated",
            "published_date": "2025-04-25",
            "local_path": str(dummy_pdf),
            "content_sha256": "sha256:" + "0" * 64,
        }
    ]
    prior = _ResolvedOperand(
        typed_value=TypedMetricValue(raw_value=Decimal("78251619000000"), value_kind="amount", unit="VND", currency="VND"),
        period="FY2023",
        scope="consolidated",
        sources=[{"source_id": "MSN_BCTC_2024"}],
        cell={"value": "78251619000000"},
    )
    curr = _ResolvedOperand(
        typed_value=TypedMetricValue(raw_value=Decimal("83177720000000"), value_kind="amount", unit="VND", currency="VND"),
        period="FY2024",
        scope="consolidated",
        sources=[{"source_id": "MSN_BCTC_2024"}],
        cell={"value": "83177720000000"},
    )

    class _EmptyCache:
        def get_version_by_source_id(self, sid: str) -> None:
            return None

    class _StubProv:
        cache = _EmptyCache()

    # Cutoff before 2025-04-25 filters out companion -> PARTIAL without touching dummy_pdf
    req_cutoff = VarianceRequest(
        market="VN_HOSE",
        ticker="MSN",
        metric_id="revenue",
        prior_period="FY2023",
        current_period="FY2024",
        scope="consolidated",
        knowledge_as_of="2025-03-15",
        require_explanation=True,
    )
    res_cutoff = execute_variance_analysis(
        req_cutoff,
        vn_provider=_StubProv(),
        prior_operand_override=prior,
        current_operand_override=curr,
        companion_disclosures=companion,
    )
    assert res_cutoff["status"] == "PARTIAL"

    # Explicit document pin also filters out companion -> PARTIAL without touching dummy_pdf
    req_pin = VarianceRequest(
        market="VN_HOSE",
        ticker="MSN",
        metric_id="revenue",
        prior_period="FY2023",
        current_period="FY2024",
        scope="consolidated",
        knowledge_as_of="2025-12-31",
        selected_source_id="MSN_BCTC_2024",
        require_explanation=True,
    )
    res_pin = execute_variance_analysis(
        req_pin,
        vn_provider=_StubProv(),
        prior_operand_override=prior,
        current_operand_override=curr,
        companion_disclosures=companion,
    )
    assert res_pin["status"] == "PARTIAL"

    bad_hash = execute_variance_analysis(
        VarianceRequest(
            market="VN_HOSE", ticker="MSN", metric_id="revenue", prior_period="FY2023",
            current_period="FY2024", scope="consolidated", knowledge_as_of="2025-12-31",
            require_explanation=True,
        ),
        vn_provider=_StubProv(),
        prior_operand_override=prior,
        current_operand_override=curr,
        companion_disclosures=companion,
    )
    assert bad_hash["status"] == "PARTIAL"
    assert bad_hash["rejected_explanation_candidates"] == [
        {"source_id": "VN_DOC:TEST_AR_2024", "reason": "companion_pdf_hash_mismatch"},
    ]
