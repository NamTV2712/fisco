"""WP0 tests: independent blinded filing-level adjudication protocol."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from src.evaluation.filing_adjudication import (
    ADJUDICATION_PROTOCOL_VERSION,
    FROZEN_M6_GRADER_SHA256,
    FROZEN_V2_GRADER_SHA256,
    AdjudicationJudgment,
    BenchmarkDiscrepancy,
    FilingCitation,
    RubricAssessment,
    export_review_package,
    reconcile_adjudications,
    select_dispute_cases,
    validate_review_package,
    verify_frozen_scorers,
)
from src.evaluation.qualification_receipts import QualificationQuestion, freeze_predictions, write_rows


def _pass_rubric(**overrides) -> RubricAssessment:
    base = {
        "answer_relevance": "PASS",
        "entity": "PASS",
        "period": "PASS",
        "financial_definition": "PASS",
        "numerical_accuracy": "PASS",
        "completeness": "PASS",
        "citation_support": "PASS",
        "interpretation": "PASS",
        "reporting_integrity": "PASS",
    }
    base.update(overrides)
    return RubricAssessment(**base)


def _sample_roster() -> tuple[QualificationQuestion, ...]:
    return (
        QualificationQuestion(id="case_01", suite="financebench_dev60", question="What was FY2022 operating margin?", issuer="Alpha Corp"),
        QualificationQuestion(id="case_02", suite="financebench_validation45", question="List FY2022 acquisitions.", issuer="Beta Inc"),
        QualificationQuestion(id="case_03", suite="financebench_validation45", question="Did FY2022 revenue grow?", issuer="Gamma LLC"),
        QualificationQuestion(id="case_04", suite="financebench_dev60", question="What was FY2022 gross margin?", issuer="Delta Bank"),
    )


def _sample_predictions(roster: tuple[QualificationQuestion, ...]) -> list[dict]:
    return [
        {
            "id": q.id,
            "suite": q.suite,
            "question": q.question,
            "issuer": q.issuer,
            "status": "VERIFIED",
            "measurement": "EXECUTED",
            "answer": f"Grounded answer for {q.issuer}.",
            "sources": [{"id": "s1", "document": f"{q.issuer}_10K", "page": 42, "value": "123"}],
            "calculations": [{"id": "c1", "expression": "100 / 1000", "result": "0.10"}],
            "verification": {"claims": [{"id": "cl1", "status": "SUPPORTED", "source_ids": ["s1"]}]},
        }
        for q in roster
    ]


def _make_judgment(
    item,
    *,
    verdict="PASS",
    passed=True,
    rubric=None,
    reviewer_kind="ai_independent_primary",
    reviewer_id="rev-agent-1",
    needs_secondary_review=False,
    non_applicable_explained=False,
    equivalent_location_accepted=False,
    **overrides,
) -> AdjudicationJudgment:
    data = {
        "review_id": item.review_id,
        "prediction_sha256": item.prediction_sha256,
        "question_sha256": item.question_sha256,
        "reviewer_id": reviewer_id,
        "reviewer_kind": reviewer_kind,
        "protocol_version": ADJUDICATION_PROTOCOL_VERSION,
        "independent_filing_answer": "Independent answer derived directly from filing.",
        "filing_citations": [
            FilingCitation(document=f"{item.issuer}_10K", page_1based=42, quote_or_cell="Operating income 100")
        ],
        "source_fingerprints": {f"{item.issuer}_10K": "a" * 64},
        "rubric": rubric or _pass_rubric(),
        "verdict": verdict,
        "passed": passed,
        "needs_secondary_review": needs_secondary_review,
        "rationale": "Checked directly against filing statements.",
        "non_applicable_explained": non_applicable_explained,
        "equivalent_location_accepted": equivalent_location_accepted,
    }
    data.update(overrides)
    return AdjudicationJudgment(**data)


def test_frozen_scorers_remain_unchanged():
    hashes = verify_frozen_scorers()
    assert hashes["v2_grader_sha256"] == FROZEN_V2_GRADER_SHA256
    assert hashes["m6_grader_sha256"] == FROZEN_M6_GRADER_SHA256


def test_export_review_package_is_blinded_deterministic_and_leaves_predictions_untouched(tmp_path):
    roster = _sample_roster()
    pred_path = tmp_path / "predictions.jsonl"
    pred_sha = freeze_predictions(pred_path, _sample_predictions(roster), roster)
    before_bytes = pred_path.read_bytes()

    items_a, keys_a = export_review_package(pred_path, roster, output_dir=tmp_path / "pkg_a")
    items_b, keys_b = export_review_package(pred_path, roster, output_dir=tmp_path / "pkg_b")

    assert pred_path.read_bytes() == before_bytes
    assert [i.review_id for i in items_a] == [i.review_id for i in items_b]
    assert [k.id for k in keys_a] == [k.id for k in keys_b]
    assert all(i.prediction_sha256 == pred_sha for i in items_a)
    pkg_text = (tmp_path / "pkg_a" / "review-package.jsonl").read_text(encoding="utf-8")
    assert "financebench_dev60" not in pkg_text
    assert "financebench_validation45" not in pkg_text
    assert "case_01" not in pkg_text
    assert "grounded_exact" not in pkg_text


@pytest.mark.parametrize(
    "leak_patch",
    [
        {"gold_answer": "$123 million"},
        {"suite": "financebench_dev60"},
        {"verdict": "grounded_exact"},
        {"financebench_id": "financebench_id_00283"},
        {"answer": "This matches financebench_id_00283 from financebench_dev60."},
        {"answer": "Legacy scorer gave grounded_exact here."},
    ],
)
def test_review_package_validator_rejects_any_label_or_cohort_leakage(tmp_path, leak_patch):
    roster = _sample_roster()
    pred_path = tmp_path / "predictions.jsonl"
    freeze_predictions(pred_path, _sample_predictions(roster), roster)
    items, _ = export_review_package(pred_path, roster)
    leaked = items[0].model_dump()
    leaked.update(leak_patch)
    with pytest.raises(ValueError, match="Review package leakage detected"):
        validate_review_package([leaked])


def test_predictor_process_cannot_open_review_artifacts(tmp_path):
    roster = _sample_roster()
    q_path = tmp_path / "questions.jsonl"
    write_rows(q_path, (q.model_dump() for q in roster))
    for forbidden_name in ("review-package.jsonl", "review-key-map.json", "independent-review.jsonl", "dispute-review.jsonl"):
        (tmp_path / forbidden_name).write_text("{}\n", encoding="utf-8")
    code = """
import sys
from pathlib import Path
from src.evaluation.qualification_receipts import restrict_prediction_reads
root = Path(sys.argv[1])
restrict_prediction_reads(root, allowed_files=(root / "questions.jsonl",), allowed_roots=(root,))
for name in ("review-package.jsonl", "review-key-map.json", "independent-review.jsonl", "dispute-review.jsonl"):
    try:
        (root / name).read_text()
    except PermissionError:
        pass
    else:
        raise AssertionError(f"predictor opened {name}")
"""
    subprocess.run([sys.executable, "-c", code, str(tmp_path)], check=True)


def test_reconcile_rejects_stale_duplicate_missing_and_mismatched_judgments(tmp_path):
    roster = _sample_roster()
    pred_path = tmp_path / "predictions.jsonl"
    freeze_predictions(pred_path, _sample_predictions(roster), roster)
    items, keys = export_review_package(pred_path, roster)
    base = [_make_judgment(item) for item in items]

    # Missing judgment
    with pytest.raises(ValueError, match="Missing adjudications"):
        reconcile_adjudications(items, keys, base[:-1])

    # Duplicate judgment
    with pytest.raises(ValueError, match="Duplicate adjudication"):
        reconcile_adjudications(items, keys, [*base, base[0]])

    # Stale prediction hash
    stale = base[0].model_copy(update={"prediction_sha256": "0" * 64})
    with pytest.raises(ValueError, match="Stale or mismatched prediction_sha256"):
        reconcile_adjudications(items, keys, [stale, *base[1:]])

    # Mismatched question hash
    bad_q = base[0].model_copy(update={"question_sha256": "1" * 64})
    with pytest.raises(ValueError, match="Mismatched question_sha256"):
        reconcile_adjudications(items, keys, [bad_q, *base[1:]])

    # Mismatched protocol version
    bad_proto = base[0].model_copy(update={"protocol_version": "old-v0"})
    with pytest.raises(ValueError, match="Mismatched protocol_version"):
        reconcile_adjudications(items, keys, [bad_proto, *base[1:]])


@pytest.mark.parametrize(
    "defect_name,failed_field",
    [
        ("incorrect_list", "completeness"),
        ("reversed_conclusion", "interpretation"),
        ("wrong_period", "period"),
        ("wrong_unit", "numerical_accuracy"),
        ("incidental_numeric_match", "financial_definition"),
        ("unsupported_explanation", "citation_support"),
        ("missing_calculation", "completeness"),
    ],
)
def test_rubric_enforces_zero_on_all_synthetic_negative_controls(tmp_path, defect_name, failed_field):
    roster = _sample_roster()[:1]
    pred_path = tmp_path / "predictions.jsonl"
    freeze_predictions(pred_path, _sample_predictions(roster), roster)
    items, keys = export_review_package(pred_path, roster)
    item = items[0]
    failing_rubric = _pass_rubric(**{failed_field: "FAIL"})

    # Cannot mark passed=True when any criterion failed
    with pytest.raises(ValueError, match="failed criteria"):
        _make_judgment(item, verdict="PASS", passed=True, rubric=failing_rubric)

    # Valid FAIL judgment scores 0 and flags verified_but_incorrect
    j = _make_judgment(item, verdict="FAIL", passed=False, rubric=failing_rubric, rationale=f"Failed: {defect_name}")
    summary = reconcile_adjudications(items, keys, [j])
    assert summary["combined"]["independently_correct"] == 0
    assert summary["combined"]["verified_but_incorrect"] == 1


def test_dispute_secondary_review_equivalent_citation_unmeasured_and_discrepancy(tmp_path):
    roster = _sample_roster()
    preds = _sample_predictions(roster)
    preds[2]["measurement"] = "UNMEASURED"
    preds[3]["status"] = "PARTIAL"
    pred_path = tmp_path / "predictions.jsonl"
    freeze_predictions(pred_path, preds, roster)
    items, keys = export_review_package(pred_path, roster)
    by_suite_id = {k.id: next(i for i in items if i.review_id == k.review_id) for k in keys}

    # case_01: equivalent filing citation passes
    j1 = _make_judgment(by_suite_id["case_01"], equivalent_location_accepted=True)
    # case_02: disputed in primary, resolved PASS in secondary
    j2 = _make_judgment(
        by_suite_id["case_02"],
        verdict="DISPUTED",
        passed=False,
        needs_secondary_review=True,
        dispute_reason="Ambiguous acquisition date",
        rubric=_pass_rubric(completeness="FAIL"),
    )
    j2_sec = _make_judgment(
        by_suite_id["case_02"],
        verdict="PASS",
        passed=True,
        reviewer_kind="ai_independent_secondary",
        reviewer_id="rev-agent-2",
    )
    # case_03: UNMEASURED always scores 0 regardless
    j3 = _make_judgment(by_suite_id["case_03"], verdict="FAIL", passed=False, rubric=_pass_rubric(completeness="FAIL"))
    # case_04: PARTIAL status with non-applicable explanation passes and counts as partial_but_complete
    j4 = _make_judgment(
        by_suite_id["case_04"],
        verdict="PASS",
        passed=True,
        non_applicable_explained=True,
        rubric=_pass_rubric(numerical_accuracy="NOT_APPLICABLE"),
    )

    assert select_dispute_cases([j1, j2, j3, j4]) == [by_suite_id["case_02"].review_id]

    # Without secondary review, unresolved dispute scores 0
    unresolved = reconcile_adjudications(items, keys, [j1, j2, j3, j4])
    assert unresolved["combined"]["independently_correct"] == 2
    assert unresolved["combined"]["total"] == 4

    # With secondary resolution + documented benchmark discrepancy (never auto-awards)
    disc = BenchmarkDiscrepancy(
        review_id=by_suite_id["case_03"].review_id,
        prediction_sha256=by_suite_id["case_03"].prediction_sha256,
        filing_evidence_summary="Filing p.41 states $700M expected, 90% incurred -> $70M remaining.",
        filing_citations=[FilingCitation(document="Gamma_10Q", page_1based=41, quote_or_cell="$700 million ... 90%")],
        reference_discrepancy_notes="Benchmark reference computes 700/9 instead of 700*0.10.",
    )
    resolved = reconcile_adjudications(
        items, keys, [j1, j2, j3, j4], secondary_judgments=[j2_sec], discrepancies=[disc]
    )
    assert resolved["combined"]["independently_correct"] == 3
    assert resolved["combined"]["partial_but_complete"] == 1
    assert resolved["combined"]["benchmark_discrepancy_count"] == 1
    rec3 = next(r for r in resolved["records"] if r["id"] == "case_03")
    assert rec3["passed"] is False
    assert rec3["final_verdict"] == "UNMEASURED_ZERO"
    assert rec3["benchmark_discrepancy"]["auto_awarded_point"] is False
