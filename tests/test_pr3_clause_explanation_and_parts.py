"""PR3 acceptance tests: clause-level explanation verification, sub-period binding, segment vs consolidated scope, and part-level status."""

from __future__ import annotations

from typing import Any

from src.runtime.variance_explainer import (
    VarianceRequest,
    execute_variance_analysis,
    verify_management_explanation_passage,
)


def test_pr3_rejects_cross_clause_metric_confusion() -> None:
    # PR3 acceptance criterion: "Doanh thu đi ngang. Chi phí tăng do tiền thuê tăng." MUST be rejected for revenue increase!
    ok, checks, reason = verify_management_explanation_passage(
        "Năm 2024, doanh thu đi ngang. Chi phí tăng do tiền thuê tăng.",
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
    )
    assert ok is False
    assert checks["clause_bound"] is False
    assert "unmatched" in reason


def test_pr3_rejects_q1_passage_for_q4_same_year_and_full_year() -> None:
    # PR3 acceptance criterion: Q1 passage MUST NOT verify Q4 of the same year!
    q1_text = "Trong Quý 1 năm 2024, doanh thu thuần hợp nhất tăng trưởng 18% chủ yếu nhờ xuất khẩu sang Nhật Bản."
    ok_q4, checks_q4, reason_q4 = verify_management_explanation_passage(
        q1_text,
        metric_id="revenue",
        direction="increase",
        current_period="Q4 FY2024",
    )
    assert ok_q4 is False
    assert checks_q4["period"] is False
    assert "period" in reason_q4

    ok_fy, checks_fy, _ = verify_management_explanation_passage(
        q1_text,
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
    )
    assert ok_fy is False
    assert checks_fy["period"] is False

    # Same passage DOES verify Q1 FY2024!
    ok_q1, checks_q1, reason_q1 = verify_management_explanation_passage(
        q1_text,
        metric_id="revenue",
        direction="increase",
        current_period="Q1 FY2024",
    )
    assert ok_q1 is True
    assert reason_q1 == "verified"
    assert checks_q1["period"] is True


def test_pr3_separates_segment_context_from_consolidated_explanation_and_accepts_coreference() -> None:
    # 1. FPT p.56 Made by FPT segment growth (+31.0%) -> classified as segment_context, NOT consolidated verified!
    seg_passage = (
        "Năm 2024, hệ sinh thái sản phẩm Made by FPT ghi nhận doanh thu 2.267 tỷ đồng, "
        "tăng trưởng 31,0% chủ yếu nhờ mở rộng các giải pháp AI và Cloud."
    )
    ok_seg, checks_seg, reason_seg = verify_management_explanation_passage(
        seg_passage,
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_seg is False
    assert checks_seg["scope"] is False
    assert reason_seg == "segment_only:Made by FPT"

    # 2. FPT p.51 consolidated group revenue growth (+19.4%) with explicit coreference ("Thành công này được thúc đẩy bởi...") -> VERIFIED!
    group_passage = (
        "Trong năm 2024, Tập đoàn duy trì đà tăng trưởng ấn tượng với mức tăng trưởng doanh thu 19,4% so với năm trước. "
        "Thành công này được thúc đẩy bởi đà tăng trưởng của cả ba khối kinh doanh cốt lõi."
    )
    ok_grp, checks_grp, reason_grp = verify_management_explanation_passage(
        group_passage,
        metric_id="revenue",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_grp is True
    assert reason_grp == "verified"
    assert checks_grp["scope"] is True
    assert checks_grp["clause_bound"] is True


def test_pr3_positive_sec_causal_case_and_part_level_statuses() -> None:
    # Positive US SEC causal explanation (clause-bound)
    ok_sec, checks_sec, reason_sec = verify_management_explanation_passage(
        "Gross margin increased by 212 basis points in FY2024 primarily due to favorable product mix and lower component costs.",
        metric_id="gross_margin",
        direction="increase",
        current_period="FY2024",
        target_scope="consolidated",
    )
    assert ok_sec is True
    assert reason_sec == "verified"
    assert checks_sec["clause_bound"] is True

    # Part-level status check: change-only -> VERIFIED; change+why without driver -> PARTIAL; missing operands -> ABSTAIN
    class _StubVn:
        def answer_question(self, q: str, **kwargs: Any) -> dict[str, Any]:
            if "2023" in q:
                return {"status": "VERIFIED", "cells": [{"value": "100", "unit": "VND"}], "sources": [{"page": 1}]}
            if "2024" in q:
                return {"status": "VERIFIED", "cells": [{"value": "120", "unit": "VND"}], "sources": [{"page": 1}]}
            return {"status": "ABSTAIN", "cells": [], "sources": []}

    r_only = execute_variance_analysis(
        VarianceRequest(market="VN_HOSE", ticker="FPT", metric_id="revenue", prior_period="FY2023", current_period="FY2024", require_explanation=False),
        vn_provider=_StubVn(),
    )
    assert r_only["status"] == "VERIFIED"
    assert r_only["parts"]["operands"]["status"] == "VERIFIED"
    assert r_only["parts"]["calculation"]["status"] == "VERIFIED"
    assert r_only["parts"]["explanation"]["status"] == "NOT_REQUESTED"

    r_why = execute_variance_analysis(
        VarianceRequest(market="VN_HOSE", ticker="FPT", metric_id="revenue", prior_period="FY2023", current_period="FY2024", require_explanation=True),
        vn_provider=_StubVn(),
    )
    assert r_why["status"] == "PARTIAL"
    assert r_why["parts"]["operands"]["status"] == "VERIFIED"
    assert r_why["parts"]["calculation"]["status"] == "VERIFIED"
    assert r_why["parts"]["explanation"]["status"] == "ABSTAIN"

    r_miss = execute_variance_analysis(
        VarianceRequest(market="VN_HOSE", ticker="FPT", metric_id="revenue", prior_period="FY2021", current_period="FY2024", require_explanation=True),
        vn_provider=_StubVn(),
    )
    assert r_miss["status"] == "ABSTAIN"
    assert r_miss["parts"]["operands"]["status"] == "ABSTAIN"
    assert r_miss["parts"]["calculation"]["status"] == "ABSTAIN"
