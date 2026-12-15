"""Synthetic regression tests for SEC and Vietnam runtime regression fixes."""

from __future__ import annotations

import inspect
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from src.agent.specialist_graph import _output_clauses
from src.decision.financial_question_plan import compile_financial_question_plan
from src.decision.models import (
    CoverageStatus,
    EvidenceCoverage,
    EvidenceFact,
    EvidenceFinding,
    EvidenceSupport,
    QuestionRequirements,
)
from src.evaluation.visible_vn import visible_vn_answer_matches
from src.generation.grounded_writer import ApprovedSource, DeterministicWriter, GroundedReportInput
from src.ingestion.vn_pdf_store import VnPilotCache
from src.runtime.evidence_gated_llm_reader import _retrieve_followup_pages, run_evidence_grounded_refinement
from src.runtime.financial_note_readers import (
    _customer_concentration_enhanced,
    _legal_proceedings_enhanced,
    _safe_quote_on_cached_page,
)
from src.runtime.vietnam_provider import (
    VietnamVasProvider,
    _clean_vn_lead_metric_label,
    _is_garbled_ocr_label,
)


def test_retrieve_followup_pages_signature_matches_refinement_caller() -> None:
    """Guard against TypeError when refinement triggers REQUEST_ADDITIONAL_EVIDENCE."""
    sig = inspect.signature(_retrieve_followup_pages)
    src = inspect.getsource(run_evidence_grounded_refinement)
    assert "followup_queries=" not in src
    assert "already_seen=" in src
    assert "follow_up_queries=" in src
    assert "max_new_pages=" in src
    assert "target_docs" in sig.parameters
    assert "follow_up_queries" in sig.parameters
    assert "already_seen" in sig.parameters
    assert "max_new_pages" in sig.parameters


def test_retention_ratio_compiles_and_strips_parenthetical_formula_clauses() -> None:
    q = (
        "What is the FY2022 retention ratio (using total cash dividends paid and "
        "net income attributable to shareholders) for Example Corp? Round answer to two decimal places."
    )
    plan = compile_financial_question_plan(q)
    assert plan.operation == "retention_ratio"
    assert plan.periods == ("FY2022",)
    assert plan.presentation.decimal_places == 2
    # Parenthetical formula hint must not create an uncovered multi-part clause
    clauses = _output_clauses(q)
    assert len(clauses) <= 1


def test_working_capital_explicit_conventional_and_negative_sign_wording() -> None:
    from src.runtime.financial_operation_engine import CalculationNode, _build_primary_conclusion

    q_neg = "Does Utility Corp have positive working capital based on FY2022 data?"
    plan = compile_financial_question_plan(q_neg)
    node = CalculationNode(
        node_id="n1",
        operation="conventional_working_capital",
        formula="1250000000 - 2811000000",
        depends_on_cells=("c1", "c2"),
        value=Decimal("-1561000000"),
        unit="USD",
        period="FY2022",
    )
    concl = _build_primary_conclusion(
        plan=plan,
        formatted="-$1,561.00 million",
        nodes=(node,),
        cells=(),
        format_kind="amount",
    )
    assert concl.direct_answer.startswith("No.")
    assert "negative at -$1,561.00 million" in concl.direct_answer
    assert "is positive at -" not in concl.direct_answer


def test_deterministic_writer_prefers_income_statement_over_cash_flow_statement() -> None:
    """When Cash Flow Statement precedes Income Statement by page, Net income lookup must cite Income Statement."""
    req = QuestionRequirements(question="Using only the income statement, what is Acme's FY2019 net income?")
    cf_chunk = {
        "chunk_id": "doc_p0036_c000",
        "document_id": "ACME_2019_10K",
        "page": 37,
        "table_title": "CONSOLIDATED STATEMENTS OF CASH FLOWS",
        "text": "CONSOLIDATED STATEMENTS OF CASH FLOWS Operating Activities Net income 11,588",
    }
    is_chunk = {
        "chunk_id": "doc_p0037_c000",
        "document_id": "ACME_2019_10K",
        "page": 38,
        "table_title": "CONSOLIDATED STATEMENTS OF OPERATIONS",
        "text": "CONSOLIDATED STATEMENTS OF OPERATIONS Net income $ 11,588",
    }
    rec_cf = SimpleNamespace(evidence_id="ev_cf", table_title="CONSOLIDATED STATEMENTS OF CASH FLOWS", page=37, xbrl_provenance=None)
    rec_is = SimpleNamespace(evidence_id="ev_is", table_title="CONSOLIDATED STATEMENTS OF OPERATIONS", page=38, xbrl_provenance=None)
    f_cf = EvidenceFact(
        evidence_id="doc_p0036_c000",
        entity_id="ACME",
        entity="Acme",
        metric_id="net_income",
        metric="net income",
        document_id="ACME_2019_10K",
        period="FY2019",
        value="USD 11,588,000,000",
        raw_value="11,588",
        unit="USD",
        support=EvidenceSupport.FULL_SUPPORT,
    )
    f_is = EvidenceFact(
        evidence_id="doc_p0037_c000",
        entity_id="ACME",
        entity="Acme",
        metric_id="net_income",
        metric="net income",
        document_id="ACME_2019_10K",
        period="FY2019",
        value="USD 11,588,000,000",
        raw_value="$ 11,588",
        unit="USD",
        support=EvidenceSupport.FULL_SUPPORT,
    )
    finding = EvidenceFinding(
        requirement_id="ACME:net_income:FY2019",
        entity_id="ACME",
        metric_id="net_income",
        period="FY2019",
        status=CoverageStatus.FOUND,
        facts=(f_cf, f_is),
    )
    cov = EvidenceCoverage(
        requirements=req,
        findings=(finding,),
        sufficient=True,
    )
    report = GroundedReportInput(
        requirements=req,
        coverage=cov,
        sources=(
            ApprovedSource(cf_chunk, (rec_cf,), ()),
            ApprovedSource(is_chunk, (rec_is,), ()),
        ),
        calculations=(),
    )
    res = DeterministicWriter().write(report)
    # Source 1 is CF (p.37), Source 2 is Income Statement (p.38) — writer MUST cite [Source 2]
    assert "[Source 2]" in res.answer
    assert "[Source 1]" not in res.answer


def test_safe_quote_preserves_word_boundaries_and_curly_apostrophes() -> None:
    body = "The company entered a Deferred Prosecution Agreement with the Department of Justice\u2019s Criminal Division."
    q = _safe_quote_on_cached_page(
        body,
        ["The company entered a Deferred Prosecution Agreement with the Department of Justice's Criminal Division."],
        fallback_anchor="Department of Justice",
    )
    assert q is not None
    assert q in body
    assert not q.startswith("red ")
    assert "Deferred Prosecution Agreement" in q


def _fake_index(pages_by_doc: dict[str, dict[int, str]], years: dict[str, int]) -> SimpleNamespace:
    class _Pages:
        def page_numbers(self, doc: str) -> list[int]:
            return sorted(pages_by_doc.get(doc, {}).keys())

        def get(self, doc: str, pg: int) -> str:
            return pages_by_doc.get(doc, {}).get(pg, "")

    recs = {
        doc: SimpleNamespace(
            document_id=doc,
            filing_form="10-K",
            fiscal_year_label=years[doc],
            reporting_end_date=None,
            pdf_sha256=f"sha_{doc}",
            conflicts=(),
        )
        for doc in pages_by_doc
    }
    return SimpleNamespace(pages=_Pages(), inventory=SimpleNamespace(records=recs, get=recs.get))


def test_customer_concentration_captures_percentage_and_excludes_market_size() -> None:
    idx = _fake_index(
        {
            "AERO_2022_10K": {
                13: (
                    "Risks Related to Our Contracts We conduct a significant portion of our business pursuant to "
                    "U.S. government contracts, which are subject to unique risks. "
                    "In 2022, 40% of our revenues were earned pursuant to U.S. government contracts, which include FMS through the U.S. government."
                ),
                9: "We derive a substantial portion of our revenue from the U.S. government, primarily from defense related programs.",
                38: "The U.S. government services market is the single largest individual market, comprising over 50 percent of the government services markets served.",
            }
        },
        {"AERO_2022_10K": 2022},
    )
    plan = compile_financial_question_plan("Who are the primary customers of Aero Corp as of FY2022?")
    passages = _customer_concentration_enhanced(plan, idx, ["AERO_2022_10K"])
    joined = " ".join(p.statement for p in passages)
    assert "40% of our revenues" in joined
    assert "50 percent of the government services markets served" not in joined


def test_legal_proceedings_filters_year_skips_risk_factors_and_attaches_settlement_amount() -> None:
    idx = _fake_index(
        {
            "PHARMA_2022_10K": {
                15: "Item 1A. Risk Factors. Risks Related to Legal Matters. Failure to maintain adequate oversight could result in litigation or fines.",
                173: (
                    "Note 16 Commitments and Contingencies. Judicial Panel on Multidistrict Litigation consolidated numerous cases concerning opioids. "
                    "In December 2022, the Company agreed to a formal settlement agreement with state Attorneys General. "
                    "The maximum amount payable by the Company under the settlement would be approximately $4.3 billion in opioid remediation and $625 million in attorneys' fees."
                ),
            },
            "PHARMA_2018_10K": {
                22: "Note 14 Contingencies. In 2018 the Company incurred a $148 million charge related to legacy supplier litigation.",
            },
        },
        {"PHARMA_2022_10K": 2022, "PHARMA_2018_10K": 2018},
    )
    plan = compile_financial_question_plan("Has Pharma Corp reported any materially important ongoing legal battles from FY2022?")
    passages = _legal_proceedings_enhanced(plan, idx, ["PHARMA_2022_10K", "PHARMA_2018_10K"])
    assert passages
    assert all(p.doc == "PHARMA_2022_10K" for p in passages)
    joined = " ".join(p.statement for p in passages)
    assert "$4.3 billion" in joined
    assert "Failure to maintain adequate oversight" not in joined


def test_legal_proceedings_returns_empty_for_boilerplate_only_filing() -> None:
    idx = _fake_index(
        {
            "BEV_2022_10K": {
                3: "Table of Contents Forward-Looking Statements within the meaning of the Private Securities Litigation Reform Act of 1995.",
                14: "Item 1A. Risk Factors. Failure to maintain adequate oversight can result in litigation or fines.",
                25: "Item 3. Legal Proceedings. Management believes that the final outcome of the foregoing will not have a material adverse effect.",
            }
        },
        {"BEV_2022_10K": 2022},
    )
    plan = compile_financial_question_plan("Has Bev Corp reported any materially important ongoing legal battles from FY2022?")
    assert _legal_proceedings_enhanced(plan, idx, ["BEV_2022_10K"]) == []


def test_vn_garbled_ocr_label_sanitization_and_visible_contract() -> None:
    assert _is_garbled_ocr_label("C. N PHI TR") is True
    assert _is_garbled_ocr_label("N PHI TR C.") is True
    assert _is_garbled_ocr_label("Doanh thu thuần về bán hàng và cung cấp dịch vụ") is False
    assert _clean_vn_lead_metric_label("C. N PHI TR", "total_liabilities", "vi") == "Tổng nợ phải trả"
    assert _clean_vn_lead_metric_label("N PHI TR C.", "total_liabilities", "vi") == "Tổng nợ phải trả"

    case = {"expected_value": "46267811302392", "expected_unit": "VND", "expected_period": "H1 FY2024"}
    quoted = "Mã số 300 — C. N PHI TR (Ngày 30 tháng 6 năm 2024): 46.267.811.302.392 VND"
    result = {
        "status": "VERIFIED",
        "answer": (
            "Tổng nợ phải trả của Công ty Cổ phần Chứng khoán SSI (SSI) kỳ H1 FY2024 "
            "(kết thúc 2024-06-30, phạm vi consolidated, chế độ VAS-TT210-TT334) là **46.267.811.302.392 đồng** [Source 1] "
            "(hồ sơ h1_financial_statements, công bố ngày 2024-08-14, trang 11).\n"
            f"Ô trong bảng: {quoted}"
        ),
        "cells": [{"ticker": "SSI", "fiscal_period": "H1 FY2024", "display_value": "46.267.811.302.392 đồng"}],
        "sources": [{"citation": 1, "quoted_span": quoted}],
    }
    assert visible_vn_answer_matches(case, result) is True


def test_vn_extract_issuers_preserves_question_mention_order(tmp_path: Path) -> None:
    prov = VietnamVasProvider(cache=VnPilotCache(tmp_path), auto_fetch_top50=False, auto_fetch_hose=False)
    order1 = [iss.ticker for iss in prov.extract_issuers_from_question("So sánh lợi nhuận trước thuế năm 2024 giữa VCB và TCB")]
    order2 = [iss.ticker for iss in prov.extract_issuers_from_question("So sánh lợi nhuận trước thuế năm 2024 giữa TCB và VCB")]
    assert order1[:2] == ["VCB", "TCB"]
    assert order2[:2] == ["TCB", "VCB"]


def test_vn_zero_version_diff_visible_contract() -> None:
    case = {"expected_delta": "0", "expected_operands": [{"issuer": "SSI"}, {"issuer": "SSI"}]}
    q1 = "Mã số 300 — N PHI TR C.: 46.267.811.302.392 VND"
    q2 = "Mã số 300 — C. N PHI TR: 46.267.811.302.392 VND"
    result = {
        "status": "VERIFIED",
        "answer": (
            "Chênh lệch Tổng nợ phải trả của Công ty Cổ phần Chứng khoán SSI (SSI) kỳ H1 FY2024 "
            "(phạm vi consolidated, giữa ngày chốt 2024-08-01 [VN_DOC:SSI_2024Q2_CONSOLIDATED] và 2024-08-15 [VN_DOC:SSI_2024H1_REVIEWED]) "
            "là **0 đồng** (không đổi).\n"
            "Công thức: 46.267.811.302.392 đồng [Source 2] − 46.267.811.302.392 đồng [Source 1]"
        ),
        "cells": [{"ticker": "SSI", "fiscal_period": "H1 FY2024", "display_value": "0 đồng", "value": "0"}],
        "sources": [
            {"citation": 1, "quoted_span": q1},
            {"citation": 2, "quoted_span": q2},
        ],
    }
    assert visible_vn_answer_matches(case, result) is True
