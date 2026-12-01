"""Tests for M3.4: Live SEC API streaming, MCP stdio server, and exact App/CLI/MCP parity."""

from __future__ import annotations

import io
import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from scripts.run_local_research import LocalResearchServer
from scripts.verify_live_sec_parity import verify_parity
from src.agent.specialist_graph import SpecialistResearchGraph
from src.mcp.sec_server import FilingScopeSecMcpServer
from src.runtime.live_sec import LiveSecService
from tests.test_live_sec_service import FakeSecClient, _base_fixtures


def test_api_research_live_sec_streaming_and_validation(tmp_path: Path) -> None:
    client = FakeSecClient(_base_fixtures())
    svc = LiveSecService(root=tmp_path / "live_api", client=client)

    with LocalResearchServer(0, SpecialistResearchGraph(), live_sec_service=svc) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Workspace reports live_sec_enabled=True
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            try:
                conn.request("GET", "/api/workspace")
                ws = json.loads(conn.getresponse().read())
                assert ws["live_sec_enabled"] is True
            finally:
                conn.close()

            # Invalid source_mode or invalid cutoff date returns 400
            for bad_body in [
                {"question": "What were Cisco's latest reported total assets?", "source_mode": "invalid"},
                {"question": "What were Cisco's latest reported total assets?", "source_mode": "live_sec", "knowledge_as_of": "not-a-date"},
            ]:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    conn.request("POST", "/api/research", json.dumps(bad_body), {
                        "Content-Type": "application/json",
                        "Origin": server.url,
                    })
                    assert conn.getresponse().status == 400
                finally:
                    conn.close()

            # Live SEC Nov 24 request streams checking_sec/acquiring_filing/indexing_filing + verified result
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            try:
                conn.request(
                    "POST",
                    "/api/research",
                    json.dumps({
                        "question": "What were Cisco's latest reported total assets?",
                        "source_mode": "live_sec",
                        "knowledge_as_of": "2026-11-24",
                    }),
                    {"Content-Type": "application/json", "Origin": server.url},
                )
                resp = conn.getresponse()
                assert resp.status == 200
                events = [json.loads(line) for line in resp]
                stages = [e["stage"] for e in events if e.get("type") == "progress"]
                assert "checking_sec" in stages
                assert "acquiring_filing" in stages
                assert "indexing_filing" in stages
                final = events[-1]["result"]
                assert final["status"] == "VERIFIED"
                assert final["source_mode"] == "live_sec"
                assert final["selected_accession"] == "0000858877-26-000185"
                assert final["snapshot_id"] is not None
                assert "USD 129,458 million" in final["answer"]
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_mcp_stdio_tools_and_exact_app_cli_mcp_parity(tmp_path: Path) -> None:
    client = FakeSecClient(_base_fixtures())
    svc = LiveSecService(root=tmp_path / "live_parity", client=client)

    # First verify direct MCP JSON-RPC stdio round-trip (initialize, tools/list, tools/call, PFGC guard)
    mcp = FilingScopeSecMcpServer(svc)
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "sec_find_filings", "arguments": {"issuer": "PFGC", "knowledge_as_of": "2026-11-24"}},
        },
    ]
    out_buf = io.StringIO()
    mcp.serve_stdio(stdin=io.StringIO("\n".join(json.dumps(r) for r in reqs) + "\n"), stdout=out_buf)
    resps = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    assert len(resps) == 3
    tool_names = {t["name"] for t in resps[1]["result"]["tools"]}
    assert tool_names == {
        "sec_find_filings",
        "sec_search_evidence",
        "sec_read_evidence",
        "sec_answer_question",
        "sec_peer_grid",
        "sec_explain_margin_change",
    }
    pfgc_res = resps[2]["result"]["structuredContent"]
    assert pfgc_res["status"] == "reserved"
    assert pfgc_res["reason_code"] == "pfgc_reserved_for_independent_acceptance"

    # Full App == Real CLI subprocess == Official MCP SDK parity requires the optional `mcp` extra.
    pytest.importorskip("mcp")
    parity = verify_parity(service=svc, knowledge_as_of="2026-11-24", mcp_offline=True)
    assert parity["parity_verified"] is True
    assert parity["sdk_used"] is True
    assert parity["cli_subprocess_used"] is True
    assert parity["groq_api_key_used"] is False
    assert parity["selected_accession"] == "0000858877-26-000185"
    assert parity["source_sha256"].startswith("sha256:")
    assert parity["evidence_fingerprint"].startswith("sha256:")
    assert parity["evidence_locator"]["locator_type"] == "html_table_cell"
    assert parity["evidence_locator"]["table_row"] == 1
    assert parity["evidence_locator"]["table_column"] == 1
