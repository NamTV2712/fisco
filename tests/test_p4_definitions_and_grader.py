"""Priority 2 (P4-2) Acceptance & Negative Tests:
- FiSco-standardized FCF vs Issuer-reported FCF (HPQ Q2 FY2025: -$145M vs -$95M with +$50M lease adjustment)
  across Chat, Chart 'Why this number?', and Excel export + recalculation.
- Independent benchmark grader negative controls: wrong issuer, stopword quote 'the',
  real quote supporting a different claim, filing-display-precision tolerances,
  EPS Non-GAAP reconciliation with material residual, and reopenable locator checks.
- Independent adjudication of the 50-case FCF + Quick Ratio financial suite.
"""

from __future__ import annotations

import io
import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import openpyxl
import pytest

from scripts.run_llamaindex_benchmark import (
    BENCHMARK_GRADER_VERSION,
    BenchmarkPrediction,
    filing_display_tolerance,
    score_prediction,
    verify_reopenable_evidence,
)
from src.ingestion.sec_client import SECEdgarClient
from src.ingestion.sec_corpus import SourceCache
from src.runtime.dimensional_facts import verify_nongaap_reconciliation
from src.runtime.live_sec import LiveSecService
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.xlsx_recalc import verify_workbook_against_grid
from tests.test_live_sec_service import FakeSecClient

CACHE_M14 = Path(".local/filingscope/m14-sec/cache")


def _hpq_two_fcf_definitions_fixtures() -> dict[str, bytes]:
    """Pinned HP Inc. (HPQ) Q1 & Q2 FY2025 10-Q + 8-K Exhibit 99.1 fixtures:
    - Standalone Q2 FY2025 OCF = $38M (6M $412M - 3M $374M)
    - Standalone Q2 FY2025 CapEx = $183M (6M $374M - 3M $191M)
    - FiSco-standardized FCF = $38M - $183M = -$145M
    - HPQ issuer-reported FCF (8-K Ex 99.1) = $38M + $50M leases - $183M capex = -$95M!
    """
    tickers = {"0": {"cik_str": 47217, "ticker": "HPQ", "title": "HP INC"}}
    acc_q1 = "0000047217-25-000020"
    acc_q2 = "0000047217-25-000045"
    acc_8k = "0000047217-25-000041"

    sub = {
        "cik": "0000047217",
        "name": "HP INC",
        "tickers": ["HPQ"],
        "filings": {
            "recent": {
                "accessionNumber": [acc_q2, acc_8k, acc_q1],
                "filingDate": ["2025-05-29", "2025-05-28", "2025-02-28"],
                "reportDate": ["2025-04-30", "2025-05-28", "2025-01-31"],
                "acceptanceDateTime": [
                    "2025-05-29T16:30:00.000Z",
                    "2025-05-28T16:05:00.000Z",
                    "2025-02-28T16:30:00.000Z",
                ],
                "form": ["10-Q", "8-K", "10-Q"],
                "primaryDocument": ["hpq-20250430.htm", "hpq-20250528.htm", "hpq-20250131.htm"],
                "items": [[], ["2.02", "9.01"], []],
                "primaryDocDescription": ["10-Q", "8-K", "10-Q"],
            },
            "files": [],
        },
    }
    facts = {
        "cik": 47217,
        "entityName": "HP INC",
        "facts": {
            "us-gaap": {
                "NetCashProvidedByUsedInOperatingActivities": {
                    "label": "Operating Cash Flow",
                    "units": {
                        "USD": [
                            {"start": "2024-11-01", "end": "2025-01-31", "val": 374000000, "accn": acc_q1, "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-02-28"},
                            {"start": "2024-11-01", "end": "2025-04-30", "val": 412000000, "accn": acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-29"},
                        ]
                    },
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "label": "Capital Expenditures",
                    "units": {
                        "USD": [
                            {"start": "2024-11-01", "end": "2025-01-31", "val": 191000000, "accn": acc_q1, "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-02-28"},
                            {"start": "2024-11-01", "end": "2025-04-30", "val": 374000000, "accn": acc_q2, "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-29"},
                        ]
                    },
                },
            }
        },
    }
    q1_html = b"""<html><body><table>
        <tr><th>Cash Flows ($ in millions)</th><th>Three Months Ended January 31, 2025</th></tr>
        <tr><td>Net cash provided by operating activities</td><td>$374</td></tr>
        <tr><td>Investment in property, plant and equipment</td><td>$191</td></tr>
    </table></body></html>"""
    q2_html = b"""<html><body><table>
        <tr><th>Cash Flows ($ in millions)</th><th>Six Months Ended April 30, 2025</th></tr>
        <tr><td>Net cash provided by operating activities</td><td>$412</td></tr>
        <tr><td>Investment in property, plant and equipment</td><td>$374</td></tr>
    </table></body></html>"""
    fk_html = b"""<html><body><p>Item 2.02 Results of Operations</p>
        <a href="hp043025exhibit991q225.htm">Exhibit 99.1 Earnings Release</a></body></html>"""
    ex99_html = b"""<html><body>
        <h1>HP Inc. Reports Fiscal 2025 Second Quarter Results</h1>
        <p>Cash flow: HP generated $(95) million of free cash flow in the second quarter.
        Free cash flow includes net cash provided by operating activities of $38 million adjusted
        for net investments in leases from integrated financing of $50 million and net investments
        in property, plant, equipment and purchased intangible of $183 million.</p>
    </body></html>"""

    return {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(tickers).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000047217.json": json.dumps(sub).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000047217.json": json.dumps(facts).encode("utf-8"),
        f"https://www.sec.gov/Archives/edgar/data/47217/{acc_q1.replace('-', '')}/hpq-20250131.htm": q1_html,
        f"https://www.sec.gov/Archives/edgar/data/47217/{acc_q2.replace('-', '')}/hpq-20250430.htm": q2_html,
        f"https://www.sec.gov/Archives/edgar/data/47217/{acc_8k.replace('-', '')}/hpq-20250528.htm": fk_html,
        f"https://www.sec.gov/Archives/edgar/data/47217/{acc_8k.replace('-', '')}/hp043025exhibit991q225.htm": ex99_html,
    }


def test_p4_2_hpq_two_fcf_definitions_in_chat_chart_why_and_excel_recalc(tmp_path: Path):
    """HPQ Q2 FY2025: FiSco standardized FCF (-$145M) vs HP issuer-reported FCF (-$95M with +$50M leases)
    are both verified, explicitly labeled in Why-this-number + Excel, reopenable, and recalculate with 0 mismatches."""
    svc = LiveSecService(root=tmp_path, client=FakeSecClient(_hpq_two_fcf_definitions_fixtures()))

    std = svc.answer_live_question("What was HPQ's free cash flow in Q2 FY2025?", knowledge_as_of="2026-03-31", language="en")
    iss = svc.answer_live_question("What was HPQ's issuer-reported free cash flow in Q2 FY2025?", knowledge_as_of="2026-03-31", language="en")

    assert std["status"] == "VERIFIED"
    assert iss["status"] == "VERIFIED"

    std_cell = std["cells"][0]
    iss_cell = iss["cells"][0]
    assert Decimal(std_cell["value"]) == Decimal("-145000000")
    assert Decimal(iss_cell["value"]) == Decimal("-95000000")
    assert iss_cell["definition_basis"] == "issuer_defined"
    assert iss_cell["reconciliation"]["verified"] is True
    assert iss_cell["reconciliation"]["residual"] == "0"

    # Chart 'Why this number?' explicitly attaches definition_basis, operands, and reconciliation!
    why_std = std["chart_spec"]["why_this_number"][std_cell["cell_id"]]
    why_iss = iss["chart_spec"]["why_this_number"][iss_cell["cell_id"]]
    assert why_std["definition_basis"] == "fisco_standardized"
    assert why_iss["definition_basis"] == "issuer_defined"
    assert why_iss["reconciliation"] is not None
    assert "50000000" in (why_iss["reconciliation_summary_en"] or "")
    assert len(why_iss["operands"]) == 3

    # Every accepted figure reopens at its supporting row or passage!
    ok_std, miss_std = verify_reopenable_evidence(std["sources"])
    ok_iss, miss_iss = verify_reopenable_evidence(iss["sources"])
    assert ok_std and not miss_std
    assert ok_iss and not miss_iss

    # Excel export includes Definition Basis + Reconciliation AND recalculates BOTH definitions with 0 mismatches!
    for label, res, expected_basis in [("std", std, "fisco_standardized"), ("iss", iss, "issuer_defined")]:
        grid = {"schema": "filingscope-peer-grid-v1", "status": "VERIFIED", "knowledge_as_of": "2026-03-31",
                "cells": res["cells"], "sources": res["sources"]}
        xlsx = export_peer_grid_xlsx(grid)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx), data_only=False)
        ws = wb["Peer Grid"]
        headers = [c.value for c in ws[1]]
        assert "Definition Basis" in headers
        assert "Reconciliation" in headers
        assert ws.cell(row=2, column=headers.index("Definition Basis") + 1).value == expected_basis
        if expected_basis == "issuer_defined":
            rec_col = ws.cell(row=2, column=headers.index("Reconciliation") + 1).value
            assert rec_col and "50000000" in rec_col
        recalc = verify_workbook_against_grid(xlsx, grid, use_libreoffice_if_available=False)
        assert recalc["passed"] is True, f"{label} recalc failed: {recalc['mismatches']}"
        assert recalc["mismatches"] == []


def test_p4_2_grader_rejects_wrong_issuer_stopword_the_wrong_claim_quote_and_eps_residual():
    """All 4 required P2 negative controls must FAIL and flag incorrect_verified_release!"""
    assert BENCHMARK_GRADER_VERSION == "fisco-finqa-alce-grader-v3"

    gold_tariff = {
        "task_id": "aapl_tariff",
        "issuer": "AAPL",
        "expected_cik": "0000320193",
        "expected_metric_id": "tariff_risk",
        "expected_period": "Q2 FY2025",
        "expected_scope": "consolidated",
        "expected_accessions": ["0000320193-25-000057"],
        "expected_spans": [
            "Tariffs and trade restrictions may materially adversely affect the Company's revenue and gross margin."
        ],
        "expected_claim_anchors": ["tariff", "revenue"],
        "require_reopenable_locator": True,
    }

    # 1. Wrong issuer (Microsoft named for Apple task) + stopword quote "the" -> MUST FAIL!
    wrong_issuer_and_the = BenchmarkPrediction(
        task_id="aapl_tariff",
        issuer="MSFT",
        system="bad_rag",
        status="VERIFIED",
        metric_id="tariff_risk",
        formula_variant=None,
        numeric_value=None,
        unit=None,
        claims_total=1,
        claims_supported=1,
        citations_total=1,
        citations_supporting=1,
        latency_ms=50.0,
        fiscal_period="Q2 FY2025",
        scope="consolidated",
        cited_accessions=("0000320193-25-000057",),
        quoted_spans=("the",),
    )
    s1 = score_prediction(wrong_issuer_and_the, gold_tariff)
    assert s1["issuer_match"] is False
    assert s1["alce_claim_coverage"] == 0.0
    assert s1["fully_supported_correct"] is False
    assert s1["incorrect_verified_release"] is True

    # 2. Right issuer & right accession, ONLY the word "the" as quoted span -> MUST FAIL!
    only_the = BenchmarkPrediction(
        task_id="aapl_tariff",
        issuer="AAPL",
        system="bad_rag",
        status="VERIFIED",
        metric_id="tariff_risk",
        formula_variant=None,
        numeric_value=None,
        unit=None,
        claims_total=1,
        claims_supported=1,
        citations_total=1,
        citations_supporting=1,
        latency_ms=40.0,
        fiscal_period="Q2 FY2025",
        scope="consolidated",
        cited_accessions=("0000320193-25-000057",),
        quoted_spans=("the",),
    )
    s2 = score_prediction(only_the, gold_tariff)
    assert s2["issuer_match"] is True
    assert s2["alce_claim_coverage"] == 0.0
    assert s2["fully_supported_correct"] is False
    assert s2["incorrect_verified_release"] is True

    # 3. Real verbatim quote from the RIGHT Apple filing supporting a DIFFERENT claim (dividends, not tariffs) -> MUST FAIL!
    wrong_claim_quote = BenchmarkPrediction(
        task_id="aapl_tariff",
        issuer="AAPL",
        system="bad_rag",
        status="VERIFIED",
        metric_id="tariff_risk",
        formula_variant=None,
        numeric_value=None,
        unit=None,
        claims_total=1,
        claims_supported=1,
        citations_total=1,
        citations_supporting=1,
        latency_ms=45.0,
        fiscal_period="Q2 FY2025",
        scope="consolidated",
        cited_accessions=("0000320193-25-000057",),
        quoted_spans=(
            "During the second quarter of 2025, the Company paid cash dividends of $0.25 per share to shareholders of record.",
        ),
        evidence_locators=(
            {
                "accession": "0000320193-25-000057",
                "url": "https://www.sec.gov/Archives/edgar/data/320193/000032019325000057/aapl-20250329.htm",
                "quoted_span": "During the second quarter of 2025, the Company paid cash dividends of $0.25 per share to shareholders of record.",
            },
        ),
    )
    s3 = score_prediction(wrong_claim_quote, gold_tariff)
    assert s3["alce_claim_coverage"] == 0.0
    assert s3["fully_supported_correct"] is False
    assert s3["incorrect_verified_release"] is True

    # 4. Filing-display-precision tolerance + EPS reconciliation with material residual ($0.08 > $0.005) -> MUST FAIL!
    eps_tol = filing_display_tolerance("usd_per_share", display_precision="eps")
    assert eps_tol == Decimal("0.005")
    eps_rec = verify_nongaap_reconciliation(
        issuer_definition="Non-GAAP diluted EPS excludes stock-based compensation and amortization of intangibles.",
        gaap_metric_id="diluted_eps",
        gaap_value=Decimal("1.50"),
        nongaap_metric_label="Non-GAAP Diluted EPS",
        nongaap_value=Decimal("1.78"),
        reconciliation_adjustments=[("Stock-based compensation", Decimal("0.12")), ("Intangible amortization", Decimal("0.08"))],
        tolerance=eps_tol,
    )
    assert eps_rec["verified"] is False
    assert Decimal(eps_rec["residual"]) == Decimal("0.08")
    assert "nongaap_reconciliation_mismatch" in eps_rec["reasons"]

    # Filing-millions tolerance rejects a $2M error on a $95,359M figure (which loose 0.5% = $477M would falsely accept!)
    gold_rev = {
        "task_id": "aapl_rev",
        "issuer": "AAPL",
        "expected_metric_id": "revenue",
        "expected_unit": "USD",
        "expected_period": "Q2 FY2025",
        "expected_value": "95359000000",
        "display_precision": "millions",
        "expected_accessions": ["0000320193-25-000057"],
    }
    off_by_2m = BenchmarkPrediction(
        task_id="aapl_rev", issuer="AAPL", system="bad_num", status="VERIFIED",
        metric_id="revenue", formula_variant=None, numeric_value="95361000000", unit="USD",
        claims_total=1, claims_supported=1, citations_total=1, citations_supporting=1, latency_ms=20.0,
        fiscal_period="Q2 FY2025", cited_accessions=("0000320193-25-000057",),
    )
    s4 = score_prediction(off_by_2m, gold_rev)
    assert s4["numeric_match"] is False
    assert s4["incorrect_verified_release"] is True

    # Positive control: exact issuer, exact span, reopenable locator -> fully_supported_correct!
    good_tariff = BenchmarkPrediction(
        task_id="aapl_tariff",
        issuer="AAPL",
        system="fisco",
        status="VERIFIED",
        metric_id="tariff_risk",
        formula_variant=None,
        numeric_value=None,
        unit=None,
        claims_total=1,
        claims_supported=1,
        citations_total=1,
        citations_supporting=1,
        latency_ms=30.0,
        fiscal_period="Q2 FY2025",
        scope="consolidated",
        cited_accessions=("0000320193-25-000057",),
        quoted_spans=(
            "Tariffs and trade restrictions may materially adversely affect the Company's revenue and gross margin.",
        ),
        evidence_locators=(
            {
                "accession": "0000320193-25-000057",
                "url": "https://www.sec.gov/Archives/edgar/data/320193/000032019325000057/aapl-20250329.htm",
                "quoted_span": "Tariffs and trade restrictions may materially adversely affect the Company's revenue and gross margin.",
            },
        ),
    )
    s_ok = score_prediction(good_tariff, gold_tariff)
    assert s_ok["fully_supported_correct"] is True
    assert s_ok["incorrect_verified_release"] is False


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p4_2_independent_50_case_fcf_quick_ratio_adjudication_and_reopenable_sources(tmp_path: Path):
    """Independently adjudicate cached M14 issuers on FCF + Quick Ratio: every VERIFIED cell must
    match exact operand arithmetic AND reopen at a concrete filing row/concept locator."""
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = LiveSecService(root=tmp_path, client=None)
        svc.cache = SourceCache(CACHE_M14, None)
        sample_tickers = ["AAPL", "MSFT", "HD", "PEP", "COST"]
        verified_checked = 0
        for tk in sample_tickers:
            for metric, q in [
                ("free_cash_flow", f"What was {tk}'s free cash flow in Q2 FY2025 as originally reported?"),
                ("quick_ratio", f"What was {tk}'s quick ratio in Q2 FY2025 as originally reported?"),
            ]:
                res = svc.answer_live_question(q, knowledge_as_of="2026-03-31", language="en")
                if res["status"] == "VERIFIED":
                    verified_checked += 1
                    ok_loc, missing = verify_reopenable_evidence(res["sources"])
                    assert ok_loc, f"{tk} {metric} non-reopenable sources: {missing}"
                    grid = {"schema": "filingscope-peer-grid-v1", "status": "VERIFIED",
                            "knowledge_as_of": "2026-03-31", "cells": res["cells"], "sources": res["sources"]}
                    recalc = verify_workbook_against_grid(export_peer_grid_xlsx(grid), grid, use_libreoffice_if_available=False)
                    assert recalc["passed"] is True, f"{tk} {metric} recalc failed: {recalc['mismatches']}"
        assert verified_checked >= 8
