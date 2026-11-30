"""Acceptance tests for the market-independent core, SEC adapter, EN-VI 20/20 parity,
Margin Bridge endpoints + driver verifier, expanded KPIs, scenarios, forecasting, and PostgreSQL/disk caching."""

from __future__ import annotations

import io
import json
import math
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import load_workbook

from src.ingestion.company_facts import RevisionPolicy, requested_revision_policies
from src.ingestion.sec_client import FilingMetadata, SECEdgarClient
from src.ingestion.sec_mda_indexer import FilingEvidenceUnit
from src.mcp.sec_server import FilingScopeSecMcpServer
from src.runtime.calc_tree import LeafNode, calc_tree_from_dict, evaluate_calc_tree
from src.runtime.forecasting import (
    QuarterRevenuePoint,
    evaluate_rolling_forecasts,
    forecast_next_quarter_revenue_growth,
)
from src.runtime.live_sec import LiveSecService
from src.runtime.live_sec_planner import (
    compute_evidence_fingerprint,
    compute_rendered_digest,
    detect_reporting_basis,
)
from src.runtime.margin_bridge import (
    MarginBridgeRequest,
    explain_margin_change_from_units,
)
from src.runtime.market_provider import (
    NormalizedFact,
    NormalizedFiling,
    NormalizedIssuer,
    SourceLocator,
    StaticFixtureProvider,
    UnsupportedMarketError,
    build_peer_grid_from_provider,
    vietnam_accounting_regime_for_fiscal_year,
)
from src.runtime.mda_driver_rag import DiskMdaEmbeddingCache, retrieve_margin_evidence
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.scenarios import (
    build_filing_event_timeline,
    build_peer_trend_series,
    evaluate_operating_margin_scenario,
)
from src.runtime.sec_fact_engine import extract_filing_html_table_fallback
from src.runtime.weekly_brief import WeeklyBriefStore


class _FakeSecClient(SECEdgarClient):
    def __init__(self, payloads: dict[str, bytes]) -> None:
        super().__init__(user_agent="FiScoTest test@example.com")
        self.payloads = payloads

    def fetch_bounded(self, url: str, *, max_bytes: int | None = None) -> bytes:
        _ = max_bytes
        if url not in self.payloads:
            raise FileNotFoundError(url)
        return self.payloads[url]


def _minimal_sec_service(tmp_path: Path) -> LiveSecService:
    ticker_map = {
        "0": {"cik_str": 858877, "ticker": "CSCO", "title": "CISCO SYSTEMS, INC."},
        "1": {"cik_str": 77476, "ticker": "PEP", "title": "PEPSICO INC"},
    }
    sub_csco = {
        "cik": "0000858877",
        "name": "CISCO SYSTEMS, INC.",
        "filings": {
            "recent": {
                "accessionNumber": ["0000858877-25-000030", "0000858877-25-000020", "0000858877-24-000010"],
                "filingDate": ["2025-05-20", "2025-02-20", "2024-05-20"],
                "reportDate": ["2025-04-26", "2025-01-25", "2024-04-27"],
                "acceptanceDateTime": [
                    "2025-05-20T16:00:00.000Z",
                    "2025-02-20T16:00:00.000Z",
                    "2024-05-20T16:00:00.000Z",
                ],
                "form": ["10-Q/A", "10-Q", "10-Q"],
                "primaryDocument": ["csco-20250426a.htm", "csco-20250125.htm", "csco-20240427.htm"],
            }
        },
    }
    facts_csco = {
        "cik": 858877,
        "entityName": "CISCO SYSTEMS, INC.",
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "start": "2024-10-27",
                                "end": "2025-01-25",
                                "val": 13991000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            },
                            {
                                "start": "2024-10-27",
                                "end": "2025-01-25",
                                "val": 14050000000,
                                "accn": "0000858877-25-000030",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q/A",
                                "filed": "2025-05-20",
                            },
                            {
                                "start": "2024-01-28",
                                "end": "2024-04-27",
                                "val": 12700000000,
                                "accn": "0000858877-24-000010",
                                "fy": 2024,
                                "fp": "Q3",
                                "form": "10-Q",
                                "filed": "2024-05-20",
                            },
                        ]
                    }
                },
                "OperatingIncomeLoss": {
                    "units": {
                        "USD": [
                            {
                                "start": "2024-10-27",
                                "end": "2025-01-25",
                                "val": 3113000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            },
                            {
                                "start": "2024-01-28",
                                "end": "2024-04-27",
                                "val": 2700000000,
                                "accn": "0000858877-24-000010",
                                "fy": 2024,
                                "fp": "Q3",
                                "form": "10-Q",
                                "filed": "2024-05-20",
                            },
                        ]
                    }
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {
                        "USD": [
                            {
                                "start": "2024-10-27",
                                "end": "2025-01-25",
                                "val": 2200000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            }
                        ]
                    }
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "units": {
                        "USD": [
                            {
                                "start": "2024-10-27",
                                "end": "2025-01-25",
                                "val": 200000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            }
                        ]
                    }
                },
                "AssetsCurrent": {
                    "units": {
                        "USD": [
                            {
                                "end": "2025-01-25",
                                "val": 35000000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            }
                        ]
                    }
                },
                "InventoryNet": {
                    "units": {
                        "USD": [
                            {
                                "end": "2025-01-25",
                                "val": 5000000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            }
                        ]
                    }
                },
                "LiabilitiesCurrent": {
                    "units": {
                        "USD": [
                            {
                                "end": "2025-01-25",
                                "val": 20000000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            }
                        ]
                    }
                },
                "Assets": {
                    "units": {
                        "USD": [
                            {
                                "end": "2025-01-25",
                                "val": 110000000000,
                                "accn": "0000858877-25-000020",
                                "fy": 2025,
                                "fp": "Q2",
                                "form": "10-Q",
                                "filed": "2025-02-20",
                            }
                        ]
                    }
                },
            }
        },
    }
    html_q2 = b"<html><body><h2>Condensed Consolidated Statements</h2><p>Revenue 13,991 million</p></body></html>"
    html_q2a = b"<html><body><h2>Condensed Consolidated Statements (Amended)</h2><p>Revenue 14,050 million</p></body></html>"
    html_q3 = b"<html><body><h2>Condensed Consolidated Statements</h2><p>Revenue 12,700 million</p></body></html>"
    sub_pep = {
        "cik": "0000077476",
        "name": "PEPSICO INC",
        "filings": {"recent": {"accessionNumber": [], "filingDate": [], "reportDate": [], "form": [], "primaryDocument": []}},
    }
    facts_pep = {"cik": 77476, "entityName": "PEPSICO INC", "facts": {"us-gaap": {}}}
    payloads = {
        SECEdgarClient.TICKER_MAP_URL: json.dumps(ticker_map).encode("utf-8"),
        "https://data.sec.gov/submissions/CIK0000858877.json": json.dumps(sub_csco).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000858877.json": json.dumps(facts_csco).encode("utf-8"),
        "https://www.sec.gov/Archives/edgar/data/858877/000085887725000020/csco-20250125.htm": html_q2,
        "https://www.sec.gov/Archives/edgar/data/858877/000085887725000030/csco-20250426a.htm": html_q2a,
        "https://www.sec.gov/Archives/edgar/data/858877/000085887724000010/csco-20240427.htm": html_q3,
        "https://data.sec.gov/submissions/CIK0000077476.json": json.dumps(sub_pep).encode("utf-8"),
        "https://data.sec.gov/api/xbrl/companyfacts/CIK0000077476.json": json.dumps(facts_pep).encode("utf-8"),
    }
    return LiveSecService(root=tmp_path / "live_sec", client=_FakeSecClient(payloads))


# 1. MarketProvider, SecEdgarProvider, unsupported_market, HTML currency guard

def test_sec_edgar_provider_and_unsupported_market_across_service_and_mcp(tmp_path: Path) -> None:
    svc = _minimal_sec_service(tmp_path)
    issuer = svc.sec_provider.resolve_issuer("CSCO")
    assert issuer.market == "US_SEC"
    assert issuer.issuer_id == "US_SEC:0000858877"
    assert issuer.default_currency == "USD"

    filings = svc.sec_provider.list_filings_and_events("CSCO", knowledge_as_of="2025-06-01")
    assert len(filings) == 3

    # Unavailable market returns explicit unsupported_market across Service & MCP
    res = svc.answer_live_question("What was CSCO revenue for Q2 FY2025?", knowledge_as_of="2025-06-01", market="VN_HOSE")
    assert res["status"] == "UNSUPPORTED"
    assert res["error"] == "unsupported_market"

    mcp = FilingScopeSecMcpServer(svc)
    mcp_res = mcp.call_tool("sec_peer_grid", {"issuers": ["FPT"], "market": "HOSE"})
    assert mcp_res["status"] == "UNSUPPORTED"
    assert mcp_res["error"] == "unsupported_market"

    with pytest.raises(UnsupportedMarketError):
        svc.build_peer_grid(["FPT"], market="VN_HNX")


def test_html_table_fallback_never_assumes_usd_and_detects_vnd() -> None:
    filing = FilingMetadata(
        ticker="SYNTH",
        cik="0000000001",
        accession_number="VN-SYNTH-2026-Q1",
        form_type="BCTC-Q1",
        filing_date="2026-04-20",
        report_date="2026-03-31",
        primary_document="bctc.htm",
    )
    # Without currency declaration AND without adapter default -> fail closed!
    no_ccy_html = b"""
    <html><body><h2>Income Statement</h2>
    <table>
      <tr><th>(in millions)</th><th>March 31, 2026</th></tr>
      <tr><td>Total revenue</td><td>12,500</td></tr>
    </table></body></html>
    """
    op_none, gap = extract_filing_html_table_fallback(
        no_ccy_html,
        filing=filing,
        official_url="https://example.local/bctc.htm",
        content_sha256="sha256:" + "a" * 64,
        metric_id="revenue",
        period_start="2026-01-01",
        period_end="2026-03-31",
        fiscal_period="Q1 FY2026",
    )
    assert op_none is None
    assert gap == "missing_table_currency_declaration"

    # Explicit VND table header -> detected as VND without assuming USD!
    vnd_html = b"""
    <html><body><h2>Consolidated Income Statement (VND in millions)</h2>
    <table>
      <tr><th>(VND in millions)</th><th>March 31, 2026</th></tr>
      <tr><td>Total revenue</td><td>12,500</td></tr>
    </table></body></html>
    """
    op_vnd, gap_vnd = extract_filing_html_table_fallback(
        vnd_html,
        filing=filing,
        official_url="https://example.local/bctc.htm",
        content_sha256="sha256:" + "a" * 64,
        metric_id="revenue",
        period_start="2026-01-01",
        period_end="2026-03-31",
        fiscal_period="Q1 FY2026",
    )
    assert gap_vnd is None
    assert op_vnd is not None
    assert op_vnd.unit == "VND"
    assert op_vnd.value == Decimal("12500000000")


# 2. Market portability proof: synthetic VND filing in millions + TT200/TT99 + restatement

def test_market_portability_synthetic_vnd_restatement_through_grid_chart_scenario_and_excel(tmp_path: Path) -> None:
    assert vietnam_accounting_regime_for_fiscal_year(2025) == "VAS-TT200"
    assert vietnam_accounting_regime_for_fiscal_year(2026) == "VAS-TT99"
    assert vietnam_accounting_regime_for_fiscal_year(2026, fiscal_start="2025-10-01") == "VAS-TT200"
    assert vietnam_accounting_regime_for_fiscal_year(2026, fiscal_start="2026-01-01") == "VAS-TT99"

    issuer = NormalizedIssuer(
        issuer_id="VN_HOSE:SYNTH",
        market="VN_HOSE",
        provider="static_vn_fixture",
        ticker="SYNTH",
        name="Synthetic Vietnam Tech JSC",
        native_id="HOSE:SYNTH",
        default_currency="VND",
        accounting_regime="VAS-TT99",
    )
    filings = [
        NormalizedFiling(
            filing_id="VN_HOSE:SYNTH:2025Q1:ORIG",
            issuer_id=issuer.issuer_id,
            market="VN_HOSE",
            provider="static_vn_fixture",
            form_type="BCTC-HN-Q1",
            filing_date="2025-04-25",
            report_date="2025-03-31",
            published_at="2025-04-25T09:00:00Z",
            official_url="https://example.local/vn/synth-2025q1.pdf",
            content_sha256="sha256:" + "1" * 64,
            accounting_regime="VAS-TT200",
            reporting_scope="consolidated",
        ),
        NormalizedFiling(
            filing_id="VN_HOSE:SYNTH:2026Q1:ORIG",
            issuer_id=issuer.issuer_id,
            market="VN_HOSE",
            provider="static_vn_fixture",
            form_type="BCTC-HN-Q1",
            filing_date="2026-04-25",
            report_date="2026-03-31",
            published_at="2026-04-25T09:00:00Z",
            official_url="https://example.local/vn/synth-2026q1.pdf",
            content_sha256="sha256:" + "2" * 64,
            accounting_regime="VAS-TT99",
            reporting_scope="consolidated",
        ),
        NormalizedFiling(
            filing_id="VN_HOSE:SYNTH:2026Q1:RESTATED",
            issuer_id=issuer.issuer_id,
            market="VN_HOSE",
            provider="static_vn_fixture",
            form_type="BCTC-HN-Q1-REV",
            filing_date="2026-05-15",
            report_date="2026-03-31",
            published_at="2026-05-15T10:00:00Z",
            official_url="https://example.local/vn/synth-2026q1-restated.pdf",
            content_sha256="sha256:" + "3" * 64,
            revision_kind="RESTATED",
            original_filing_id="VN_HOSE:SYNTH:2026Q1:ORIG",
            accounting_regime="VAS-TT99",
            reporting_scope="consolidated",
        ),
    ]

    def _loc(fid: str, sha: str, code: str) -> SourceLocator:
        return SourceLocator(
            locator_type="pdf_table_cell",
            filing_id=fid,
            official_url=f"https://example.local/{fid}.pdf",
            content_sha256=sha,
            section="Bao cao ket qua hoat dong kinh doanh hop nhat",
            page=4,
            concept_id=code,
            binding_method="vas_code_table_cell",
        )

    facts = [
        # Q1 FY2025 under TT200 (in VND millions -> base VND value = millions * 1_000_000)
        NormalizedFact(
            fact_id="f1", issuer_id=issuer.issuer_id, filing_id="VN_HOSE:SYNTH:2025Q1:ORIG",
            market="VN_HOSE", provider="static_vn_fixture", metric_id="revenue",
            fiscal_period="Q1 FY2025", period_start="2025-01-01", period_end="2025-03-31",
            reporting_scope="consolidated", accounting_basis="VAS-TT200",
            value=Decimal("10000000000000"), currency="VND", scale=1_000_000,
            filing_date="2025-04-25", form_type="BCTC-HN-Q1",
            locator=_loc("VN_HOSE:SYNTH:2025Q1:ORIG", "sha256:" + "1" * 64, "VAS-TT200:10"),
        ),
        NormalizedFact(
            fact_id="f2", issuer_id=issuer.issuer_id, filing_id="VN_HOSE:SYNTH:2025Q1:ORIG",
            market="VN_HOSE", provider="static_vn_fixture", metric_id="operating_income",
            fiscal_period="Q1 FY2025", period_start="2025-01-01", period_end="2025-03-31",
            reporting_scope="consolidated", accounting_basis="VAS-TT200",
            value=Decimal("2000000000000"), currency="VND", scale=1_000_000,
            filing_date="2025-04-25", form_type="BCTC-HN-Q1",
            locator=_loc("VN_HOSE:SYNTH:2025Q1:ORIG", "sha256:" + "1" * 64, "VAS-TT200:30"),
        ),
        # Q1 FY2026 original under TT99
        NormalizedFact(
            fact_id="f3", issuer_id=issuer.issuer_id, filing_id="VN_HOSE:SYNTH:2026Q1:ORIG",
            market="VN_HOSE", provider="static_vn_fixture", metric_id="revenue",
            fiscal_period="Q1 FY2026", period_start="2026-01-01", period_end="2026-03-31",
            reporting_scope="consolidated", accounting_basis="VAS-TT99",
            value=Decimal("12000000000000"), currency="VND", scale=1_000_000,
            filing_date="2026-04-25", form_type="BCTC-HN-Q1",
            locator=_loc("VN_HOSE:SYNTH:2026Q1:ORIG", "sha256:" + "2" * 64, "VAS-TT99:10"),
        ),
        NormalizedFact(
            fact_id="f4", issuer_id=issuer.issuer_id, filing_id="VN_HOSE:SYNTH:2026Q1:ORIG",
            market="VN_HOSE", provider="static_vn_fixture", metric_id="operating_income",
            fiscal_period="Q1 FY2026", period_start="2026-01-01", period_end="2026-03-31",
            reporting_scope="consolidated", accounting_basis="VAS-TT99",
            value=Decimal("2640000000000"), currency="VND", scale=1_000_000,
            filing_date="2026-04-25", form_type="BCTC-HN-Q1",
            locator=_loc("VN_HOSE:SYNTH:2026Q1:ORIG", "sha256:" + "2" * 64, "VAS-TT99:30"),
        ),
        # Q1 FY2026 RESTATED revenue (12,500,000 million VND instead of 12,000,000 million VND)
        NormalizedFact(
            fact_id="f5", issuer_id=issuer.issuer_id, filing_id="VN_HOSE:SYNTH:2026Q1:RESTATED",
            market="VN_HOSE", provider="static_vn_fixture", metric_id="revenue",
            fiscal_period="Q1 FY2026", period_start="2026-01-01", period_end="2026-03-31",
            reporting_scope="consolidated", accounting_basis="VAS-TT99",
            value=Decimal("12500000000000"), currency="VND", scale=1_000_000,
            filing_date="2026-05-15", form_type="BCTC-HN-Q1-REV", revision_kind="RESTATED",
            original_filing_id="VN_HOSE:SYNTH:2026Q1:ORIG",
            locator=_loc("VN_HOSE:SYNTH:2026Q1:RESTATED", "sha256:" + "3" * 64, "VAS-TT99:10"),
        ),
    ]
    provider = StaticFixtureProvider(
        market="VN_HOSE",
        provider_id="static_vn_fixture",
        issuers=[issuer],
        filings=filings,
        facts=facts,
    )

    grid_orig = build_peer_grid_from_provider(
        provider,
        ["SYNTH"],
        kpis=("revenue", "operating_income", "operating_margin", "yoy_revenue_growth"),
        knowledge_as_of="2026-06-01",
        revision_policy="as_originally_reported",
    )
    grid_latest = build_peer_grid_from_provider(
        provider,
        ["SYNTH"],
        kpis=("revenue", "operating_income", "operating_margin", "yoy_revenue_growth"),
        knowledge_as_of="2026-06-01",
        revision_policy="latest_known_by_cutoff",
    )

    rev_orig = next(c for c in grid_orig["cells"] if c["metric_id"] == "revenue" and c["fiscal_period"] == "Q1 FY2026")
    rev_latest = next(c for c in grid_latest["cells"] if c["metric_id"] == "revenue" and c["fiscal_period"] == "Q1 FY2026")
    assert rev_orig["value"] == "12000000000000"
    assert rev_latest["value"] == "12500000000000"
    assert rev_latest["unit"] == "VND"
    assert rev_latest["accounting_basis"] == "VAS-TT99"
    assert rev_latest["reporting_scope"] == "consolidated"
    assert rev_latest["revision_info"]["revision_kind"] == "RESTATED"
    assert rev_latest["revision_info"]["value_changed"] is True

    # LeafNode works cleanly with generic issuer_id/filing_id (no US CIK required)
    leaf = calc_tree_from_dict(rev_latest["calc_tree"])
    assert isinstance(leaf, LeafNode)
    assert leaf.market == "VN_HOSE"
    assert leaf.issuer_id == "VN_HOSE:SYNTH"
    assert evaluate_calc_tree(leaf) == Decimal("12500000000000")

    # Trends chart, editable scenario, and Excel export all preserve VND!
    trends = build_peer_trend_series(grid_latest)
    assert trends["market"] == "VN_HOSE"
    assert len(trends["metrics"]["operating_margin"]["comparable_peer_median"]) == 2

    scen = evaluate_operating_margin_scenario(
        issuer="SYNTH",
        base_period="Q1 FY2026",
        base_revenue=rev_latest["value"],
        base_operating_income="2640000000000",
        revenue_growth_assumption="0.10",
        operating_cost_growth_assumption="0.05",
        currency="VND",
        market="VN_HOSE",
        base_filing_id="VN_HOSE:SYNTH:2026Q1:RESTATED",
    )
    assert scen["currency"] == "VND"
    assert Decimal(scen["margin_delta_bp"]) > Decimal(0)

    xlsx_bytes = export_peer_grid_xlsx(grid_latest, output_path=tmp_path / "vn_synth.xlsx", scenario=scen)
    wb = load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    assert {"Peer Grid", "Operands", "Provenance", "Scenario"} <= set(wb.sheetnames)
    ws_ops = wb["Operands"]
    units_col = [row[6].value for row in ws_ops.iter_rows(min_row=2)]
    assert all(u == "VND millions" for u in units_col)


# 3. English-Vietnamese 20/20 parity + intentional revision difference + rendered brief digest

def test_en_vi_20_pairs_plan_and_evidence_fingerprint_parity_and_revision_sensitivity(tmp_path: Path) -> None:
    svc = _minimal_sec_service(tmp_path)
    pairs: list[tuple[str, str]] = [
        ("What was Cisco's revenue for Q2 FY2025 as originally reported?", "Doanh thu của Cisco trong quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was CSCO revenue in Q2 FY2025 as originally reported?", "Doanh thu CSCO quý 2 FY2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's revenue for Q2 FY2025?", "Doanh thu của Cisco quý 2 năm tài chính 2025 là bao nhiêu?"),
        ("What was Cisco's operating income for Q2 FY2025 as originally reported?", "Lợi nhuận hoạt động của Cisco quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's operating margin for Q2 FY2025 as originally reported?", "Biên lợi nhuận hoạt động của Cisco quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's operating cash flow for Q2 FY2025 as originally reported?", "Dòng tiền hoạt động của Cisco quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's total assets for Q2 FY2025 as originally reported?", "Tổng tài sản của Cisco quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's capital expenditures for Q2 FY2025 as originally reported?", "Chi phí vốn của Cisco quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's current assets for Q2 FY2025 as originally reported?", "Tài sản ngắn hạn của Cisco quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's current liabilities for Q2 FY2025 as originally reported?", "Nợ ngắn hạn của Cisco quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's latest revenue?", "Doanh thu mới nhất của Cisco là bao nhiêu?"),
        ("What was Cisco's latest total assets?", "Tổng tài sản mới nhất của Cisco là bao nhiêu?"),
        ("What was Cisco's latest operating income?", "Lợi nhuận hoạt động mới nhất của Cisco là bao nhiêu?"),
        ("What was Cisco's latest operating cash flow?", "Dòng tiền hoạt động mới nhất của Cisco là bao nhiêu?"),
        ("What was Cisco's revenue for Q3 FY2024 as originally reported?", "Doanh thu của Cisco quý 3 năm tài chính 2024 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's operating income for Q3 FY2024 as originally reported?", "Lợi nhuận hoạt động của Cisco quý 3 năm tài chính 2024 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's operating margin for Q3 FY2024 as originally reported?", "Biên lợi nhuận hoạt động của Cisco quý 3 năm tài chính 2024 theo báo cáo gốc là bao nhiêu?"),
        ("What was CSCO revenue for Q2 FY2025 as restated?", "Doanh thu của CSCO quý 2 năm tài chính 2025 sau điều chỉnh là bao nhiêu?"),
        ("What was Cisco's revenue in USD for Q2 FY2025 as originally reported?", "Doanh thu của Cisco bằng USD trong quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?"),
        ("What was Cisco's operating income in USD for Q2 FY2025?", "Lợi nhuận hoạt động của Cisco bằng USD trong quý 2 năm tài chính 2025 là bao nhiêu?"),
    ]
    assert len(pairs) == 20

    for idx, (en_q, vi_q) in enumerate(pairs, start=1):
        res_en = svc.answer_live_question(en_q, knowledge_as_of="2025-06-01", language="en")
        res_vi = svc.answer_live_question(vi_q, knowledge_as_of="2025-06-01", language="vi")
        assert res_en["plan_sha256"] == res_vi["plan_sha256"], f"Pair {idx} plan mismatch: {en_q} vs {vi_q}"
        assert res_en["evidence_fingerprint"] == res_vi["evidence_fingerprint"], f"Pair {idx} fingerprint mismatch"

    # Shared frozen/live revision intent: Vietnamese "theo báo cáo gốc" -> AS_REPORTED
    assert requested_revision_policies("Doanh thu theo báo cáo gốc") == frozenset({RevisionPolicy.AS_REPORTED})
    assert detect_reporting_basis("Doanh thu theo báo cáo gốc") == ("as_originally_reported", RevisionPolicy.AS_REPORTED)

    # Deliberate switch from original to revised selects different evidence & fingerprint!
    orig_res = svc.answer_live_question(
        "Doanh thu của Cisco trong quý 2 năm tài chính 2025 theo báo cáo gốc là bao nhiêu?",
        knowledge_as_of="2025-06-01",
    )
    rev_res = svc.answer_live_question(
        "Doanh thu của Cisco trong quý 2 năm tài chính 2025 sau điều chỉnh là bao nhiêu?",
        knowledge_as_of="2025-06-01",
    )
    assert orig_res["cells"][0]["value"] == "13991000000"
    assert rev_res["cells"][0]["value"] == "14050000000"
    assert orig_res["evidence_fingerprint"] != rev_res["evidence_fingerprint"]

    # Separate rendered digest on WeeklyBriefStore blocks approval on mismatch
    store = WeeklyBriefStore(tmp_path / "briefs.json")
    grid = svc.build_peer_grid(["CSCO"], kpis=("revenue",), knowledge_as_of="2025-06-01", fiscal_periods=("Q2 FY2025",))
    brief = store.create_draft(
        workspace_id="w1",
        title="Test Brief",
        author="a@example.com",
        grid=grid,
        alerts=[],
        management_explanations=[],
    )
    rev1 = brief["revisions"][0]
    assert rev1["rendered_brief_digest"].startswith("sha256:")
    with pytest.raises(ValueError, match="rendered_brief_digest mismatch"):
        store.approve_revision(
            brief["brief_id"],
            rev1["revision_id"],
            reviewer="r@example.com",
            expected_rendered_digest="sha256:" + "0" * 64,
        )
    approved = store.approve_revision(
        brief["brief_id"],
        rev1["revision_id"],
        reviewer="r@example.com",
        expected_rendered_digest=rev1["rendered_brief_digest"],
    )
    assert approved["status"] == "APPROVED"


# 4. Margin Bridge connected fact endpoints (PARTIAL) + verified structured driver proposals

def test_margin_bridge_partial_arithmetic_endpoints_and_verified_driver_proposer() -> None:
    units = [
        FilingEvidenceUnit(
            unit_id="mda-1",
            accession="0000858877-25-000020",
            form="10-Q",
            filing_date="2025-02-20",
            report_date="2025-01-25",
            official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887725000020/csco.htm",
            content_sha256="sha256:" + "b" * 64,
            part="Part I",
            item="Item 2",
            heading_hierarchy=("Item 2", "Operating Margin"),
            section_path="Item 2 > Operating Margin",
            unit_type="narrative_group",
            period_scope="three_months",
            is_mda=True,
            is_risk_factor=False,
            text=(
                "For the three months ended January 25, 2025, operating margin improved primarily due to "
                "higher software mix contributing 150 basis points and lower restructuring charges of 50 basis points."
            ),
            rows=(),
            bullets=(),
            footnotes=(),
            order_index=1,
        ),
        FilingEvidenceUnit(
            unit_id="mda-guidance",
            accession="0000858877-25-000020",
            form="10-Q",
            filing_date="2025-02-20",
            report_date="2025-01-25",
            official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887725000020/csco.htm",
            content_sha256="sha256:" + "b" * 64,
            part="Part I",
            item="Item 2",
            heading_hierarchy=("Item 2", "Outlook"),
            section_path="Item 2 > Outlook",
            unit_type="narrative_group",
            period_scope="three_months",
            is_mda=True,
            is_risk_factor=False,
            text="In future periods we expect operating margin to expand by 100 basis points.",
            rows=(),
            bullets=(),
            footnotes=(),
            order_index=2,
        ),
    ]
    req = MarginBridgeRequest(
        issuer="CSCO",
        metric_id="operating_margin",
        segment_scope="consolidated",
        period_scope="three_months",
        reporting_basis="GAAP",
        period_label="Q2 FY2025",
        language="en",
    )

    # Without any matching MD&A driver disclosure, connected cited endpoints release PARTIAL arithmetic (not ABSTAIN!)
    arithmetic_only_units = [
        FilingEvidenceUnit(
            unit_id="mda-plain",
            accession="0000858877-25-000020",
            form="10-Q",
            filing_date="2025-02-20",
            report_date="2025-01-25",
            official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887725000020/csco.htm",
            content_sha256="sha256:" + "b" * 64,
            part="Part I",
            item="Item 2",
            heading_hierarchy=("Item 2", "Overview"),
            section_path="Item 2 > Overview",
            unit_type="narrative_group",
            period_scope="three_months",
            is_mda=True,
            is_risk_factor=False,
            text="Consolidated financial results for the three months ended January 25, 2025 are presented in the accompanying statements.",
            rows=(),
            bullets=(),
            footnotes=(),
            order_index=1,
        )
    ]
    partial_res = explain_margin_change_from_units(
        units=arithmetic_only_units,
        request=req,
        prior_period="Q2 FY2024",
        current_period="Q2 FY2025",
        observed_prior_margin_pct=Decimal("20.00"),
        observed_current_margin_pct=Decimal("22.25"),
        endpoint_sources=[{"id": "ep_1", "accession": "0000858877-25-000020"}],
        policy="lexical",
    )
    assert partial_res["status"] == "PARTIAL"
    assert partial_res["reconciliation_status"] == "arithmetic_only_no_verified_driver"
    assert partial_res["net_change_bp"] == 225
    assert len(partial_res["endpoint_evidence"]) == 1

    # Structured driver proposer on narrative prose without standard regex phrasing:
    # valid verbatim drivers verified, guidance/hallucinated rejected, residual shown!
    proposer_units = [
        FilingEvidenceUnit(
            unit_id="mda-1",
            accession="0000858877-25-000020",
            form="10-Q",
            filing_date="2025-02-20",
            report_date="2025-01-25",
            official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887725000020/csco.htm",
            content_sha256="sha256:" + "b" * 64,
            part="Part I",
            item="Item 2",
            heading_hierarchy=("Item 2", "Operating Performance"),
            section_path="Item 2 > Operating Performance",
            unit_type="narrative_group",
            period_scope="three_months",
            is_mda=True,
            is_risk_factor=False,
            text=(
                "For the three months ended January 25, 2025, software mix added a favorable 150 basis points "
                "and lower restructuring charges added 50 basis points."
            ),
            rows=(),
            bullets=(),
            footnotes=(),
            order_index=1,
        ),
        units[1],
    ]

    def _proposer(_req: MarginBridgeRequest, _selected: Any) -> list[dict[str, Any]]:
        return [
            {
                "unit_id": "mda-1",
                "driver": "Higher software mix",
                "impact_bp": 150,
                "direction": "favorable",
                "kind": "observed_driver",
                "quoted_span": "software mix added a favorable 150 basis points",
            },
            {
                "unit_id": "mda-1",
                "driver": "Lower restructuring charges",
                "impact_bp": 50,
                "direction": "favorable",
                "kind": "observed_driver",
                "quoted_span": "lower restructuring charges added 50 basis points",
            },
            # Should be rejected: fabricated impact not in span
            {
                "unit_id": "mda-1",
                "driver": "Hallucinated FX",
                "impact_bp": 25,
                "direction": "favorable",
                "quoted_span": "software mix added a favorable 150 basis points",
            },
            # Should be rejected: forward-looking guidance
            {
                "unit_id": "mda-guidance",
                "driver": "Future expansion",
                "impact_bp": 100,
                "direction": "favorable",
                "quoted_span": "In future periods we expect operating margin to expand by 100 basis points.",
            },
        ]

    verified_res = explain_margin_change_from_units(
        units=proposer_units,
        request=req,
        prior_period="Q2 FY2024",
        current_period="Q2 FY2025",
        observed_prior_margin_pct=Decimal("20.00"),
        observed_current_margin_pct=Decimal("22.25"),
        policy="lexical",
        driver_proposer=_proposer,
    )
    assert verified_res["status"] == "VERIFIED", f"rejected={verified_res['rejected_candidates']}"
    assert len(verified_res["drivers"]) == 2
    assert verified_res["sum_quantified_bp"] == 200
    assert verified_res["residual_bp"] == 25
    assert verified_res["reconciliation_status"] == "partially_quantified"
    reasons = {r["reason"] for r in verified_res["rejected_candidates"]}
    assert "ungrounded_impact_bp" in reasons


# 5. Peer Grid expanded KPIs (free_cash_flow & quick_ratio) + Excel formulas

def test_peer_grid_free_cash_flow_and_quick_ratio_with_excel_formulas(tmp_path: Path) -> None:
    svc = _minimal_sec_service(tmp_path)
    grid = svc.build_peer_grid(
        ["CSCO"],
        kpis=("free_cash_flow", "quick_ratio"),
        knowledge_as_of="2025-06-01",
        fiscal_periods=("Q2 FY2025",),
    )
    by_kpi = {c["metric_id"]: c for c in grid["cells"]}
    assert by_kpi["free_cash_flow"]["status"] == "verified"
    assert by_kpi["free_cash_flow"]["value"] == "2000000000"  # 2,200M - 200M
    assert by_kpi["quick_ratio"]["status"] == "verified"
    assert Decimal(by_kpi["quick_ratio"]["value"]) == Decimal("1.5")  # (35B - 5B) / 20B
    assert by_kpi["quick_ratio"]["display_value"] == "1.50x"

    xlsx = export_peer_grid_xlsx(grid)
    wb = load_workbook(io.BytesIO(xlsx), data_only=False)
    ws = wb["Peer Grid"]
    headers = [c.value for c in ws[1]]
    rows = {r[headers.index("KPI")].value: r for r in ws.iter_rows(min_row=2)}
    assert str(rows["free_cash_flow"][headers.index("Excel Formula")].value).startswith("=Operands!F")
    assert "-" in str(rows["free_cash_flow"][headers.index("Excel Formula")].value)
    assert "/" in str(rows["quick_ratio"][headers.index("Excel Formula")].value)
    assert rows["quick_ratio"][headers.index("Unit")].value == "ratio"


# 6. Deduplicated filing-event timeline & rolling-origin forecasting validation

def test_filing_event_timeline_deduplicates_8k_and_10q() -> None:
    events = [
        {
            "ticker": "CSCO",
            "form": "8-K",
            "event_role": "earnings_release_8k",
            "report_date": "2026-10-24",
            "filing_date": "2026-11-12",
            "published_at": "2026-11-12T21:05:00Z",
            "accession": "0000858877-26-000170",
            "official_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000170/csco8k.htm",
        },
        {
            "ticker": "CSCO",
            "form": "10-Q",
            "event_role": "authoritative_periodic_filing",
            "report_date": "2026-10-24",
            "filing_date": "2026-11-17",
            "published_at": "2026-11-17T21:10:00Z",
            "accession": "0000858877-26-000185",
            "official_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco10q.htm",
        },
        {
            "ticker": "CSCO",
            "form": "8-K",
            "summary": "Item 2.05 restructuring plan announced",
            "filing_date": "2026-11-01",
            "published_at": "2026-11-01T14:00:00Z",
            "accession": "0000858877-26-000150",
            "official_url": "https://www.sec.gov/Archives/edgar/data/858877/000085887726000150/csco8k_restruct.htm",
        },
    ]
    timeline = build_filing_event_timeline(events)
    assert len(timeline) == 2
    earnings = next(e for e in timeline if e["category"] == "earnings_release")
    assert earnings["dual_source_period"] is True
    assert len(earnings["sources"]) == 2
    assert any(e["category"] == "restructuring" for e in timeline)


def test_rolling_origin_revenue_forecast_evaluation_and_event_ablation() -> None:
    # Build 16 synthetic issuers x 30 quarters with deterministic seasonality, guidance, and event signal
    issuers_history: dict[str, list[QuarterRevenuePoint]] = {}
    for iss_idx in range(16):
        pts: list[QuarterRevenuePoint] = []
        base_rev = 1000.0 + iss_idx * 120.0
        revs: list[float] = []
        for t in range(30):
            year = 2019 + (t // 4)
            q = (t % 4) + 1
            month_end = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[q]
            pub_month = {1: "05-05", 2: "08-05", 3: "11-05", 4: "02-15"}[q]
            pub_year = year + 1 if q == 4 else year
            # True YoY growth driven by smooth mean-reversion + informative management guidance + event signal
            true_yoy = 0.06 + 0.03 * math.sin((t + iss_idx) * 0.6)
            event_sig = 0.015 if (t % 5 == 0) else (-0.01 if t % 7 == 0 else 0.0)
            guidance = true_yoy + 0.004 * math.cos(t + iss_idx)
            noise = 0.006 * math.sin(t * 1.9 + iss_idx * 0.7)
            realized_yoy = true_yoy + event_sig + noise
            if t < 4:
                rev = base_rev * (1.0 + 0.05 * q)
            else:
                rev = revs[t - 4] * (1.0 + realized_yoy)
            revs.append(rev)
            pts.append(
                QuarterRevenuePoint(
                    fiscal_period=f"Q{q} FY{year}",
                    period_end=f"{year}-{month_end}",
                    publication_date=f"{pub_year}-{pub_month}",
                    revenue=Decimal(str(round(rev, 2))),
                    filing_id=f"ISS{iss_idx:02d}-{year}Q{q}",
                    management_guidance_yoy=Decimal(str(round(guidance, 5))),
                    event_signal=Decimal(str(round(event_sig, 5))),
                )
            )
        issuers_history[f"ISS{iss_idx:02d}"] = pts

    eval_with = evaluate_rolling_forecasts(issuers_history, reserved_origins=8, min_quarters=20, include_events=True)
    eval_no_events = evaluate_rolling_forecasts(issuers_history, reserved_origins=8, min_quarters=20, include_events=False)

    assert eval_with["eligible_issuers"] == 16
    assert eval_with["eligible_issuer_fraction"] == 1.0
    assert eval_with["gates"]["mae_reduction_gte_10pct"] is True
    assert eval_with["gates"]["direction_accuracy_gte_baseline"] is True
    assert eval_with["issuer_weighted_mae"]["model"] < eval_no_events["issuer_weighted_mae"]["model"]

    # Point-in-time single forecast preserves distinct labels for guidance and analyst scenario
    single = forecast_next_quarter_revenue_growth(
        issuer="ISS00",
        history=issuers_history["ISS00"],
        publication_cutoff="2025-05-10",
        published_guidance_yoy=Decimal("0.075"),
        analyst_scenario_yoy=Decimal("0.090"),
    )
    assert single["status"] == "FORECAST_READY"
    assert single["label_type"] == "statistical_forecast"
    assert single["management_guidance"]["label_type"] == "management_guidance"
    assert single["analyst_scenario"]["label_type"] == "analyst_scenario"
    assert all(inp["publication_date"] <= "2025-05-10" for inp in single["cited_inputs"])


# 7. Unified PostgreSQL migration SQL & Persistent MD&A Disk Embedding Cache

def test_postgres_003_migration_and_disk_mda_embedding_cache(tmp_path: Path) -> None:
    sql_path = Path("deploy/postgres/003_unified_postgres_and_market.sql")
    sql = sql_path.read_text(encoding="utf-8")
    for required in (
        "CREATE TABLE IF NOT EXISTS evidence_ledgers",
        "CREATE TABLE IF NOT EXISTS filing_chunks",
        "USING GIN (search_tsv)",
        "pg_available_extensions WHERE name = 'vector'",
        "CREATE TABLE IF NOT EXISTS mda_embedding_cache",
        "CREATE TABLE IF NOT EXISTS scenario_runs",
        "CREATE TABLE IF NOT EXISTS forecast_runs",
    ):
        assert required in sql

    class _CountingEmbedder:
        model_name = "nomic-test"
        model_revision = "rev-1"
        code_revision = "code-1"

        def __init__(self) -> None:
            self.doc_calls = 0

        def embed_query(self, _text: str) -> list[float]:
            return [1.0, 0.0, 0.0]

        def embed_documents(self, texts: list[str], show_progress_bar: bool = False) -> list[list[float]]:
            _ = show_progress_bar
            self.doc_calls += len(texts)
            return [[1.0, 0.0, 0.0] for _ in texts]

    unit = FilingEvidenceUnit(
        unit_id="u-cache-1",
        accession="0000858877-26-000185",
        form="10-Q",
        filing_date="2026-11-17",
        report_date="2026-10-24",
        official_url="https://www.sec.gov/csco.htm",
        content_sha256="sha256:" + "c" * 64,
        part="Part I",
        item="Item 2",
        heading_hierarchy=("Item 2", "Gross Margin"),
        section_path="Item 2 > Gross Margin",
        unit_type="narrative_group",
        period_scope="three_months",
        is_mda=True,
        is_risk_factor=False,
        text="Product gross margin decreased 270 basis points due to product mix.",
        rows=(),
        bullets=(),
        footnotes=(),
        order_index=1,
    )
    cache = DiskMdaEmbeddingCache(tmp_path / "embed_cache")
    emb1 = _CountingEmbedder()
    r1 = retrieve_margin_evidence(
        [unit],
        query="product gross margin change",
        policy="nomic_bm25",
        embedder=emb1,
        embedding_cache=cache,
    )
    assert emb1.doc_calls == 1
    assert r1["trace"]["embedding_cache_misses"] == 1

    # Simulate cold process restart by clearing in-memory cache -> disk cache serves 100% hits!
    from src.runtime import mda_driver_rag

    mda_driver_rag._DOC_EMBED_CACHE.clear()
    emb2 = _CountingEmbedder()
    r2 = retrieve_margin_evidence(
        [unit],
        query="product gross margin change",
        policy="nomic_bm25",
        embedder=emb2,
        embedding_cache=cache,
    )
    assert emb2.doc_calls == 0
    assert r2["trace"]["embedding_cache_hits"] == 1
    assert r2["trace"]["dense_candidates_embedded"] == 0
