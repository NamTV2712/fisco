"""Verify App, real CLI subprocess, and official MCP SDK resolve the exact same typed answer, period, locator, hash, and evidence fingerprint without a Groq API key."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any

from configs.settings import settings
from scripts.run_local_research import LocalResearchServer
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ingestion.sec_client import SECEdgarClient
from src.runtime.live_sec import LiveSecService


def _extract_parity_projection(result: dict[str, Any]) -> dict[str, Any]:
    """Extract the canonical typed fields compared across App, CLI subprocess, and MCP official SDK."""
    first_cell = (result.get("cells") or [{}])[0]
    first_source = (result.get("sources") or [{}])[0]
    return {
        "status": result.get("status"),
        "answer": result.get("answer"),
        "selected_accession": result.get("selected_accession"),
        "source_sha256": result.get("source_sha256"),
        "evidence_fingerprint": result.get("evidence_fingerprint"),
        "period": {
            "fiscal_period": first_cell.get("fiscal_period") or first_source.get("period"),
            "period_start": first_cell.get("period_start") or first_source.get("start"),
            "period_end": first_cell.get("period_end") or first_source.get("end"),
            "duration_days": first_cell.get("duration_days") or first_source.get("duration_days"),
        },
        "evidence_locator": {
            "locator_type": first_source.get("locator_type"),
            "binding_method": first_source.get("binding_method"),
            "accession": first_source.get("accession"),
            "xbrl_concept": first_source.get("xbrl_concept"),
            "table_index": first_source.get("table_index"),
            "table_row": first_source.get("table_row"),
            "table_column": first_source.get("table_column"),
            "row_label": first_source.get("row_label"),
            "column_header": first_source.get("column_header"),
        },
    }


def _parse_mcp_call_result(call_result: Any) -> dict[str, Any]:
    structured = getattr(call_result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured
    content = getattr(call_result, "content", None) or []
    for item in content:
        txt = getattr(item, "text", None)
        if isinstance(txt, str) and txt.strip():
            return json.loads(txt)
    raise ValueError(f"Unparseable MCP tool response: {call_result!r}")


async def _run_mcp_sdk_parity(
    *,
    live_sec_dir: Path,
    issuer: str,
    question: str,
    knowledge_as_of: str,
    mcp_offline: bool,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    args = ["-m", "scripts.run_sec_mcp", "--live-sec-dir", str(live_sec_dir)]
    if mcp_offline:
        args.append("--offline")
    params = StdioServerParameters(command=sys.executable, args=args)

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools_res = await session.list_tools()
            tool_names = {t.name for t in tools_res.tools}
            assert {"sec_find_filings", "sec_search_evidence", "sec_read_evidence", "sec_answer_question"} <= tool_names

            ans_call = await session.call_tool(
                "sec_answer_question",
                {"question": question, "knowledge_as_of": knowledge_as_of},
            )
            mcp_answer = _parse_mcp_call_result(ans_call)

            find_call = await session.call_tool(
                "sec_find_filings",
                {
                    "issuer": issuer,
                    "forms": ["10-K", "10-Q", "10-K/A", "10-Q/A"],
                    "knowledge_as_of": knowledge_as_of,
                    "limit": 5,
                },
            )
            mcp_find = _parse_mcp_call_result(find_call)

            read_call = await session.call_tool(
                "sec_read_evidence",
                {
                    "issuer": issuer,
                    "accession": mcp_answer["selected_accession"],
                    "query": "total assets",
                    "knowledge_as_of": knowledge_as_of,
                    "max_blocks": 3,
                },
            )
            mcp_read = _parse_mcp_call_result(read_call)
            return mcp_answer, mcp_find, mcp_read


def verify_parity(
    *,
    service: LiveSecService,
    issuer: str = "CSCO",
    question: str = "What were Cisco's latest reported total assets?",
    knowledge_as_of: str = "2026-11-24",
    mcp_offline: bool = True,
) -> dict[str, Any]:
    """Run the same query via App HTTP, real CLI subprocess, and official MCP SDK and assert full parity."""
    # Warm cache once via App path so offline CLI subprocess & MCP SDK replay the exact same cached SEC blobs.
    # 1. App path (LocalResearchServer POST /api/research with source_mode='live_sec')
    app_res: dict[str, Any] | None = None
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

    # 2. Real CLI subprocess path (scripts.live_sec_cli)
    cli_cmd = [
        sys.executable,
        "-m",
        "scripts.live_sec_cli",
        "--question",
        question,
        "--knowledge-as-of",
        knowledge_as_of,
        "--live-sec-dir",
        str(service.root),
    ]
    if mcp_offline:
        cli_cmd.append("--offline")
    cli_proc = subprocess.run(
        cli_cmd,
        encoding="utf-8",
        capture_output=True,
        check=True,
        timeout=30,
    )
    cli_res = json.loads(cli_proc.stdout.strip())
    assert cli_res["status"] == "VERIFIED", f"CLI subprocess failed: {cli_res}"

    # 3. Official Python MCP SDK stdio path (scripts.run_sec_mcp WITHOUT --no-sdk!)
    mcp_ans, mcp_find, mcp_read = asyncio.run(
        _run_mcp_sdk_parity(
            live_sec_dir=service.root,
            issuer=issuer,
            question=question,
            knowledge_as_of=knowledge_as_of,
            mcp_offline=mcp_offline,
        )
    )
    assert mcp_ans["status"] == "VERIFIED", f"MCP official SDK answer failed: {mcp_ans}"
    assert mcp_find["status"] == "ok", f"MCP find failed: {mcp_find}"
    assert mcp_read["status"] == "ok", f"MCP read failed: {mcp_read}"

    app_proj = _extract_parity_projection(app_res)
    cli_proj = _extract_parity_projection(cli_res)
    mcp_proj = _extract_parity_projection(mcp_ans)

    assert app_proj == cli_proj == mcp_proj, (
        f"Parity mismatch!\nAPP={app_proj}\nCLI={cli_proj}\nMCP={mcp_proj}"
    )
    assert mcp_read["content_sha256"] == app_proj["source_sha256"]

    return {
        "parity_verified": True,
        "sdk_used": True,
        "cli_subprocess_used": True,
        "groq_api_key_used": False,
        "knowledge_as_of": knowledge_as_of,
        "selected_accession": app_proj["selected_accession"],
        "source_sha256": app_proj["source_sha256"],
        "evidence_fingerprint": app_proj["evidence_fingerprint"],
        "period": app_proj["period"],
        "evidence_locator": app_proj["evidence_locator"],
        "answer": app_proj["answer"],
        "mcp_official_url": mcp_read["official_url"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-sec-dir", type=Path, default=Path(".local/filingscope/live-sec"))
    parser.add_argument("--question", default="What were Cisco's latest reported total assets?")
    parser.add_argument("--issuer", default="CSCO")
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
    report = verify_parity(
        service=service,
        issuer=args.issuer,
        question=args.question,
        knowledge_as_of=args.knowledge_as_of,
        mcp_offline=True,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
