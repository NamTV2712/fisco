"""Tests for Vietnam MCP tools (`vn_find_filings`, `vn_answer_question`, `compare_cross_market`),
Cross-Market VN (VAS/HOSE) <-> US (US-GAAP/SEC) comparison engine + chart_spec,
HTTP `POST /api/cross-market/compare`, and Tier-1 audit citation precision.
"""

from __future__ import annotations

import io
import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any

from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ingestion.vn_hose_client import HoseFilingEntry
from src.mcp.sec_server import FilingScopeSecMcpServer
from src.runtime.cross_market import compare_cross_market
from src.runtime.live_sec import LiveSecService
from tests.test_live_sec_service import FakeSecClient, _base_fixtures


class _StubVnProvider:
    """Offline deterministic stub for VietnamVasProvider for fast MCP & cross-market tests."""

    def list_hose_filings(
        self,
        ticker: str,
        *,
        allow_network: bool = True,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        tk = ticker.strip().upper()
        if tk != "FPT":
            return []
        entry = HoseFilingEntry(
            source_id="vn_hose_fpt_q3_2026",
            ticker="FPT",
            hose_id=143,
            company_name="Công ty Cổ phần FPT",
            sector="corporate",
            file_name="20261028 - FPT - BCTC hop nhat Quy 3 nam 2026.pdf",
            pdf_url="https://staticfile.hsx.vn/Uploads/News/2026/10/28/fpt_q3_2026.pdf",
            published_on_vn="2026-10-28",
            fiscal_year=2026,
            period_kind="quarter",
            fiscal_period="Q3 FY2026",
            period_start="2026-07-01",
            period_end="2026-09-30",
            scope="consolidated",
            assurance_status="as_filed_quarter",
            document_kind="financial_statements",
        )
        d = entry.to_dict()
        d["cached_locally"] = False
        d["local_pdf_url"] = None
        return [d]

    def answer_question(
        self,
        question: str,
        *,
        knowledge_as_of: str | None = None,
        language: str = "auto",
    ) -> dict[str, Any]:
        q = question.casefold()
        if "fpt" not in q:
            return {"status": "ABSTAIN", "answer": "Không tìm thấy dữ liệu.", "cells": [], "sources": []}
        if "biên lợi nhuận gộp" in q:
            return {
                "status": "VERIFIED",
                "answer": "Biên lợi nhuận gộp FY2024 của FPT là 37,71% [Source 1].",
                "cells": [
                    {
                        "ticker": "FPT",
                        "company": "Công ty Cổ phần FPT",
                        "accounting_basis": "VAS-TT200",
                        "fiscal_period": "FY2024",
                        "unit": "%",
                        "value": "0.3771",
                        "display_value": "37.71%",
                    }
                ],
                "sources": [
                    {
                        "source_id": "vn_hose_fpt_2024",
                        "page": 152,
                        "pdf_url": "https://staticfile.hsx.vn/fpt_2024.pdf",
                    }
                ],
            }
        if "doanh thu thuần" in q:
            return {
                "status": "VERIFIED",
                "answer": "Doanh thu thuần hợp nhất FY2024 của FPT là 62.848.794.351.367 VND [Source 1].",
                "cells": [
                    {
                        "ticker": "FPT",
                        "company": "Công ty Cổ phần FPT",
                        "accounting_basis": "VAS-TT200",
                        "fiscal_period": "FY2024",
                        "unit": "VND",
                        "value": "62848794351367",
                        "display_value": "62,848,794,351,367 VND",
                    }
                ],
                "sources": [
                    {
                        "source_id": "vn_hose_fpt_2024",
                        "page": 152,
                        "pdf_url": "https://staticfile.hsx.vn/fpt_2024.pdf",
                    }
                ],
            }
        return {"status": "ABSTAIN", "answer": "Chưa có chỉ tiêu này.", "cells": [], "sources": []}


class _StubSecService:
    """Offline deterministic stub for US SEC side of cross-market comparison."""

    def answer_live_question(
        self,
        question: str,
        *,
        knowledge_as_of: str | None = None,
        language: str = "en",
    ) -> dict[str, Any]:
        q = question.casefold()
        if "csco" not in q:
            return {"status": "ABSTAIN", "cells": [], "sources": []}
        if "gross margin" in q:
            return {
                "status": "VERIFIED",
                "cells": [
                    {
                        "ticker": "CSCO",
                        "company": "Cisco Systems, Inc.",
                        "fiscal_period": "FY2024",
                        "unit": "%",
                        "value": "0.6462",
                        "display_value": "64.62%",
                    }
                ],
                "sources": [
                    {
                        "accession": "0000858877-24-000100",
                        "filing_url": "https://www.sec.gov/Archives/edgar/data/858877/csco-2024.htm",
                    }
                ],
            }
        if "revenue" in q:
            return {
                "status": "VERIFIED",
                "cells": [
                    {
                        "ticker": "CSCO",
                        "company": "Cisco Systems, Inc.",
                        "fiscal_period": "FY2024",
                        "unit": "USD",
                        "value": "53803000000",
                        "display_value": "USD 53,803 million",
                    }
                ],
                "sources": [
                    {
                        "accession": "0000858877-24-000100",
                        "filing_url": "https://www.sec.gov/Archives/edgar/data/858877/csco-2024.htm",
                    }
                ],
            }
        return {"status": "ABSTAIN", "cells": [], "sources": []}


def test_cross_market_comparison_preserves_currency_and_builds_ratio_chart() -> None:
    res = compare_cross_market(
        vn_issuers=["FPT"],
        us_issuers=["CSCO"],
        vn_provider=_StubVnProvider(),  # type: ignore[arg-type]
        sec_service=_StubSecService(),
        metrics=("gross_margin", "revenue"),
        period="FY2024",
        language="vi",
    )
    assert res["schema"] == "fisco-cross-market-comparison-v2"
    assert res["status"] == "VERIFIED"
    assert res["verified_cells"] == 4
    assert res["total_cells"] == 4

    rows = res["comparison_table"]["rows"]
    gm_vn = next(r for r in rows if r["ticker"] == "FPT" and r["metric_id"] == "gross_margin")
    gm_us = next(r for r in rows if r["ticker"] == "CSCO" and r["metric_id"] == "gross_margin")
    rev_vn = next(r for r in rows if r["ticker"] == "FPT" and r["metric_id"] == "revenue")
    rev_us = next(r for r in rows if r["ticker"] == "CSCO" and r["metric_id"] == "revenue")

    assert gm_vn["comparable_directly"] is True
    assert gm_us["comparable_directly"] is True
    assert rev_vn["comparable_directly"] is False and rev_vn["currency"] == "VND"
    assert rev_us["comparable_directly"] is False and rev_us["currency"] == "USD"
    assert gm_vn["accounting_regime"] == "VAS-TT200"
    assert gm_us["accounting_regime"] == "US-GAAP"

    # Chart spec must ONLY include currency-neutral % ratios, NEVER mix VND and USD!
    chart = res["chart_spec"]
    assert chart is not None
    assert chart["schema"] == "fisco-chart-spec-v1"
    assert chart["unit"] == "%"
    assert len(chart["series"]) == 1
    assert chart["series"][0]["id"] == "gross_margin"
    pts = {p["x"]: p["y"] for p in chart["series"][0]["points"]}
    assert pts["FPT (VN)"] == 37.71
    assert pts["CSCO (US_SEC)"] == 64.62

    assert "VND vs USD" in res["comparability_note"]
    assert "| **FPT** |" in res["comparison_table"]["markdown"]
    assert "| **CSCO** |" in res["comparison_table"]["markdown"]


def test_cross_market_partial_when_one_side_abstains() -> None:
    res = compare_cross_market(
        vn_issuers=["FPT"],
        us_issuers=["UNKNOWN_US"],
        vn_provider=_StubVnProvider(),  # type: ignore[arg-type]
        sec_service=_StubSecService(),
        metrics=("gross_margin",),
        period="FY2024",
        language="en",
    )
    assert res["status"] == "PARTIAL"
    assert res["verified_cells"] == 1
    assert res["total_cells"] == 2
    assert "native reporting currency" in res["comparability_note"]


def test_mcp_server_exposes_vn_and_cross_market_tools_via_jsonrpc(tmp_path: Path) -> None:
    sec_svc = LiveSecService(root=tmp_path / "sec", client=FakeSecClient(_base_fixtures()))
    vn_stub = _StubVnProvider()
    mcp = FilingScopeSecMcpServer(sec_svc, vn_provider=vn_stub)

    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "vn_find_filings", "arguments": {"ticker": "FPT", "allow_network": False}},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "vn_answer_question", "arguments": {"question": "Biên lợi nhuận gộp năm 2024 của FPT là bao nhiêu?"}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "compare_cross_market",
                "arguments": {
                    "vn_issuers": ["FPT"],
                    "us_issuers": ["CSCO"],
                    "metrics": ["gross_margin"],
                    "period": "FY2024",
                    "language": "vi",
                },
            },
        },
    ]
    out_buf = io.StringIO()
    mcp.serve_stdio(stdin=io.StringIO("\n".join(json.dumps(r) for r in reqs) + "\n"), stdout=out_buf)
    resps = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    assert len(resps) == 4

    tool_names = {t["name"] for t in resps[0]["result"]["tools"]}
    assert {
        "sec_find_filings",
        "sec_answer_question",
        "vn_find_filings",
        "vn_answer_question",
        "compare_cross_market",
        "explain_metric_change",
    } <= tool_names
    assert len(tool_names) == 10

    vn_find = resps[1]["result"]["structuredContent"]
    assert vn_find["ticker"] == "FPT"
    assert vn_find["count"] == 1
    assert vn_find["filings"][0]["fiscal_period"] == "Q3 FY2026"

    vn_ans = resps[2]["result"]["structuredContent"]
    assert vn_ans["status"] == "VERIFIED"
    assert "37,71%" in vn_ans["answer"]

    cmp_res = resps[3]["result"]["structuredContent"]
    assert cmp_res["schema"] == "fisco-cross-market-comparison-v2"
    assert cmp_res["verified_cells"] >= 1


def test_http_api_cross_market_compare_endpoint(tmp_path: Path) -> None:
    sec_svc = LiveSecService(root=tmp_path / "sec_http", client=FakeSecClient(_base_fixtures()))
    vn_stub = _StubVnProvider()

    with LocalResearchServer(
        0,
        SpecialistResearchGraph(),
        live_sec_service=sec_svc,
        vn_provider=vn_stub,  # type: ignore[arg-type]
    ) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            try:
                body = json.dumps(
                    {
                        "vn_issuers": ["FPT"],
                        "us_issuers": ["CSCO"],
                        "metrics": ["gross_margin", "revenue"],
                        "period": "FY2024",
                        "language": "vi",
                    }
                )
                conn.request(
                    "POST",
                    "/api/cross-market/compare",
                    body,
                    {"Content-Type": "application/json", "Origin": server.url},
                )
                resp = conn.getresponse()
                assert resp.status == 200
                payload = json.loads(resp.read())
                assert payload["schema"] == "fisco-cross-market-comparison-v2"
                assert payload["chart_spec"]["unit"] == "%"
                assert len(payload["comparison_table"]["rows"]) == 4
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
