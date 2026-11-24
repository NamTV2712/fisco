"""Tests for M4.1 validated score comparison, claim-linked pages, and format adherence."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.evaluation.replay_comparison import (
    claim_linked_zero_based_pages,
    compare_versioned_runs,
    evaluate_final_result_and_format,
    fixed_slot_operand_coverage,
    load_validated_score,
)


def test_evaluate_final_result_separates_numeric_agreement_from_decimal_format_adherence():
    mgm = evaluate_final_result_and_format(
        question="What is the FY2018 - FY2020 3 year average of capex as a % of revenue for MGM Resorts? Answer in units of percents and round to one decimal place.",
        answer="mgm resorts international's average annual capital expenditures as a percentage of revenue was 7.87% from FY2018 to FY2020. [Source 1]",
        gold_answer="7.9%",
    )
    assert mgm["typed_scored"] is True
    assert mgm["typed_final_result_exact"] is True
    assert mgm["requested_decimal_places"] == 1
    assert mgm["observed_decimal_places"] == 2
    assert mgm["requested_format_adherent"] is False

    mgm_fixed = evaluate_final_result_and_format(
        question="What is the FY2018 - FY2020 3 year average of capex as a % of revenue for MGM Resorts? Answer in units of percents and round to one decimal place.",
        answer="MGM Resorts's average annual capital expenditures as a percentage of revenue was 7.9% from FY2018 to FY2020. [Source 1]",
        gold_answer="7.9%",
    )
    assert mgm_fixed["typed_final_result_exact"] is True
    assert mgm_fixed["requested_format_adherent"] is True


def test_claim_linked_pages_excludes_uncited_returned_candidates():
    result = {
        "sources": [
            {"id": "ev_1", "document": "DOC_A", "page": 10},
            {"id": "ev_2", "document": "DOC_A", "page": 25},
        ],
        "verification": {
            "claims": [
                {"status": "SUPPORTED", "source_ids": ["ev_1"]},
                {"status": "UNSUPPORTED", "source_ids": ["ev_2"]},
            ],
        },
    }
    assert claim_linked_zero_based_pages(result) == {("DOC_A", 9)}


def test_load_validated_score_rejects_missing_overall_group(tmp_path: Path):
    bad = tmp_path / "bad.score.json"
    bad.write_text(json.dumps({
        "schema": "v4", "prediction_sha256": "sha256:0", "prediction_manifest": {},
        "groups": {"all": {}}, "cases": {},
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="groups.overall"):
        load_validated_score(bad)


def test_compare_versioned_runs_flags_writer_mismatch_and_separates_claim_linked(tmp_path: Path):
    labels_path = tmp_path / "labels.json"
    labels_path.write_text(json.dumps({
        "c1": {
            "answer": "7.9%",
            "evidence": [{"doc_name": "DOC_1", "evidence_page_num": 5}],
        }
    }), encoding="utf-8")

    def write_arm(name: str, *, answer_model_id: str, provider_limits: dict | None, llm_calls: int, answer_text: str):
        pred = tmp_path / f"{name}.jsonl"
        manifest = {
            "type": "manifest",
            "answer_model_id": answer_model_id,
            "translation_model_id": None,
            "provider_limits": provider_limits,
        }
        row = {
            "type": "prediction",
            "case_id": "c1",
            "question": "What is the 3-year average ratio? Round to one decimal place.",
            "answer": {
                "status": "VERIFIED",
                "answer": answer_text,
                "usage": {"llm_calls": llm_calls},
                "sources": [{"id": "s1", "document": "DOC_1", "page": 6}],
                "verification": {"claims": [{"status": "SUPPORTED", "source_ids": ["s1"]}]},
            },
        }
        pred.write_text(json.dumps(manifest) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
        score = tmp_path / f"{name}.score.json"
        score.write_text(json.dumps({
            "schema": "v4",
            "prediction_sha256": "sha256:abc",
            "prediction_manifest": manifest,
            "groups": {
                "overall": {
                    "case_count": 1,
                    "status_counts": {"VERIFIED": 1},
                    "all_gold_evidence_pages_present": 1,
                    "route_eligible_count": 1,
                    "retriever_invoked_count": 1,
                }
            },
            "cases": {},
        }), encoding="utf-8")
        return score, pred

    b_score, b_pred = write_arm(
        "base",
        answer_model_id="openai/gpt-oss-120b",
        provider_limits={"max_calls": 20},
        llm_calls=1,
        answer_text="Average ratio was 7.87% [Source 1]",
    )
    c_score, c_pred = write_arm(
        "chal",
        answer_model_id="filingscope-deterministic-report-writer",
        provider_limits=None,
        llm_calls=0,
        answer_text="Average ratio was 7.9% [Source 1]",
    )
    cmp = compare_versioned_runs(
        baseline_score_path=b_score,
        baseline_pred_path=b_pred,
        challenger_score_path=c_score,
        challenger_pred_path=c_pred,
        labels_path=labels_path,
    )
    assert cmp["writer_settings_matched"] is False
    assert "openai/gpt-oss-120b" in cmp["writer_mismatch_note"]
    assert cmp["baseline"]["claim_linked_sources_all_gold_pages"] == 1
    assert cmp["baseline"]["requested_format_adherent_on_verified"] == {"numerator": 0, "denominator": 1}
    assert cmp["challenger"]["requested_format_adherent_on_verified"] == {"numerator": 1, "denominator": 1}


def test_fixed_slot_operand_coverage_uses_invariant_denominator():
    preds = {
        "c1": {
            "answer": {
                "sources": [{"id": "s1", "metric": "revenue"}],
                "verification": {"claims": [{"status": "SUPPORTED", "text": "FY2022 revenue was USD 100 million."}]},
            }
        }
    }
    cov = fixed_slot_operand_coverage(preds, fixed_slots={"c1": ["revenue", "capex"]})
    assert cov == {"numerator": 1, "denominator": 2, "rate": 0.5}
