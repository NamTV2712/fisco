"""M11 Exit-Gate Regression Suite: unified CalcNode tree -> Excel recalculation (Q4 margins, negative opinc, YoY growth, pp changes, zero denominator), per-column comparability, entity/bp-bound brief approval, and fail-closed M10 harness."""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.evaluation.m10_harness import (
    build_exposure_register,
    evaluate_peer_grid_coverage,
    run_concurrent_warm_workload,
)
from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.weekly_brief import WeeklyBriefStore
from src.runtime.xlsx_recalc import verify_workbook_against_grid
from tests.test_live_sec_service import FakeSecClient, TICKER_MAP_FIXTURE
from tests.test_m7_peer_grid import _build_12_quarter_issuer_fixtures


def _pepsico_q4_2024_exact_fixtures() -> dict[str, bytes]:
    """Reproduce exact PepsiCo FY2024 Q4 operating margin: USD 2,250M / USD 27,784M = 8.10% (NEVER 121.15%!).

    FY2024 Annual: Revenue = 91,854M, OpInc = 12,887M, COGS = 41,744M
    Q3 YTD FY2024 (36 weeks): Revenue = 64,070M, OpInc = 10,637M, COGS = 28,900M
    -> Standalone Q4 FY2024: Revenue = 27,784M, OpInc = 2,250M -> Operating Margin = 8.10%!
    Plus FY2023 Annual & Q3 YTD so Q4 YoY revenue growth and Q4 YoY margin change (pp) are ALSO 4-leaf nested formulas!
    Plus a negative operating income quarter (Q2 FY2024) to test negative margin sign preservation!
    """
    sub = {
        "cik": "0000077476",
        "entityType": "operating",
        "name": "PEPSICO INC",
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000077476-25-000010",  # FY2024 10-K
                    "0000077476-24-000070",  # Q3 FY2024 10-Q
                    "0000077476-24-000042",  # Q2 FY2024 10-Q
                    "0000077476-24-000017",  # Q1 FY2024 10-Q
                    "0000077476-24-000005",  # FY2023 10-K
                    "0000077476-23-000060",  # Q3 FY2023 10-Q
                ],
                "filingDate": ["2025-02-04", "2024-10-08", "2024-07-11", "2024-04-23", "2024-02-09", "2023-10-10"],
                "reportDate": ["2024-12-28", "2024-09-07", "2024-06-15", "2024-03-23", "2023-12-30", "2023-09-09"],
                "acceptanceDateTime": [
                    "2025-02-04T16:00:00.000Z", "2024-10-08T11:00:00.000Z", "2024-07-11T11:00:00.000Z",
                    "2024-04-23T11:00:00.000Z", "2024-02-09T16:00:00.000Z", "2023-10-10T11:00:00.000Z",
                ],
                "form": ["10-K", "10-Q", "10-Q", "10-Q", "10-K", "10-Q"],
                "primaryDocument": [
                    "pep-20241228.htm", "pep-20240907.htm", "pep-20240615.htm",
                    "pep-20240323.htm", "pep-20231230.htm", "pep-20230909.htm",
                ],
                "items": [[], [], [], [], [], []],
                "primaryDocDescription": ["10-K", "10-Q", "10-Q", "10-Q", "10-K", "10-Q"],
            },
            "files": [],
        },
    }
    facts = {
        "cik": 77476,
        "entityName": "PEPSICO INC",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "label": "Revenues",
                    "units": {
                        "USD": [
                            {"start": "2023-01-01", "end": "2023-09-09", "val": 63625000000, "accn": "0000077476-23-000060", "fy": 2023, "fp": "Q3", "form": "10-Q", "filed": "2023-10-10"},
                            {"start": "2023-01-01", "end": "2023-12-30", "val": 91471000000, "accn": "0000077476-24-000005", "fy": 2023, "fp": "FY", "form": "10-K", "filed": "2024-02-09"},
                            {"start": "2023-12-31", "end": "2024-03-23", "val": 18250000000, "accn": "0000077476-24-000017", "fy": 2024, "fp": "Q1", "form": "10-Q", "filed": "2024-04-23"},
                            {"start": "2024-03-24", "end": "2024-06-15", "val": 22501000000, "accn": "0000077476-24-000042", "fy": 2024, "fp": "Q2", "form": "10-Q", "filed": "2024-07-11"},
                            {"start": "2023-12-31", "end": "2024-09-07", "val": 64070000000, "accn": "0000077476-24-000070", "fy": 2024, "fp": "Q3", "form": "10-Q", "filed": "2024-10-08"},
                            {"start": "2023-12-31", "end": "2024-12-28", "val": 91854000000, "accn": "0000077476-25-000010", "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2025-02-04"},
                        ]
                    },
                },
                "OperatingIncomeLoss": {
                    "label": "Operating Profit",
                    "units": {
                        "USD": [
                            {"start": "2023-01-01", "end": "2023-09-09", "val": 10300000000, "accn": "0000077476-23-000060", "fy": 2023, "fp": "Q3", "form": "10-Q", "filed": "2023-10-10"},
                            {"start": "2023-01-01", "end": "2023-12-30", "val": 11986000000, "accn": "0000077476-24-000005", "fy": 2023, "fp": "FY", "form": "10-K", "filed": "2024-02-09"},
                            {"start": "2023-12-31", "end": "2024-03-23", "val": 2717000000, "accn": "0000077476-24-000017", "fy": 2024, "fp": "Q1", "form": "10-Q", "filed": "2024-04-23"},
                            # Negative operating income control in Q2 FY2024!
                            {"start": "2024-03-24", "end": "2024-06-15", "val": -500000000, "accn": "0000077476-24-000042", "fy": 2024, "fp": "Q2", "form": "10-Q", "filed": "2024-07-11"},
                            {"start": "2023-12-31", "end": "2024-09-07", "val": 10637000000, "accn": "0000077476-24-000070", "fy": 2024, "fp": "Q3", "form": "10-Q", "filed": "2024-10-08"},
                            {"start": "2023-12-31", "end": "2024-12-28", "val": 12887000000, "accn": "0000077476-25-000010", "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2025-02-04"},
                        ]
                    },
                },
                "CostOfRevenue": {
                    "label": "Cost of Sales",
                    "units": {
                        "USD": [
                            {"start": "2023-01-01", "end": "2023-09-09", "val": 29000000000, "accn": "0000077476-23-000060", "fy": 2023, "fp": "Q3", "form": "10-Q", "filed": "2023-10-10"},
                            {"start": "2023-01-01", "end": "2023-12-30", "val": 41881000000, "accn": "0000077476-24-000005", "fy": 2023, "fp": "FY", "form": "10-K", "filed": "2024-02-09"},
                            {"start": "2023-12-31", "end": "2024-09-07", "val": 28900000000, "accn": "0000077476-24-000070", "fy": 2024, "fp": "Q3", "form": "10-Q", "filed": "2024-10-08"},
                            {"start": "2023-12-31", "end": "2024-12-28", "val": 41744000000, "accn": "0000077476-25-000010", "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2025-02-04"},
                        ]
                    },
                },
            }
        },
    }
    htmls = {
        f"https://www.sec.gov/Archives/edgar/data/77476/{acc.replace('-', '')}/{doc}": b"<html><body><p>PepsiCo filing</p></body></html>"
        for acc, doc in zip(sub["filings"]["recent"]["accessionNumber"], sub["filings"]["recent"]["primaryDocument"], strict=True)
    }
    return {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(sub).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000077476.json": json.dumps(facts).encode("utf-8"),
        **htmls,
    }


def test_m11_q4_operating_margin_and_full_grid_xlsx_recalculation_zero_mismatches(tmp_path: Path) -> None:
    """M11.1 + M11.2 Exit Gate: Q4 FY2024 PepsiCo operating margin must recalculate to 8.10% (NEVER 121.15%),
    and EVERY formula on a full 8-quarter grid (including Q4 margins, negative opinc, Q4 YoY growth, and pp changes)
    must match the API with ZERO mismatches."""
    svc = LiveSecService(root=tmp_path / "m11_q4", client=FakeSecClient(_pepsico_q4_2024_exact_fixtures()))
    grid = svc.build_peer_grid(
        ["PEP"],
        kpis=["revenue", "cost_of_revenue", "operating_income", "gross_margin", "operating_margin", "yoy_revenue_growth"],
        display_quarters=4,
        history_quarters=8,
        knowledge_as_of="2025-06-01",
    )
    by_key = {(c["fiscal_period"], c["metric_id"]): c for c in grid["cells"]}

    # Exact PepsiCo Q4 FY2024 operating margin: 2,250M / 27,784M = 8.10%!
    q4_om = by_key[("Q4 FY2024", "operating_margin")]
    assert q4_om["status"] == "verified"
    assert q4_om["display_value"] == "8.10%"
    assert q4_om["calc_tree"]["kind"] == "divide"
    assert q4_om["calc_tree"]["numerator"]["kind"] == "subtract"
    assert q4_om["calc_tree"]["denominator"]["kind"] == "subtract"

    # Negative operating income margin in Q2 FY2024 preserves exact sign (-500 / 22501 = -2.22%)
    q2_om = by_key[("Q2 FY2024", "operating_margin")]
    assert q2_om["status"] == "verified"
    assert q2_om["display_value"] == "-2.22%"

    # M11.3 single-issuer comparability check: a single issuer across multiple quarters MUST NOT trigger cross-company flags!
    assert grid["comparability_flags"] == []
    assert grid["ranking_suppressed"] is False

    xlsx_bytes = export_peer_grid_xlsx(grid)
    req_lo = os.environ.get("FILINGSCOPE_REQUIRE_LIBREOFFICE") == "1"
    recalc = verify_workbook_against_grid(xlsx_bytes, grid, require_libreoffice=req_lo)
    assert recalc["passed"] is True, f"Mismatches: {recalc['mismatches']}"
    assert recalc["mismatch_count"] == 0
    assert recalc["formulas_evaluated"] >= 12
    assert recalc["pp_formulas_evaluated"] >= 2

    # Full 2-issuer × 8-quarter × 8-KPI development grid (all 128 cells including Q4 margins, Q4 YoY growth, zero denom)
    fixtures_8q = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        **_build_12_quarter_issuer_fixtures(cik=858877, ticker="CSCO", title="CISCO SYSTEMS, INC.", quarter_days=91, zero_prior_rev_on_oldest=True),
        **_build_12_quarter_issuer_fixtures(cik=77476, ticker="PEP", title="PEPSICO INC", quarter_days=84),
    }
    svc_8q = LiveSecService(root=tmp_path / "m11_8q", client=FakeSecClient(fixtures_8q))
    grid_8q = svc_8q.build_peer_grid(["CSCO", "PEP"], display_quarters=8, history_quarters=12, knowledge_as_of="2025-06-01")
    xlsx_8q = export_peer_grid_xlsx(grid_8q)
    recalc_8q = verify_workbook_against_grid(xlsx_8q, grid_8q, require_libreoffice=req_lo)
    assert recalc_8q["passed"] is True, f"8q mismatches: {recalc_8q['mismatches']}"
    assert recalc_8q["mismatch_count"] == 0
    assert recalc_8q["formulas_evaluated"] == 127  # 128 minus 1 zero_denominator incomparable cell!


def test_m11_brief_rejects_wrong_company_revenue_and_unsupported_bp_and_keeps_approved_rev(tmp_path: Path) -> None:
    """M11.3 Exit Gate:
    1. Reject swapping Company B's revenue into Company A's sentence!
    2. Reject an unsupported 700-basis-point edit!
    3. Keep previously approved revision available to viewers when a subsequent edit fails or awaits approval!
    """
    fixtures = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        **_build_12_quarter_issuer_fixtures(cik=858877, ticker="CSCO", title="CISCO SYSTEMS, INC.", quarter_days=91),
        **_build_12_quarter_issuer_fixtures(cik=77476, ticker="PEP", title="PEPSICO INC", quarter_days=84),
    }
    # Give PEP distinct revenue values from CSCO by shifting PEP's Q1 revenue slightly in our grid
    svc = LiveSecService(root=tmp_path / "m11_brief", client=FakeSecClient(fixtures))
    grid = svc.build_peer_grid(["CSCO", "PEP"], kpis=["revenue", "operating_margin"], display_quarters=1, history_quarters=6, knowledge_as_of="2025-06-01")
    # Make PEP revenue distinct (USD 99,000 million) vs CSCO revenue (USD 12,800 million)
    for c in grid["cells"]:
        if c["ticker"] == "PEP" and c["metric_id"] == "revenue":
            c["value"] = "99000000000"
            c["display_value"] = "USD 99,000 million"

    bstore = WeeklyBriefStore(tmp_path / "m11_brief_store")
    draft = bstore.create_draft(
        title="Two-Company Peer Brief",
        workspace_id="ws-ir",
        author="analyst@acme.com",
        grid=grid,
        alerts=[],
        management_explanations=[],
    )
    bid = draft["brief_id"]
    rev1_id = draft["revisions"][0]["revision_id"]
    bstore.approve_revision(bid, rev1_id, reviewer="reviewer@acme.com")

    # 1. Wrong-company revenue edit: attribute PEP's USD 99,000 million to Cisco -> MUST FAIL RECHECK!
    csco_sent = next(s for s in draft["revisions"][0]["sentences"] if s["claim"]["ticker"] == "CSCO" and s["claim"]["metric_id"] == "revenue")
    bad_company_edit = list(draft["revisions"][0]["sentences"])
    idx_csco = bad_company_edit.index(csco_sent)
    bad_company_edit[idx_csco] = {
        **csco_sent,
        "text": f"CISCO SYSTEMS, INC. (CSCO) revenue for {csco_sent['claim']['period']}: USD 99,000 million.",
    }
    rev2 = bstore.edit_draft(bid, editor="analyst@acme.com", sentences=bad_company_edit)
    assert rev2["recheck"]["passed"] is False
    assert any(i["reason"] == "edited_financial_claim_mismatch" for i in rev2["recheck"]["issues"])
    with pytest.raises(ValueError, match="claim recheck failed"):
        bstore.approve_revision(bid, rev2["revision_id"], reviewer="reviewer@acme.com")

    # 2. Unsupported 700-basis-point edit -> MUST FAIL RECHECK!
    bad_bp_edit = list(draft["revisions"][0]["sentences"])
    bad_bp_edit[idx_csco] = {
        **csco_sent,
        "text": csco_sent["text"] + " Margin expanded by +700 basis points.",
    }
    rev3 = bstore.edit_draft(bid, editor="analyst@acme.com", sentences=bad_bp_edit)
    assert rev3["recheck"]["passed"] is False
    assert any(i["reason"] == "unsupported_basis_points_claim" for i in rev3["recheck"]["issues"])

    # 3. Previously approved rev1 MUST STILL be openable by viewers untouched!
    viewer_view = bstore.get_brief(bid, viewer_only=True)
    assert viewer_view["active_revision"]["revision_id"] == rev1_id
    assert viewer_view["active_revision"]["status"] == "APPROVED"


def test_m11_harness_five_failure_workload_fails_gate_decimal_equality_and_cik_canon(tmp_path: Path) -> None:
    """M11.4 Exit Gate:
    - Five-failure workload -> 0 completions, p95 = None (unavailable), warm_grid_under_2s_p95 = False, gate_passed = False!
    - CIK canonicalization detects '858877' == '0000858877' == 'CIK0000858877' overlap!
    - Decimal numeric scoring treats '1.0' == '1.00'!
    - Pre-enumerated short-history cells count as missing & audit sample + selection probabilities persist to disk!
    """
    # 1. Five-failure workload MUST fail the latency & release gate!
    def _boom() -> Any:
        raise RuntimeError("Simulated upstream failure")

    fail_rep = run_concurrent_warm_workload(
        warm_grid_fn=_boom,
        open_evidence_fn=_boom,
        brief_fn=_boom,
        concurrency=2,
        total_grid_requests=3,
        total_evidence_requests=1,
        total_brief_requests=1,
    )
    assert fail_rep["scheduled_requests"] == 5
    assert fail_rep["completed_requests"] == 0
    assert fail_rep["failures"] == 5
    assert fail_rep["warm_grid_ms"]["available"] is False
    assert fail_rep["warm_grid_ms"]["p95"] is None
    assert fail_rep["warm_grid_under_2s_p95"] is False
    assert fail_rep["gate_passed"] is False

    # 2. CIK canonicalization catches Cisco representations ('858877' vs '0000858877') as the SAME issuer!
    reg = build_exposure_register(
        benchmark_id="m11-canon",
        dev_issuers=["858877"],
        eval_issuers=["0000858877"],
    )
    assert reg["clean_separation"] is False
    assert reg["overlap_dev_eval"] == ["0000858877"]

    # 3. Decimal equality ('1.0' == '1.00') + pre-enumerated short-history cells + persisted audit sample!
    grid_stub = {
        "cells": [{
            "cell_id": "c1", "cik": "0000858877", "ticker": "CSCO", "metric_id": "operating_margin",
            "fiscal_period": "Q1 FY2025", "status": "verified", "value": "1.0", "unit": "percent",
            "derived": True, "comparability_flags": [],
        }],
    }
    audit_file = tmp_path / "audit_sample.json"
    cov = evaluate_peer_grid_coverage(
        [grid_stub],
        requested_cell_keys=[
            ("CSCO", "Q1 FY2025", "operating_margin"),
            ("CSCO", "Q2 FY2025", "operating_margin"),  # Missing short-history slot!
        ],
        reference_answers={("CSCO", "Q1 FY2025", "operating_margin"): {"value": "1.00", "unit": "percent"}},
        stratified_sample_size=2,
        audit_sample_path=audit_file,
    )
    assert cov["requested_cells_total"] == 2
    assert cov["counts"]["missing"] == 1
    assert cov["denominators"]["correct_of_released"] == {"numerator": 1, "denominator": 1}
    assert audit_file.is_file()
    persisted = json.loads(audit_file.read_text(encoding="utf-8"))
    assert persisted["sample_size"] == 2
    assert all("selection_probability" in row for row in persisted["sampled_cells"])
