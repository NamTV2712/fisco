"""M12 Acceptance Tests: Auditable Margin-Change Explanation across Real SEC Filings & Controls.

Verifies:
1. Cisco Q1 FY2027 (`0000858877-26-000185`) product gross margin `-270 bp` exact bridge
   (`-190` productivity with footnote `(1)`, `+260` pricing, `-420` product mix, `+60` amortization,
   `+20` other) with exact table rows and consolidated `-180 bp` excluded as different scope.
2. P&G Q2 FY2026 (`0000080424-26-000011`) quarterly gross margin `-120 bp` narrative+bullet bridge
   (`-340 bp` adverse + `+220 bp` offsets = `-120 bp`) with six-month `-90 bp` YTD strictly excluded.
3. Cisco Q1 FY2027 services gross margin `+250 bp` qualitative-only disclosure with ZERO fabricated bp.
4. Negative controls: Item 1A hypothetical risks & forward guidance rejected, wrong-scope excluded,
   bilingual EN/VI equivalence produces identical evidence fingerprint & driver basis points.
5. Cross-surface parity: LiveSecService == MCP `sec_explain_margin_change` == recalculated XLSX
   `Margin Bridge` sheet (zero formula mismatches).
6. Controlled 4-arm retrieval experiment (`lexical`, `nomic_bm25`, `hybrid_minilm`, `reviewer_selected`)
   reporting honest model provenance and `reranker_pairs <= 4`.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.ingestion.sec_mda_indexer import FilingEvidenceUnit, index_sec_html_filing
from src.mcp.sec_server import FilingScopeSecMcpServer
from src.runtime.live_sec import LiveSecService
from src.runtime.margin_bridge import (
    classify_attribution_kind,
    explain_margin_change_from_units,
    parse_margin_bridge_question,
    run_margin_bridge_4arm_experiment,
)
from src.runtime.peer_grid_export import export_peer_grid_xlsx
from src.runtime.xlsx_recalc import verify_workbook_against_grid


CACHE_ROOT = Path(".local/filingscope/live-sec-smoke-20261124")
CISCO_BLOB = CACHE_ROOT / "cache/sha256/184dbb1f0f1506bff480577eae32d55d06f35e2c10e5771ec1b08977786b0bd6.blob"
PG_BLOB = CACHE_ROOT / "cache/sha256/4a99a6bc6e2d63b760110ab3760f507088d82cfffc56abeadc71227683faf6e8.blob"


class _DeterministicStubEmbedder:
    """Fast deterministic embedder for unit tests (real Nomic + MiniLM tested separately!)."""

    model_name = "stub-dense-test"
    model_revision = "test-rev"
    code_revision = "test-code"

    @staticmethod
    def _vec(text: str) -> list[float]:
        low = text.casefold()
        feats = [
            "product gross margin",
            "services gross margin",
            "gross margin",
            "productivity",
            "pricing",
            "mix",
            "basis points",
            "partially offset",
            "three months",
            "six months",
            "risk factors",
        ]
        return [1.0 if f in low else 0.0 for f in feats]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)

    def embed_documents(self, texts: list[str], show_progress_bar: bool = False) -> list[list[float]]:
        return [self._vec(t) for t in texts]


def _synthetic_cisco_html() -> bytes:
    return b"""
    <html><body>
      <div>PART I. FINANCIAL INFORMATION</div>
      <table><tr><td>Item 2.</td><td>Management's Discussion and Analysis of Financial Condition and Results of Operations</td></tr></table>
      <div>Three Months Ended October 24, 2026 Compared with Three Months Ended October 25, 2025</div>
      <p>Total gross margin decreased by 1.8 percentage points, primarily driven by a decline in product gross margin, partially offset by an increase in services gross margin.</p>
      <table>
        <tr><td>Gross margin:</td><td>October 24, 2026</td><td>October 25, 2025</td></tr>
        <tr><td>Product</td><td>61.8%</td><td>64.5%</td></tr>
        <tr><td>Services</td><td>70.9%</td><td>68.4%</td></tr>
        <tr><td>Total</td><td>63.7%</td><td>65.5%</td></tr>
      </table>
      <p>The following table summarizes the key factors that contributed to the change in product gross margin percentage for the first quarter of fiscal 2027, as compared with the corresponding prior year period:</p>
      <table>
        <tr><td></td><td>Product Gross Margin Percentage</td></tr>
        <tr><td>Fiscal 2026</td><td>64.5%</td></tr>
        <tr><td>Productivity (1)</td><td>(1.9)%</td></tr>
        <tr><td>Product pricing</td><td>2.6%</td></tr>
        <tr><td>Mix of products sold</td><td>(4.2)%</td></tr>
        <tr><td>Amortization of purchased intangible assets</td><td>0.6%</td></tr>
        <tr><td>Other</td><td>0.2%</td></tr>
        <tr><td>Fiscal 2027</td><td>61.8%</td></tr>
      </table>
      <table><tr><td>(1)</td><td>Productivity includes overall manufacturing-related costs, such as component costs (including memory).</td></tr></table>
      <p>Our services gross margin percentage increased by 2.5 percentage points primarily driven by productivity benefits in our support services and cost efficiencies.</p>
      <div>PART II. OTHER INFORMATION</div>
      <table><tr><td>Item 1A.</td><td>Risk Factors</td></tr></table>
      <p>Our level of product gross margins could decline in future periods due to adverse impacts from rising memory costs and remain significant risks.</p>
      <table><tr><td>Item 2.</td><td>Unregistered Sales of Equity Securities and Use of Proceeds</td></tr></table>
      <p>During the quarter we repurchased shares of common stock under our authorization.</p>
    </body></html>
    """


def _synthetic_pg_html() -> bytes:
    return b"""
    <html><body>
      <div>PART I. FINANCIAL INFORMATION</div>
      <table><tr><td>Item 2.</td><td>Management's Discussion and Analysis of Financial Condition and Results of Operations</td></tr></table>
      <div>Three Months Ended December 31, 2025</div>
      <div>Operating Costs</div>
      <div>Gross margin decreased 120 basis points to 51.2% of net sales for the quarter. The decrease in gross margin was due to:</div>
      <div>&#8226; 120 basis points of decline from unfavorable product mix,</div>
      <div>&#8226; 70 basis points of higher restructuring costs,</div>
      <div>&#8226; 60 basis points of product and packaging investments,</div>
      <div>&#8226; 60 basis points of higher costs from tariffs,</div>
      <div>&#8226; 20 basis points of unfavorable foreign exchange impacts and</div>
      <div>&#8226; 10 basis points of other items and rounding.</div>
      <div>These impacts were partially offset by:</div>
      <div>&#8226; 170 basis points of manufacturing productivity savings and</div>
      <div>&#8226; 50 basis points of increase due to higher pricing.</div>
      <div>Six Months Ended December 31, 2025</div>
      <div>Operating Costs</div>
      <div>Gross margin decreased 90 basis points to 51.3% of net sales for the period. The decrease in gross margin was due to:</div>
      <div>&#8226; 90 basis points of decline from unfavorable product mix,</div>
      <div>&#8226; 60 basis points of product and packaging investments,</div>
      <div>&#8226; 60 basis points of higher tariff costs,</div>
      <div>&#8226; 60 basis points of unfavorable foreign exchange impacts and</div>
      <div>&#8226; 50 basis points of higher restructuring costs.</div>
      <div>These impacts were partially offset by:</div>
      <div>&#8226; 170 basis points of manufacturing productivity savings,</div>
      <div>&#8226; 50 basis points of increase due to higher pricing and</div>
      <div>The Procter &amp; Gamble Company 21</div>
      <div>&#8226; 10 basis points of other items and rounding.</div>
    </body></html>
    """


def test_indexer_separates_part1_item2_mda_from_part2_item2_and_item1a_risks() -> None:
    units = index_sec_html_filing(
        _synthetic_cisco_html(),
        accession="0000858877-26-000185",
        form="10-Q",
        filing_date="2026-11-18",
        report_date="2026-10-24",
        official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm",
    )
    mda_units = [u for u in units if u.is_mda]
    risk_units = [u for u in units if u.is_risk_factor]
    part2_item2 = [u for u in units if u.part == "Part II" and u.item == "Item 2"]
    assert len(mda_units) >= 4
    assert len(risk_units) >= 1
    assert all(not u.is_mda for u in risk_units)
    assert len(part2_item2) >= 1
    assert all(not u.is_mda for u in part2_item2)

    # Table footnotes attached directly to Cisco product gross margin table
    bridge_tables = [u for u in mda_units if u.unit_type == "table_group" and "Product Gross Margin Percentage" in u.text]
    assert len(bridge_tables) == 1
    assert any("component costs (including memory)" in fn for fn in bridge_tables[0].footnotes)


def test_cisco_product_bridge_services_qualitative_and_bilingual_parity() -> None:
    units = index_sec_html_filing(
        _synthetic_cisco_html(),
        accession="0000858877-26-000185",
        form="10-Q",
        filing_date="2026-11-18",
        report_date="2026-10-24",
        official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm",
    )
    emb = _DeterministicStubEmbedder()

    # 1) Product gross margin bridge (-270 bp exact reconciliation)
    req_en = parse_margin_bridge_question("Why did Cisco product gross margin change in Q1 FY2027?")
    req_vi = parse_margin_bridge_question("Vì sao biên lợi nhuận gộp mảng sản phẩm của Cisco thay đổi trong quý 1 FY2027?")
    res_en = explain_margin_change_from_units(units=units, request=req_en, policy="hybrid_minilm", embedder=emb, allow_neural_models=False)
    res_vi = explain_margin_change_from_units(units=units, request=req_vi, policy="hybrid_minilm", embedder=emb, allow_neural_models=False)

    assert res_en["status"] == "VERIFIED"
    assert res_en["reconciliation_status"] == "reconciled_exact"
    assert res_en["start_margin_pct"] == "64.5"
    assert res_en["end_margin_pct"] == "61.8"
    assert res_en["net_change_bp"] == -270
    assert res_en["sum_quantified_bp"] == -270
    assert res_en["residual_bp"] == 0
    by_name = {d["driver"]: d for d in res_en["drivers"]}
    assert by_name["Productivity (1)"]["impact_bp"] == -190
    assert "memory" in (by_name["Productivity (1)"]["footnote"] or "").casefold()
    assert by_name["Product pricing"]["impact_bp"] == 260
    assert by_name["Mix of products sold"]["impact_bp"] == -420
    assert by_name["Amortization of purchased intangible assets"]["impact_bp"] == 60
    assert by_name["Other"]["impact_bp"] == 20
    # Consolidated (-180 bp) explicitly separated as different scope
    assert any("segment_scope_mismatch:consolidated!=product" in e["reason"] for e in res_en["excluded_out_of_scope"])

    # Bilingual EN/VI parity: identical fingerprint and identical driver bps!
    assert res_vi["evidence_fingerprint"] == res_en["evidence_fingerprint"]
    assert [d["impact_bp"] for d in res_vi["drivers"]] == [d["impact_bp"] for d in res_en["drivers"]]

    # 2) Services gross margin (+250 bp qualitative-only — ZERO fabricated driver bp!)
    req_srv = parse_margin_bridge_question("Why did Cisco services gross margin change in Q1 FY2027?")
    res_srv = explain_margin_change_from_units(units=units, request=req_srv, policy="hybrid_minilm", embedder=emb, allow_neural_models=False)
    assert res_srv["status"] == "VERIFIED"
    assert res_srv["reconciliation_status"] == "qualitative_only"
    assert res_srv["net_change_bp"] == 250
    assert res_srv["start_margin_pct"] == "68.4"
    assert res_srv["end_margin_pct"] == "70.9"
    assert len(res_srv["drivers"]) >= 1
    assert all(d["impact_bp"] is None and d["quantified"] is False for d in res_srv["drivers"])
    assert "productivity" in res_srv["drivers"][0]["driver"].casefold()


def test_pg_quarterly_narrative_bullet_bridge_excludes_six_month_ytd() -> None:
    units = index_sec_html_filing(
        _synthetic_pg_html(),
        accession="0000080424-26-000011",
        form="10-Q",
        filing_date="2026-01-23",
        report_date="2025-12-31",
        official_url="https://www.sec.gov/Archives/edgar/data/80424/000008042426000011/pg-20251231.htm",
    )
    emb = _DeterministicStubEmbedder()
    req_q2 = parse_margin_bridge_question("Why did Procter & Gamble gross margin change in Q2 FY2026 quarter?")
    res_q2 = explain_margin_change_from_units(units=units, request=req_q2, policy="hybrid_minilm", embedder=emb, allow_neural_models=False)

    assert res_q2["status"] == "VERIFIED"
    assert res_q2["reconciliation_status"] == "reconciled_exact"
    assert res_q2["net_change_bp"] == -120
    assert res_q2["adverse_total_bp"] == -340
    assert res_q2["favorable_total_bp"] == 220
    assert res_q2["sum_quantified_bp"] == -120
    assert res_q2["residual_bp"] == 0
    assert len(res_q2["drivers"]) == 8
    # Six-month -90 bp YTD disclosure MUST be excluded from quarterly answer!
    assert any("period_scope_mismatch:six_months!=three_months" in e["reason"] for e in res_q2["excluded_out_of_scope"])
    assert "-90" not in res_q2["summary"]


def test_negative_controls_reject_guidance_and_risk_factors() -> None:
    guidance_unit = FilingEvidenceUnit(
        unit_id="0000858877-26-000185:u9001",
        unit_type="narrative",
        accession="0000858877-26-000185",
        form="10-Q",
        filing_date="2026-11-18",
        report_date="2026-10-24",
        official_url="https://www.sec.gov/example",
        content_sha256="sha256:test",
        part="Part I",
        item="Item 2",
        section_path="Part I > Item 2 > Outlook",
        heading_hierarchy=("Part I", "Item 2", "Outlook"),
        period_scope="three_months",
        is_mda=True,
        is_risk_factor=False,
        text="We expect gross margin to improve by 50 basis points next quarter due to pricing actions.",
    )
    risk_unit = FilingEvidenceUnit(
        unit_id="0000858877-26-000185:u9002",
        unit_type="narrative",
        accession="0000858877-26-000185",
        form="10-Q",
        filing_date="2026-11-18",
        report_date="2026-10-24",
        official_url="https://www.sec.gov/example",
        content_sha256="sha256:test",
        part="Part II",
        item="Item 1A",
        section_path="Part II > Item 1A > Risk Factors",
        heading_hierarchy=("Part II", "Item 1A", "Risk Factors"),
        period_scope="three_months",
        is_mda=False,
        is_risk_factor=True,
        text="Our gross margin could decline in future periods if memory component costs increase.",
    )
    assert classify_attribution_kind(guidance_unit) == "management_guidance"
    assert classify_attribution_kind(risk_unit) == "hypothetical_risk"

    req = parse_margin_bridge_question("Why did Cisco gross margin change in Q1 FY2027?")
    res = explain_margin_change_from_units(
        units=[guidance_unit, risk_unit],
        request=req,
        policy="lexical",
        allow_neural_models=False,
    )
    assert res["status"] == "ABSTAIN"
    assert res["drivers"] == []
    assert len(res["rejected_candidates"]) >= 1


def test_margin_bridge_xlsx_recalculation_and_4arm_experiment() -> None:
    units = index_sec_html_filing(
        _synthetic_cisco_html(),
        accession="0000858877-26-000185",
        form="10-Q",
        filing_date="2026-11-18",
        report_date="2026-10-24",
        official_url="https://www.sec.gov/Archives/edgar/data/858877/000085887726000185/csco-20261024.htm",
    )
    bridge_unit_id = next(u.unit_id for u in units if u.unit_type == "table_group" and "Product Gross Margin Percentage" in u.text)
    req = parse_margin_bridge_question("Why did Cisco product gross margin change in Q1 FY2027?")
    exp = run_margin_bridge_4arm_experiment(
        units=units,
        request=req,
        reviewer_selected_ids=[bridge_unit_id],
        expected_net_bp=-270,
        expected_driver_count=5,
        embedder=_DeterministicStubEmbedder(),
        reranker_fn=lambda pairs: [3.0 if "Product Gross Margin Percentage" in p[1] else 0.1 for p in pairs],
        allow_neural_models=False,
    )
    assert len(exp["summary"]) == 4
    by_arm = {row["arm"]: row for row in exp["summary"]}
    assert by_arm["lexical"]["actual_model_ran"] == "lexical_fts5_bm25"
    assert by_arm["hybrid_minilm"]["reranker_pairs"] <= 4
    assert by_arm["hybrid_minilm"]["driver_attribution_correct"] is True
    assert all(not row["incorrect_release"] for row in exp["summary"])

    # Export minimal peer grid + Cisco Margin Bridge sheet and verify live SUM/residual formulas!
    minimal_grid: dict[str, Any] = {
        "schema": "filingscope-peer-grid-v1",
        "status": "VERIFIED",
        "knowledge_as_of": "2026-11-24",
        "revision_policy": "latest_known_by_cutoff",
        "concept_mapping_version": "v1",
        "display_quarters": 1,
        "history_quarters": 1,
        "ranking_suppressed": False,
        "evidence_fingerprint": "sha256:test",
        "comparability_flags": [],
        "sources": [],
        "cells": [],
    }
    bridge_payload = exp["arms"]["hybrid_minilm"]
    xlsx_bytes = export_peer_grid_xlsx(minimal_grid, margin_bridge=bridge_payload)
    ver = verify_workbook_against_grid(xlsx_bytes, minimal_grid, use_libreoffice_if_available=False)
    assert ver["passed"] is True
    assert ver["bridge_formulas_evaluated"] == 3  # Observed Net Change, SUM(drivers), Residual
    assert ver["mismatch_count"] == 0


def test_fractional_basis_points_survive_the_verified_bridge_and_workbook() -> None:
    html = _synthetic_cisco_html().replace(b"(1.9)%", b"(1.905)%").replace(b"61.8%", b"61.795%")
    units = index_sec_html_filing(
        html, accession="0000858877-26-000185", form="10-Q", filing_date="2026-11-18",
        report_date="2026-10-24", official_url="https://www.sec.gov/Archives/edgar/data/858877/example.htm",
    )
    bridge = explain_margin_change_from_units(
        units=units, request=parse_margin_bridge_question("Why did Cisco product gross margin change in Q1 FY2027?"),
        policy="lexical", allow_neural_models=False,
    )
    assert bridge["net_change_bp"] == -270.5 and bridge["net_change_pp"] == "-2.705 pp"
    assert bridge["reconciliation_status"] == "reconciled_exact"
    assert bridge["drivers"][0]["impact_bp"] == -190.5
    grid: dict[str, Any] = {"cells": [], "sources": []}
    workbook = export_peer_grid_xlsx(grid, margin_bridge=bridge)
    assert verify_workbook_against_grid(workbook, grid, use_libreoffice_if_available=False)["passed"]


@pytest.mark.skipif(not (CISCO_BLOB.is_file() and PG_BLOB.is_file()), reason="Cached live SEC blobs not present")
def test_real_cached_cisco_and_pg_filings_app_and_mcp_parity() -> None:
    """End-to-end verification on real cached Cisco Q1 FY2027 & P&G Q2 FY2026 SEC HTML filings."""
    svc = LiveSecService(root=CACHE_ROOT, client=None)
    mcp = FilingScopeSecMcpServer(svc)

    # 1) Cisco Product (-270 bp) via App service AND MCP tool
    app_csco = svc.explain_margin_change(
        question="Why did Cisco product gross margin change in Q1 FY2027?",
        accession="0000858877-26-000185",
        knowledge_as_of="2026-11-24",
        policy="lexical",
        allow_neural_models=False,
    )
    mcp_csco = mcp.call_tool(
        "sec_explain_margin_change",
        {
            "question": "Why did Cisco product gross margin change in Q1 FY2027?",
            "accession": "0000858877-26-000185",
            "knowledge_as_of": "2026-11-24",
            "policy": "lexical",
        },
    )
    assert app_csco["status"] == "VERIFIED"
    assert app_csco["net_change_bp"] == -270
    assert app_csco["sum_quantified_bp"] == -270
    assert app_csco["residual_bp"] == 0
    assert app_csco["reconciliation_status"] == "reconciled_exact"
    assert any("memory" in (d.get("footnote") or "").casefold() for d in app_csco["drivers"])
    assert any("segment_scope_mismatch:consolidated!=product" in e["reason"] for e in app_csco["excluded_out_of_scope"])
    # App == MCP exact evidence fingerprint parity!
    assert mcp_csco["evidence_fingerprint"] == app_csco["evidence_fingerprint"]
    assert mcp_csco["net_change_bp"] == app_csco["net_change_bp"]

    # 2) Cisco Services (+250 bp qualitative only)
    app_srv = svc.explain_margin_change(
        question="Why did Cisco services gross margin change in Q1 FY2027?",
        accession="0000858877-26-000185",
        knowledge_as_of="2026-11-24",
        policy="lexical",
        allow_neural_models=False,
    )
    assert app_srv["status"] == "VERIFIED"
    assert app_srv["reconciliation_status"] == "qualitative_only"
    assert app_srv["net_change_bp"] == 250
    assert app_srv["start_margin_pct"] == "68.4"
    assert app_srv["end_margin_pct"] == "70.9"
    assert all(d["impact_bp"] is None for d in app_srv["drivers"])

    # 3) P&G Q2 FY2026 (-120 bp quarterly, excluding -90 bp 6-month YTD)
    app_pg = svc.explain_margin_change(
        question="Why did Procter & Gamble gross margin change in Q2 FY2026 quarter?",
        accession="0000080424-26-000011",
        knowledge_as_of="2026-11-24",
        policy="lexical",
        allow_neural_models=False,
    )
    assert app_pg["status"] == "VERIFIED"
    assert app_pg["reconciliation_status"] == "reconciled_exact"
    assert app_pg["net_change_bp"] == -120
    assert app_pg["adverse_total_bp"] == -340
    assert app_pg["favorable_total_bp"] == 220
    assert app_pg["residual_bp"] == 0
    assert any("period_scope_mismatch:six_months!=three_months" in e["reason"] for e in app_pg["excluded_out_of_scope"])
