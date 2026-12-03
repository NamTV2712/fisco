"""PR1 acceptance tests: strict independent variance adjudication & baseline scorecard."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.evaluation.independent_adjudicator import (
    ADJUDICATOR_VERSION,
    adjudicate_vn_variance_case,
)


def _sample_msn_rev_case() -> dict[str, Any]:
    return {
        "id": "VAL_VAR_MSN_REV",
        "category": "comparison_variance_narrative",
        "eval_mode": "variance_explain",
        "issuer": "MSN",
        "question": "Doanh thu thuần hợp nhất của MSN thay đổi bao nhiêu từ năm 2023 sang năm 2024, và doanh nghiệp giải thích thế nào?",
        "question_en": "How much did MSN's consolidated net revenue change from FY2023 to FY2024, and how did management explain it?",
        "prior_period": "FY2023",
        "current_period": "FY2024",
        "require_explanation": True,
        "expected_status": "PARTIAL",
        "expected_prior_value": "78251619000000",
        "expected_current_value": "83177720000000",
        "expected_delta_raw": "4926101000000",
        "expected_unit": "VND",
        "expected_scope": "consolidated",
        "expected_period_prior": "FY2023",
        "expected_period_current": "FY2024",
        "expected_source_id": "MSN_FY2024_HOSE_AUDITED",
        "expected_pdf_sha256": "931bda1ee47d16ac2182e2b1f84c605acdbf8bf4a67293f06323efd9c95afb73",
        "expected_page": 11,
        "expected_prior_cells": [
            {"page": 11, "bbox": [499.87, 210.7, 553.45, 222.29], "raw_text": "78.251.619", "period": "FY2023", "scope": "consolidated"}
        ],
        "expected_current_cells": [
            {"page": 11, "bbox": [421.89, 210.7, 475.87, 222.29], "raw_text": "83.177.720", "period": "FY2024", "scope": "consolidated"}
        ],
        "expected_explanation_available": False,
    }


def _valid_partial_result() -> dict[str, Any]:
    return {
        "status": "PARTIAL",
        "explanation_status": "withheld_unmatched",
        "prior_period": "FY2023",
        "current_period": "FY2024",
        "scope": "consolidated",
        "prior_value": {"raw_value": "78251619000000", "unit": "VND", "period": "FY2023", "scope": "consolidated"},
        "current_value": {"raw_value": "83177720000000", "unit": "VND", "period": "FY2024", "scope": "consolidated"},
        "change": {"delta_raw": "4926101000000", "unit": "VND", "direction": "increase"},
        "management_explanations": [],
        "sources": [
            {
                "role": "prior_value",
                "source_id": "MSN_FY2024_HOSE_AUDITED",
                "content_sha256": "sha256:931bda1ee47d16ac2182e2b1f84c605acdbf8bf4a67293f06323efd9c95afb73",
                "page": 11,
                "period": "FY2023",
                "scope": "consolidated",
                "bbox": [499.87, 210.7, 553.45, 222.29],
                "cell_text": "78.251.619",
            },
            {
                "role": "current_value",
                "source_id": "MSN_FY2024_HOSE_AUDITED",
                "content_sha256": "sha256:931bda1ee47d16ac2182e2b1f84c605acdbf8bf4a67293f06323efd9c95afb73",
                "page": 11,
                "period": "FY2024",
                "scope": "consolidated",
                "bbox": [421.89, 210.7, 475.87, 222.29],
                "cell_text": "83.177.720",
            },
        ],
    }


def test_pr1_right_delta_with_empty_sources_must_fail() -> None:
    case = _sample_msn_rev_case()
    res = _valid_partial_result()
    res["sources"] = []
    adj = adjudicate_vn_variance_case(case, res, cache=None, verify_pdf_io=False)
    assert adj.passed is False
    assert adj.numeric_correct is False
    assert adj.reopenable is False
    assert adj.scored_case.answer_exact is False
    assert "empty_sources" in adj.reason


def test_pr1_two_wrong_operands_cancelling_to_right_delta_must_fail() -> None:
    case = _sample_msn_rev_case()
    res = _valid_partial_result()
    # Shift BOTH prior and current by +1,000,000,000,000 so delta is STILL 4,926,101,000,000!
    res["prior_value"]["raw_value"] = "79251619000000"
    res["current_value"]["raw_value"] = "84177720000000"
    adj = adjudicate_vn_variance_case(case, res, cache=None, verify_pdf_io=False)
    assert adj.passed is False
    assert adj.numeric_correct is False
    assert adj.scored_case.answer_exact is False
    assert "prior_operand_mismatch" in adj.reason
    assert "current_operand_mismatch" in adj.reason


def test_pr1_right_page_wrong_column_period_or_scope_must_fail() -> None:
    case = _sample_msn_rev_case()

    # 1. Right page (11), WRONG column bbox (prior source points to 2024 column!)
    res_col = _valid_partial_result()
    res_col["sources"][0]["bbox"] = [421.89, 210.7, 475.87, 222.29]
    adj_col = adjudicate_vn_variance_case(case, res_col, cache=None, verify_pdf_io=False)
    assert adj_col.passed is False
    assert adj_col.numeric_correct is False
    assert adj_col.sources_supporting == 1

    # 2. Right page (11), WRONG period on prior source
    res_per = _valid_partial_result()
    res_per["sources"][0]["period"] = "FY2022"
    adj_per = adjudicate_vn_variance_case(case, res_per, cache=None, verify_pdf_io=False)
    assert adj_per.passed is False
    assert adj_per.numeric_correct is False

    # 3. Right page (11), WRONG scope ("parent" instead of "consolidated")
    res_scope = _valid_partial_result()
    res_scope["sources"][1]["scope"] = "parent"
    adj_scope = adjudicate_vn_variance_case(case, res_scope, cache=None, verify_pdf_io=False)
    assert adj_scope.passed is False
    assert adj_scope.numeric_correct is False


def test_pr1_partial_separates_numeric_accuracy_from_question_completion() -> None:
    case = _sample_msn_rev_case()
    res = _valid_partial_result()
    adj = adjudicate_vn_variance_case(case, res, cache=None, verify_pdf_io=False)
    # Honest PARTIAL: numbers & sources 100% verified, zero false release, yet question_complete is False!
    assert adj.passed is True
    assert adj.numeric_correct is True
    assert adj.question_complete is False
    assert adj.reopenable is True
    assert adj.sources_supporting == 2
    assert adj.sources_total == 2
    assert adj.scored_case.answer_exact is True


def test_pr1_validation_suite_all_8_variance_cases_have_vi_en_questions_and_gold_cells() -> None:
    root = Path(__file__).resolve().parent.parent
    suite = json.loads((root / "tests" / "fixtures" / "vn_validation_30_suite.json").read_text(encoding="utf-8"))
    var_cases = [c for c in suite["cases"] if c.get("eval_mode") == "variance_explain"]
    assert len(var_cases) == 8
    for vc in var_cases:
        assert vc.get("question"), f"Missing VI question on {vc['id']}"
        assert vc.get("question_en"), f"Missing EN question on {vc['id']}"
        assert vc.get("expected_prior_value"), f"Missing expected_prior_value on {vc['id']}"
        assert vc.get("expected_current_value"), f"Missing expected_current_value on {vc['id']}"
        assert vc.get("expected_prior_cells"), f"Missing expected_prior_cells on {vc['id']}"
        assert vc.get("expected_current_cells"), f"Missing expected_current_cells on {vc['id']}"
    assert ADJUDICATOR_VERSION == "fisco-independent-adjudicator-v2"
