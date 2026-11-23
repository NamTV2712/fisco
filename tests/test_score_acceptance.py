from __future__ import annotations

import hashlib
import json

import pytest

from scripts.score_acceptance_2026 import (
    _calculation_correct,
    _read_predictions,
    _typed_numeric_value_exact,
)
from src.retrieval.canonical_json import canonical_json_bytes, canonical_sha256


def _write_v2_receipt(path, *, complete: bool = True) -> None:
    answer = {"answer": "USD 10", "status": "VERIFIED"}
    prediction = {
        "type": "prediction",
        "case_id": "case-1",
        "answer": answer,
        "answer_sha256": canonical_sha256(answer),
    }
    prediction["prediction_sha256"] = canonical_sha256(prediction)
    record_hash = hashlib.sha256(canonical_json_bytes(prediction) + b"\n").hexdigest()
    rows = [
        {"type": "manifest", "schema": "filingscope-predictions-v2"},
        prediction,
    ]
    if complete:
        rows.append({
            "type": "complete",
            "case_count": 1,
            "case_ids_sha256": canonical_sha256(["case-1"]),
            "prediction_records_sha256": f"sha256:{record_hash}",
        })
    path.write_bytes(b"\n".join(canonical_json_bytes(row) for row in rows) + b"\n")


def test_read_predictions_accepts_complete_v2_receipt(tmp_path) -> None:
    path = tmp_path / "predictions.jsonl"
    _write_v2_receipt(path)

    manifest, predictions = _read_predictions(path, {"case-1"})

    assert manifest["schema"] == "filingscope-predictions-v2"
    assert predictions["case-1"]["answer"]["status"] == "VERIFIED"


def test_read_predictions_rejects_incomplete_v2_receipt(tmp_path) -> None:
    path = tmp_path / "predictions.jsonl"
    _write_v2_receipt(path, complete=False)

    with pytest.raises(ValueError, match="completion marker"):
        _read_predictions(path, {"case-1"})


def test_read_predictions_rejects_tampered_v2_prediction(tmp_path) -> None:
    path = tmp_path / "predictions.jsonl"
    _write_v2_receipt(path)
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    rows[1]["answer"]["answer"] = "USD 11"
    path.write_bytes(b"\n".join(canonical_json_bytes(row) for row in rows) + b"\n")

    with pytest.raises(ValueError, match="answer checksum"):
        _read_predictions(path, {"case-1"})


def test_read_predictions_keeps_legacy_v1_compatibility(tmp_path) -> None:
    path = tmp_path / "predictions.jsonl"
    rows = [
        {"type": "manifest", "schema": "filingscope-predictions-v1"},
        {"case_id": "case-1", "answer": {"status": "VERIFIED"}},
    ]
    path.write_bytes(b"\n".join(canonical_json_bytes(row) for row in rows) + b"\n")

    _, predictions = _read_predictions(path, {"case-1"})

    assert predictions["case-1"]["answer"]["status"] == "VERIFIED"


def _calculation_fixture() -> tuple[dict, dict]:
    label = {
        "kind": "percent",
        "value": "25.00",
        "period": "2024-12-31",
        "evidence": [
            {
                "role": "numerator", "raw_value_usd_millions": "25", "row": "Cash and cash equivalents",
                "source": "EXMP_FY2024_10K#p2",
            },
            {
                "role": "denominator", "raw_value_usd_millions": "100", "row": "Total assets",
                "source": "EXMP_FY2024_10K#p2",
            },
        ],
    }
    result = {
        "answer": (
            "Cash was USD 25 million.\nTotal assets were USD 100 million.\n"
            "Cash represented 25.00% of assets."
        ),
        "calculations": [{
            "operation": "percentage", "status": "verified", "unit": "%", "result": "25.00",
            "formula": "numerator / denominator × 100", "period": "FY2024",
            "inputs": [
                {"source_id": "cash", "value": "25000000"},
                {"source_id": "assets", "value": "100000000"},
            ],
        }],
        "sources": [
            {
                "id": "cash", "document": "EXMP_FY2024_10K", "page": 3,
                "row_label": "Cash and cash equivalents", "unit": "USD", "original_scale": "millions",
                "end": "2024-12-31", "period": "FY2024",
            },
            {
                "id": "assets", "document": "EXMP_FY2024_10K", "page": 3,
                "row_label": "TOTAL ASSETS", "unit": "USD", "original_scale": "millions",
                "end": "2024-12-31", "period": "FY2024",
            },
        ],
    }
    return label, result


def test_calculation_scoring_accepts_verified_operands_and_result() -> None:
    label, result = _calculation_fixture()

    assert _typed_numeric_value_exact(result["answer"], "25.00%")
    assert _calculation_correct(label, result) is True


def test_typed_numeric_scoring_allows_explicit_period_and_ignores_currency_on_percent() -> None:
    assert _typed_numeric_value_exact("Revenue was USD 87,032 million for FY2026.", "USD 87,032,000,000")
    assert _typed_numeric_value_exact("Cash represented 7.86% for FY2026.", "7.86%")


def test_calculation_scoring_rejects_missing_result_or_wrong_operand() -> None:
    label, result = _calculation_fixture()
    result["calculations"] = []
    assert _calculation_correct(label, result) is False

    label, result = _calculation_fixture()
    result["calculations"][0]["inputs"][0]["value"] = "26000000"
    assert _calculation_correct(label, result) is False

    label, result = _calculation_fixture()
    result["calculations"][0]["period"] = "FY2023"
    assert _calculation_correct(label, result) is False


def test_calculation_scoring_supports_usd_operands_in_thousands() -> None:
    label = {
        "kind": "percent",
        "value": "1.51",
        "period": "FY2026",
        "evidence": [
            {
                "role": "numerator", "amount_usd": "326115000", "scale": "thousands",
                "row": "Cash and cash equivalents", "period_end": "2026-08-29",
                "source": "AZO_FY2026_10K#p162",
            },
            {
                "role": "denominator", "amount_usd": "21630510000", "scale": "thousands",
                "row": "Total assets", "period_end": "2026-08-29",
                "source": "AZO_FY2026_10K#p162",
            },
        ],
    }
    result = {
        "calculations": [{
            "operation": "percentage", "status": "verified", "unit": "%", "result": "1.51",
            "formula": "numerator / denominator × 100", "period": "FY2026",
            "inputs": [
                {"source_id": "cash", "value": "326115000"},
                {"source_id": "assets", "value": "21630510000"},
            ],
        }],
        "sources": [
            {
                "id": "cash", "document": "AZO_FY2026_10K", "page": 163,
                "row_label": "Cash and cash equivalents", "unit": "USD", "original_scale": "thousands",
                "end": "2026-08-29", "period": "FY2026",
            },
            {
                "id": "assets", "document": "AZO_FY2026_10K", "page": 163,
                "row_label": "TOTAL ASSETS", "unit": "USD", "original_scale": "thousands",
                "end": "2026-08-29", "period": "FY2026",
            },
        ],
    }

    assert _calculation_correct(label, result) is True


def _growth_calculation_fixture() -> tuple[dict, dict]:
    label = {
        "kind": "percent",
        "value": "7.39",
        "evidence": [
            {
                "role": "current_period", "amount_usd": "20338555000", "scale": "thousands",
                "row": "Net sales", "column": "August 29, 2026 (52 weeks)",
                "source": "AZO_FY2026_10K#p161",
            },
            {
                "role": "prior_period", "amount_usd": "18938717000", "scale": "thousands",
                "row": "Net sales", "column": "August 30, 2025 (52 weeks)",
                "source": "AZO_FY2026_10K#p161",
            },
        ],
    }
    result = {
        "calculations": [{
            "operation": "growth", "status": "verified", "unit": "%", "result": "7.39",
            "formula": "(later - earlier) / earlier * 100", "period": "FY2025 to FY2026",
            "inputs": [
                {"source_id": "prior-sales", "value": "18938717000"},
                {"source_id": "current-sales", "value": "20338555000"},
            ],
        }],
        "sources": [
            {
                "id": "prior-sales", "document": "AZO_FY2026_10K", "page": 162,
                "metric": "revenue", "unit": "USD", "original_scale": "thousands",
                "end": "2025-08-30", "period": "FY2025",
            },
            {
                "id": "current-sales", "document": "AZO_FY2026_10K", "page": 162,
                "metric": "revenue", "unit": "USD", "original_scale": "thousands",
                "end": "2026-08-29", "period": "FY2026",
            },
        ],
    }
    return label, result


def test_growth_calculation_scoring_binds_prior_and_current_period_operands() -> None:
    label, result = _growth_calculation_fixture()

    assert _calculation_correct(label, result) is True


def test_growth_calculation_scoring_rejects_swapped_operands_and_wrong_period() -> None:
    label, result = _growth_calculation_fixture()
    result["calculations"][0]["inputs"].reverse()
    assert _calculation_correct(label, result) is False

    label, result = _growth_calculation_fixture()
    result["sources"][1]["end"] = "2025-08-30"
    assert _calculation_correct(label, result) is False

    label, result = _growth_calculation_fixture()
    label["value"] = "7.40"
    result["calculations"][0]["result"] = "7.40"
    assert _calculation_correct(label, result) is False
