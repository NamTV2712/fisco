"""M34 regression suite: strict evaluator booleans/ranks, hardened blind CLI (JSONL + SEC/VN mount + uncited display risk),
Excel zero/negative prior & %/pp/bps formulas, pure Decimal CAGR precision, AST depth/node bounds, and unified budget tracking.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from scripts.run_blind_eval import load_blind_questions, run_blind_predict, score_blind_predictions
from src.evaluation.ragas_eval import (
    score_answer_relevancy,
    score_context_precision,
    score_context_recall,
    score_faithfulness,
)
from src.runtime.credit_review_memo import (
    CreditReviewMetricRow,
    CreditReviewRequest,
    build_credit_review_memo,
    export_credit_review_workbook,
)
from src.runtime.evidence_gated_llm_reader import (
    FRACTIONAL_POWER_PRECISION_POLICY,
    LLMBudgetTracker,
    _safe_eval_decimal,
)


def test_ragas_strict_bool_and_rank_validation_rejects_string_false_and_bad_ranks() -> None:
    # String "false" MUST NOT be coerced via bool("false") == True!
    llm_faith = lambda _s, _u: json.dumps({
        "statements": [
            {"statement": "Revenue was $100M", "supported": True},
            {"statement": "Bad string verdict", "supported": "false"},
        ]
    })
    f = score_faithfulness(question="Q", answer="A", contexts=["Revenue was $100M"], llm=llm_faith)
    assert f["supported"] == 1 and f["total"] == 1 and f["invalid_verdict_count"] == 1

    llm_cp = lambda _s, _u: json.dumps({
        "verdicts": [
            {"rank": 1, "relevant": True},
            {"rank": 1, "relevant": False},   # duplicate rank
            {"rank": 99, "relevant": True},   # out-of-range rank
            {"rank": 2, "relevant": "true"},  # non-bool verdict
        ]
    })
    cp = score_context_precision(question="Q", ground_truth="GT", contexts=["c1", "c2"], llm=llm_cp)
    assert cp["duplicate_rank_count"] == 1
    assert cp["out_of_range_rank_count"] == 1
    assert cp["invalid_verdict_count"] >= 1

    llm_cr = lambda _s, _u: json.dumps({
        "statements": [
            {"statement": "s1", "attributed": True},
            {"statement": "s2", "attributed": "false"},
        ]
    })
    cr = score_context_recall(question="Q", ground_truth="GT", contexts=["c1"], llm=llm_cr)
    assert cr["attributed"] == 1 and cr["total"] == 1 and cr["invalid_verdict_count"] == 1

    llm_ar = lambda _s, _u: json.dumps({"noncommittal": "false", "generated_questions": ["Q1"]})
    ar = score_answer_relevancy(question="Q", answer="A", llm=llm_ar, embed_fn=lambda _: [1.0, 0.0])
    assert ar["invalid_verdict_count"] == 1 and ar["score"] == 0.0


def test_blind_cli_multiline_jsonl_strict_bool_displayed_conclusion_and_unmounted_error(tmp_path: Path) -> None:
    # 1. Multi-line JSONL starting with '{' MUST parse cleanly!
    q_jsonl = tmp_path / "blind.jsonl"
    q_jsonl.write_text(
        json.dumps({"case_id": "b1", "category": "lookup", "market": "US_SEC", "issuer_ids": ["US_SEC:0009999991"], "question": "What was Acme FY2024 revenue?"})
        + "\n"
        + json.dumps({"case_id": "b2", "category": "lookup", "market": "VN_HOSE", "issuer_ids": ["VN_HOSE:ZZZ"], "question": "Doanh thu 2024 cua ZZZ?"})
        + "\n",
        encoding="utf-8",
    )
    qs, _ = load_blind_questions(q_jsonl)
    assert [q.case_id for q in qs] == ["b1", "b2"]

    # 2. Unmounted corpus MUST fail closed with ValueError (not silently emit fake ABSTAINs!)
    with pytest.raises(ValueError, match="not mounted"):
        run_blind_predict(questions_path=q_jsonl, out_path=tmp_path / "pred_fail.json", mode="deterministic")

    # 3. Predict with injected runner: b1 displays a financial conclusion WITH status=ABSTAIN & no citations -> MUST count in release risk!
    def _runner(q, *, mode: str):
        if q.case_id == "b1":
            return {"status": "ABSTAIN", "answer": "Acme revenue was $500 million.", "sources": []}
        return {"status": "VERIFIED", "answer": "ZZZ revenue was 100 tỷ VND.", "sources": [{"id": "s1"}]}

    pred_path = tmp_path / "preds.json"
    receipt = run_blind_predict(questions_path=q_jsonl, out_path=pred_path, runner_fn=_runner)

    # 4. Score with JSONL labels containing a string "false" verdict -> counted as invalid & worst-case G6 error!
    lbl_jsonl = tmp_path / "labels.jsonl"
    lbl_jsonl.write_text(
        json.dumps({"case_id": "b1", "answerable": True, "correct_and_supported": True, "critical_issuer_period_or_scope_error": False})
        + "\n"
        + json.dumps({"case_id": "b2", "answerable": True, "correct_and_supported": "true", "critical_issuer_period_or_scope_error": False})
        + "\n",
        encoding="utf-8",
    )
    sc = score_blind_predictions(
        predictions_path=pred_path,
        expected_predictions_sha256=receipt["predictions_sha256"],
        labels_path=lbl_jsonl,
    )
    assert sc["uncited_released_count"] == 1
    assert sc["refusal_status_with_displayed_conclusion_count"] == 1
    assert sc["released_total"] == 2
    assert sc["released_errors"] == 1
    assert sc["missing_or_invalid_verdict_count"] == 1
    assert sc["g6_release_risk_gate"] == "FAIL"

    # 5. Tampering with committed predictions MUST raise ValueError!
    tampered = json.loads(pred_path.read_text(encoding="utf-8"))
    tampered["predictions"]["b2"]["answer"] = "TAMPERED"
    pred_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="tamper|mismatch"):
        score_blind_predictions(
            predictions_path=pred_path,
            expected_predictions_sha256=receipt["predictions_sha256"],
            labels_path=lbl_jsonl,
        )


def test_credit_review_excel_zero_and_negative_base_and_pp_bps(tmp_path: Path) -> None:
    req = CreditReviewRequest(
        market="US_SEC", issuer="TESTCO", prior_period="FY2023", current_period="FY2024",
        knowledge_as_of="2025-05-01", language="en",
    )
    rows = (
        CreditReviewMetricRow(metric_id="rev", label="Zero-Base Revenue", prior_value="0", current_value="500", unit="USD million", scope="consolidated", status="VERIFIED"),
        CreditReviewMetricRow(metric_id="ni", label="Negative-Base Net Income", prior_value="-100", current_value="200", unit="USD million", scope="consolidated", status="VERIFIED"),
        CreditReviewMetricRow(metric_id="gm", label="Gross Margin", prior_value="25.50", current_value="27.25", unit="%", scope="consolidated", status="VERIFIED"),
    )
    memo = build_credit_review_memo(req, rows)
    out = tmp_path / "m34_memo.xlsx"
    export_credit_review_workbook(memo, out)
    ws = openpyxl.load_workbook(out, data_only=False)["Credit_Review_Memo"]
    # Zero & negative monetary base: exact absolute delta kept, pct delta shows explicit N/A (NEVER 0.00%!)
    assert ws["E11"].value == "=D11-C11"
    assert '"N/A (prior=0)"' in str(ws["F11"].value)
    assert '"N/A (negative prior)"' in str(ws["F12"].value)
    # Percentage metric: E = pp delta, F = bps delta
    assert ws["E13"].value == "=D13-C13"
    assert ws["F13"].value == "=(D13-C13)*100"


def test_pure_decimal_cagr_precision_ast_depth_bounds_and_unified_budget() -> None:
    assert "decimal_28digit" in FRACTIONAL_POWER_PRECISION_POLICY
    # Independent reference: (150/100)^(1/3) - 1 = 0.144714242553...
    cagr = _safe_eval_decimal("(150 / 100) ** (1 / 3) - 1")
    assert cagr is not None
    assert abs(cagr - Decimal("0.144714242553")) < Decimal("0.000000001")

    # Deeply nested AST (>12 depth) MUST be blocked cleanly
    deep_expr = "1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + (1 + 1))))))))))))"
    assert _safe_eval_decimal(deep_expr) is None

    # Unified shared_parent budget cap across arms + cache_hit = $0
    parent = LLMBudgetTracker(max_usd=Decimal("0.01"))
    arm_a = LLMBudgetTracker(max_usd=Decimal("0.05"), shared_parent=parent)
    arm_b = LLMBudgetTracker(max_usd=Decimal("0.05"), shared_parent=parent)
    assert parent.input_cost_per_million_usd == Decimal("0.33")
    assert parent.output_cost_per_million_usd == Decimal("0.71")
    arm_a.record(0, 0, cache_hit=True)
    assert parent.spent_usd == Decimal("0") and parent.cache_hits == 1
    arm_a.record(20_000, 5_000, cache_hit=False)  # ~$0.01015 -> exhausts shared parent $0.01 cap!
    assert not arm_b.can_spend(1000, 500)
