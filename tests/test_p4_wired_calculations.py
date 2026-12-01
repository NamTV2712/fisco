"""Priority 3 (P4-3) Acceptance & Negative Tests:
Wire 4-quarter TTM FCF, multi-year mean annual margin, and dynamic XBRL concept discovery
end-to-end through Chat, Chart 'Why this number?', and Excel recalculation — with explicit
missing-quarter and ambiguous-concept diagnostics.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

from src.ingestion.sec_client import SECEdgarClient
from src.ingestion.sec_corpus import SourceCache
from src.runtime.live_sec import LiveSecService
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.xlsx_recalc import verify_workbook_against_grid
from tests.test_live_sec_service import FakeSecClient

CACHE_M14 = Path(".local/filingscope/m14-sec/cache")


def _p3_wired_fixtures(*, drop_q3_2024: bool = False, include_ambiguous_tax: bool = True) -> dict[str, bytes]:
    """Pinned Apple-style SEC fixtures covering 4 consecutive quarters of FCF, 3 annual operating margins,
    one unambiguous unmapped GAAP concept (AllocatedShareBasedCompensationExpense), and one ambiguous pair."""
    tickers = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}}

    # Filings: FY2022 10-K, FY2023 10-K, Q3 FY2024 10-Q, FY2024 10-K, Q1 FY2025 10-Q, Q2 FY2025 10-Q
    filings = [
        ("0000320193-25-000057", "2025-05-02", "2025-03-29", "10-Q", "aapl-20250329.htm"),
        ("0000320193-25-000008", "2025-01-31", "2024-12-28", "10-Q", "aapl-20241228.htm"),
        ("0000320193-24-000123", "2024-11-01", "2024-09-28", "10-K", "aapl-20240928.htm"),
        ("0000320193-24-000081", "2024-08-02", "2024-06-29", "10-Q", "aapl-20240629.htm"),
        ("0000320193-24-000069", "2024-05-03", "2024-03-30", "10-Q", "aapl-20240330.htm"),
        ("0000320193-23-000106", "2023-11-03", "2023-09-30", "10-K", "aapl-20230930.htm"),
        ("0000320193-22-000108", "2022-10-28", "2022-09-24", "10-K", "aapl-20220924.htm"),
    ]
    if drop_q3_2024:
        filings = [f for f in filings if f[0] != "0000320193-24-000081"]

    sub = {
        "cik": "0000320193",
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "accessionNumber": [f[0] for f in filings],
                "filingDate": [f[1] for f in filings],
                "reportDate": [f[2] for f in filings],
                "acceptanceDateTime": [f"{f[1]}T16:30:00.000Z" for f in filings],
                "form": [f[3] for f in filings],
                "primaryDocument": [f[4] for f in filings],
                "items": [[] for _ in filings],
                "primaryDocDescription": [f[3] for f in filings],
            },
            "files": [],
        },
    }

    # Standalone quarterly OCF & CapEx for Q3 FY24, Q4 FY24, Q1 FY25, Q2 FY25:
    # Q3 FY24: OCF 28,858 - CapEx 2,151 = 26,707M
    # Q4 FY24: OCF 26,811 - CapEx 2,908 = 23,903M
    # Q1 FY25: OCF 29,935 - CapEx 2,940 = 26,995M
    # Q2 FY25: OCF 23,952 - CapEx 3,071 = 20,881M
    # TTM Q2 FY25 FCF = 26,707 + 23,903 + 26,995 + 20,881 = 98,486M!
    ocf_obs = [
        {"start": "2023-10-01", "end": "2024-03-30", "val": 62585000000, "accn": "0000320193-24-000069", "fy": 2024, "fp": "Q2", "form": "10-Q", "filed": "2024-05-03"},
        {"start": "2023-10-01", "end": "2024-06-29", "val": 91443000000, "accn": "0000320193-24-000081", "fy": 2024, "fp": "Q3", "form": "10-Q", "filed": "2024-08-02"},
        {"start": "2023-10-01", "end": "2024-09-28", "val": 118254000000, "accn": "0000320193-24-000123", "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2024-11-01"},
        {"start": "2024-09-29", "end": "2024-12-28", "val": 29935000000, "accn": "0000320193-25-000008", "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-01-31"},
        {"start": "2024-09-29", "end": "2025-03-29", "val": 53887000000, "accn": "0000320193-25-000057", "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
    ]
    capex_obs = [
        {"start": "2023-10-01", "end": "2024-03-30", "val": 4388000000, "accn": "0000320193-24-000069", "fy": 2024, "fp": "Q2", "form": "10-Q", "filed": "2024-05-03"},
        {"start": "2023-10-01", "end": "2024-06-29", "val": 6539000000, "accn": "0000320193-24-000081", "fy": 2024, "fp": "Q3", "form": "10-Q", "filed": "2024-08-02"},
        {"start": "2023-10-01", "end": "2024-09-28", "val": 9447000000, "accn": "0000320193-24-000123", "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2024-11-01"},
        {"start": "2024-09-29", "end": "2024-12-28", "val": 2940000000, "accn": "0000320193-25-000008", "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-01-31"},
        {"start": "2024-09-29", "end": "2025-03-29", "val": 6011000000, "accn": "0000320193-25-000057", "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
    ]
    if drop_q3_2024:
        ocf_obs = [o for o in ocf_obs if o["accn"] != "0000320193-24-000081"]
        capex_obs = [o for o in capex_obs if o["accn"] != "0000320193-24-000081"]

    us_gaap: dict[str, dict] = {
        "RevenueFromContractWithCustomerExcludingAssessedTax": {
            "label": "Revenue",
            "units": {
                "USD": [
                    {"start": "2021-09-26", "end": "2022-09-24", "val": 394328000000, "accn": "0000320193-22-000108", "fy": 2022, "fp": "FY", "form": "10-K", "filed": "2022-10-28"},
                    {"start": "2022-09-25", "end": "2023-09-30", "val": 383285000000, "accn": "0000320193-23-000106", "fy": 2023, "fp": "FY", "form": "10-K", "filed": "2023-11-03"},
                    {"start": "2023-10-01", "end": "2024-09-28", "val": 391035000000, "accn": "0000320193-24-000123", "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2024-11-01"},
                    {"start": "2024-09-29", "end": "2024-12-28", "val": 124300000000, "accn": "0000320193-25-000008", "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2025-01-31"},
                    {"start": "2024-12-29", "end": "2025-03-29", "val": 95359000000, "accn": "0000320193-25-000057", "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
                ]
            },
        },
        "OperatingIncomeLoss": {
            "label": "Operating Income",
            "units": {
                "USD": [
                    {"start": "2021-09-26", "end": "2022-09-24", "val": 119437000000, "accn": "0000320193-22-000108", "fy": 2022, "fp": "FY", "form": "10-K", "filed": "2022-10-28"},
                    {"start": "2022-09-25", "end": "2023-09-30", "val": 114301000000, "accn": "0000320193-23-000106", "fy": 2023, "fp": "FY", "form": "10-K", "filed": "2023-11-03"},
                    {"start": "2023-10-01", "end": "2024-09-28", "val": 123216000000, "accn": "0000320193-24-000123", "fy": 2024, "fp": "FY", "form": "10-K", "filed": "2024-11-01"},
                ]
            },
        },
        "NetCashProvidedByUsedInOperatingActivities": {"label": "Operating Cash Flow", "units": {"USD": ocf_obs}},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"label": "Capital Expenditures", "units": {"USD": capex_obs}},
        "AllocatedShareBasedCompensationExpense": {
            "label": "Share-Based Compensation Expense",
            "description": "Amount of expense for award under share-based payment arrangement.",
            "units": {
                "USD": [
                    {"start": "2024-12-29", "end": "2025-03-29", "val": 3226000000, "accn": "0000320193-25-000057", "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"},
                ]
            },
        },
    }
    if include_ambiguous_tax:
        us_gaap["CommercialPaperDebtCurrent"] = {
            "label": "Commercial Paper Debt",
            "description": "Carrying value of commercial paper debt obligations.",
            "units": {
                "USD": [{"end": "2025-03-29", "val": 5982000000, "accn": "0000320193-25-000057", "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"}]
            },
        }
        us_gaap["CommercialPaperDebtNoncurrent"] = {
            "label": "Commercial Paper Debt",
            "description": "Noncurrent carrying value of commercial paper debt obligations.",
            "units": {
                "USD": [{"end": "2025-03-29", "val": 12450000000, "accn": "0000320193-25-000057", "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-05-02"}]
            },
        }

    facts = {"cik": 320193, "entityName": "Apple Inc.", "facts": {"us-gaap": us_gaap}}
    html_map = {
        f"https://www.sec.gov/Archives/edgar/data/320193/{f[0].replace('-', '')}/{f[4]}": b"<html><body><p>Apple SEC Filing</p></body></html>"
        for f in filings
    }
    return {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(tickers).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000320193.json": json.dumps(sub).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json": json.dumps(facts).encode("utf-8"),
        **html_map,
    }


def test_p4_3_ttm_fcf_wired_end_to_end_chat_chart_excel_and_missing_quarter_reason(tmp_path: Path):
    """Chat TTM FCF resolves $98,486M (EN & VI), shows operands in chart_spec, recalculates in Excel,
    and names the exact missing quarter(s) when a quarter is unavailable."""
    svc = LiveSecService(root=tmp_path / "full", client=FakeSecClient(_p3_wired_fixtures()))
    r_en = svc.answer_live_question(
        "What was Apple's trailing four-quarter free cash flow as of Q2 FY2025?",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    r_vi = svc.answer_live_question(
        "Dòng tiền tự do 4 quý gần nhất của Apple tính đến Q2 FY2025 là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        language="vi",
    )
    assert r_en["status"] == "VERIFIED"
    assert r_vi["status"] == "VERIFIED"
    assert r_en["plan_sha256"] == r_vi["plan_sha256"]
    cell = r_en["cells"][0]
    assert Decimal(cell["value"]) == Decimal("98486000000")
    assert cell["derivation_method"] == "rolling_4q_sum"

    why = r_en["chart_spec"]["why_this_number"][cell["cell_id"]]
    assert why["derivation_method"] == "rolling_4q_sum"
    assert len(why["operands"]) >= 6

    grid = {"schema": "filingscope-peer-grid-v1", "status": "VERIFIED", "knowledge_as_of": "2026-03-31",
            "cells": r_en["cells"], "sources": r_en["sources"]}
    recalc = verify_workbook_against_grid(export_peer_grid_xlsx(grid), grid, use_libreoffice_if_available=False)
    assert recalc["passed"] is True
    assert recalc["mismatches"] == []

    # Missing Q3 FY2024 -> MUST NOT return VERIFIED, and MUST explicitly identify which quarter(s) prevented calculation!
    svc_gap = LiveSecService(root=tmp_path / "gap", client=FakeSecClient(_p3_wired_fixtures(drop_q3_2024=True)))
    r_gap = svc_gap.answer_live_question(
        "What was Apple's trailing four-quarter free cash flow as of Q2 FY2025?",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    assert r_gap["status"] != "VERIFIED"
    reason_str = str(r_gap["cells"][0].get("reason") or "")
    assert "Q3 FY2024" in reason_str or "Q4 FY2024" in reason_str


def test_p4_3_three_year_mean_margin_wired_end_to_end_range_and_anchored_en_vi_excel(tmp_path: Path):
    """3-year mean operating margin returns ONE aggregated MeanNode cell (30.54%, NEVER 3 unaggregated cells),
    supports both explicit range and '3-year ending FY2024' in EN & VI, and recalculates in Excel."""
    svc = LiveSecService(root=tmp_path, client=FakeSecClient(_p3_wired_fixtures()))

    r_range_en = svc.answer_live_question(
        "What was Apple's mean annual operating margin for FY2022 to FY2024?",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    r_range_vi = svc.answer_live_question(
        "Biên lợi nhuận hoạt động trung bình của Apple giai đoạn FY2022 đến FY2024 là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        language="vi",
    )
    r_anchor = svc.answer_live_question(
        "What was Apple's 3-year average operating margin ending FY2024?",
        knowledge_as_of="2026-03-31",
        language="en",
    )

    assert r_range_en["status"] == "VERIFIED"
    assert r_range_vi["status"] == "VERIFIED"
    assert r_anchor["status"] == "VERIFIED"
    assert r_range_en["plan_sha256"] == r_range_vi["plan_sha256"] == r_anchor["plan_sha256"]
    assert len(r_range_en["cells"]) == 1  # Aggregated into ONE MeanNode cell!
    cell = r_range_en["cells"][0]
    assert cell["display_value"] == "30.54%"
    assert cell["derivation_method"] == "mean_of_ratios"
    assert cell["formula_variant"] == "mean_of_ratios"

    why = r_range_en["chart_spec"]["why_this_number"][cell["cell_id"]]
    assert why["derivation_method"] == "mean_of_ratios"
    assert len(why["operands"]) == 6  # 3 years × (operating_income + revenue)

    grid = {"schema": "filingscope-peer-grid-v1", "status": "VERIFIED", "knowledge_as_of": "2026-03-31",
            "cells": r_range_en["cells"], "sources": r_range_en["sources"]}
    recalc = verify_workbook_against_grid(export_peer_grid_xlsx(grid), grid, use_libreoffice_if_available=False)
    assert recalc["passed"] is True
    assert recalc["mismatches"] == []

    # Missing FY2021 in a 4-year range FY2021..FY2024 -> names FY2021 as missing period!
    r_miss = svc.answer_live_question(
        "What was Apple's mean annual operating margin for FY2021 to FY2024?",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    assert r_miss["status"] != "VERIFIED"
    assert "FY2021" in str(r_miss["cells"][0].get("reason") or "")


def test_p4_3_dynamic_concept_discovery_in_chat_chart_excel_and_ambiguity_abstention(tmp_path: Path):
    """Unmapped GAAP line item (Share-based compensation) resolves end-to-end via Chat + Chart + Excel in EN & VI;
    ambiguous competing XBRL concepts abstain cleanly with explicit candidate list."""
    svc = LiveSecService(root=tmp_path, client=FakeSecClient(_p3_wired_fixtures()))

    r_en = svc.answer_live_question(
        "What was Apple's share-based compensation expense in Q2 FY2025?",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    r_vi = svc.answer_live_question(
        "Chi phí thưởng cổ phiếu của Apple Q2 FY2025 là bao nhiêu?",
        knowledge_as_of="2026-03-31",
        language="vi",
    )
    assert r_en["status"] == "VERIFIED"
    assert r_vi["status"] == "VERIFIED"
    cell = r_en["cells"][0]
    assert Decimal(cell["value"]) == Decimal("3226000000")
    assert cell["xbrl_concept"] == "us-gaap:AllocatedShareBasedCompensationExpense"
    assert cell["derivation_method"] == "dynamic_concept_discovery"
    assert Decimal(r_vi["cells"][0]["value"]) == Decimal("3226000000")

    why = r_en["chart_spec"]["why_this_number"][cell["cell_id"]]
    assert "AllocatedShareBasedCompensationExpense" in (why["definition_en"] or "")
    assert len(why["operands"]) == 1

    grid = {"schema": "filingscope-peer-grid-v1", "status": "VERIFIED", "knowledge_as_of": "2026-03-31",
            "cells": r_en["cells"], "sources": r_en["sources"]}
    recalc = verify_workbook_against_grid(export_peer_grid_xlsx(grid), grid, use_libreoffice_if_available=False)
    assert recalc["passed"] is True
    assert recalc["mismatches"] == []

    # Ambiguous concept ('commercial paper debt') -> ABSTAIN with ambiguous_xbrl_concept & explicit candidate list!
    r_amb = svc.answer_live_question(
        "What was Apple's commercial paper debt in Q2 FY2025?",
        knowledge_as_of="2026-03-31",
        language="en",
    )
    assert r_amb["status"] == "ABSTAIN"
    assert "ambiguous_xbrl_concept" in (r_amb.get("verification") or {}).get("reason_codes", ())
    assert "CommercialPaperDebtCurrent" in r_amb["answer"]
    assert "CommercialPaperDebtNoncurrent" in r_amb["answer"]
    assert len(r_amb.get("discovered_concepts") or []) >= 2


@pytest.mark.skipif(not CACHE_M14.is_dir(), reason="Requires local M14 offline SEC cache")
def test_p4_3_real_m14_cache_dynamic_concept_discovery_and_ttm_mean_excel(tmp_path: Path):
    """Verify real M14 Apple Company Facts unambiguous dynamic discovery (SG&A = $6,728M + Excel recalc)
    and ambiguous concept abstention (depreciation & amortization)."""
    with patch("socket.socket.connect", side_effect=OSError("offline")):
        svc = LiveSecService(root=tmp_path, client=None)
        svc.cache = SourceCache(CACHE_M14, None)
        r_sga = svc.answer_live_question(
            "What was Apple's selling general and administrative expense in Q2 FY2025?",
            knowledge_as_of="2026-03-31",
            language="en",
        )
        assert r_sga["status"] == "VERIFIED"
        assert r_sga["cells"][0]["xbrl_concept"] == "us-gaap:SellingGeneralAndAdministrativeExpense"
        assert Decimal(r_sga["cells"][0]["value"]) == Decimal("6728000000")
        grid = {"schema": "filingscope-peer-grid-v1", "status": "VERIFIED", "knowledge_as_of": "2026-03-31",
                "cells": r_sga["cells"], "sources": r_sga["sources"]}
        recalc = verify_workbook_against_grid(export_peer_grid_xlsx(grid), grid, use_libreoffice_if_available=False)
        assert recalc["passed"] is True

        r_amb = svc.answer_live_question(
            "What was Apple's depreciation and amortization in Q2 FY2025?",
            knowledge_as_of="2026-03-31",
            language="en",
        )
        assert r_amb["status"] == "ABSTAIN"
        assert "ambiguous_xbrl_concept" in (r_amb.get("verification") or {}).get("reason_codes", ())
        assert len(r_amb.get("discovered_concepts") or []) >= 2
