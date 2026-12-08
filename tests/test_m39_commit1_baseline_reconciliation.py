"""Commit 1 verification tests: M37 MD/JSON reconciliation, row-summed retrieval totals, and scope disclosures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.build_m39_commit1_baseline import CountingOfflineFakeLLM

REPO = Path(__file__).resolve().parents[1]


def test_m37_markdown_matches_json_automated_gate() -> None:
    m37_json = json.loads((REPO / "docs/scorecards/m37_ablations.json").read_text(encoding="utf-8"))
    m37_md = (REPO / "docs/scorecards/m37_ablations.md").read_text(encoding="utf-8")

    fr = m37_json["finrank_14_paired_live_ablation"]
    assert fr["quantitative_before_match"] == "0/11"
    assert fr["quantitative_after_match"] == "1/11"
    assert fr["net_quantitative_gain"] == 1
    assert fr["issuers_improved"] == ["EOG"]
    assert fr["promotion_gate_passed"] is False

    # Reconciled Markdown MUST reflect the exact JSON gate and keep manual +7 separate
    assert "`0/11`" in m37_md
    assert "`1/11`" in m37_md
    assert "promotion_gate_passed: false" in m37_md
    assert "Separate Manual Review Verdict" in m37_md
    assert "PROMOTE FF1 + FF2" not in m37_md


def test_m39_baseline_retrieval_totals_reconstruct_from_per_case_rows() -> None:
    ret = json.loads((REPO / "docs/scorecards/m39_baseline_retrieval.json").read_text(encoding="utf-8"))
    rows = ret["rows"]
    assert len(rows) == 130
    assert ret["hosted_calls"] == 0

    union_rows = [r for r in rows if r["in_union_68"]]
    aligned_rows = [r for r in rows if r["aligned"]]
    unaligned_rows = [r for r in rows if not r["aligned"]]

    assert len(union_rows) == 68
    assert len(aligned_rows) + len(unaligned_rows) == 130
    assert sorted(r["id"] for r in union_rows) == ret["cohort_ids"]["union_68_ids"]
    assert sorted(r["id"] for r in aligned_rows) == ret["cohort_ids"]["aligned_124_ids"]
    assert sorted(r["id"] for r in unaligned_rows) == ret["cohort_ids"]["unaligned_6_ids"]

    # Reconstruct aggregates directly from per-case rows
    u68 = ret["cohorts"]["union_68_m35_gold"]
    assert u68["count"] == len(union_rows)
    assert u68["any_gold@10"] == sum(1 for r in union_rows if r["m35_any_gold@10"])
    assert u68["all_gold@10"] == sum(1 for r in union_rows if r["m35_all_gold@10"])
    assert u68["any_gold@16"] == sum(1 for r in union_rows if r["m35_any_gold@16"])
    assert u68["all_gold@16"] == sum(1 for r in union_rows if r["m35_all_gold@16"])

    a124 = ret["cohorts"]["aligned_124_exact"]
    assert a124["count"] == len(aligned_rows)
    assert a124["any_gold@10"] == sum(1 for r in aligned_rows if r["any_gold@10"])
    assert a124["all_gold@10"] == sum(1 for r in aligned_rows if r["all_gold@10"])
    assert a124["any_gold@16"] == sum(1 for r in aligned_rows if r["any_gold@16"])
    assert a124["all_gold@16"] == sum(1 for r in aligned_rows if r["all_gold@16"])


def test_scope_disclosures_aligned_across_readme_and_handoff() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    handoff = (REPO / "docs/scorecards/m38_pilot_candidate_handoff.md").read_text(encoding="utf-8")

    for doc in (readme, handoff):
        assert "fixture rehearsal" in doc.casefold()
        assert "unmeasured" in doc.casefold()
        assert "projected" in doc.casefold()
        assert "two scorers on" in doc.casefold()
        assert "promotion_gate_passed: false" in doc


def test_counting_offline_fake_llm_blocks_hosted_calls() -> None:
    fake = CountingOfflineFakeLLM()
    assert fake.total_hosted_calls == 0
    with pytest.raises(RuntimeError, match="Offline \\$0.00 guard violation"):
        fake("hello")
    assert fake.generator_calls == 1
    assert fake.total_hosted_calls == 1
    with pytest.raises(RuntimeError, match="Offline \\$0.00 guard violation"):
        fake.judge("hello")
    assert fake.judge_calls == 1
    assert fake.total_hosted_calls == 2
