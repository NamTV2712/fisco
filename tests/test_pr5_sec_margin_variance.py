"""PR5 acceptance tests: SEC frozen-filing margin-change reader, conditional applicability gate, and first-stop-stage diagnostics."""

from __future__ import annotations

from src.runtime.sec_frozen_variance import (
    detect_sec_margin_variance_question,
    try_answer_frozen_sec_margin_variance,
)


def test_pr5_amcor_improving_gross_margin_profile_declines_84_bps() -> None:
    q = "Does AMCOR have an improving gross margin profile as of FY2023? If gross margin is not a useful metric for a company like this, then state that and explain why."
    spec = detect_sec_margin_variance_question(q)
    assert spec is not None
    assert spec.metric_id == "gross_margin"
    assert spec.intent_kind == "profile_trend"
    assert spec.has_applicability_condition is True

    chunks = [
        {
            "doc_name": "AMCOR_2023_10K",
            "page_number": 49,
            "chunk_id": "amcor_p49_c0",
            "text": (
                "Amcor plc and Subsidiaries\nConsolidated Statements of Income\n"
                "For the years ended June 30, 2023 2022 2021\n"
                "Net sales $ 14,694 $ 14,544 $ 12,861\n"
                "Cost of sales (11,969) (11,724) (10,129)\n"
                "Gross profit 2,725 2,820 2,732\n"
            ),
        }
    ]
    res = try_answer_frozen_sec_margin_variance(q, chunks)
    assert res is not None
    assert res["status"] == "VERIFIED"
    assert res["conditional_metric_applicable"] is True
    assert res["change"]["direction"] == "decrease"
    assert res["change"]["delta_bps"] == -84
    assert res["answer"].startswith("**No.**")
    assert len(res["sources"]) == 2


def test_pr5_conditional_gate_blocks_gross_and_operating_margin_for_financial_institution() -> None:
    amex_chunks = [
        {
            "doc_name": "AMERICANEXPRESS_2022_10K",
            "page_number": 95,
            "chunk_id": "amex_p95_c0",
            "text": (
                "CONSOLIDATED STATEMENTS OF INCOME\n"
                "Year Ended December 31 (Millions) 2022 2021 2020\n"
                "Non-interest revenues\nDiscount revenue $ 30,739 $ 24,563 $ 19,435\n"
                "Interest income\nInterest on loans 11,967 8,850 9,779\n"
                "Total expenses 41,095 33,110 27,061\n"
                "Pretax income 9,585 10,689 4,296\n"
            ),
        }
    ]
    q_gm = "What drove gross margin change as of the FY2022 for American Express? If gross margin is not a useful metric for a company like this, then please state that and explain why."
    r_gm = try_answer_frozen_sec_margin_variance(q_gm, amex_chunks)
    assert r_gm is not None
    assert r_gm["status"] == "VERIFIED"
    assert r_gm["conditional_metric_applicable"] is False
    assert "not" in r_gm["answer"].casefold()

    q_om = "Does AMEX have an improving operating margin profile as of 2022? If operating margin is not a useful metric for a company like this, then state that and explain why."
    r_om = try_answer_frozen_sec_margin_variance(q_om, amex_chunks)
    assert r_om is not None
    assert r_om["status"] == "VERIFIED"
    assert r_om["conditional_metric_applicable"] is False


def test_pr5_3m_operating_margin_change_and_verified_driver_bridge() -> None:
    q = "What drove operating margin change as of FY2022 for 3M? If operating margin is not a useful metric for a company like this, then please state that and explain why."
    chunks = [
        {
            "doc_name": "3M_2022_10K",
            "page_number": 26,
            "chunk_id": "mmm_p26_c0",
            "text": (
                "RESULTS OF OPERATIONS\nOperating Expenses:\n"
                "(Percent of net sales) 2022 2021 Change\n"
                "Cost of sales 56.2 % 53.2 % 3.0 %\n"
                "Selling, general and administrative expenses (SG&A) 26.5 20.4 6.1\n"
                "Gain on business divestitures (8.0) - (8.0)\n"
                "Operating income margin 19.1 % 20.8 %\n"
            ),
        },
        {
            "doc_name": "3M_2022_10K",
            "page_number": 26,
            "chunk_id": "mmm_p26_c1",
            "text": (
                "SG&A, measured as a percent of sales, increased in 2022 when compared to the same period last year. "
                "SG&A was impacted by increased special item costs for significant litigation primarily related to "
                "Combat Arms Earplugs litigation resulting in a 2022 charge of $1.2 billion and PFAS exit impairment costs."
            ),
        },
    ]
    res = try_answer_frozen_sec_margin_variance(q, chunks)
    assert res is not None
    assert res["status"] == "VERIFIED"
    assert res["change"]["delta_bps"] == -170
    assert len(res["management_explanations"]) >= 1
    assert "Combat Arms Earplugs" in res["answer"]
