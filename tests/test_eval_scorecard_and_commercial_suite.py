"""Tests for the FiSco 3-tier Evaluation Scorecard, Forecast Backtest extractor, and Commercial Acceptance Suite."""

from __future__ import annotations

import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

from configs.commercial_acceptance_suite import (
    COMMERCIAL_ACCEPTANCE_CASES,
    COMMERCIAL_ACCEPTANCE_SUITE_VERSION,
    validate_commercial_suite,
)
from scripts.run_forecast_backtest import extract_quarterly_revenue_history
from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.evaluation.scorecard import (
    SCORECARD_SCHEMA,
    build_fisco_scorecard,
    render_scorecard_dashboard_html,
)


def test_commercial_acceptance_suite_is_rights_cleared_and_excludes_pfgc() -> None:
    meta = validate_commercial_suite(COMMERCIAL_ACCEPTANCE_CASES)
    assert meta["schema"] == COMMERCIAL_ACCEPTANCE_SUITE_VERSION
    assert meta["financebench_overlap"] is False
    assert meta["pfgc_excluded"] is True
    assert meta["total_cases"] >= 10
    assert meta["bilingual_cases"] == meta["total_cases"]
    # Ensure both original and revised revision policies are represented
    policies = {c.expected_revision_policy for c in COMMERCIAL_ACCEPTANCE_CASES}
    assert {"original", "revised"}.issubset(policies)


def test_extract_quarterly_revenue_history_filters_and_deduplicates() -> None:
    payload = {
        "entityName": "Demo Corp",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            # Annual row (365 days) should be ignored
                            {"form": "10-K", "start": "2024-01-01", "end": "2024-12-31", "filed": "2025-02-15", "val": 4000, "fy": 2024, "fp": "FY", "accn": "0000000001-25-000001"},
                            # Standalone Q1 (90 days) reported originally and later restated -> keep earliest filed
                            {"form": "10-Q", "start": "2024-01-01", "end": "2024-03-31", "filed": "2024-05-01", "val": 950, "fy": 2024, "fp": "Q1", "accn": "0000000001-24-000002"},
                            {"form": "10-Q", "start": "2024-01-01", "end": "2024-03-31", "filed": "2025-05-01", "val": 960, "fy": 2025, "fp": "Q1", "accn": "0000000001-25-000002"},
                            # Standalone Q2 (91 days)
                            {"form": "10-Q", "start": "2024-04-01", "end": "2024-06-30", "filed": "2024-08-01", "val": 1020, "fy": 2024, "fp": "Q2", "accn": "0000000001-24-000003"},
                        ]
                    }
                }
            }
        },
    }
    pts = extract_quarterly_revenue_history(payload)
    assert len(pts) == 2
    assert pts[0].fiscal_period == "Q1 FY2024"
    assert str(pts[0].revenue) == "950"
    assert pts[0].publication_date == "2024-05-01"
    assert pts[1].fiscal_period == "Q2 FY2024"


def test_build_fisco_scorecard_and_render_html(tmp_path: Path) -> None:
    m5_path = tmp_path / "m5.json"
    m5_path.write_text(json.dumps({
        "policies": {
            "statement": {
                "status_counts": {"VERIFIED": 22, "ABSTAIN": 9, "UNSUPPORTED": 29},
                "verified_count": 22,
                "returned_sources_all_gold_pages": 23,
                "claim_linked_sources_all_gold_pages": 21,
                "citation_complete_on_verified": {"numerator": 22, "denominator": 22},
                "retrieved_top10_union_complete": {"numerator": 14, "denominator": 21},
                "isolated_call_p50_ms": 102.2,
                "isolated_call_p95_ms": 174.0,
                "fts5_calls": 0,
                "minilm_pairs": 0,
            },
            "hybrid_statement_rerank": {
                "status_counts": {"VERIFIED": 22, "ABSTAIN": 9, "UNSUPPORTED": 29},
                "verified_count": 22,
                "returned_sources_all_gold_pages": 26,
                "claim_linked_sources_all_gold_pages": 21,
                "citation_complete_on_verified": {"numerator": 22, "denominator": 22},
                "retrieved_top10_union_complete": {"numerator": 16, "denominator": 21},
                "isolated_call_p50_ms": 1044.1,
                "isolated_call_p95_ms": 2559.6,
                "fts5_calls": 52,
                "minilm_pairs": 1040,
            },
        }
    }), encoding="utf-8")

    m14_path = tmp_path / "m14.json"
    m14_path.write_text(json.dumps({
        "scores": {
            "period_specific": {"live_sec": {"n": 36, "number_and_source_match": 36, "incorrect_verified_release": 0}},
            "cross_company": {"live_sec": {"n": 36, "number_and_source_match": 36, "incorrect_verified_release": 0}},
            "expected_withholding": {"live_sec": {"n": 24, "number_and_source_match": 24, "incorrect_verified_release": 0}},
            "disclosure_change": {
                "lexical": {"n": 24, "number_and_source_match": 24, "status_PARTIAL": 24, "status_VERIFIED": 0, "status_ABSTAIN": 0, "incorrect_verified_release": 0},
            },
        },
        "bilingual": {"pairs": 20, "both_expected_values": 20, "evidence_match": 20},
        "retrieval_latency_ms": {"lexical": {"n": 24, "p95": 2.0}},
    }), encoding="utf-8")

    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps({
        "numeric_mismatches": 0,
        "metrics": {"released_value_and_source_confirmed": {"numerator": 282, "denominator": 282, "approximate_ci95": [0.972, 1.0]}},
        "rows": [{"released": True}, {"released": False, "output": {"reason": "standalone_quarter_operands_unavailable"}}],
    }), encoding="utf-8")

    fc_path = tmp_path / "fc.json"
    fc_path.write_text(json.dumps({
        "with_events": {
            "total_issuers": 36,
            "eligible_issuers": 32,
            "eligible_issuer_fraction": 0.8889,
            "reserved_origins": 8,
            "issuer_weighted_mae": {"model": 0.0888, "latest_yoy_baseline": 0.1087, "stronger_baseline": "latest_yoy_baseline", "mae_reduction_vs_stronger_baseline": 0.1826},
            "direction_accuracy": {"model": 0.8281, "stronger_baseline": 0.7734},
            "interval_80_observed_coverage": 0.8047,
            "gates": {"mae_reduction_gte_10pct": True, "direction_accuracy_gte_baseline": True, "interval_80_coverage_in_75_85": True, "min_15_issuers": True},
            "release_gate_passed": True,
        }
    }), encoding="utf-8")

    sc = build_fisco_scorecard(
        m5_analysis_path=m5_path,
        m14_task_score_path=m14_path,
        m14_audit_path=audit_path,
        forecast_backtest_path=fc_path,
    )
    assert sc["schema"] == SCORECARD_SCHEMA
    assert sc["data_hygiene"]["synthetic_numbers"] is False
    assert sc["tier1_safety_gates"]["selective_precision_peer_grid_audit"]["gate_passed"] is True
    assert sc["tier1_safety_gates"]["bilingual_en_vi_evidence_parity"]["gate_passed"] is True
    assert sc["tier2_coverage_and_extraction"]["financebench_extraction_vs_retrieval_gap"]["retrieved_but_not_released_gap"] == 4
    assert sc["tier3_system_and_forecast"]["forecast_rolling_origin"]["release_gate_passed"] is True

    html_doc = render_scorecard_dashboard_html(sc)
    assert "FiSco 3-Tier Evaluation Scorecard" in html_doc
    assert "282/282" in html_doc
    assert "18.3%" in html_doc


def test_local_server_serves_evaluation_scorecard_endpoints() -> None:
    with LocalResearchServer(0, SpecialistResearchGraph()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            conn.request("GET", "/api/evaluation/scorecard")
            r1 = conn.getresponse()
            body1 = r1.read()
            assert r1.status == 200
            parsed = json.loads(body1)
            assert parsed["schema"] == SCORECARD_SCHEMA
            conn.close()

            conn2 = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            conn2.request("GET", "/evaluation")
            r2 = conn2.getresponse()
            body2 = r2.read()
            assert r2.status == 200
            assert b"FiSco 3-Tier Evaluation Scorecard" in body2
            conn2.close()
        finally:
            server.shutdown()
