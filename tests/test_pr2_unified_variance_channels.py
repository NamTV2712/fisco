"""PR2 acceptance tests: unified two-period variance contract across Chat, HTTP API, and MCP."""

from __future__ import annotations

import io
import json
import pytest
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any

from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ingestion.vn_pdf_store import VnPilotCache
from src.mcp.sec_server import FilingScopeSecMcpServer
from src.runtime.live_sec import LiveSecService
from src.runtime.value_contract import TypedMetricValue
from src.runtime.variance_explainer import (
    VarianceRequest,
    _ResolvedOperand,
    _compute_change,
    execute_variance_analysis,
    parse_two_period_variance_question,
)
from src.runtime.vietnam_provider import VietnamVasProvider
from tests.test_live_sec_service import FakeSecClient, _base_fixtures


def test_pr2_exact_0_02_bp_precision_and_integer_display() -> None:
    p = TypedMetricValue(raw_value=Decimal("0.300000"), value_kind="ratio", unit="%")
    c = TypedMetricValue(raw_value=Decimal("0.300002"), value_kind="ratio", unit="%")
    chg = _compute_change(p, c, language="en")
    assert chg["direction"] == "increase"
    assert chg["delta_ratio_exact"] == "0.000002"
    assert chg["delta_pp_exact"] == "0.0002"
    assert chg["delta_bps_exact"] == "0.02"
    assert chg["delta_bps"] == 0
    assert chg["delta_bps_display"] == "0 bps"


def test_pr2_zero_prior_base_returns_absolute_delta_and_explicit_reason() -> None:
    p = TypedMetricValue(raw_value=Decimal("0"), value_kind="amount", unit="VND", currency="VND")
    c = TypedMetricValue(raw_value=Decimal("500000000"), value_kind="amount", unit="VND", currency="VND")
    chg = _compute_change(p, c, language="vi")
    assert chg["delta_raw"] == "500000000"
    assert chg["pct_change_raw"] is None
    assert chg["pct_change_unavailable_reason"] == "prior_period_zero"


def test_pr2_blocks_mixed_currency_period_kind_and_scope_before_subtraction() -> None:
    # 1. Mixed currency USD vs VND
    op_usd = _ResolvedOperand(
        typed_value=TypedMetricValue(raw_value=Decimal("100"), value_kind="amount", unit="USD", currency="USD"),
        period="FY2023",
        scope="consolidated",
        sources=[{"page": 1}],
        cell={"value": "100"},
    )
    op_vnd = _ResolvedOperand(
        typed_value=TypedMetricValue(raw_value=Decimal("2500000"), value_kind="amount", unit="VND", currency="VND"),
        period="FY2024",
        scope="consolidated",
        sources=[{"page": 1}],
        cell={"value": "2500000"},
    )
    res_curr = execute_variance_analysis(
        VarianceRequest(market="VN_HOSE", ticker="FPT", metric_id="revenue", prior_period="FY2023", current_period="FY2024"),
        prior_operand_override=op_usd,
        current_operand_override=op_vnd,
    )
    assert res_curr["status"] == "ABSTAIN"
    assert "incompatible_currency" in res_curr["reason"]

    # 2. Mixed period-kind Q1 vs 9M (blocked before fetching or subtracting!)
    res_pk = execute_variance_analysis(
        VarianceRequest(market="VN_HOSE", ticker="FPT", metric_id="revenue", prior_period="Q1 FY2024", current_period="9M FY2024"),
    )
    assert res_pk["status"] == "ABSTAIN"
    assert "incompatible_period_kind" in res_pk["reason"]

    # 3. Mixed reporting scope parent vs consolidated
    op_parent = _ResolvedOperand(
        typed_value=TypedMetricValue(raw_value=Decimal("1000"), value_kind="amount", unit="VND", currency="VND"),
        period="FY2023",
        scope="parent",
        sources=[{"page": 1}],
        cell={"value": "1000"},
    )
    op_consol = _ResolvedOperand(
        typed_value=TypedMetricValue(raw_value=Decimal("2000"), value_kind="amount", unit="VND", currency="VND"),
        period="FY2024",
        scope="consolidated",
        sources=[{"page": 1}],
        cell={"value": "2000"},
    )
    res_scope = execute_variance_analysis(
        VarianceRequest(market="VN_HOSE", ticker="FPT", metric_id="revenue", prior_period="FY2023", current_period="FY2024"),
        prior_operand_override=op_parent,
        current_operand_override=op_consol,
    )
    assert res_scope["status"] == "ABSTAIN"
    assert "incompatible_scope" in res_scope["reason"]


def test_pr2_missing_comparison_period_asks_for_clarification() -> None:
    intent = parse_two_period_variance_question("Doanh thu thuần năm 2024 của FPT thay đổi bao nhiêu?")
    assert intent is not None
    assert intent.missing_comparison_period is True
    assert intent.require_explanation is False

    res = execute_variance_analysis(
        VarianceRequest(market="VN_HOSE", ticker="FPT", metric_id="revenue", prior_period="FY2024", current_period=None),
    )
    assert res["status"] == "ABSTAIN"
    assert res["reason"] == "missing_comparison_period"
    assert res["needs_clarification"] is True


def test_pr2_chat_http_mcp_exact_parity_and_pinned_single_pdf(tmp_path: Path) -> None:
    """Verify Chat, HTTP API, and MCP emit identical operands, delta, sources, and status."""
    # Use a deterministic VN provider stub implementing retrieve_financial_facts OR real cached MSN PDF if present
    cache = VnPilotCache()
    msn_ver = cache.get_version_by_source_id("MSN_FY2024_HOSE_AUDITED")
    if msn_ver is None or cache.cached_pdf_path(msn_ver) is None:
        pytest.skip("The local real-PDF parity corpus is unavailable")

    vn_prov = VietnamVasProvider(cache=cache, auto_fetch_top50=False, auto_fetch_hose=False)
    sec_svc = LiveSecService(root=tmp_path / "sec", client=FakeSecClient(_base_fixtures()))

    # 1. Chat (pinned single PDF: MSN_FY2024_HOSE_AUDITED containing both FY2024 & comparative FY2023!)
    chat_res = vn_prov.answer_question(
        "Doanh thu thuần hợp nhất của MSN thay đổi bao nhiêu từ năm 2023 sang năm 2024, và doanh nghiệp giải thích thế nào?",
        knowledge_as_of="2025-12-31",
        language="vi",
        selected_source_id="MSN_FY2024_HOSE_AUDITED",
    )

    # 2. MCP JSON-RPC call
    mcp = FilingScopeSecMcpServer(sec_svc, vn_provider=vn_prov)
    req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "explain_metric_change",
            "arguments": {
                "ticker": "MSN",
                "metric_id": "revenue",
                "prior_period": "FY2023",
                "current_period": "FY2024",
                "market": "VN_HOSE",
                "selected_source_id": "MSN_FY2024_HOSE_AUDITED",
                "knowledge_as_of": "2025-12-31",
                "language": "vi",
            },
        },
    }
    out_buf = io.StringIO()
    mcp.serve_stdio(stdin=io.StringIO(json.dumps(req) + "\n"), stdout=out_buf)
    mcp_res = json.loads(out_buf.getvalue().splitlines()[0])["result"]["structuredContent"]

    # 3. HTTP POST /api/variance/explain
    with LocalResearchServer(0, SpecialistResearchGraph(), live_sec_service=sec_svc, vn_provider=vn_prov) as server:  # type: ignore[arg-type]
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            try:
                body = json.dumps(
                    {
                        "ticker": "MSN",
                        "metric_id": "revenue",
                        "prior_period": "FY2023",
                        "current_period": "FY2024",
                        "market": "VN_HOSE",
                        "selected_source_id": "MSN_FY2024_HOSE_AUDITED",
                        "knowledge_as_of": "2025-12-31",
                        "language": "vi",
                    }
                )
                conn.request("POST", "/api/variance/explain", body, {"Content-Type": "application/json", "Origin": server.url})
                r = conn.getresponse()
                assert r.status == 200
                http_res = json.loads(r.read())
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)

    # Assert EXACT three-way parity across Chat, HTTP API, and MCP!
    for key in ("status", "prior_value", "current_value", "change", "sources"):
        assert chat_res[key] == http_res[key] == mcp_res[key], f"Mismatch on {key}"
    assert chat_res["prior_value"]["raw_value"] == "78251619000000"
    assert chat_res["current_value"]["raw_value"] == "83177720000000"
    assert chat_res["change"]["delta_raw"] == "4926101000000"
    # Verify pinned single PDF kept distinct column bboxes for FY2023 vs FY2024!
    assert chat_res["sources"][0]["source_id"] == "MSN_FY2024_HOSE_AUDITED"
    assert chat_res["sources"][1]["source_id"] == "MSN_FY2024_HOSE_AUDITED"
    assert chat_res["sources"][0]["bbox"] != chat_res["sources"][1]["bbox"]

    # 4. Change-only question (no "why") -> VERIFIED!
    chat_change_only = vn_prov.answer_question(
        "Doanh thu thuần hợp nhất của MSN thay đổi bao nhiêu từ năm 2023 sang năm 2024?",
        knowledge_as_of="2025-12-31",
        language="vi",
    )
    assert chat_change_only["status"] == "VERIFIED"
    assert chat_change_only["explanation_status"] == "not_requested"
