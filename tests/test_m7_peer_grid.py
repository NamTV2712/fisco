"""M7 tests: 8-quarter peer grid (12-quarter history), PepsiCo Q2 FY2024 standalone OCF derivation + XLSX export, fiscal comparability, zero-denominator guard, unrelated disclosure amendments, and filing-level HTML table fallback."""

from __future__ import annotations

import io
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from tests.test_live_sec_service import FakeSecClient, TICKER_MAP_FIXTURE


# --- M7 First End-to-End Acceptance Case: PepsiCo FY2024 Q2 Standalone Operating Cash Flow ---
# Q1 FY2024 (12 weeks ended 2024-03-23): USD -1,041M, accession 0000077476-24-000017
# Q2 YTD FY2024 (24 weeks ended 2024-06-15): USD +1,315M, accession 0000077476-24-000042
# Standalone Q2 FY2024 OCF MUST derive as: 1,315M - (-1,041M) = USD 2,356 million (84 days: 2024-03-24..2024-06-15)

PEPSI_2024_SUBMISSIONS = {
    "cik": "0000077476",
    "entityType": "operating",
    "name": "PEPSICO INC",
    "filings": {
        "recent": {
            "accessionNumber": [
                "0000077476-24-000055",  # Unrelated disclosure 10-Q/A (no financial facts)
                "0000077476-24-000042",  # Q2 FY2024 10-Q (24 weeks ended 2024-06-15)
                "0000077476-24-000017",  # Q1 FY2024 10-Q (12 weeks ended 2024-03-23)
            ],
            "filingDate": ["2024-08-01", "2024-07-11", "2024-04-23"],
            "reportDate": ["2024-06-15", "2024-06-15", "2024-03-23"],
            "acceptanceDateTime": [
                "2024-08-01T16:00:00.000Z",
                "2024-07-11T11:30:00.000Z",
                "2024-04-23T11:30:00.000Z",
            ],
            "form": ["10-Q/A", "10-Q", "10-Q"],
            "primaryDocument": ["pep-20240615_a.htm", "pep-20240615.htm", "pep-20240323.htm"],
            "items": [[], [], []],
            "primaryDocDescription": ["10-Q/A", "10-Q", "10-Q"],
        },
        "files": [],
    },
}

PEPSI_2024_FACTS = {
    "cik": 77476,
    "entityName": "PEPSICO INC",
    "facts": {
        "us-gaap": {
            "NetCashProvidedByUsedInOperatingActivities": {
                "label": "Net Cash Provided by (Used in) Operating Activities",
                "units": {
                    "USD": [
                        {
                            "start": "2023-12-31",
                            "end": "2024-03-23",
                            "val": -1041000000,
                            "accn": "0000077476-24-000017",
                            "fy": 2024,
                            "fp": "Q1",
                            "form": "10-Q",
                            "filed": "2024-04-23",
                        },
                        {
                            "start": "2023-12-31",
                            "end": "2024-06-15",
                            "val": 1315000000,
                            "accn": "0000077476-24-000042",
                            "fy": 2024,
                            "fp": "Q2",
                            "form": "10-Q",
                            "filed": "2024-07-11",
                        },
                    ]
                },
            },
        }
    },
}

PEPSI_Q1_2024_HTML = b"""
<html><body>
<h2>Condensed Consolidated Statement of Cash Flows</h2>
<table>
  <tr><th>(in millions)</th><th>12 Weeks Ended March 23, 2024</th></tr>
  <tr><td>Net Cash Provided by (Used in) Operating Activities</td><td>(1,041)</td></tr>
</table>
</body></html>
"""

PEPSI_Q2_2024_HTML = b"""
<html><body>
<h2>Condensed Consolidated Statement of Cash Flows</h2>
<table>
  <tr><th>(in millions)</th><th>24 Weeks Ended June 15, 2024</th></tr>
  <tr><td>Net Cash Provided by (Used in) Operating Activities</td><td>1,315</td></tr>
</table>
</body></html>
"""

PEPSI_Q2_2024_UNRELATED_AMEND_HTML = b"""
<html><body>
<h2>Explanatory Note</h2>
<p>This Form 10-Q/A is filed solely to correct a typographical error in Exhibit 31.1 certification.</p>
</body></html>
"""


def test_m7_pepsico_q2_2024_standalone_ocf_derivation_and_xlsx_export(tmp_path: Path) -> None:
    fixtures = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(PEPSI_2024_SUBMISSIONS).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000077476.json": json.dumps(PEPSI_2024_FACTS).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000017/pep-20240323.htm": PEPSI_Q1_2024_HTML,
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000042/pep-20240615.htm": PEPSI_Q2_2024_HTML,
        "https://www.sec.gov/Archives/edgar/data/77476/000007747624000055/pep-20240615_a.htm": PEPSI_Q2_2024_UNRELATED_AMEND_HTML,
    }
    svc = LiveSecService(root=tmp_path / "m7_pep", client=FakeSecClient(fixtures))

    # Build grid after the unrelated 10-Q/A was filed (2024-08-15):
    # - Q2 FY2024 standalone OCF MUST be USD 2,356 million (derived=True)
    # - BOTH source statements (0000077476-24-000042 and 0000077476-24-000017) preserved!
    # - Unrelated 10-Q/A (0000077476-24-000055) MUST NOT hijack the financial cell's source!
    grid = svc.build_peer_grid(
        ["PEP"],
        kpis=["operating_cash_flow"],
        display_quarters=2,
        history_quarters=4,
        knowledge_as_of="2024-08-15",
    )
    assert grid["status"] == "VERIFIED"
    q2_cell = next(c for c in grid["cells"] if c["fiscal_period"] == "Q2 FY2024")
    assert q2_cell["status"] == "verified"
    assert q2_cell["value"] == "2356000000"
    assert q2_cell["display_value"] == "USD 2,356 million"
    assert q2_cell["derived"] is True
    assert q2_cell["derivation_method"] == "ytd_difference"
    assert q2_cell["period_start"] == "2024-03-24"
    assert q2_cell["period_end"] == "2024-06-15"
    assert q2_cell["duration_days"] == 84
    assert "12_week_quarter" in q2_cell["comparability_flags"]
    assert q2_cell["operand_accessions"] == ["0000077476-24-000042", "0000077476-24-000017"]
    assert "0000077476-24-000055" not in q2_cell["operand_accessions"]

    # Both HTML source statements are bound to exact table cells with official SEC URLs!
    by_acc = {s["accession"]: s for s in grid["sources"]}
    assert "0000077476-24-000042" in by_acc
    assert "0000077476-24-000017" in by_acc
    assert by_acc["0000077476-24-000042"]["url"].endswith("/pep-20240615.htm")
    assert by_acc["0000077476-24-000017"]["url"].endswith("/pep-20240323.htm")
    assert by_acc["0000077476-24-000042"]["locator_type"] == "html_table_cell"
    assert by_acc["0000077476-24-000017"]["locator_type"] == "html_table_cell"

    # Also verify XLSX export contains the exact value (2356), live Excel formula, units, and both accessions!
    xlsx_path = tmp_path / "pepsico_q2_2024.xlsx"
    xlsx_bytes = export_peer_grid_xlsx(grid, output_path=xlsx_path)
    assert xlsx_path.is_file()
    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    assert set(wb.sheetnames) == {"Peer Grid", "Operands", "Provenance"}

    ws_grid = wb["Peer Grid"]
    headers = [cell.value for cell in ws_grid[1]]
    rows = [dict(zip(headers, [cell.value for cell in row], strict=True)) for row in ws_grid.iter_rows(min_row=2)]
    q2_row = next(r for r in rows if r["Fiscal Period"] == "Q2 FY2024")
    assert q2_row["Value"] == 2356.0
    assert q2_row["Unit"] == "USD millions"
    assert q2_row["Derived"] is True
    assert isinstance(q2_row["Excel Formula"], str) and q2_row["Excel Formula"].startswith("=Operands!F")
    assert "-" in q2_row["Excel Formula"]
    assert "0000077476-24-000042" in q2_row["Accessions"]
    assert "0000077476-24-000017" in q2_row["Accessions"]

    ws_ops = wb["Operands"]
    op_headers = [cell.value for cell in ws_ops[1]]
    op_rows = [dict(zip(op_headers, [cell.value for cell in row], strict=True)) for row in ws_ops.iter_rows(min_row=2)]
    op_by_acc = {r["Accession"]: r for r in op_rows}
    assert op_by_acc["0000077476-24-000042"]["Value (Scaled)"] == 1315.0
    assert op_by_acc["0000077476-24-000017"]["Value (Scaled)"] == -1041.0


def _build_12_quarter_issuer_fixtures(
    *,
    cik: int,
    ticker: str,
    title: str,
    quarter_days: int = 91,
    zero_prior_rev_on_oldest: bool = False,
) -> dict[str, bytes]:
    """Generate 12 consecutive quarters (FY2022 Q1 .. FY2024 Q4) with native Q1-Q3 + FY annual (to test Q4 derivation & 8-quarter YoY display)."""
    sub_acc: list[str] = []
    sub_filed: list[str] = []
    sub_report: list[str] = []
    sub_accept: list[str] = []
    sub_form: list[str] = []
    sub_doc: list[str] = []
    sub_items: list[list[str]] = []
    sub_desc: list[str] = []

    rev_rows: list[dict[str, Any]] = []
    cogs_rows: list[dict[str, Any]] = []
    opinc_rows: list[dict[str, Any]] = []
    ocf_rows: list[dict[str, Any]] = []
    asset_rows: list[dict[str, Any]] = []
    html_payloads: dict[str, bytes] = {}

    norm_cik = str(cik).zfill(10)
    cur_start = date(2022, 1, 1)
    seq = 10
    for fy in (2022, 2023, 2024):
        fy_start = cur_start
        ytd_rev = 0
        ytd_cogs = 0
        ytd_opinc = 0
        ytd_ocf = 0
        for q_num in (1, 2, 3, 4):
            seq += 1
            q_end = cur_start + timedelta(days=quarter_days - 1)
            filed = q_end + timedelta(days=30)
            form = "10-K" if q_num == 4 else "10-Q"
            fp = "FY" if q_num == 4 else f"Q{q_num}"
            acc = f"{norm_cik}-{str(filed.year)[-2:]}-{seq:06d}"
            doc = f"{ticker.lower()}-{q_end.strftime('%Y%m%d')}.htm"

            sub_acc.insert(0, acc)
            sub_filed.insert(0, filed.isoformat())
            sub_report.insert(0, q_end.isoformat())
            sub_accept.insert(0, f"{filed.isoformat()}T16:00:00.000Z")
            sub_form.insert(0, form)
            sub_doc.insert(0, doc)
            sub_items.insert(0, [])
            sub_desc.insert(0, form)

            q_rev = 0 if (zero_prior_rev_on_oldest and fy == 2022 and q_num == 1) else (10_000 + (fy - 2022) * 1_000 + q_num * 200) * 1_000_000
            q_cogs = int(q_rev * 0.40)
            q_opinc = int(q_rev * 0.25)
            q_ocf = int(q_rev * 0.30)
            q_assets = (100_000 + seq * 500) * 1_000_000

            ytd_rev += q_rev
            ytd_cogs += q_cogs
            ytd_opinc += q_opinc
            ytd_ocf += q_ocf

            if q_num < 4:
                # Native standalone Q1-Q3 for revenue/cogs/opinc + YTD for Q2/Q3 (for Q4 derivation!)
                for rows, q_val, y_val in (
                    (rev_rows, q_rev, ytd_rev),
                    (cogs_rows, q_cogs, ytd_cogs),
                    (opinc_rows, q_opinc, ytd_opinc),
                    (ocf_rows, q_ocf, ytd_ocf),
                ):
                    rows.append({
                        "start": cur_start.isoformat(), "end": q_end.isoformat(), "val": q_val,
                        "accn": acc, "fy": fy, "fp": fp, "form": form, "filed": filed.isoformat(),
                    })
                    if q_num in (2, 3):
                        rows.append({
                            "start": fy_start.isoformat(), "end": q_end.isoformat(), "val": y_val,
                            "accn": acc, "fy": fy, "fp": fp, "form": form, "filed": filed.isoformat(),
                        })
            else:
                # 10-K reports full-year annual ONLY (forcing Q4 standalone derivation: FY - Q3 YTD!)
                for rows, y_val in (
                    (rev_rows, ytd_rev),
                    (cogs_rows, ytd_cogs),
                    (opinc_rows, ytd_opinc),
                    (ocf_rows, ytd_ocf),
                ):
                    rows.append({
                        "start": fy_start.isoformat(), "end": q_end.isoformat(), "val": y_val,
                        "accn": acc, "fy": fy, "fp": "FY", "form": "10-K", "filed": filed.isoformat(),
                    })

            asset_rows.append({
                "end": q_end.isoformat(), "val": q_assets,
                "accn": acc, "fy": fy, "fp": fp, "form": form, "filed": filed.isoformat(),
            })
            html_payloads[f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"] = (
                f"<html><body><h2>Financial Statements</h2><p>{title} {fp} FY{fy}</p></body></html>".encode("utf-8")
            )
            cur_start = q_end + timedelta(days=1)

    submissions = {
        "cik": norm_cik,
        "entityType": "operating",
        "name": title,
        "filings": {
            "recent": {
                "accessionNumber": sub_acc,
                "filingDate": sub_filed,
                "reportDate": sub_report,
                "acceptanceDateTime": sub_accept,
                "form": sub_form,
                "primaryDocument": sub_doc,
                "items": sub_items,
                "primaryDocDescription": sub_desc,
            },
            "files": [],
        },
    }
    facts = {
        "cik": cik,
        "entityName": title,
        "facts": {
            "us-gaap": {
                "Revenues": {"label": "Revenues", "units": {"USD": rev_rows}},
                "CostOfRevenue": {"label": "Cost of Revenue", "units": {"USD": cogs_rows}},
                "OperatingIncomeLoss": {"label": "Operating Income", "units": {"USD": opinc_rows}},
                "NetCashProvidedByUsedInOperatingActivities": {"label": "Operating Cash Flow", "units": {"USD": ocf_rows}},
                "Assets": {"label": "Assets", "units": {"USD": asset_rows}},
            }
        },
    }
    return {
        f"https://data.sec.gov/submissions/CIK{norm_cik}.json": json.dumps(submissions).encode("utf-8"),
        f"https://data.sec.gov/api/xbrl/companyfacts/CIK{norm_cik}.json": json.dumps(facts).encode("utf-8"),
        **html_payloads,
    }


def test_m7_eight_quarter_grid_all_eight_kpis_q4_derivation_pp_and_zero_denom_guard(tmp_path: Path) -> None:
    fixtures = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        **_build_12_quarter_issuer_fixtures(
            cik=858877,
            ticker="CSCO",
            title="CISCO SYSTEMS, INC.",
            quarter_days=91,
            zero_prior_rev_on_oldest=True,  # Makes Q1 FY2023 YoY revenue growth have zero denominator!
        ),
        **_build_12_quarter_issuer_fixtures(
            cik=77476,
            ticker="PEP",
            title="PEPSICO INC",
            quarter_days=84,  # 12-week quarters vs Cisco 13-week quarters -> triggers unequal_quarter_length!
        ),
    }
    svc = LiveSecService(root=tmp_path / "m7_8q", client=FakeSecClient(fixtures))

    grid = svc.build_peer_grid(
        ["CSCO", "PEP"],
        display_quarters=8,
        history_quarters=12,
        knowledge_as_of="2025-06-01",
    )
    assert len(grid["kpis"]) == 8
    assert grid["issuers"][0]["history_quarters_discovered"] == 12
    assert len(grid["issuers"][0]["display_quarters"]) == 8

    # Unequal quarter lengths (91d vs 84d) flagged and misleading rankings suppressed!
    assert "unequal_quarter_length" in grid["comparability_flags"]
    assert grid["ranking_suppressed"] is True

    by_key = {(c["ticker"], c["fiscal_period"], c["metric_id"]): c for c in grid["cells"]}

    # Q4 FY2024 derived from FY2024 annual minus Q3 YTD FY2024 with BOTH accessions preserved!
    q4_rev = by_key[("CSCO", "Q4 FY2024", "revenue")]
    assert q4_rev["status"] == "verified"
    assert q4_rev["derived"] is True
    assert q4_rev["derivation_method"] == "ytd_difference"
    assert len(q4_rev["operand_accessions"]) == 2

    # Operating margin verified + YoY change expressed in percentage points (pp)!
    q4_om = by_key[("CSCO", "Q4 FY2024", "operating_margin")]
    assert q4_om["status"] == "verified"
    assert q4_om["display_value"] == "25.00%"
    assert q4_om["yoy_margin_change_pp"] == "0.00 pp"

    # Zero denominator on Q1 FY2023 YoY revenue growth MUST be withheld as incomparable!
    q1_yoy = by_key[("CSCO", "Q1 FY2023", "yoy_revenue_growth")]
    assert q1_yoy["status"] == "incomparable"
    assert q1_yoy["reason"] == "zero_denominator"


def test_m7_missing_standard_tag_filing_table_fallback_and_ambiguous_gap(tmp_path: Path) -> None:
    sub = {
        "cik": "0000858877",
        "entityType": "operating",
        "name": "CISCO SYSTEMS, INC.",
        "filings": {
            "recent": {
                "accessionNumber": ["0000858877-25-000022", "0000858877-25-000011"],
                "filingDate": ["2025-02-18", "2024-11-18"],
                "reportDate": ["2025-01-25", "2024-10-26"],
                "acceptanceDateTime": ["2025-02-18T16:00:00.000Z", "2024-11-18T16:00:00.000Z"],
                "form": ["10-Q", "10-Q"],
                "primaryDocument": ["csco-20250125.htm", "csco-20241026.htm"],
                "items": [[], []],
                "primaryDocDescription": ["10-Q", "10-Q"],
            },
            "files": [],
        },
    }
    # Company Facts has NO CostOfRevenue tag at all (missing standard tag!)
    facts_missing_cogs = {
        "cik": 858877,
        "entityName": "CISCO SYSTEMS, INC.",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "label": "Revenues",
                    "units": {
                        "USD": [
                            {
                                "start": "2024-07-28", "end": "2024-10-26", "val": 13841000000,
                                "accn": "0000858877-25-000011", "fy": 2025, "fp": "Q1", "form": "10-Q", "filed": "2024-11-18",
                            },
                            {
                                "start": "2024-10-27", "end": "2025-01-25", "val": 13991000000,
                                "accn": "0000858877-25-000022", "fy": 2025, "fp": "Q2", "form": "10-Q", "filed": "2025-02-18",
                            },
                        ]
                    },
                }
            }
        },
    }
    # Q2 HTML has an unambiguous Cost of sales table row -> filing-level HTML fallback succeeds!
    q2_html = b"""
    <html><body>
    <h2>Consolidated Statements of Operations</h2>
    <table>
      <tr><th>(in millions)</th><th>January 25, 2025</th></tr>
      <tr><td>Total revenue</td><td>13,991</td></tr>
      <tr><td>Total cost of sales</td><td>4,890</td></tr>
    </table>
    </body></html>
    """
    # Q1 HTML has TWO conflicting plausible Cost of sales rows -> MUST return named gap `ambiguous_issuer_concept_mapping`!
    q1_ambiguous_html = b"""
    <html><body>
    <h2>Consolidated Statements of Operations</h2>
    <table>
      <tr><th>(in millions)</th><th>October 26, 2024</th></tr>
      <tr><td>Cost of sales</td><td>4,700</td></tr>
      <tr><td>Total cost of sales</td><td>4,810</td></tr>
    </table>
    </body></html>
    """
    fixtures = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(TICKER_MAP_FIXTURE).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000858877.json": json.dumps(sub).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000858877.json": json.dumps(facts_missing_cogs).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/858877/000085887725000022/csco-20250125.htm": q2_html,
        "https://www.sec.gov/Archives/edgar/data/858877/000085887725000011/csco-20241026.htm": q1_ambiguous_html,
    }
    svc = LiveSecService(root=tmp_path / "m7_fb", client=FakeSecClient(fixtures))
    grid = svc.build_peer_grid(
        ["CSCO"],
        kpis=["cost_of_revenue"],
        display_quarters=2,
        history_quarters=4,
        knowledge_as_of="2025-06-01",
    )
    by_q = {c["fiscal_period"]: c for c in grid["cells"]}

    # Q2 resolved via filing-level HTML table fallback with concept_mapping_version & html_table_cell locator!
    assert by_q["Q2 FY2025"]["status"] == "verified"
    assert by_q["Q2 FY2025"]["value"] == "4890000000"
    assert by_q["Q2 FY2025"]["derivation_method"] == "filing_html_table"
    src_q2 = next(s for s in grid["sources"] if s["accession"] == "0000858877-25-000022")
    assert src_q2["locator_type"] == "html_table_cell"
    assert src_q2["concept_mapping_version"] == "filingscope-sec-concept-map-v2"

    # Q1 returned named ambiguity gap instead of guessing!
    assert by_q["Q1 FY2025"]["status"] == "missing"
    assert by_q["Q1 FY2025"]["reason"] == "ambiguous_issuer_concept_mapping"
