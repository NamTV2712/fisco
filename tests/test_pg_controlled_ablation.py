"""Tests for the controlled PostgreSQL 17 SEC150 ablation runner and metric integrity."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import financebench_dev_pack as pack
from scripts.run_pg_controlled_ablation import (
    DEFAULT_A0_REF_DIR,
    VARIANTS,
    compare_variant_vs_a0,
    compute_sec150_offline_metrics,
    load_verified_prompt_cache,
)

from scripts.run_vn80_pg_ablation import VN_VARIANTS, _apply_vn_a3_offline_bypass

REPO = Path(__file__).resolve().parents[1]


def test_published_pg17_coverage_and_paired_counts() -> None:
    report = json.loads((REPO / "docs/scorecards/pg17-ablation-55b8de9.json").read_bytes())
    for name, result in report["sec150"].items():
        assert result["scored"] + len(result["cache_miss_ids"]) == 150, name
        assert result["passed"] == result["reference_passed_same_ids"] + result["gains"] - result["losses"], name
    for name, result in report["vn80"].items():
        assert result["scored"] == 80
        expected = "output_simulation" if VN_VARIANTS[name].bypass_verification_gate_offline else "end_to_end"
        assert result["evaluation_mode"] == expected
    judge = report["rag_evaluation"]
    for key in ("released_cases", "total_cases"):
        assert judge["combined_230"][key] == judge["sec150"][key] + judge["vn80_all"][key]


def test_vn80_variants_and_offline_a3_bypass() -> None:
    a0 = VN_VARIANTS["VN_A0"]
    assert not a0.disable_tier2_notes and not a0.disable_tier3_narrative and not a0.bypass_verification_gate_offline
    assert VN_VARIANTS["VN_A1_no_tier3_narrative"].disable_tier3_narrative is True
    assert VN_VARIANTS["VN_A2_no_tier2_notes"].disable_tier2_notes is True
    assert VN_VARIANTS["VN_A3_no_verification_gate_offline"].bypass_verification_gate_offline is True

    out, bypassed = _apply_vn_a3_offline_bypass(
        {"status": "ABSTAIN", "answer": "Insufficient data", "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_future_period"]}}
    )
    assert bypassed is True
    assert out["status"] == "VERIFIED"
    assert "vn_a3_verification_gate_bypassed_offline" in out["verification"]["reason_codes"]

    out_ok, bypassed_ok = _apply_vn_a3_offline_bypass({"status": "VERIFIED", "answer": "42"})
    assert bypassed_ok is False
    assert out_ok["status"] == "VERIFIED"


def test_primary_variants_are_single_variable_changes_from_a0() -> None:
    a0 = VARIANTS["A0"]
    fields = (
        "retrieval_mode",
        "reranker_on",
        "enable_offline_recovery",
        "bypass_verification_gate_offline",
        "routing_policy",
        "enable_llm_fallback",
        "enable_financial_refinement",
    )
    for name in ("A1_dense", "A1_fts", "A1", "A2", "A3", "A4"):
        spec = VARIANTS[name]
        assert spec.primary is True
        diffs = [f for f in fields if getattr(spec, f) != getattr(a0, f)]
        assert len(diffs) == 1, f"{name} must change exactly 1 switch from A0, got {diffs}"


def test_compare_variant_vs_a0_integrity_and_na_handling() -> None:
    a0_preds = [
        {"id": "c1", "answer": "10", "status": "VERIFIED", "measurement": "EXECUTED", "runtime_error": None},
        {"id": "c2", "answer": "20", "status": "VERIFIED", "measurement": "EXECUTED", "runtime_error": None},
        {"id": "c3", "answer": "30", "status": "VERIFIED", "measurement": "EXECUTED", "runtime_error": None},
    ]
    a0_judgs = [
        {"id": "c1", "passed": True, "verdict": "grounded_exact", "strict": "grounded_correct"},
        {"id": "c2", "passed": False, "verdict": "numeric_mismatch", "strict": "numeric_mismatch"},
        {"id": "c3", "passed": True, "verdict": "grounded_exact", "strict": "grounded_correct"},
    ]
    var_preds = [
        {"id": "c1", "answer": "10", "status": "VERIFIED", "measurement": "EXECUTED", "runtime_error": None},
        {"id": "c2", "answer": "21", "status": "VERIFIED", "measurement": "EXECUTED", "runtime_error": None},
        {"id": "c3", "answer": "99", "status": "ABSTAIN", "measurement": "EXECUTED", "runtime_error": None},
    ]
    var_judgs = [
        {"id": "c1", "passed": True, "verdict": "grounded_exact", "strict": "grounded_correct"},
        {"id": "c2", "passed": True, "verdict": "grounded_exact", "strict": "grounded_correct"},
        {"id": "c3", "passed": False, "verdict": "abstained", "strict": "abstained"},
    ]

    comp = compare_variant_vs_a0(
        variant_name="A1",
        a0_preds=a0_preds,
        a0_judgs=a0_judgs,
        var_preds=var_preds,
        var_judgs=var_judgs,
        eligible_ids={"c2", "c3"},
        activated_ids={"c2", "c3"},
    )
    assert comp["causal_status"] == "MEASURED"
    assert comp["full_set"]["n"] == 3
    assert comp["full_set"]["fail_to_pass"] == ["c2"]
    assert comp["full_set"]["pass_to_fail"] == ["c3"]
    assert comp["full_set"]["delta_v2_pp"] == 0.0
    assert comp["full_set"]["abstentions"] == 1
    assert comp["eligible_subset"]["n"] == 2

    comp_na = compare_variant_vs_a0(
        variant_name="A2",
        a0_preds=a0_preds,
        a0_judgs=a0_judgs,
        var_preds=a0_preds,
        var_judgs=a0_judgs,
        eligible_ids=set(),
        activated_ids=set(),
    )
    assert comp_na["causal_status"] == "N/A_NOT_ACTIVATED"
    assert comp_na["activated_count"] == 0
    assert comp_na["activated_subset"]["v2_rate"] is None

    # A blocked prompt on either side excludes the pair. Provider errors
    # with an executed fallback remain observable in the end-to-end score.
    a0_preds[0]["measurement"] = "UNMEASURED_CACHE_MISS"
    var_preds[1]["measurement"] = "UNMEASURED_CACHE_MISS"
    var_preds[2]["llm_errors"] = ["provider_invalid_request"]
    partial = compare_variant_vs_a0(
        variant_name="A3",
        a0_preds=a0_preds,
        a0_judgs=a0_judgs,
        var_preds=var_preds,
        var_judgs=var_judgs,
        eligible_ids={"c2", "c3"},
        activated_ids={"c2"},
    )
    assert partial["causal_status"] == "PARTIAL_CACHE_COVERAGE"
    assert partial["unmeasured_pair_ids"] == ["c1", "c2"]
    assert partial["full_set"]["n"] == 1
    assert partial["full_set"]["provider_error_cases"] == 1
    assert partial["eligible_subset"]["fail_to_pass"] == []
    assert partial["activated_subset"]["v2_rate"] is None


@pytest.mark.skipif(
    not (REPO / ".local/SEC150_OFFLINE_C3D3E76.json").is_file()
    or not (DEFAULT_A0_REF_DIR / "predictions.jsonl").is_file(),
    reason="Local historical c3d3e76 receipt not present in this checkout",
)
def test_offline_metrics_match_c3d3e76_reference_exactly() -> None:
    ref = json.loads((REPO / ".local/SEC150_OFFLINE_C3D3E76.json").read_text(encoding="utf-8"))
    preds = [json.loads(ln) for ln in (DEFAULT_A0_REF_DIR / "predictions.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    judgs = [json.loads(ln) for ln in (DEFAULT_A0_REF_DIR / "judgments.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    sc = json.loads((DEFAULT_A0_REF_DIR / "scorecard.json").read_text(encoding="utf-8"))
    raw_fb = [json.loads(ln) for ln in pack.FINANCEBENCH_SOURCE_PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]
    fb_by_id = {r["financebench_id"]: r for r in raw_fb}

    got = compute_sec150_offline_metrics(preds, judgs, sc, fb_by_id)
    assert got == ref["offline"]
    assert len(load_verified_prompt_cache()) == 7
