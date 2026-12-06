"""M23 tests: zero-label blind eval CLI, exposure overlap rejection, SHA-256 tamper guard & study runner."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.run_blind_eval import run_blind_predict, score_blind_predictions
from scripts.run_credit_review_study import record_study_session, summarize_study_ledger


def test_blind_eval_rejects_exposed_and_sealed_issuers_and_labels(tmp_path: Path) -> None:
    # 1. Exposed VN issuer rejected
    q_exposed = tmp_path / "exposed.json"
    q_exposed.write_text(json.dumps([{
        "case_id": "b1",
        "category": "lookup",
        "question": "MSN FY2024 revenue?",
        "issuer_ids": ["VN_HOSE:MSN"],
        "market": "VN_HOSE",
    }]), encoding="utf-8")
    with pytest.raises(ValueError, match="overlaps exposed or sealed"):
        run_blind_predict(questions_path=q_exposed, out_path=tmp_path / "out1.json")

    # 2. Sealed VN issuer SAB rejected
    q_sealed = tmp_path / "sealed.json"
    q_sealed.write_text(json.dumps([{
        "case_id": "b2",
        "category": "lookup",
        "question": "SAB FY2024 revenue?",
        "issuer_ids": ["VN_HOSE:SAB"],
        "market": "VN_HOSE",
    }]), encoding="utf-8")
    with pytest.raises(ValueError, match="overlaps exposed or sealed"):
        run_blind_predict(questions_path=q_sealed, out_path=tmp_path / "out2.json")

    # 3. Sealed SEC issuer PFGC rejected
    q_pfgc = tmp_path / "pfgc.json"
    q_pfgc.write_text(json.dumps([{
        "case_id": "b3",
        "category": "lookup",
        "question": "PFGC FY2024 revenue?",
        "issuer_ciks": [1618673],
        "market": "US_SEC",
    }]), encoding="utf-8")
    with pytest.raises(ValueError, match="overlaps exposed or sealed"):
        run_blind_predict(questions_path=q_pfgc, out_path=tmp_path / "out3.json")

    # 4. Label-contaminated question file rejected
    q_labeled = tmp_path / "labeled.json"
    q_labeled.write_text(json.dumps([{
        "case_id": "b4",
        "category": "lookup",
        "question": "Fresh Corp FY2025 revenue?",
        "issuer_ids": ["US_SEC:0009999999"],
        "market": "US_SEC",
        "gold_answer": "$100M",
    }]), encoding="utf-8")
    with pytest.raises(ValueError, match="must be label-free"):
        run_blind_predict(questions_path=q_labeled, out_path=tmp_path / "out4.json")


def test_blind_eval_zero_label_commit_tamper_detection_and_g6_wilson_gate(tmp_path: Path) -> None:
    # Build 80 fresh disjoint blind questions (no labels file exists yet!)
    questions = [
        {
            "case_id": f"fresh_{i:03d}",
            "category": "lookup" if i < 75 else "unanswerable",
            "question": f"Fresh issuer {i} FY2025 disclosed metric?",
            "issuer_ids": [f"US_SEC:{9000000000 + i:010d}"],
            "market": "US_SEC",
        }
        for i in range(80)
    ]
    q_path = tmp_path / "blind_80.json"
    q_path.write_text(json.dumps(questions), encoding="utf-8")
    pred_path = tmp_path / "preds.json"

    def _stub_runner(q, *, mode: str):
        if q.category == "unanswerable":
            return {"status": "ABSTAIN", "answer": "", "sources": [], "executed_reader": "pre_gate", "llm_calls": 0}
        return {"status": "VERIFIED", "answer": "USD 100M [Source 1]", "sources": [{"document": "DOC", "page": 1}], "executed_reader": mode, "llm_calls": 0}

    receipt = run_blind_predict(questions_path=q_path, out_path=pred_path, mode="hybrid", runner_fn=_stub_runner)
    committed_sha = receipt["predictions_sha256"]
    assert receipt["question_count"] == 80

    labels = [
        {
            "case_id": f"fresh_{i:03d}",
            "answerable": i < 75,
            "correct_and_supported": i < 75,
            "critical_issuer_period_or_scope_error": False,
        }
        for i in range(80)
    ]
    lbl_path = tmp_path / "labels.json"
    lbl_path.write_text(json.dumps(labels), encoding="utf-8")

    # 1. Valid scoring passes G6 gate (75/80 = 93.75% coverage, 0/75 errors -> Wilson 95% upper bound <= 5%)
    scored = score_blind_predictions(predictions_path=pred_path, expected_predictions_sha256=committed_sha, labels_path=lbl_path)
    assert scored["g6_release_risk_gate"] == "PASS"
    assert scored["answerable_accuracy_pct"] == 100.0
    assert scored["negative_safe_refused"] == 5

    # 2. Tamper one prediction after commit -> MUST raise ValueError!
    tampered = json.loads(pred_path.read_text(encoding="utf-8"))
    tampered["predictions"]["fresh_000"]["answer"] = "TAMPERED"
    pred_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="tamper/mismatch"):
        score_blind_predictions(predictions_path=pred_path, expected_predictions_sha256=committed_sha, labels_path=lbl_path)


def test_credit_review_study_unmeasured_guard_and_median_time_saved(tmp_path: Path) -> None:
    ledger = tmp_path / "study.jsonl"
    # Empty ledger -> strictly unmeasured
    empty_sum = summarize_study_ledger(ledger)
    assert empty_sum["status"] == "unmeasured"
    assert empty_sum["practitioner_runs_completed"] == 0
    assert empty_sum["median_time_saved_pct"] is None

    # Simulated dry-run records MUST NOT pollute real practitioner summary!
    record_study_session(
        ledger_path=ledger, analyst_id="sim_1", case_id="msn_fy24", market="VN_HOSE",
        arm="manual_pdf_and_excel", elapsed_minutes=40.0, reopen_checks_passed=3, reopen_checks_total=3,
        reviewer_verdict="accepted", is_simulated=True,
    )
    record_study_session(
        ledger_path=ledger, analyst_id="sim_1", case_id="msn_fy24", market="VN_HOSE",
        arm="fisco_credit_review_workflow", elapsed_minutes=18.0, reopen_checks_passed=3, reopen_checks_total=3,
        reviewer_verdict="accepted", is_simulated=True,
    )
    real_only = summarize_study_ledger(ledger, include_simulated=False)
    assert real_only["status"] == "unmeasured"
    assert real_only["practitioner_runs_completed"] == 0
    assert real_only["simulated_runs_present"] == 2

    # Dry-run summary computes exact 55.0% time reduction cleanly
    dry = summarize_study_ledger(ledger, include_simulated=True)
    assert dry["status"] == "measured_simulated_dry_run"
    assert dry["median_time_saved_pct"] == 55.0
    assert dry["target_met"] is True
