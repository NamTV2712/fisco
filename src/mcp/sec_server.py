"""Local stdio MCP server exposing FiSco's unified LiveSecService tools.

Uses the official Python `mcp` SDK (`mcp.server.fastmcp.FastMCP`) when the
optional `mcp` extra is installed, and falls back to a standards-compliant
MCP JSON-RPC 2.0 stdio transport using the exact same typed tool registry and
schemas so offline and locked environments remain fully testable.
"""

import json
import sys
from typing import Any, Optional, TextIO

from src.runtime.live_sec import LiveSecService

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "fisco-sec", "version": "0.1.0"}


TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "sec_find_filings",
        "description": (
            "Discover point-in-time SEC EDGAR filings (10-K, 10-Q, 8-K, and /A amendments) "
            "for any registrant on or before knowledge_as_of. Excludes reserved PFGC."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "issuer": {"type": "string", "description": "Ticker, 10-digit CIK, or company name."},
                "forms": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of form types (e.g. ['10-K', '10-Q', '8-K']).",
                },
                "knowledge_as_of": {
                    "type": "string",
                    "description": "ISO date cutoff YYYY-MM-DD (inclusive). Defaults to today UTC.",
                },
                "start_date": {
                    "type": "string",
                    "description": "Optional earliest filing date YYYY-MM-DD (triggers historical submissions pagination if needed).",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "force_revalidate": {"type": "boolean", "default": False},
                "market": {"type": "string", "description": "Optional market code (defaults to US_SEC)."},
            },
            "required": ["issuer"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sec_search_evidence",
        "description": (
            "Run a bounded topical SEC search (EFTS with official submissions fallback), acquire at most "
            "2 official accessions + 2 exhibits, and return section-located HTML citations."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "issuer": {"type": "string", "description": "Ticker, 10-digit CIK, or company name."},
                "query": {"type": "string", "description": "Topical search query (e.g. 'five-year credit agreement')."},
                "forms": {"type": "array", "items": {"type": "string"}},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD."},
                "start_date": {"type": "string", "description": "Optional earliest filing date YYYY-MM-DD."},
                "max_accessions": {"type": "integer", "minimum": 1, "maximum": 2, "default": 2},
                "max_exhibits": {"type": "integer", "minimum": 0, "maximum": 2, "default": 2},
            },
            "required": ["issuer", "query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sec_read_evidence",
        "description": (
            "Read verified HTML evidence blocks with explicit section and quoted-span locators "
            "from one official SEC filing accession."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "issuer": {"type": "string", "description": "Ticker, CIK, or company name."},
                "accession": {"type": "string", "description": "SEC accession number (0000000000-00-000000)."},
                "document": {"type": "string", "description": "Optional HTML filename/exhibit inside the accession."},
                "query": {"type": "string", "description": "Optional filter query to rank relevant blocks."},
                "max_blocks": {"type": "integer", "minimum": 1, "maximum": 30, "default": 8},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD."},
            },
            "required": ["issuer", "accession"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sec_answer_question",
        "description": (
            "Answer a point-in-time SEC financial question (single-issuer, multi-issuer comparison, "
            "explicit period or latest, or credit-facility 8-K disclosure) with verified cells, "
            "fact-bound evidence locators, source hashes, and a stable evidence fingerprint."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "English or Vietnamese financial question."},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD."},
                "language": {"type": "string", "enum": ["auto", "en", "vi"], "default": "auto"},
                "market": {"type": "string", "description": "Optional market code (defaults to US_SEC)."},
            },
            "required": ["question"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sec_peer_grid",
        "description": (
            "Build an eight-quarter (12-quarter history) verified SEC peer grid across up to 8 KPIs "
            "with standalone-quarter YTD derivation, fiscal comparability flags, amendment policies, "
            "and fact-bound evidence locators."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "issuers": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "kpis": {"type": "array", "items": {"type": "string"}},
                "display_quarters": {"type": "integer", "minimum": 1, "maximum": 12, "default": 8},
                "history_quarters": {"type": "integer", "minimum": 4, "maximum": 16, "default": 12},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD."},
                "revision_policy": {
                    "type": "string",
                    "enum": ["latest_known_by_cutoff", "as_originally_reported"],
                    "default": "latest_known_by_cutoff",
                },
                "requested_currency": {"type": "string"},
                "market": {"type": "string", "description": "Optional market code (defaults to US_SEC)."},
            },
            "required": ["issuers"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sec_explain_margin_change",
        "description": (
            "Explain why a company's margin changed, by how many basis points, and cite exact SEC MD&A "
            "tables or narrative passages with signed basis-point reconciliation and retrieval trace."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "English or Vietnamese margin-explanation question."},
                "issuer": {"type": "string", "description": "Ticker, 10-digit CIK, or company name."},
                "accession": {"type": "string", "description": "Optional explicit SEC accession number."},
                "metric_id": {"type": "string", "enum": ["gross_margin", "operating_margin"]},
                "segment_scope": {"type": "string", "enum": ["consolidated", "product", "services"]},
                "period_scope": {"type": "string", "enum": ["three_months", "six_months", "fiscal_year"]},
                "period_label": {"type": "string"},
                "reporting_basis": {"type": "string", "enum": ["GAAP", "Non-GAAP"]},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD."},
                "language": {"type": "string", "enum": ["auto", "en", "vi"], "default": "auto"},
                "policy": {
                    "type": "string",
                    "enum": ["lexical", "nomic_bm25", "hybrid_minilm"],
                    "default": "lexical",
                },
            },
            "additionalProperties": False,
        },
    },
)


class FilingScopeSecMcpServer:
    """Typed MCP dispatcher backed directly by LiveSecService."""

    def __init__(self, service: LiveSecService):
        self.service = service

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        from src.runtime.market_provider import UnsupportedMarketError

        args = arguments or {}
        market = args.get("market")
        try:
            if name == "sec_find_filings":
                forms_raw = args.get("forms")
                forms = tuple(str(x) for x in forms_raw) if forms_raw else None
                return self.service.find_filings(
                    str(args["issuer"]),
                    forms=forms,
                    knowledge_as_of=args.get("knowledge_as_of"),
                    start_date=args.get("start_date"),
                    limit=int(args.get("limit", 10)),
                    force_revalidate=bool(args.get("force_revalidate", False)),
                    market=market,
                )
            if name == "sec_search_evidence":
                forms_raw = args.get("forms")
                forms = tuple(str(x) for x in forms_raw) if forms_raw else None
                return self.service.search_evidence(
                    str(args["issuer"]),
                    str(args["query"]),
                    forms=forms,
                    knowledge_as_of=args.get("knowledge_as_of"),
                    start_date=args.get("start_date"),
                    max_accessions=int(args.get("max_accessions", 2)),
                    max_exhibits=int(args.get("max_exhibits", 2)),
                    market=market,
                )
            if name == "sec_read_evidence":
                return self.service.read_evidence(
                    str(args["issuer"]),
                    str(args["accession"]),
                    document=args.get("document"),
                    query=args.get("query"),
                    max_blocks=int(args.get("max_blocks", 8)),
                    knowledge_as_of=args.get("knowledge_as_of"),
                    market=market,
                )
            if name == "sec_answer_question":
                return self.service.answer_live_question(
                    str(args["question"]),
                    knowledge_as_of=args.get("knowledge_as_of"),
                    language=str(args.get("language", "auto")),
                    market=market,
                )
            if name == "sec_peer_grid":
                return self.service.build_peer_grid(
                    [str(x) for x in args["issuers"]],
                    kpis=[str(x) for x in args["kpis"]] if args.get("kpis") else None,
                    display_quarters=int(args.get("display_quarters", 8)),
                    history_quarters=int(args.get("history_quarters", 12)),
                    knowledge_as_of=args.get("knowledge_as_of"),
                    revision_policy=str(args.get("revision_policy", "latest_known_by_cutoff")),
                    requested_currency=args.get("requested_currency"),
                    market=market,
                )
            if name == "sec_explain_margin_change":
                if market is not None:
                    self.service.require_market(market)
                return self.service.explain_margin_change(
                    question=args.get("question"),
                    issuer=args.get("issuer"),
                    accession=args.get("accession"),
                    metric_id=args.get("metric_id"),
                    segment_scope=args.get("segment_scope"),
                    period_scope=args.get("period_scope"),
                    period_label=args.get("period_label"),
                    reporting_basis=args.get("reporting_basis"),
                    knowledge_as_of=args.get("knowledge_as_of"),
                    language=str(args.get("language", "auto")),
                    policy=str(args.get("policy", "lexical")),
                )
        except UnsupportedMarketError as exc:
            return exc.to_error_payload()
        raise KeyError(f"Unknown MCP tool: {name}")

    def handle_jsonrpc(self, request: dict[str, Any]) -> dict[str, Any] | None:
        """Process one MCP JSON-RPC 2.0 request object; returns None for notifications."""
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params") or {}

        if method == "notifications/initialized":
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": list(TOOL_DEFINITIONS)},
            }
        if method == "tools/call":
            tool_name = params.get("name")
            tool_args = params.get("arguments") or {}
            try:
                payload = self.call_tool(str(tool_name), dict(tool_args))
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, sort_keys=True)}],
                        "structuredContent": payload,
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(self, *, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        """Serve MCP JSON-RPC 2.0 line-delimited messages over stdio."""
        inp = stdin if stdin is not None else sys.stdin
        out = stdout if stdout is not None else sys.stdout
        for raw in inp:
            line = raw.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                err = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out.write(json.dumps(err, ensure_ascii=False) + "\n")
                out.flush()
                continue
            response = self.handle_jsonrpc(message)
            if response is not None:
                out.write(json.dumps(response, ensure_ascii=False) + "\n")
                out.flush()


def run_mcp_stdio(service: LiveSecService, *, prefer_official_sdk: bool = True) -> None:
    """Run the local MCP server over stdio, using the official `mcp` SDK if installed."""
    if prefer_official_sdk:
        try:
            from mcp.server.fastmcp import FastMCP

            mcp = FastMCP(SERVER_INFO["name"])

            @mcp.tool()
            def sec_find_filings(
                issuer: str,
                forms: list[str] | None = None,
                knowledge_as_of: str | None = None,
                start_date: str | None = None,
                limit: int = 10,
                force_revalidate: bool = False,
            ) -> dict[str, Any]:
                return service.find_filings(
                    issuer,
                    forms=tuple(forms) if forms else None,
                    knowledge_as_of=knowledge_as_of,
                    start_date=start_date,
                    limit=limit,
                    force_revalidate=force_revalidate,
                )

            @mcp.tool()
            def sec_search_evidence(
                issuer: str,
                query: str,
                forms: list[str] | None = None,
                knowledge_as_of: str | None = None,
                start_date: str | None = None,
                max_accessions: int = 2,
                max_exhibits: int = 2,
            ) -> dict[str, Any]:
                return service.search_evidence(
                    issuer,
                    query,
                    forms=tuple(forms) if forms else None,
                    knowledge_as_of=knowledge_as_of,
                    start_date=start_date,
                    max_accessions=max_accessions,
                    max_exhibits=max_exhibits,
                )

            @mcp.tool()
            def sec_read_evidence(
                issuer: str,
                accession: str,
                document: str | None = None,
                query: str | None = None,
                max_blocks: int = 8,
                knowledge_as_of: str | None = None,
            ) -> dict[str, Any]:
                return service.read_evidence(
                    issuer,
                    accession,
                    document=document,
                    query=query,
                    max_blocks=max_blocks,
                    knowledge_as_of=knowledge_as_of,
                )

            @mcp.tool()
            def sec_answer_question(
                question: str,
                knowledge_as_of: str | None = None,
                language: str = "auto",
                market: str | None = None,
            ) -> dict[str, Any]:
                return service.answer_live_question(
                    question,
                    knowledge_as_of=knowledge_as_of,
                    language=language,
                    market=market,
                )

            @mcp.tool()
            def sec_peer_grid(
                issuers: list[str],
                kpis: list[str] | None = None,
                display_quarters: int = 8,
                history_quarters: int = 12,
                knowledge_as_of: str | None = None,
                revision_policy: str = "latest_known_by_cutoff",
                requested_currency: str | None = None,
                market: str | None = None,
            ) -> dict[str, Any]:
                from src.runtime.market_provider import UnsupportedMarketError

                try:
                    return service.build_peer_grid(
                        issuers,
                        kpis=kpis,
                        display_quarters=display_quarters,
                        history_quarters=history_quarters,
                        knowledge_as_of=knowledge_as_of,
                        revision_policy=revision_policy,
                        requested_currency=requested_currency,
                        market=market,
                    )
                except UnsupportedMarketError as exc:
                    return exc.to_error_payload()

            @mcp.tool()
            def sec_explain_margin_change(
                question: str | None = None,
                issuer: str | None = None,
                accession: str | None = None,
                metric_id: str | None = None,
                segment_scope: str | None = None,
                period_scope: str | None = None,
                period_label: str | None = None,
                reporting_basis: str | None = None,
                knowledge_as_of: str | None = None,
                language: str = "auto",
                policy: str = "lexical",
            ) -> dict[str, Any]:
                return service.explain_margin_change(
                    question=question,
                    issuer=issuer,
                    accession=accession,
                    metric_id=metric_id,
                    segment_scope=segment_scope,
                    period_scope=period_scope,
                    period_label=period_label,
                    reporting_basis=reporting_basis,
                    knowledge_as_of=knowledge_as_of,
                    language=language,
                    policy=policy,
                )

            mcp.run(transport="stdio")
            return
        except ImportError:
            pass

    FilingScopeSecMcpServer(service).serve_stdio()
