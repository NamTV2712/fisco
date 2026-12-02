"""Adversarial acceptance tests for PR 1 (Independent VN/SEC Adjudicator + Recall@K)
and PR 2 (Unified Typed Value Contract across API, Chat, Charts, and Excel).
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from typing import Any

from openpyxl import load_workbook

from scripts.run_pilot_qualification import _fisco_result_to_prediction
from scripts.run_vn_sec_parity_metrics import _compute_ir_policy_metrics
from src.evaluation.independent_adjudicator import (
    adjudicate_vn_case,
    count_independent_sec_supporting_citations,
)
from src.evaluation.primary_metrics import score_primary_metrics
from src.runtime.cross_market import compare_cross_market, export_cross_market_xlsx
from src.runtime.value_contract import TypedMetricValue, parse_typed_metric_value


# ---------------------------------------------------------------------------
# PR 1: Adversarial Independent Adjudicator & Recall@K Tests
# ---------------------------------------------------------------------------

def test_pr1_off_topic_answer_wrong_doc_right_page_145_must_fail() -> None:
    """Decisive test: off-topic answer + wrong PDF on exact gold page 145 MUST FAIL."""
    gold_case = {
        "id": "CORP_FPT_AUDIT",
        "issuer": "FPT",
        "expected_status": "VERIFIED",
        "expected_source_id": "FPT_FY2024_ANNUAL",
        "expected_pdf_sha256": "041c5a2ac49f0e8f4a29f2b1fdb82aea00608579ad33c0606adf9ad06dd8da40",
        "expected_page": 145,
        "expected_narrative_support": {
            "required_phrases": ["y kien cua kiem toan", "trung thuc va hop ly"],
            "required_entity": "fpt",
            "required_period": "2024",
            "required_polarity": "affirmative",
        },
    }
    bad_result = {
        "status": "VERIFIED",
        "answer": "Hôm nay trời nắng đẹp ở Hà Nội [Source 1].",
        "cells": [],
        "sources": [
            {
                "source_id": "WRONG_PDF_DOC",
                "content_sha256": "sha256:deadbeef",
                "page": 145,
                "quoted_span": "Đoạn văn hoàn toàn lạc đề về thời tiết.",
            }
        ],
    }
    adj = adjudicate_vn_case(gold_case, bad_result, cache=None, verify_pdf_io=False)
    assert adj.passed is False
    assert adj.reopenable is False
    assert adj.scored_case.answer_exact is False
    assert adj.scored_case.claims is not None
    assert adj.scored_case.claims[0].citations[0].supports_claim is False


def test_pr1_negated_audit_opinion_fails_polarity_check() -> None:
    """Negation / qualified opinion on right PDF + right page MUST FAIL affirmative gold."""
    gold_case = {
        "id": "CORP_FPT_AUDIT",
        "issuer": "FPT",
        "expected_status": "VERIFIED",
        "expected_source_id": "FPT_FY2024_ANNUAL",
        "expected_pdf_sha256": "041c5a2ac49f0e8f4a29f2b1fdb82aea00608579ad33c0606adf9ad06dd8da40",
        "expected_page": 145,
        "expected_narrative_support": {
            "required_phrases": ["y kien cua kiem toan", "trung thuc va hop ly"],
            "required_entity": "fpt",
            "required_period": "2024",
            "required_polarity": "affirmative",
        },
    }
    negated_result = {
        "status": "VERIFIED",
        "answer": "Ý kiến của kiểm toán viên về FPT năm 2024: báo cáo không phản ánh trung thực và hợp lý.",
        "cells": [],
        "sources": [
            {
                "source_id": "FPT_FY2024_ANNUAL",
                "content_sha256": "sha256:041c5a2ac49f0e8f4a29f2b1fdb82aea00608579ad33c0606adf9ad06dd8da40",
                "page": 145,
                "quoted_span": "Ý kiến của kiểm toán viên FPT năm 2024: không phản ánh trung thực và hợp lý.",
            }
        ],
    }
    adj = adjudicate_vn_case(gold_case, negated_result, cache=None, verify_pdf_io=False)
    assert adj.passed is False
    assert "negation_polarity_violation" in adj.reason


def test_pr1_wrong_sign_wrong_period_wrong_scope_and_swapped_issuers_all_fail() -> None:
    base_gold = {
        "id": "CORP_FPT_REV24",
        "issuer": "FPT",
        "expected_status": "VERIFIED",
        "expected_value": "62848794351367",
        "expected_unit": "VND",
        "expected_period": "FY2024",
        "expected_scope": "consolidated",
        "expected_source_id": "FPT_FY2024_ANNUAL",
        "expected_pdf_sha256": "041c5a2ac49f0e8f4a29f2b1fdb82aea00608579ad33c0606adf9ad06dd8da40",
        "expected_page": 151,
    }
    good_src = {
        "source_id": "FPT_FY2024_ANNUAL",
        "content_sha256": "sha256:041c5a2ac49f0e8f4a29f2b1fdb82aea00608579ad33c0606adf9ad06dd8da40",
        "page": 151,
        "bbox": [10.0, 10.0, 50.0, 25.0],
        "cell_text": "62.848.794.351.367",
    }

    # 1. Wrong sign
    res_sign = {
        "status": "VERIFIED",
        "cells": [{"ticker": "FPT", "value": "-62848794351367", "unit": "VND", "fiscal_period": "FY2024", "reporting_scope": "consolidated"}],
        "sources": [good_src],
    }
    assert adjudicate_vn_case(base_gold, res_sign, verify_pdf_io=False).passed is False

    # 2. Wrong period
    res_period = {
        "status": "VERIFIED",
        "cells": [{"ticker": "FPT", "value": "62848794351367", "unit": "VND", "fiscal_period": "FY2023", "reporting_scope": "consolidated"}],
        "sources": [good_src],
    }
    assert adjudicate_vn_case(base_gold, res_period, verify_pdf_io=False).passed is False

    # 3. Wrong scope
    res_scope = {
        "status": "VERIFIED",
        "cells": [{"ticker": "FPT", "value": "62848794351367", "unit": "VND", "fiscal_period": "FY2024", "reporting_scope": "parent"}],
        "sources": [good_src],
    }
    assert adjudicate_vn_case(base_gold, res_scope, verify_pdf_io=False).passed is False

    # 4. Swapped peer comparison issuers (VCB gets TCB value and vice versa)
    peer_gold = {
        "id": "PEER_VCB_TCB_PBT",
        "issuer": "VCB,TCB",
        "expected_status": "VERIFIED",
        "expected_delta": "14697767000000",
        "expected_source_ids": ["VCB_FY2024_ANNUAL", "TCB_FY2024_HOSE_AUDITED"],
        "expected_pages": [13, 67],
        "expected_operands": [
            {"issuer": "VCB", "value": "42236135000000", "period": "FY2024", "unit": "VND"},
            {"issuer": "TCB", "value": "27538368000000", "period": "FY2024", "unit": "VND"},
        ],
    }
    swapped_peer = {
        "status": "VERIFIED",
        "cells": [
            {"ticker": "VCB", "value": "27538368000000", "fiscal_period": "FY2024", "unit": "VND"},
            {"ticker": "TCB", "value": "42236135000000", "fiscal_period": "FY2024", "unit": "VND"},
        ],
        "sources": [
            {"source_id": "VCB_FY2024_ANNUAL", "page": 67, "bbox": [1, 1, 10, 10]},
            {"source_id": "TCB_FY2024_HOSE_AUDITED", "page": 13, "bbox": [1, 1, 10, 10]},
        ],
    }
    adj_swap = adjudicate_vn_case(peer_gold, swapped_peer, verify_pdf_io=False)
    assert adj_swap.passed is False
    assert "operand_value_mismatch" in adj_swap.reason


def test_pr1_missing_gold_is_unjudged_and_partial_claims_are_scored() -> None:
    unlabeled_case = {"id": "NO_GOLD_CASE", "issuer": "FPT", "expected_status": "VERIFIED"}
    res = {"status": "VERIFIED", "cells": [{"ticker": "FPT", "value": "123"}], "sources": [{"source_id": "X", "page": 1}]}
    adj_u = adjudicate_vn_case(unlabeled_case, res, verify_pdf_io=False)
    assert adj_u.unjudged is True
    assert adj_u.scored_case.answer_exact is None
    summary = score_primary_metrics([adj_u.scored_case])
    assert summary["diagnostics"]["unjudged_releases"] == 1

    # PARTIAL release with wrong value MUST be treated as released and flagged as incorrect release
    gold = {
        "id": "PARTIAL_CASE",
        "issuer": "FPT",
        "expected_status": "VERIFIED",
        "expected_value": "100",
        "expected_source_id": "DOC1",
        "expected_page": 1,
    }
    partial_res = {
        "status": "PARTIAL",
        "cells": [{"ticker": "FPT", "value": "999", "unit": "VND"}],
        "sources": [{"source_id": "DOC1", "page": 1, "bbox": [1, 1, 5, 5]}],
    }
    adj_p = adjudicate_vn_case(gold, partial_res, verify_pdf_io=False)
    assert adj_p.scored_case.released is True
    assert adj_p.passed is False


def test_pr1_recall_at_k_divides_by_total_gold_not_min_k() -> None:
    """Finding 5 of 10 relevant pages in top-5 must report Recall@5=0.5 AND Recall@10=0.5."""
    gold = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10}
    ranked = [1, 2, 3, 4, 5, 91, 92, 93, 94, 95]
    metrics = _compute_ir_policy_metrics([(ranked, gold)])
    assert metrics["recall_at_5"] == 0.5
    assert metrics["recall_at_10"] == 0.5


def test_pr1_sec_citations_supporting_is_independently_verified() -> None:
    gold = {
        "expected_accessions": ["0000320193-25-000079"],
        "expected_xbrl_concepts": ["us-gaap:Revenues"],
        "expected_period": "FY2025",
    }
    wrong_res = {
        "status": "VERIFIED",
        "cells": [{"ticker": "AAPL", "metric_id": "revenue", "value": "100", "unit": "USD", "status": "verified"}],
        "sources": [
            {
                "accession": "0000320193-99-999999",  # WRONG accession!
                "url": "https://www.sec.gov/Archives/edgar/data/320193/wrong.htm",
                "xbrl_concept": "us-gaap:Revenues",
                "period": "FY2025",
            }
        ],
    }
    pred = _fisco_result_to_prediction("t1", "AAPL", wrong_res, latency_ms=1.0, gold=gold)
    assert pred.citations_total == 1
    assert pred.citations_supporting == 0

    # Also verify direct helper checks dimensions
    cnt, reasons = count_independent_sec_supporting_citations(
        [
            {
                "accession": "0000320193-25-000079",
                "url": "https://www.sec.gov/Archives/edgar/data/320193/ok.htm",
                "xbrl_concept": "us-gaap:Revenues",
                "period": "FY2025",
                "dimensions": {"geography": "Japan"},
            }
        ],
        {**gold, "expected_dimensions": {"geography": "Americas"}},
    )
    assert cnt == 0
    assert any("dimension_mismatch" in r for r in reasons)


# ---------------------------------------------------------------------------
# PR 2: Typed Value Contract (ratio / percent / percentage_point) & Cross-Market
# ---------------------------------------------------------------------------

def test_pr2_value_contract_never_turns_1_50_percent_into_150_percent() -> None:
    # 1. ratio 0.015 -> 1.50%
    v_ratio = TypedMetricValue(Decimal("0.015"), value_kind="ratio", unit="%")
    assert v_ratio.format_display() == "1.50%"
    assert v_ratio.to_chart_number() == 1.5
    assert v_ratio.to_excel_cell() == (0.015, "0.00%")

    # 2. percent 1.50 -> 1.50% (NEVER 150%!)
    v_pct = TypedMetricValue(Decimal("1.50"), value_kind="percent", unit="%")
    assert v_pct.format_display() == "1.50%"
    assert v_pct.to_chart_number() == 1.5
    assert v_pct.to_excel_cell() == (0.015, "0.00%")

    # Also via parse_typed_metric_value with raw "1.50" and unit="%"
    parsed_pct = parse_typed_metric_value("1.50", unit="%", is_ratio_metric=True)
    assert parsed_pct is not None
    assert parsed_pct.value_kind == "percent"
    assert parsed_pct.to_chart_number() == 1.5
    assert parsed_pct.format_display() == "1.50%"

    # 3. percentage_point 1.50 -> 1.50 pp (NEVER 150%!)
    v_pp = TypedMetricValue(Decimal("1.50"), value_kind="percentage_point", unit="pp")
    assert v_pp.format_display(language="en") == "1.50 pp"
    assert v_pp.format_display(language="vi", signed=True) == "+1.50 điểm %"
    assert v_pp.to_chart_number() == 1.5
    assert v_pp.to_excel_cell()[0] == 1.5
    assert "pp" in v_pp.to_excel_cell()[1]


class _LowMarginVnStub:
    def answer_question(self, question: str, *, knowledge_as_of: str | None = None, language: str = "auto") -> dict[str, Any]:
        return {
            "status": "VERIFIED",
            "cells": [
                {
                    "ticker": "VNCO",
                    "company": "VN Low Margin JSC",
                    "accounting_basis": "VAS-TT200",
                    "fiscal_period": "FY2024",
                    "period_end": "2024-12-31",
                    "reporting_scope": "consolidated",
                    "value_kind": "percent",
                    "unit": "%",
                    "value": "1.50",
                    "display_value": "1.50%",
                }
            ],
            "sources": [{"source_id": "VNCO_FY2024", "page": 10, "end": "2024-12-31"}],
        }


class _LowMarginUsStub:
    def answer_live_question(self, question: str, *, knowledge_as_of: str | None = None, language: str = "en") -> dict[str, Any]:
        return {
            "status": "VERIFIED",
            "cells": [
                {
                    "ticker": "USCO",
                    "company": "US Low Margin Inc.",
                    "fiscal_period": "FY2024",
                    "period_end": "2024-07-27",
                    "reporting_scope": "consolidated",
                    "value_kind": "ratio",
                    "unit": "%",
                    "value": "0.0300",
                    "display_value": "3.00%",
                }
            ],
            "sources": [{"accession": "0000123456-24-000010", "end": "2024-07-27"}],
        }


def test_pr2_cross_market_clock_fiscal_end_diff_basis_and_excel_parity() -> None:
    fixed_clock = lambda: date(2026, 6, 15)
    res = compare_cross_market(
        vn_issuers=["VNCO"],
        us_issuers=["USCO"],
        vn_provider=_LowMarginVnStub(),  # type: ignore[arg-type]
        sec_service=_LowMarginUsStub(),
        metrics=("net_margin",),
        period="FY2024",
        scope="consolidated",
        knowledge_as_of=None,  # Must use app clock, NOT hardcoded 2026-12-31!
        language="en",
        clock=fixed_clock,
    )
    assert res["knowledge_as_of"] == "2026-06-15"
    assert res["fiscal_year_end_mismatch"] is True
    assert res["fiscal_period_ends"] == {"VNCO (VN)": "2024-12-31", "USCO (US_SEC)": "2024-07-27"}
    assert res["definition_basis_mismatch"] is True
    assert "2024-12-31" in res["answer"] and "2024-07-27" in res["answer"]
    assert "VAS-TT200" in res["answer"] and "US-GAAP" in res["answer"]

    # Chart must show 1.5 and 3.0 (NEVER 150.0!)
    pts = {p["x"]: p["y"] for p in res["chart_spec"]["series"][0]["points"]}
    assert pts["VNCO (VN)"] == 1.5
    assert pts["USCO (US_SEC)"] == 3.0

    # Spread must be -1.50 pp (percentage_point)
    assert len(res["ratio_spreads"]) == 1
    sp = res["ratio_spreads"][0]
    assert sp["value_kind"] == "percentage_point"
    assert sp["display_value"] == "-1.50 pp"

    # Excel export must carry exact same ratio (0.015, 0.03) with 0.00% format and -1.50 pp spread
    xlsx_bytes = export_cross_market_xlsx(res)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb["CrossMarket"]
    assert ws.cell(row=2, column=14).value == 0.015
    assert ws.cell(row=2, column=14).number_format == "0.00%"
    assert ws.cell(row=3, column=14).value == 0.03
    assert ws.cell(row=3, column=14).number_format == "0.00%"
    ws_sp = wb["RatioSpreads"]
    assert ws_sp.cell(row=2, column=9).value == -1.5
    assert "pp" in ws_sp.cell(row=2, column=9).number_format
