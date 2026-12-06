"""M19 tests: Grounded Grader V2 numeric, rounding, qualitative, provenance, and M6 immutability."""

from __future__ import annotations

import json

from scripts.financebench_dev_pack import M6_GRADER
from src.evaluation.filing_dev import grader_fingerprint
from src.evaluation.grounded_grader_v2 import judge_grounded_v2


def _mock_result(answer: str, *, doc: str = "DOC_2022_10K", page_1based: int = 10, status: str = "VERIFIED") -> dict:
    return {
        "status": status,
        "answer": answer,
        "sources": [{"id": "ev_1", "document": doc, "page": page_1based}],
        "verification": {
            "claims": [
                {"status": "SUPPORTED", "source_ids": ["ev_1"], "statement": answer},
            ]
        },
    }


def _mock_label(question: str, gold: str, *, doc: str = "DOC_2022_10K", page_0based: int = 9) -> dict:
    return {
        "question": question,
        "answer": gold,
        "evidence": [{"doc_name": doc, "evidence_page_num": page_0based}],
    }


def test_m6_frozen_grader_fingerprint_remains_untouched() -> None:
    assert grader_fingerprint() == M6_GRADER


def test_v2_scores_mn_bn_ratios_and_rounding_separately() -> None:
    locs_ok = [{"printed_value_or_span_found": True}]

    # 1. $2,018mn vs USD 2,018 million -> exact match!
    r1 = judge_grounded_v2(
        _mock_label("Adjusted EBITDA?", "AMCOR's Adj. EBITDA was $2,018mn in FY 2023"),
        _mock_result("Amcor reported adjusted EBITDA of USD 2,018 million for FY2023. [Source 1]"),
        reopenable_locations=locs_ok,
    )
    assert r1["passed"] is True and r1["verdict"] == "grounded_exact"

    # 2. Money + percent on same line: USD 2,544 million (-5.11%) vs $2.5bn -> rounding equivalent (does not grab -5.11%!)
    r2 = judge_grounded_v2(
        _mock_label("Debt increase?", "No. Microsoft decreased its debt by $2.5bn in FY 2023 vs FY 2022."),
        _mock_result("No. Microsoft decreased total balance-sheet debt by USD 2,544 million (-5.11%). [Source 1]"),
        reopenable_locations=locs_ok,
    )
    assert r2["passed"] is True and r2["verdict"] == "grounded_rounding_or_format_equivalent"

    # 3. Bare dimensionless ratio (3.46)
    r3 = judge_grounded_v2(
        _mock_label("Inventory turnover?", "3.46"),
        _mock_result("Nike's inventory turnover ratio was 3.46 for FY2021. [Source 1]"),
        reopenable_locations=locs_ok,
    )
    assert r3["passed"] is True and r3["verdict"] == "grounded_exact"

    # 4. Printed 1,615.9 million vs rounded $1616.00 (requested_scale="million")
    r4 = judge_grounded_v2(
        _mock_label("Net AR in USD millions?", "$1616.00"),
        _mock_result("Amcor reported net AR of USD 1,615.9 million for FY2020. [Source 1]"),
        requested_scale="million",
        reopenable_locations=locs_ok,
    )
    assert r4["passed"] is True and r4["verdict"] == "grounded_rounding_or_format_equivalent"


def test_v2_enforces_mandatory_provenance_and_blocks_wrong_polarity() -> None:
    # Unreopenable source MUST fail even if answer text is exact!
    r_unloc = judge_grounded_v2(
        _mock_label("Inventory turnover?", "3.46"),
        _mock_result("Nike's inventory turnover ratio was 3.46 for FY2021. [Source 1]"),
        reopenable_locations=[{"printed_value_or_span_found": False}],
    )
    assert r_unloc["passed"] is False and r_unloc["verdict"] == "unlocated_source"

    # Wrong polarity MUST fail!
    r_pol = judge_grounded_v2(
        _mock_label("Debt increase?", "No. Microsoft decreased its debt by $2.5bn."),
        _mock_result("Yes. Microsoft increased debt by USD 2,544 million. [Source 1]"),
        reopenable_locations=[{"printed_value_or_span_found": True}],
    )
    assert r_pol["passed"] is False and r_pol["verdict"] == "polarity_mismatch"


def test_v2_qualitative_rubric_and_mock_blind_llm_judge() -> None:
    locs_ok = [{"printed_value_or_span_found": True}]
    # Qualitative securities list match
    r_sec = judge_grounded_v2(
        _mock_label(
            "Which debt securities?",
            "Registered on NYSE: -1.500% Notes due 2026 (MMM26) -1.750% Notes due 2030 (MMM30)",
        ),
        _mock_result("3M lists 1.500% Notes due 2026 MMM26; 1.750% Notes due 2030 MMM30 on NYSE. [Source 1]"),
        reopenable_locations=locs_ok,
    )
    assert r_sec["passed"] is True and r_sec["verdict"] == "grounded_qualitative_verified"

    # Blind LLM judge flags gold arithmetic defect cleanly
    def _mock_judge(sys_p: str, usr_p: str) -> str:
        return json.dumps({"verdict": "GOLD_LABEL_DEFECT", "reason": "700 * 10% = 70, not 77.78"})

    r_def = judge_grounded_v2(
        _mock_label("Expected future payment in USD million?", "77.78"),
        _mock_result("Remaining expected future payment is USD 70.00 million (700 * (1 - 90%)). [Source 1]"),
        requested_scale="million",
        reopenable_locations=locs_ok,
        llm_judge_fn=_mock_judge,
    )
    assert r_def["passed"] is False
    assert r_def["verdict"] == "gold_label_defect_disclosed"
