"""Unit and HTTP integration tests for FiSco end-user features (Groups 1-3)."""

from __future__ import annotations

import json
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any

from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.runtime.end_user_tools import (
    build_scenario_sensitivity_matrix,
    compute_filing_diff,
    evaluate_kpi_threshold_rules,
    render_executive_one_pager_html,
    resolve_followup_question,
    search_issuers_autocomplete,
)


def test_issuer_autocomplete_ranks_matches_and_excludes_pfgc() -> None:
    ticker_map = {
        "0": {"cik_str": 858877, "ticker": "CSCO", "title": "CISCO SYSTEMS, INC."},
        "1": {"cik_str": 1618673, "ticker": "PFGC", "title": "Performance Food Group Co"},
        "2": {"cik_str": 77476, "ticker": "PEP", "title": "PEPSICO INC"},
    }
    res_csco = search_issuers_autocomplete("csc", ticker_map_payload=ticker_map)
    assert [r["ticker"] for r in res_csco] == ["CSCO"]

    res_pfgc = search_issuers_autocomplete("pfgc", ticker_map_payload=ticker_map)
    assert res_pfgc == []

    res_all = search_issuers_autocomplete("", ticker_map_payload=ticker_map)
    assert all(r["cik"] != "0001618673" for r in res_all)
    assert {r["ticker"] for r in res_all} == {"CSCO", "PEP"}


def test_followup_context_resolution() -> None:
    enriched = resolve_followup_question(
        "What about operating margin?",
        previous_issuer="AAPL",
        previous_period="FY2024",
    )
    assert "AAPL" in enriched
    assert "FY2024" in enriched
    assert enriched.endswith("?")

    explicit = resolve_followup_question(
        "What was Cisco's revenue in Q1 FY2025?",
        previous_issuer="AAPL",
        previous_period="FY2024",
    )
    assert explicit == "What was Cisco's revenue in Q1 FY2025?"


def test_scenario_sensitivity_matrix_5x5_exact_decimal() -> None:
    mat = build_scenario_sensitivity_matrix(
        issuer="CSCO",
        base_period="Q1 FY2026",
        base_revenue=Decimal("1000"),
        base_operating_income=Decimal("250"),
        center_revenue_growth=Decimal("0.08"),
        center_cost_growth=Decimal("0.05"),
    )
    assert mat["schema"] == "filingscope-scenario-sensitivity-v1"
    assert len(mat["matrix"]) == 5
    assert all(len(row) == 5 for row in mat["matrix"])
    assert mat["matrix"][2][2]["is_center"] is True
    # Higher revenue growth (same cost growth) strictly improves margin
    assert Decimal(mat["matrix"][2][4]["projected_operating_margin"]) > Decimal(
        mat["matrix"][2][0]["projected_operating_margin"]
    )
    # Higher cost growth (same revenue growth) strictly reduces margin
    assert Decimal(mat["matrix"][4][2]["projected_operating_margin"]) < Decimal(
        mat["matrix"][0][2]["projected_operating_margin"]
    )


def test_compute_filing_diff_numeric_and_narrative_redline() -> None:
    left_html = b"""
    <html><body>
      <h2>Item 1A. Risk Factors</h2>
      <p>Supply chain disruptions in Asia could materially impact our quarterly product shipments and gross margins over the fiscal year.</p>
      <h2>Item 2. Management's Discussion and Analysis of Financial Condition</h2>
      <p>Product gross margin was 65.0% in the prior period driven by stable component pricing and favorable networking mix.</p>
    </body></html>
    """
    right_html = b"""
    <html><body>
      <h2>Item 1A. Risk Factors</h2>
      <p>Supply chain disruptions in Asia could materially impact our quarterly product shipments and gross margins over the fiscal year.</p>
      <p>New tariff regimes and geopolitical export restrictions introduced in 2026 may increase hardware procurement costs substantially.</p>
      <h2>Item 2. Management's Discussion and Analysis of Financial Condition</h2>
      <p>Product gross margin was 63.8% in the current period driven by higher memory costs and unfavorable networking mix.</p>
    </body></html>
    """
    diff = compute_filing_diff(
        issuer="CSCO",
        left_filing={"accession": "0000858877-25-000010", "form": "10-Q", "report_date": "2025-10-25"},
        right_filing={"accession": "0000858877-26-000020", "form": "10-Q", "report_date": "2026-01-24"},
        left_html=left_html,
        right_html=right_html,
        left_metrics={
            "revenue": (Decimal("13800000000"), "USD"),
            "operating_margin": (Decimal("0.2400"), "percent"),
        },
        right_metrics={
            "revenue": (Decimal("14500000000"), "USD"),
            "operating_margin": (Decimal("0.2550"), "percent"),
        },
    )
    assert diff["schema"] == "filingscope-filing-diff-v1"
    by_metric = {d["metric_id"]: d for d in diff["numeric_diffs"]}
    assert by_metric["revenue"]["delta"] == "700000000"
    assert by_metric["operating_margin"]["delta"] == "0.0150"
    assert diff["narrative_diff"]["added_count"] >= 1
    assert diff["narrative_diff"]["modified_count"] >= 1


def test_evaluate_kpi_threshold_rules() -> None:
    grid = {
        "cells": [
            {
                "ticker": "CSCO",
                "company": "Cisco Systems, Inc.",
                "metric_id": "operating_margin",
                "fiscal_period": "Q2 FY2026",
                "period_end": "2026-01-24",
                "status": "verified",
                "value": "0.1850",
                "display_value": "18.5%",
                "unit": "percent",
                "source_ids": ["s1"],
            },
            {
                "ticker": "PEP",
                "company": "PepsiCo, Inc.",
                "metric_id": "operating_margin",
                "fiscal_period": "Q4 FY2025",
                "period_end": "2025-12-27",
                "status": "verified",
                "value": "0.2200",
                "display_value": "22.0%",
                "unit": "percent",
                "source_ids": ["s2"],
            },
        ],
        "sources": [
            {"id": "s1", "accession": "0000858877-26-000001", "url": "https://www.sec.gov/Archives/edgar/data/858877/a.htm"},
            {"id": "s2", "accession": "0000077476-26-000001", "url": "https://www.sec.gov/Archives/edgar/data/77476/b.htm"},
        ],
    }
    alerts = evaluate_kpi_threshold_rules(
        grid,
        [
            {"ticker": "*", "metric_id": "operating_margin", "operator": "<", "threshold": 20, "threshold_unit": "percent"},
            {"ticker": "PEP", "metric_id": "operating_margin", "operator": ">=", "threshold": 21, "threshold_unit": "percent"},
        ],
    )
    assert len(alerts) == 2
    assert {a["ticker"] for a in alerts} == {"CSCO", "PEP"}


def test_render_executive_one_pager_html_bilingual_and_escaped() -> None:
    html_vi = render_executive_one_pager_html(
        title="Báo cáo <script>alert(1)</script> CSCO",
        language="vi",
        summary_items=[{"question": "Doanh thu CSCO?", "answer": "$14.5B", "status": "VERIFIED"}],
        scenario={
            "issuer": "CSCO",
            "base_period": "Q2 FY2026",
            "base_operating_margin_display": "24.0%",
            "projected_revenue_display": "$15.66B",
            "projected_operating_margin_display": "26.1%",
            "margin_delta_bp": 210,
        },
        sources=[
            {"company": "Cisco", "form": "10-Q", "accession": "0000858877-26-000001", "url": "https://www.sec.gov/Archives/edgar/data/858877/a.htm"}
        ],
    )
    assert "<script>alert(1)</script>" not in html_vi
    assert "Tóm tắt kết quả đã xác minh" in html_vi
    assert "In / Lưu PDF" in html_vi
    assert "https://www.sec.gov/Archives/edgar/data/858877/a.htm" in html_vi


class _FakeCache:
    def __init__(self, tmp_path: Path) -> None:
        self._l = tmp_path / "left.htm"
        self._r = tmp_path / "right.htm"
        self._l.write_bytes(
            b"<html><body><h2>Item 2. MD&A</h2><p>Gross margin was 64.0% in Q1 FY2025 due to steady product mix across enterprise networks.</p></body></html>"
        )
        self._r.write_bytes(
            b"<html><body><h2>Item 2. MD&A</h2><p>Gross margin was 65.5% in Q1 FY2026 due to strong AI infrastructure demand and software mix.</p></body></html>"
        )

    def source(self, url: str, *, max_bytes: int = 0) -> tuple[Path, dict[str, str]]:
        if "left" in url:
            return self._l, {"sha256": "sha256:" + "1" * 64}
        return self._r, {"sha256": "sha256:" + "2" * 64}


class _FakeLiveSecService:
    def __init__(self, tmp_path: Path) -> None:
        self.cache = _FakeCache(tmp_path)

    def _load_ticker_map(self, *, force_revalidate: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
        return (
            {
                "0": {"cik_str": 858877, "ticker": "CSCO", "title": "CISCO SYSTEMS, INC."},
                "1": {"cik_str": 1618673, "ticker": "PFGC", "title": "Performance Food Group Co"},
            },
            {},
        )

    def read_evidence(self, issuer: str, accession: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "issuer": issuer,
            "accession": accession,
            "blocks": [{"section_heading": "Item 2. MD&A", "text": "Product revenue rose 8% YoY."}],
        }

    def find_filings(self, issuer: str, **kwargs: Any) -> dict[str, Any]:
        return {
            "issuer": {"ticker": "CSCO", "cik": "0000858877", "title": "CISCO SYSTEMS, INC."},
            "filings": [
                {
                    "accession": "0000858877-26-000020",
                    "form": "10-Q",
                    "filing_date": "2026-02-20",
                    "report_date": "2026-01-24",
                    "official_url": "https://www.sec.gov/Archives/edgar/data/858877/right.htm",
                },
                {
                    "accession": "0000858877-25-000010",
                    "form": "10-Q",
                    "filing_date": "2025-11-20",
                    "report_date": "2025-10-25",
                    "official_url": "https://www.sec.gov/Archives/edgar/data/858877/left.htm",
                },
            ],
        }

    def build_peer_grid(self, issuers: list[str], **kwargs: Any) -> dict[str, Any]:
        cells: list[dict[str, Any]] = []
        # Provide 12 consecutive quarters so forecast + scenario + diff + alerts all work
        base_rev = Decimal("10000000000")
        for idx in range(12):
            year = 2023 + (idx // 4)
            q = (idx % 4) + 1
            # Consistent Cisco-style fiscal calendar (Q1=Apr 25, Q2=Jul 25, Q3=Oct 25, Q4=Jan 24 next yr)
            end_by_q = {
                1: f"{year}-04-25",
                2: f"{year}-07-25",
                3: f"{year}-10-25",
                4: f"{year + 1}-01-24",
            }
            period_end = end_by_q[q]
            rev = base_rev + Decimal(idx * 250000000)
            oi = (rev * Decimal("0.22")).quantize(Decimal("1"))
            fp = f"Q{q} FY{year}"
            cells.extend(
                [
                    {
                        "ticker": "CSCO",
                        "company": "Cisco Systems, Inc.",
                        "metric_id": "revenue",
                        "fiscal_period": fp,
                        "period_end": period_end,
                        "status": "verified",
                        "value": str(rev),
                        "display_value": f"${rev / Decimal('1e9'):.2f}B",
                        "unit": "USD",
                        "source_ids": ["src1"],
                        "operand_accessions": ["0000858877-26-000020"],
                    },
                    {
                        "ticker": "CSCO",
                        "company": "Cisco Systems, Inc.",
                        "metric_id": "operating_income",
                        "fiscal_period": fp,
                        "period_end": period_end,
                        "status": "verified",
                        "value": str(oi),
                        "display_value": f"${oi / Decimal('1e9'):.2f}B",
                        "unit": "USD",
                        "source_ids": ["src1"],
                        "operand_accessions": ["0000858877-26-000020"],
                    },
                    {
                        "ticker": "CSCO",
                        "company": "Cisco Systems, Inc.",
                        "metric_id": "operating_margin",
                        "fiscal_period": fp,
                        "period_end": period_end,
                        "status": "verified",
                        "value": "0.2200",
                        "display_value": "22.0%",
                        "unit": "percent",
                        "source_ids": ["src1"],
                        "operand_accessions": ["0000858877-26-000020"],
                    },
                ]
            )
        return {
            "status": "VERIFIED",
            "market": "US_SEC",
            "knowledge_as_of": "2026-03-01",
            "issuers": [{"ticker": "CSCO", "cik": "0000858877"}],
            "cells": cells,
            "sources": [
                {
                    "id": "src1",
                    "company": "Cisco Systems, Inc.",
                    "form": "10-Q",
                    "accession": "0000858877-26-000020",
                    "filed": "2026-02-20",
                    "url": "https://www.sec.gov/Archives/edgar/data/858877/right.htm",
                    "content_sha256": "sha256:" + "2" * 64,
                }
            ],
        }


def _http_req(port: int, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, bytes, dict[str, str]]:
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        headers = {"Origin": f"http://127.0.0.1:{port}"}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read(), dict(resp.getheaders())
    finally:
        conn.close()


def test_local_server_end_user_endpoints_and_ui_shell(tmp_path: Path) -> None:
    fake_live = _FakeLiveSecService(tmp_path)
    with LocalResearchServer(0, SpecialistResearchGraph(), live_sec_service=fake_live) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port
        try:
            # The SPA renders feature panels after startup. Check the actual entry
            # points over HTTP while preserving coverage for the static shell.
            st, html_bytes, _ = _http_req(port, "GET", "/")
            assert st == 200
            html_str = html_bytes.decode("utf-8")
            if 'id="app"' in html_str:
                for asset in ("/research.js", "/research.css"):
                    assert f'"{asset}"' in html_str
                    status, content, _ = _http_req(port, "GET", asset)
                    assert status == 200 and content
            else:
                for marker in (
                    'id="evidence-drawer"',
                    'id="history-card"',
                    'id="studio-pane-scenarios"',
                    'id="studio-pane-forecast"',
                    'id="studio-pane-diff"',
                    'id="studio-pane-alerts"',
                    'id="prompt-templates"',
                ):
                    assert marker in html_str

            # 2. Autocomplete (PFGC excluded)
            st, body, _ = _http_req(port, "GET", "/api/issuers/suggest?q=csco")
            assert st == 200
            assert [s["ticker"] for s in json.loads(body)["suggestions"]] == ["CSCO"]
            st, body, _ = _http_req(port, "GET", "/api/issuers/suggest?q=pfgc")
            assert st == 200
            assert json.loads(body)["suggestions"] == []

            # 3. Inline evidence read
            st, body, _ = _http_req(port, "POST", "/api/evidence/read", {"issuer": "CSCO", "accession": "0000858877-26-000020"})
            assert st == 200
            assert json.loads(body)["blocks"][0]["section_heading"] == "Item 2. MD&A"

            # 4. Scenarios + 5x5 Sensitivity Heatmap + Excel export
            st, body, _ = _http_req(
                port,
                "POST",
                "/api/scenarios",
                {"issuer": "CSCO", "revenue_growth_assumption": "0.10", "operating_cost_growth_assumption": "0.04"},
            )
            assert st == 200
            sc_payload = json.loads(body)
            assert sc_payload["scenario"]["issuer"] == "CSCO"
            assert len(sc_payload["sensitivity"]["matrix"]) == 5

            st, xlsx_bytes, _ = _http_req(
                port,
                "POST",
                "/api/scenarios.xlsx",
                {"issuer": "CSCO", "revenue_growth_assumption": "0.10", "operating_cost_growth_assumption": "0.04"},
            )
            assert st == 200
            assert xlsx_bytes[:4] == b"PK\x03\x04"

            # 5. 80% Forecast Fan Chart endpoint
            st, body, _ = _http_req(
                port,
                "POST",
                "/api/forecast",
                {"issuer": "CSCO", "published_guidance_yoy": "0.07", "analyst_scenario_yoy": "0.09", "knowledge_as_of": "2026-03-01"},
            )
            assert st == 200
            fc = json.loads(body)
            assert fc["status"] == "FORECAST_READY"
            assert len(fc["historical_yoy"]) == 8
            assert fc["interval_80"]["lower_yoy"] is not None
            assert fc["interval_80"]["upper_yoy"] is not None
            assert fc["management_guidance"]["value_yoy"] == 0.07
            assert fc["analyst_scenario"]["value_yoy"] == 0.09

            # 6. Filing Redline / Diff
            st, body, _ = _http_req(port, "POST", "/api/filing-diff", {"issuer": "CSCO"})
            assert st == 200
            diff = json.loads(body)
            assert diff["schema"] == "filingscope-filing-diff-v1"
            assert diff["narrative_diff"]["modified_count"] >= 1

            # 7. KPI Threshold Alerts
            st, body, _ = _http_req(
                port,
                "POST",
                "/api/alerts/rules/evaluate",
                {
                    "issuers": ["CSCO"],
                    "rules": [{"ticker": "*", "metric_id": "operating_margin", "operator": "<", "threshold": 25, "threshold_unit": "percent"}],
                },
            )
            assert st == 200
            al = json.loads(body)
            assert al["triggered_count"] == 1
            assert al["alerts"][0]["ticker"] == "CSCO"

            # 8. Executive One-Pager HTML export
            st, body, _ = _http_req(
                port,
                "POST",
                "/api/export/one-pager",
                {"title": "CSCO Executive Brief", "language": "en", "summary_items": [{"question": "Q", "answer": "A", "status": "VERIFIED"}]},
            )
            assert st == 200
            assert b"CSCO Executive Brief" in body
        finally:
            server.shutdown()
