"""Verify App, CLI, and MCP resolve the exact same SEC accession and source SHA-256 without a Groq API key."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

from configs.settings import settings
from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService


def verify_parity(
    *,
    service: LiveSecService,
    issuer: str = "CSCO",
    question: str = "What were Cisco's latest reported total assets?",
    knowledge_as_of: str = "2026-11-24",
    mcp_offline: bool = True,
) -> dict:
    """Run the same Cisco query via CLI, App (/api/research), and MCP stdio and assert exact accession + hash match."""
    # 1. CLI path (LiveSecService directly, no Groq key)
    cli_res = service.answer_live_question(question, knowledge_as_of=knowledge_as_of)
    assert cli_res["status"] == "VERIFIED", f"CLI failed: {cli_res}"

    # 2. App path (LocalResearchServer POST /api/research with source_mode='live_sec')
    app_res = None
    with LocalResearchServer(0, SpecialistResearchGraph(), live_sec_service=service) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=30)
            try:
                body = json.dumps({
                    "question": question,
                    "source_mode": "live_sec",
                    "knowledge_as_of": knowledge_as_of,
                })
                conn.request("POST", "/api/research", body, {
                    "Content-Type": "application/json",
                    "Origin": server.url,
                })
                resp = conn.getresponse()
                assert resp.status == 200, f"App HTTP status {resp.status}"
                events = [json.loads(line) for line in resp]
                app_res = events[-1]["result"]
            finally:
                conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
    assert app_res is not None and app_res["status"] == "VERIFIED", f"App failed: {app_res}"

    # 3. MCP stdio path (scripts.run_sec_mcp using the exact same live-sec cache directory)
    mcp_cmd = [sys.executable, "-m", "scripts.run_sec_mcp", "--live-sec-dir", str(service.root), "--no-sdk"]
    if mcp_offline:
        mcp_cmd.append("--offline")
    rpc_requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "sec_find_filings",
                "arguments": {
                    "issuer": issuer,
                    "forms": ["10-K", "10-Q", "10-K/A", "10-Q/A"],
                    "knowledge_as_of": knowledge_as_of,
                    "limit": 5,
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "sec_read_evidence",
                "arguments": {
                    "issuer": issuer,
                    "accession": cli_res["selected_accession"],
                    "query": "total assets",
                    "knowledge_as_of": knowledge_as_of,
                    "max_blocks": 3,
                },
            },
        },
    ]
    proc = subprocess.run(
        mcp_cmd,
        input="\n".join(json.dumps(r) for r in rpc_requests) + "\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    mcp_find = responses[1]["result"]["structuredContent"]
    mcp_read = responses[2]["result"]["structuredContent"]

    assert mcp_find["status"] == "ok", f"MCP find failed: {mcp_find}"
    assert mcp_read["status"] == "ok", f"MCP read failed: {mcp_read}"
    mcp_top_accession = mcp_find["filings"][0]["accession"]
    mcp_hash = mcp_read["content_sha256"]

    assert cli_res["selected_accession"] == app_res["selected_accession"] == mcp_top_accession
    assert cli_res["source_sha256"] == app_res["source_sha256"] == mcp_hash

    return {
        "parity_verified": True,
        "groq_api_key_used": False,
        "knowledge_as_of": knowledge_as_of,
        "selected_accession": cli_res["selected_accession"],
        "source_sha256": cli_res["source_sha256"],
        "answer": cli_res["answer"],
        "mcp_official_url": mcp_read["official_url"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-sec-dir", type=Path, default=Path(".local/filingscope/live-sec"))
    parser.add_argument("--knowledge-as-of", default="2026-11-24")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()

    client = None
    if not args.offline:
        ua = settings.sec_user_agent.strip()
        if "@" not in ua:
            parser.error("SEC_USER_AGENT with a real contact email is required unless --offline is set")
        client = SECEdgarClient(ua)

    service = LiveSecService(root=args.live_sec_dir, client=client)
    report = verify_parity(service=service, knowledge_as_of=args.knowledge_as_of, mcp_offline=True)
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
