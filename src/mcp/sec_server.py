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

VN_AND_CROSS_MARKET_TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": "vn_find_filings",
        "description": (
            "Discover official Vietnam HOSE financial statement PDFs (Q1-Q4, 6M, 9M, FY audited/reviewed) "
            "for any of 412+ HOSE-listed tickers without bulk-downloading files."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Vietnam HOSE ticker (e.g. FPT, VCB, HPG, VNM, TCB, VCI)."},
                "allow_network": {"type": "boolean", "default": True},
                "force_refresh": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "required": ["ticker"],
            "additionalProperties": False,
        },
    },
    {
        "name": "vn_answer_question",
        "description": (
            "Answer a Vietnam financial question (VAS corporate B02-DN/HN, banking B03/TCTD, securities B02-CTCK, "
            "quarterly Q1-Q4/6M/9M, audit opinions, debt/notes) with on-demand official HOSE PDF acquisition, "
            "exact PDF page/bbox locators, and strict ABSTAIN on missing data."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Vietnamese or English financial question."},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD (inclusive)."},
                "language": {"type": "string", "enum": ["auto", "vi", "en"], "default": "auto"},
            },
            "required": ["question"],
            "additionalProperties": False,
        },
    },
    {
        "name": "compare_cross_market",
        "description": (
            "Compare verified financial metrics across Vietnam (HOSE/VAS) and U.S. (SEC EDGAR/US-GAAP) companies. "
            "Returns a structured comparison table, Markdown table, declarative chart_spec for directly comparable "
            "% ratios, native currency preservation (VND vs USD), and verified citations from both markets."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "vn_issuers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Vietnam HOSE tickers (e.g. ['FPT', 'HPG']).",
                },
                "us_issuers": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "U.S. SEC tickers (e.g. ['MSFT', 'CSCO', 'AAPL']).",
                },
                "metrics": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "gross_margin",
                            "operating_margin",
                            "net_margin",
                            "revenue",
                            "net_income",
                            "pretax_income",
                            "total_assets",
                        ],
                    },
                    "default": ["gross_margin", "revenue", "net_income"],
                },
                "period": {"type": "string", "default": "FY2024", "description": "Fiscal period (e.g. FY2024, Q3 FY2026)."},
                "scope": {"type": "string", "enum": ["consolidated", "parent"], "default": "consolidated"},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD (defaults to UTC today)."},
                "language": {"type": "string", "enum": ["vi", "en"], "default": "vi"},
            },
            "required": ["vn_issuers", "us_issuers"],
            "additionalProperties": False,
        },
    },
    {
        "name": "explain_metric_change",
        "description": (
            "Compute exact verified change between two periods (pp/bps for ratios or amount + % YoY for monetary metrics) "
            "and attach ONLY management disclosure passages verified to match metric, direction, period, and driver "
            "(returns PARTIAL with both verified numbers when explanation is unmatched)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Issuer ticker (e.g. FPT, VCB, CSCO, AAPL)."},
                "metric_id": {
                    "type": "string",
                    "enum": ["revenue", "gross_margin", "operating_margin", "net_margin", "net_income", "pretax_income", "nii", "toi", "cir"],
                },
                "prior_period": {"type": "string", "default": "FY2023"},
                "current_period": {"type": "string", "default": "FY2024"},
                "market": {"type": "string", "enum": ["VN_HOSE", "US_SEC"], "default": "VN_HOSE"},
                "scope": {"type": "string", "enum": ["consolidated", "parent"], "default": "consolidated"},
                "revision_policy": {"type": "string", "enum": ["latest_known_by_cutoff", "as_originally_reported"], "default": "latest_known_by_cutoff"},
                "selected_source_id": {"type": "string", "description": "Optional pinned PDF/filing source_id."},
                "require_explanation": {"type": "boolean", "default": True},
                "knowledge_as_of": {"type": "string", "description": "ISO date cutoff YYYY-MM-DD (defaults to UTC today)."},
                "language": {"type": "string", "enum": ["vi", "en"], "default": "vi"},
                "use_reranker": {"type": "boolean", "default": False},
            },
            "required": ["ticker", "metric_id"],
            "additionalProperties": False,
        },
    },
)


class FilingScopeSecMcpServer:
    """Typed MCP dispatcher backed directly by LiveSecService and optional VietnamVasProvider."""

    def __init__(self, service: LiveSecService, *, vn_provider: Any | None = None):
        self.service = service
        self.vn_provider = vn_provider

    def _get_vn_provider(self) -> Any:
        if self.vn_provider is None:
            from src.runtime.vietnam_provider import VietnamVasProvider

            self.vn_provider = VietnamVasProvider(auto_fetch_top50=True, auto_fetch_hose=True)
        return self.vn_provider

    def active_tool_definitions(self) -> list[dict[str, Any]]:
        if self.vn_provider is not None:
            return list(TOOL_DEFINITIONS) + list(VN_AND_CROSS_MARKET_TOOL_DEFINITIONS)
        return list(TOOL_DEFINITIONS)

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
            if name == "vn_find_filings":
                vn_prov = self._get_vn_provider()
                ticker = str(args["ticker"]).strip().upper()
                limit = int(args.get("limit", 20))
                filings = vn_prov.list_hose_filings(
                    ticker,
                    allow_network=bool(args.get("allow_network", True)),
                    force_refresh=bool(args.get("force_refresh", False)),
                )
                return {
                    "ticker": ticker,
                    "market": "VN_HOSE",
                    "count": len(filings),
                    "filings": filings[:limit],
                }
            if name == "vn_answer_question":
                vn_prov = self._get_vn_provider()
                return vn_prov.answer_question(
                    str(args["question"]),
                    knowledge_as_of=args.get("knowledge_as_of"),
                    language=str(args.get("language", "auto")),
                )
            if name == "compare_cross_market":
                from src.runtime.cross_market import compare_cross_market as _compare_cross_market

                vn_prov = self._get_vn_provider()
                return _compare_cross_market(
                    vn_issuers=[str(x) for x in args.get("vn_issuers") or []],
                    us_issuers=[str(x) for x in args.get("us_issuers") or []],
                    vn_provider=vn_prov,
                    sec_service=self.service,
                    metrics=tuple(str(x) for x in (args.get("metrics") or ("gross_margin", "revenue", "net_income"))),
                    period=str(args.get("period") or "FY2024"),
                    scope=str(args.get("scope") or "consolidated"),
                    knowledge_as_of=args.get("knowledge_as_of"),
                    language=str(args.get("language") or "vi"),
                )
            if name == "explain_metric_change":
                from src.runtime.variance_explainer import explain_metric_change as _explain_metric_change

                mkt = str(args.get("market") or "VN_HOSE")
                vn_prov = self._get_vn_provider() if mkt.upper() in {"VN", "VN_HOSE", "HOSE"} else self.vn_provider
                return _explain_metric_change(
                    ticker=str(args["ticker"]),
                    metric_id=str(args["metric_id"]),
                    prior_period=str(args.get("prior_period") or "FY2023"),
                    current_period=str(args.get("current_period") or "FY2024"),
                    market=mkt,
                    scope=str(args.get("scope") or "consolidated"),
                    revision_policy=str(args.get("revision_policy") or "latest_known_by_cutoff"),
                    selected_source_id=args.get("selected_source_id"),
                    require_explanation=bool(args.get("require_explanation", True)),
                    vn_provider=vn_prov,
                    sec_service=self.service,
                    knowledge_as_of=args.get("knowledge_as_of"),
                    language=str(args.get("language") or "vi"),
                    use_reranker=bool(args.get("use_reranker", False)),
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
                "result": {"tools": self.active_tool_definitions()},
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


def run_mcp_stdio(
    service: LiveSecService,
    *,
    vn_provider: Any | None = None,
    prefer_official_sdk: bool = True,
) -> None:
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

            if vn_provider is not None:
                @mcp.tool()
                def vn_find_filings(
                    ticker: str,
                    allow_network: bool = True,
                    force_refresh: bool = False,
                    limit: int = 20,
                ) -> dict[str, Any]:
                    tk = ticker.strip().upper()
                    filings = vn_provider.list_hose_filings(
                        tk,
                        allow_network=allow_network,
                        force_refresh=force_refresh,
                    )
                    return {
                        "ticker": tk,
                        "market": "VN_HOSE",
                        "count": len(filings),
                        "filings": filings[:limit],
                    }

                @mcp.tool()
                def vn_answer_question(
                    question: str,
                    knowledge_as_of: str | None = None,
                    language: str = "auto",
                ) -> dict[str, Any]:
                    return vn_provider.answer_question(
                        question,
                        knowledge_as_of=knowledge_as_of,
                        language=language,
                    )

                @mcp.tool()
                def compare_cross_market(
                    vn_issuers: list[str],
                    us_issuers: list[str],
                    metrics: list[str] | None = None,
                    period: str = "FY2024",
                    scope: str = "consolidated",
                    knowledge_as_of: str | None = None,
                    language: str = "vi",
                ) -> dict[str, Any]:
                    from src.runtime.cross_market import compare_cross_market as _compare_cross_market

                    return _compare_cross_market(
                        vn_issuers=vn_issuers,
                        us_issuers=us_issuers,
                        vn_provider=vn_provider,
                        sec_service=service,
                        metrics=tuple(metrics or ("gross_margin", "revenue", "net_income")),
                        period=period,
                        scope=scope,
                        knowledge_as_of=knowledge_as_of,
                        language=language,
                    )

                @mcp.tool()
                def explain_metric_change(
                    ticker: str,
                    metric_id: str,
                    prior_period: str = "FY2023",
                    current_period: str = "FY2024",
                    market: str = "VN_HOSE",
                    knowledge_as_of: str | None = None,
                    language: str = "vi",
                    use_reranker: bool = False,
                ) -> dict[str, Any]:
                    from src.runtime.variance_explainer import explain_metric_change as _explain_metric_change

                    return _explain_metric_change(
                        ticker=ticker,
                        metric_id=metric_id,
                        prior_period=prior_period,
                        current_period=current_period,
                        market=market,
                        vn_provider=vn_provider,
                        sec_service=service,
                        knowledge_as_of=knowledge_as_of,
                        language=language,
                        use_reranker=use_reranker,
                    )

            mcp.run(transport="stdio")
            return
        except ImportError:
            pass

    FilingScopeSecMcpServer(service, vn_provider=vn_provider).serve_stdio()
