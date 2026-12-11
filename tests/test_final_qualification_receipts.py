from __future__ import annotations

import subprocess
import sys

import pytest

from scripts.run_m39_offline_abc_replay import _conclusion_rubric, paired_changes, reconcile_archived_row
from src.evaluation.qualification_receipts import (
    QualificationQuestion,
    freeze_predictions,
    judge_predictions,
    question_inputs,
    write_rows,
)


def _roster():
    return tuple(QualificationQuestion(id=key, suite="dry_run", question=f"Explain {key}", issuer="Issuer")
                 for key in ("one", "two"))


def _predictions(roster):
    return [{"id": item.id, "suite": item.suite, "question": item.question, "status": "VERIFIED",
             "answer": item.id, "route": "bounded_recovery", "evidence": ["document#p0"], "calculations": []}
            for item in roster]


def test_prediction_bytes_stay_fixed_when_gold_is_permuted(tmp_path):
    roster = _roster()
    prediction = tmp_path / "predictions.jsonl"
    digest = freeze_predictions(prediction, _predictions(roster), roster)
    prior_bytes = prediction.read_bytes()
    labels = {("dry_run", "one"): "one", ("dry_run", "two"): "two"}
    swapped = {("dry_run", "one"): "two", ("dry_run", "two"): "one"}

    def score(reference, suffix):
        return judge_predictions(prediction, roster,
                                 label_loader=lambda: reference,
                                 judge=lambda row, label: {"correct": row["answer"] == label},
                                 destination=tmp_path / f"judgments-{suffix}.jsonl")

    correct = score(labels, "original")
    reversed_labels = score(swapped, "swapped")
    assert sum(row["correct"] for row in correct) == 2
    assert sum(row["correct"] for row in reversed_labels) == 0
    assert all(row["prediction_sha256"] == digest for row in [*correct, *reversed_labels])
    assert prediction.read_bytes() == prior_bytes
    rows = [dict(row, status="VERIFIED", rubric="same", label_sha256="fp") for row in correct]
    regressed = [dict(row, correct=False) for row in rows]
    assert paired_changes(rows, regressed)["right_to_wrong"] == ["one", "two"]


def test_single_changed_byte_stops_before_label_loader(tmp_path):
    path = tmp_path / "predictions.jsonl"
    roster = _roster()
    freeze_predictions(path, _predictions(roster), roster)
    path.write_bytes(path.read_bytes().replace(b'"answer":"one"', b'"answer":"bad"'))
    with pytest.raises(ValueError, match="prediction digest mismatch"):
        judge_predictions(path, roster, label_loader=lambda: pytest.fail("opened gold before digest"),
                          judge=lambda *_: {}, destination=tmp_path / "judgments.jsonl")


def test_roster_rejects_duplicate_ids_gold_fields_and_missing_predictions(tmp_path):
    path = tmp_path / "questions.jsonl"
    q = _roster()[0].model_dump()
    write_rows(path, (q, q))
    with pytest.raises(ValueError, match="duplicate"):
        question_inputs(path)
    labeled = tmp_path / "labeled.jsonl"
    write_rows(labeled, (dict(q, answer="secret answer"),))
    with pytest.raises(ValueError, match="Extra inputs"):
        question_inputs(labeled)
    with pytest.raises(ValueError, match="prediction IDs"):
        freeze_predictions(tmp_path / "predictions.jsonl", [], _roster())


def test_isolated_prediction_process_cannot_open_gold(tmp_path):
    roster = tmp_path / "questions.jsonl"
    write_rows(roster, (q.model_dump() for q in _roster()))
    gold = tmp_path / "labels.json"
    gold.write_text('{"one":"gold"}', encoding="ascii")
    code = """
import sys
from pathlib import Path
from src.evaluation.qualification_receipts import question_inputs, restrict_prediction_reads
root, inputs, labels = (Path(p) for p in sys.argv[1:])
restrict_prediction_reads(root, allowed_files=(inputs,), allowed_roots=())
assert len(question_inputs(inputs)) == 2
try:
    labels.read_text()
except PermissionError:
    pass
else:
    raise AssertionError("predictor opened labels")
"""
    subprocess.run([sys.executable, "-c", code, str(tmp_path), str(roster), str(gold)], check=True)


def test_legacy_reconciliation_requires_the_actual_pdf_span():
    class Pages:
        def get(self, doc, page):
            return "Other details. Correct quoted result." if doc == "A" and page == 0 else None

    row = {"id": "a", "ticker": "AA", "status": "VERIFIED", "answer": "Correct quoted result. [Source 1]",
           "cited_pages": ["A#p0", 0, "B#p0", "A#p9", False]}
    receipt = reconcile_archived_row(row, "A", Pages())
    assert [r["state"] for r in receipt["references"]] == [
        "opened", "opened", "wrong_document", "page_unavailable", "invalid_locator",
    ]
    assert receipt["verbatim_bindings"][0]["quote"] == "Correct quoted result."
    assert receipt["receipt_state"] == "insufficient_receipt"
    faux = reconcile_archived_row(dict(row, answer="Synthesized $5 million", cited_pages=["A#p0"]), "A", Pages())
    assert faux["verbatim_bindings"] == []


def test_numbers_in_supporting_text_do_not_count_as_verified_conclusion():
    claim = {"type": "calculation", "status": "SUPPORTED", "statement": "Coverage is 8.2x.",
             "calculation_id": "calc", "source_ids": ["ev"]}
    row = {"id": "r", "question": "What was FY2025 interest coverage?", "status": "VERIFIED",
           "answer": "Coverage is 8.2x. [Source 1]\nThe comparison was 19.3x.",
           "sources": [{"id": "ev", "document": "A", "page": 1}], "verification": {"claims": [claim]}}
    label = {"reference": "Coverage is 19.3x.", "reasoning_type": "Quantitative",
             "gold_disputed": False, "gold_locators": ["A#p0"]}
    result = _conclusion_rubric(row, label)
    assert result["numeric_conclusion_match"] is False and result["correct"] is False
