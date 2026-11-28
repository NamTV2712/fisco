"""Replay the three public M12 filing controls through HTTP, MCP and exports."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

from configs.settings import settings
from scripts.run_local_research import LocalResearchServer
from scripts.verify_live_sec_parity import _parse_mcp_call_result
from src.agent.specialist_graph import SpecialistResearchGraph
from src.ingestion.sec_client import SECEdgarClient
from src.ingestion.sec_corpus import SourceCache
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file
from src.runtime.live_sec import LiveSecService
from src.runtime.weekly_brief import WeeklyBriefStore
from src.runtime.xlsx_recalc import recalculate_xlsx_with_libreoffice, verify_workbook_against_grid


_CUTOFF = "2026-11-24"
CASES = (
    ("cisco-product", "CSCO", "0000858877-26-000185", "Q1 FY2027", "product", -270, [-420, -190, 20, 60, 260]),
    ("pg-quarter", "PG", "0000080424-26-000011", "Q2 FY2026", "consolidated", -120,
     [-120, -70, -60, -60, -20, -10, 50, 170]),
    ("cisco-services", "CSCO", "0000858877-26-000185", "Q1 FY2027", "services", 250, []),
)


async def verify_mcp(cache: Path, inputs: list[dict]) -> list[dict]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "scripts.run_sec_mcp", "--live-sec-dir", str(cache), "--offline"],
    )
    async with stdio_client(params) as (receive, send):
        async with ClientSession(receive, send, read_timeout_seconds=timedelta(seconds=60)) as session:
            await session.initialize()
            return [
                _parse_mcp_call_result(await session.call_tool("sec_explain_margin_change", body))
                for body in inputs
            ]


def verify_http(service: LiveSecService, inputs: list[dict]) -> list[dict]:
    outputs = []
    with LocalResearchServer(0, SpecialistResearchGraph(), live_sec_service=service) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for data in inputs:
                client = HTTPConnection("127.0.0.1", server.server_port, timeout=60)
                try:
                    client.request("POST", "/api/v1/explain-margin-change", json.dumps(data), {
                        "Content-Type": "application/json", "Origin": server.url,
                    })
                    response = client.getresponse()
                    payload = json.loads(response.read())
                    if response.status != 200:
                        raise ValueError(f"Margin explanation returned HTTP {response.status}: {payload}")
                    outputs.append(payload)
                finally:
                    client.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-libreoffice", action="store_true")
    parser.add_argument("--measure-models", action="store_true")
    parser.add_argument("--acquire", action="store_true", help="Fill the development source cache before offline replay")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    inputs = [
        {"issuer": issuer, "accession": accession, "period_label": period, "segment_scope": segment,
         "knowledge_as_of": _CUTOFF, "language": "en", "policy": "lexical"}
        for _, issuer, accession, period, segment, *_ in CASES
    ]
    if args.acquire:
        if "@" not in settings.sec_user_agent:
            parser.error("Set SEC_USER_AGENT with a contact email to acquire public filings.")
        online = LiveSecService(root=args.cache, client=SECEdgarClient(settings.sec_user_agent))
        for issuer in {body["issuer"] for body in inputs}:
            online.build_peer_grid(
                [issuer], kpis=["gross_margin"], display_quarters=1, history_quarters=5, knowledge_as_of=_CUTOFF,
            )
        for body in inputs:
            online.explain_margin_change(**body)
    service = LiveSecService(root=args.cache, client=None)
    http = verify_http(service, inputs)
    mcp = asyncio.run(verify_mcp(args.cache, inputs))
    cases = {}
    for case, body, result, mcp_result in zip(CASES, inputs, http, mcp, strict=True):
        name, issuer, accession, period, _segment, delta, contributions = case
        assert result["status"] == "VERIFIED" and result["net_change_bp"] == delta, name
        assert result["primary_evidence"]["accession"] == accession, name
        assert result["evidence_fingerprint"] == mcp_result["evidence_fingerprint"], name
        assert sorted(d["impact_bp"] for d in result["drivers"] if d["impact_bp"] is not None) == contributions, name
        if not contributions:
            assert result["reconciliation_status"] == "qualitative_only" and result["drivers"]
        vi = service.explain_margin_change(**{**body, "language": "vi"})
        assert vi["evidence_fingerprint"] == result["evidence_fingerprint"], name
        grid = service.build_peer_grid(
            [issuer], kpis=["gross_margin"], display_quarters=1, history_quarters=10,
            fiscal_periods=[period], knowledge_as_of=_CUTOFF,
        )
        store = WeeklyBriefStore(args.output / "briefs")
        brief = store.create_draft(
            title=name, workspace_id="public-replay", author="Engineering replay", grid=grid,
            alerts=[], management_explanations=[result],
        )
        revision = brief["revisions"][0]
        assert revision["recheck"]["passed"], revision["recheck"]
        store.approve_revision(brief["brief_id"], revision["revision_id"], reviewer="Engineering replay")
        approved = store.get_brief(brief["brief_id"], viewer_only=True)
        sheet = args.output / f"{name}.xlsx"
        workbook = store.export_brief_xlsx(approved)
        recalculated = recalculate_xlsx_with_libreoffice(workbook)
        recalc = verify_workbook_against_grid(
            workbook, grid, use_libreoffice_if_available=False,
            require_libreoffice=args.require_libreoffice, recalculated_xlsx_bytes=recalculated,
        )
        assert recalc["passed"], recalc
        sheet.write_bytes(recalculated or workbook)
        (args.output / f"{name}.html").write_text(store.export_print_ready_html(approved), encoding="utf-8")
        trials = {}
        if args.measure_models:
            ids = sorted({d["unit_id"] for d in result["drivers"]} | {result["primary_evidence"]["unit_id"]})
            for policy in ("lexical", "nomic_bm25", "hybrid_minilm", "reviewer_selected"):
                arm = service.explain_margin_change(
                    **{**body, "policy": policy},
                    reviewer_selected_ids=ids if policy == "reviewer_selected" else None,
                    force_rerank=policy == "hybrid_minilm",
                )
                amounts = sorted(d["impact_bp"] for d in arm["drivers"] if d["impact_bp"] is not None)
                selected = arm["retrieval_trace"]["selected_evidence_ids"]
                trials[policy] = {
                    "complete_required_unit_recall": set(ids) <= set(selected),
                    "verified_expected_amounts": arm["status"] == "VERIFIED" and arm["net_change_bp"] == delta
                    and amounts == contributions,
                    "trace": arm["retrieval_trace"],
                }
        cases[name] = {
            "evidence": {k: v for k, v in result.items() if k != "retrieval_trace"},
            "http_mcp_bilingual_parity": True, "workbook_sha256": sha256_file(sheet),
            "workbook_recalculation": recalc, "development_trial": trials,
        }
        print(f"{name}: {delta:+d} bp, {len(result['drivers'])} cited drivers, HTTP/MCP/EN/VI verified", flush=True)
    receipt = args.output / "margin-bridge-replay.json"
    SourceCache._atomic_write(receipt, canonical_json_bytes({
        "schema": "filingscope-m12-public-development-replay-v1", "cases": cases,
    }))
    print(sha256_file(receipt))


if __name__ == "__main__":
    main()
