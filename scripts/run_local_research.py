"""Serve the evidence-first FiSco workspace on IPv4 loopback."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
from datetime import date
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from src.agent.research_progress import ResearchProgress
from src.agent.specialist_graph import SpecialistResearchGraph
from src.agent.stage_trace import StageTrace
from src.generation.grounded_writer import ProviderLimits
from src.local_research import public_result
from src.runtime.application import answer_question
from src.runtime.live_sec import LiveSecService
from src.runtime.policy_compare import (
    CHALLENGER_POLICIES,
    compare_policies,
    describe_policy_availability,
)
from src.generation.groq_translation import GroqTranslator


LOGGER = logging.getLogger(__name__)
ASSET_DIR = Path(__file__).resolve().parents[1] / "src" / "research_ui"
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/research.css": ("research.css", "text/css; charset=utf-8"),
    "/research.js": ("research.js", "text/javascript; charset=utf-8"),
}
MAX_REQUEST_BYTES = 8192
MAX_QUESTION_LENGTH = 1000


class _ClientDisconnectedError(Exception):
    """The NDJSON peer closed while the handler was sending progress."""


class LocalResearchServer(ThreadingHTTPServer):
    def __init__(
        self,
        port: int,
        graph: SpecialistResearchGraph,
        *,
        stage_traces: bool = False,
        filing_runtime=None,
        translator: GroqTranslator | None = None,
        lab_sparse_index=None,
        lab_reranker=None,
        research_lab: bool = False,
        live_sec_service: LiveSecService | None = None,
        vn_provider: Any | None = None,
        metadata_store: Any | None = None,
        postgres_retriever: Any | None = None,
    ):
        super().__init__(("127.0.0.1", port), ResearchHandler)
        self.graph = graph
        self.research_lock = Lock()
        self.stage_traces = stage_traces
        self.filing_runtime = filing_runtime
        self.translator = translator
        self.lab_sparse_index = lab_sparse_index
        self.lab_reranker = lab_reranker
        self.research_lab = research_lab
        self.live_sec_service = live_sec_service
        self.vn_provider = vn_provider
        self.metadata_store = metadata_store
        self.postgres_retriever = postgres_retriever
        from src.runtime.comparison_service import InMemoryComparisonStore

        self.comparison_store = InMemoryComparisonStore()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(15)
        return connection, address


class ResearchHandler(BaseHTTPRequestHandler):
    server: LocalResearchServer

    def log_request(self, code="-", size="-"):
        # Requests contain research questions. Keep input out of server logs.
        pass

    def _is_local(self) -> bool:
        return (
            self.headers.get("Host") == self.server.url.removeprefix("http://")
            and self.headers.get("Origin", self.server.url) == self.server.url
        )

    def _headers(self, status: HTTPStatus, content_type: str, length: int | None = None,
                 *, disposition: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if length is not None:
            self.send_header("Content-Length", str(length))
        if disposition is not None:
            self.send_header("Content-Disposition", disposition)
        self.end_headers()

    def _error(self, status: HTTPStatus, message: str) -> None:
        body = json.dumps({"message": message}).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body))
        self.wfile.write(body)

    def do_GET(self) -> None:
        if not self._is_local():
            self._error(HTTPStatus.FORBIDDEN, "Open the workspace at its loopback address.")
            return
        if self.path == "/api/workspace":
            self._workspace()
            return
        if self.path.startswith("/api/issuers/suggest"):
            self._handle_issuer_suggest()
            return
        if self.path == "/api/evaluation/scorecard":
            self._handle_evaluation_scorecard(as_html=False)
            return
        if self.path == "/evaluation":
            self._handle_evaluation_scorecard(as_html=True)
            return
        if self.path == "/api/watchlists":
            self._handle_list_watchlists()
            return
        if self.path.startswith("/api/comparisons/"):
            self._handle_get_comparison()
            return
        if self.path.startswith("/api/watchlists/") and self.path.endswith("/brief"):
            self._handle_watchlist_brief()
            return
        if self.path.startswith("/api/filings/"):
            self._filing_pdf()
            return
        if self.path.startswith("/api/metadata/filings"):
            self._handle_metadata_filings()
            return
        if self.path.startswith("/api/metadata/citation"):
            self._handle_metadata_citation()
            return
        if self.path == "/api/vn/sources":
            self._handle_vn_sources()
            return
        if self.path == "/api/vn/top50":
            self._handle_vn_top50()
            return
        if self.path.startswith("/api/vn/hose/filings"):
            self._handle_vn_hose_filings()
            return
        if self.path.startswith("/api/vn/pdf/"):
            self._handle_vn_pdf()
            return
        if self.path.startswith("/api/vn/crop"):
            self._handle_vn_crop()
            return
        if self.path not in ASSETS:
            self._error(HTTPStatus.NOT_FOUND, "Page not found.")
            return
        filename, content_type = ASSETS[self.path]
        body = (ASSET_DIR / filename).read_bytes()
        self._headers(HTTPStatus.OK, content_type, len(body))
        self.wfile.write(body)

    def _filing_pdf(self) -> None:
        runtime = self.server.filing_runtime
        path = urlsplit(self.path)
        document = unquote(path.path.removeprefix("/api/filings/").removesuffix(".pdf"))
        if (runtime is None or path.query or not path.path.endswith(".pdf")
                or document not in runtime.documents):
            self._error(HTTPStatus.NOT_FOUND, "Filing not found in this workspace.")
            return
        try:
            content = runtime.documents[document].read_bytes()
        except OSError:
            self._error(HTTPStatus.NOT_FOUND, "The local filing PDF is unavailable.")
            return
        if f"sha256:{hashlib.sha256(content).hexdigest()}" != runtime.document_hashes[document]:
            self._error(HTTPStatus.CONFLICT, "The local filing changed after verification. Reload the verified bundle.")
            return
        self._headers(HTTPStatus.OK, "application/pdf", len(content), disposition=f'inline; filename="{document}.pdf"')
        self.wfile.write(content)

    def _workspace(self) -> None:
        runtime = self.server.filing_runtime
        available_policies, unavailable_policies = describe_policy_availability(
            self.server.graph.retriever,
            sparse_index=self.server.lab_sparse_index,
            reranker=self.server.lab_reranker,
        )
        result: dict[str, Any] = {
            "bundle": runtime is not None,
            "research_lab": self.server.research_lab,
            "live_sec_enabled": self.server.live_sec_service is not None,
            "vn_enabled": self.server.vn_provider is not None,
            "metadata_backend": getattr(self.server.metadata_store, "backend_name", "local"),
            "retrieval_backend": "postgres" if self.server.postgres_retriever is not None else "local",
            "available_policies": available_policies,
            "unavailable_policies": unavailable_policies,
        }
        if self.server.metadata_store is not None:
            result["metadata_counts"] = self.server.metadata_store.counts()
            if hasattr(self.server.metadata_store, "has_pgvector"):
                result["postgres_pgvector"] = self.server.metadata_store.has_pgvector()
        if runtime is not None:
            documents = runtime.router.corpus_map.documents
            names = sorted({name for document in documents for name in document.company_names})
            provider = getattr(runtime.graph, "provider_writer", None)
            result.update({
                "companies": names,
                "documents": len(runtime.documents),
                "cutoff": runtime.cutoff,
                "retrieval_policy": runtime.retrieval_policy,
                "answer_model": getattr(getattr(provider, "generator", None), "model_id", None),
                "translation_model": getattr(self.server.translator, "model_id", None),
            })
            inventory_rows = sorted(
                runtime.filing_inventory.values(),
                key=lambda row: (row.ticker or row.company, row.document_id),
            )
            first_inventory = next(
                (row for row in inventory_rows if row.form.casefold() == "10-k"),
                inventory_rows[0] if inventory_rows else None,
            )
            if first_inventory is not None:
                company = first_inventory.company
                year = first_inventory.fiscal_year
                cisco_annual = next(
                    (row for row in inventory_rows
                     if row.ticker and row.ticker.casefold() == "csco" and row.form.casefold() == "10-k"),
                    None,
                )
                pg_annual = next(
                    (row for row in inventory_rows
                     if row.ticker and row.ticker.casefold() == "pg" and row.form.casefold() == "10-k"),
                    None,
                )
                segment_question = (
                    f"What geographic segments does {cisco_annual.company} disclose in its "
                    f"FY{cisco_annual.fiscal_year} 10-K?"
                    if cisco_annual is not None
                    else f"What reportable segments does {company} disclose in its FY{year} 10-K?"
                )
                compare_question = (
                    f"What was {pg_annual.company}'s FY{pg_annual.fiscal_year} unadjusted EBITDA "
                    f"using operating income and depreciation and amortization from the cash flow statement in USD millions?"
                    if pg_annual is not None
                    else segment_question
                )
                result["examples"] = [
                    {"question": f"What were {company}'s total assets in FY{year}?", "mode": "auto"},
                    {"question": (
                        f"Trong FY{year}, tiền và tương đương tiền chiếm bao nhiêu phần trăm tổng tài sản "
                        f"của {company}?"
                    ), "mode": "research"},
                    {"question": segment_question, "mode": "research"},
                    {"question": f"What were {company}'s total assets in FY2030?", "mode": "auto"},
                ]
                result["comparison_examples"] = [
                    {
                        "label": "Verified disclosure search (invokes FTS5 + MiniLM, rankings change)",
                        "question": segment_question,
                        "mode": "research",
                        "challenger": "hybrid_statement_rerank",
                    },
                    {
                        "label": "Missing-operand check (invokes FTS5 + MiniLM, verifier withholds)",
                        "question": compare_question,
                        "mode": "research",
                        "challenger": "hybrid_statement_rerank",
                    },
                    {
                        "label": "Direct lookup control (skips dense/FTS5 retrieval)",
                        "question": f"What were {company}'s total assets in FY{year}?",
                        "mode": "auto",
                        "challenger": "hybrid_statement",
                    },
                ]
            else:
                first = next((document for document in documents if document.company_names), None)
                if first is not None:
                    years = re.findall(r"(?:19|20)\d{2}", " ".join(first.filing_periods))
                    if years:
                        company, year = first.company_names[0], max(years)
                        result["examples"] = [
                            {"question": f"What were {company}'s total assets in FY{year}?", "mode": "auto"},
                            {"question": f"What reportable segments does {company} disclose?", "mode": "research"},
                            {"question": f"What were {company}'s total assets in FY2030?", "mode": "auto"},
                        ]
        content = json.dumps(result).encode("utf-8")
        self._headers(HTTPStatus.OK, "application/json; charset=utf-8", len(content))
        self.wfile.write(content)

    def _source_links(self, result: dict[str, Any]) -> dict[str, Any]:
        runtime = self.server.filing_runtime
        if runtime is None:
            return result
        for source in result["sources"]:
            document = source["document"]
            if document not in runtime.documents:
                continue
            base = f"/api/filings/{quote(document, safe='')}.pdf"
            page = source["page"]
            source["local_url"] = base + (f"#page={page}" if isinstance(page, int) and page >= 1 else "")
            if source.get("unit_source_page") is not None:
                source["unit_source_url"] = base + f"#page={source['unit_source_page']}"
            if isinstance(page, int) and page >= 1 and source.get("row_label") and source.get("value"):
                text = runtime.pages.get(document, page - 1) or ""
                label = " ".join(source["row_label"].casefold().split())
                row_index = source.get("table_row")
                rows = text.splitlines()
                if type(row_index) is int and 0 <= row_index < len(rows):
                    row = " ".join(rows[row_index].split())
                    if row.casefold().startswith(label):
                        source["excerpt"] = row[:1000]
        return result

    def _request_input(self) -> tuple[str, str, str, str, str | None] | None:
        if self.headers.get_content_type() != "application/json":
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send the question as JSON.")
            return None
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_REQUEST_BYTES:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or data.keys() - {
                "question",
                "mode",
                "language",
                "source_mode",
                "knowledge_as_of",
                "selected_source_id",
            }:
                raise ValueError
            question = data.get("question")
            mode = data.get("mode", "auto")
            language = data.get("language", "auto")
            source_mode = data.get("source_mode", "frozen")
            knowledge_as_of = data.get("knowledge_as_of")
            selected_source_id = data.get("selected_source_id")
            if not isinstance(question, str) or not 0 < len(question.strip()) <= MAX_QUESTION_LENGTH:
                raise ValueError
            if mode not in ("auto", "research"):
                raise ValueError
            if language not in ("auto", "vi", "en"):
                raise ValueError
            if source_mode not in ("frozen", "live_sec", "vn_filings"):
                raise ValueError
            if selected_source_id is not None and not isinstance(selected_source_id, str):
                raise ValueError
            if knowledge_as_of is not None:
                if not isinstance(knowledge_as_of, str):
                    raise ValueError
                knowledge_as_of = knowledge_as_of.strip() or None
                if knowledge_as_of is not None:
                    date.fromisoformat(knowledge_as_of)
            question.encode("utf-8")
        except (ValueError, RecursionError, TimeoutError):
            self._error(
                HTTPStatus.BAD_REQUEST,
                "Enter a question of 1–1,000 characters, a valid search mode, and an optional ISO cutoff date (YYYY-MM-DD).",
            )
            return None
        return question.strip(), mode, language, source_mode, knowledge_as_of, (
            selected_source_id.strip() if isinstance(selected_source_id, str) and selected_source_id.strip() else None
        )

    def _compare_input(self) -> tuple[str, str, str, str] | None:
        if self.headers.get_content_type() != "application/json":
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send the comparison request as JSON.")
            return None
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_REQUEST_BYTES:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or data.keys() - {"question", "mode", "language", "challenger"}:
                raise ValueError
            question = data.get("question")
            mode = data.get("mode", "auto")
            language = data.get("language", "auto")
            challenger = data.get("challenger")
            if not isinstance(question, str) or not 0 < len(question.strip()) <= MAX_QUESTION_LENGTH:
                raise ValueError
            if mode not in ("auto", "research"):
                raise ValueError
            if language not in ("auto", "vi", "en"):
                raise ValueError
            if challenger not in CHALLENGER_POLICIES:
                raise ValueError
            question.encode("utf-8")
        except (ValueError, RecursionError, TimeoutError):
            self._error(
                HTTPStatus.BAD_REQUEST,
                "Enter a question of 1–1,000 characters, a valid search mode, and an allowlisted challenger policy.",
            )
            return None
        return question.strip(), mode, language, challenger

    def do_POST(self) -> None:
        if not self._is_local():
            self._error(HTTPStatus.FORBIDDEN, "Open the workspace at its loopback address.")
            return
        if self.path == "/api/research/compare":
            self._handle_compare()
            return
        if self.path in {"/api/explain-margin-change", "/api/v1/explain-margin-change"}:
            self._handle_explain_margin_change()
            return
        if self.path == "/api/v1/explain-margin-change.xlsx":
            self._handle_explain_margin_change(as_xlsx=True)
            return
        if self.path == "/api/peer-grid":
            self._handle_peer_grid(as_xlsx=False)
            return
        if self.path == "/api/peer-grid.xlsx":
            self._handle_peer_grid(as_xlsx=True)
            return
        if self.path == "/api/comparisons":
            self._handle_create_comparison()
            return
        if self.path.startswith("/api/comparisons/") and self.path.endswith("/select-issuer"):
            self._handle_select_comparison_issuer()
            return
        if self.path == "/api/evaluation/scorecard":
            self._handle_evaluation_scorecard(as_html=False)
            return
        if self.path == "/evaluation":
            self._handle_evaluation_scorecard(as_html=True)
            return
        if self.path == "/api/watchlists":
            self._handle_save_watchlist()
            return
        if self.path == "/api/watchlists/poll":
            self._handle_poll_watchlists()
            return
        if self.path == "/api/evidence/read":
            self._handle_read_evidence()
            return
        if self.path == "/api/scenarios":
            self._handle_scenarios(as_xlsx=False)
            return
        if self.path == "/api/scenarios.xlsx":
            self._handle_scenarios(as_xlsx=True)
            return
        if self.path == "/api/forecast":
            self._handle_forecast()
            return
        if self.path == "/api/filing-diff":
            self._handle_filing_diff()
            return
        if self.path == "/api/alerts/rules/evaluate":
            self._handle_alert_rules_evaluate()
            return
        if self.path == "/api/export/one-pager":
            self._handle_export_one_pager()
            return
        if self.path == "/api/shock-radar/analyze":
            self._handle_shock_radar()
            return
        if self.path == "/api/metadata/search":
            self._handle_metadata_search()
            return
        if self.path == "/api/vn/upload":
            self._handle_vn_upload()
            return
        if self.path == "/api/vn/fetch":
            self._handle_vn_fetch()
            return
        if self.path == "/api/vn/compare-versions":
            self._handle_vn_compare_versions()
            return
        if self.path == "/api/vn/export-xlsx":
            self._handle_vn_export_xlsx()
            return
        if self.path == "/api/cross-market/compare":
            self._handle_cross_market_compare(as_xlsx=False)
            return
        if self.path == "/api/cross-market/compare.xlsx":
            self._handle_cross_market_compare(as_xlsx=True)
            return
        if self.path == "/api/variance/explain":
            self._handle_variance_explain()
            return
        if self.path != "/api/research":
            self._error(HTTPStatus.NOT_FOUND, "Page not found.")
            return
        inputs = self._request_input()
        if inputs is None:
            return
        if not self.server.research_lock.acquire(blocking=False):
            self._error(HTTPStatus.CONFLICT, "Another question is running. Try again when it finishes.")
            return
        try:
            self._headers(HTTPStatus.OK, "application/x-ndjson; charset=utf-8")
            question, mode, language, source_mode, knowledge_as_of, selected_source_id = inputs
            try:
                if source_mode == "vn_filings":
                    vn_prov = self.server.vn_provider
                    if vn_prov is None:
                        self._event({
                            "type": "error",
                            "message": "Vietnam filings mode is not enabled in this session.",
                        })
                        return
                    vn_payload = vn_prov.answer_question(
                        question,
                        knowledge_as_of=knowledge_as_of,
                        language=language,
                        selected_source_id=selected_source_id,
                    )
                    vn_payload.setdefault("source_mode", "vn_filings")
                    vn_payload.setdefault("route", "vn_vas_provider")
                    result = {"type": "result", "result": vn_payload}
                elif source_mode == "live_sec":
                    live_svc = self.server.live_sec_service
                    if live_svc is None:
                        self._event({
                            "type": "error",
                            "message": "Live SEC mode is not enabled in this session. Start with .\\demo.ps1 -LiveSEC.",
                        })
                        return
                    live_payload = live_svc.answer_live_question(
                        question,
                        knowledge_as_of=knowledge_as_of,
                        language=language,
                        on_progress=self._progress,
                    )
                    result = {"type": "result", "result": live_payload}
                else:
                    provider = getattr(self.server.graph, "provider_writer", None)
                    prior_calls = provider.usage.attempted_calls if provider else 0
                    translation_before = getattr(self.server.translator, "usage", None)
                    execution = answer_question(
                        self.server.filing_runtime or self.server.graph,
                        question,
                        language=language,
                        mode=mode,
                        translator=self.server.translator,
                        pinned_document=selected_source_id,
                        published_by=date.fromisoformat(knowledge_as_of) if knowledge_as_of else None,
                        on_progress=self._progress,
                        on_stage_trace=self._log_stage if self.server.stage_traces else None,
                    )
                    if provider and provider.usage.attempted_calls != prior_calls:
                        usage = provider.usage
                        LOGGER.info("Provider %s attempts=%d responses=%d observed_input=%d observed_output=%d "
                                    "reported_cost_usd=%s reserved_cost_usd=%s missing_usage=%d budget_breached=%s",
                                    getattr(provider.generator, "model_id", "injected"), usage.attempted_calls, usage.responses,
                                    usage.observed_input_tokens, usage.observed_output_tokens, usage.reported_cost_usd,
                                    usage.cost_upper_bound_usd, usage.missing_usage_responses, usage.budget_breached)
                    translation_after = getattr(self.server.translator, "usage", None)
                    if translation_after and translation_before and (
                        translation_after.attempted_calls != translation_before.attempted_calls
                    ):
                        LOGGER.info("Translation %s attempts=%d responses=%d input=%d output=%d estimated_cost_usd=%s",
                                    getattr(self.server.translator, "model_id", "local"),
                                    translation_after.attempted_calls - translation_before.attempted_calls,
                                    translation_after.responses - translation_before.responses,
                                    translation_after.prompt_tokens - translation_before.prompt_tokens,
                                    translation_after.completion_tokens - translation_before.completion_tokens,
                                    translation_after.estimated_cost_usd - translation_before.estimated_cost_usd)
                    pub = self._source_links(public_result(execution))
                    pub.setdefault("source_mode", "frozen")
                    pub.setdefault("freshness_outcome", "frozen_bundle")
                    pub.setdefault("knowledge_as_of", knowledge_as_of or getattr(self.server.filing_runtime, "cutoff", None))
                    result = {"type": "result", "result": pub}
            except _ClientDisconnectedError:
                return
            except Exception as error:
                LOGGER.error("Local research failed (%s)", type(error).__name__)
                try:
                    self._event({"type": "error", "message": "Research could not finish. Retry the question."})
                except (ConnectionError, TimeoutError):
                    return
            else:
                try:
                    self._event(result)
                except (ConnectionError, TimeoutError):
                    return
        finally:
            self.server.research_lock.release()

    def _handle_compare(self) -> None:
        inputs = self._compare_input()
        if inputs is None:
            return
        if not self.server.research_lock.acquire(blocking=False):
            self._error(HTTPStatus.CONFLICT, "Another question is running. Try again when it finishes.")
            return
        try:
            question, mode, language, challenger = inputs
            try:
                comparison = compare_policies(
                    question=question,
                    mode=mode,
                    language=language,
                    challenger=challenger,
                    base_graph=self.server.graph,
                    filing_runtime=self.server.filing_runtime,
                    sparse_index=self.server.lab_sparse_index,
                    reranker=self.server.lab_reranker,
                    translator=self.server.translator,
                    source_links_fn=self._source_links,
                )
            except ValueError as error:
                self._error(HTTPStatus.BAD_REQUEST, str(error))
                return
            except Exception as error:
                LOGGER.error("Policy comparison failed (%s)", type(error).__name__)
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Comparison could not finish. Retry the question.")
                return
            body = json.dumps(comparison, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self._headers(HTTPStatus.OK, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)
        finally:
            self.server.research_lock.release()

    def _progress(self, stage: ResearchProgress) -> None:
        try:
            self._event({"type": "progress", "stage": stage.value})
        except (ConnectionError, TimeoutError) as error:
            raise _ClientDisconnectedError from error

    @staticmethod
    def _log_stage(trace: StageTrace) -> None:
        LOGGER.info("stage_trace %s", trace.model_dump_json())

    def _read_json_body(self) -> dict[str, Any] | None:
        if self.headers.get_content_type() != "application/json":
            self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Send the request as JSON.")
            return None
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= MAX_REQUEST_BYTES:
                raise ValueError
            raw = self.rfile.read(size) if size > 0 else b"{}"
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            return data
        except (ValueError, RecursionError, TimeoutError):
            self._error(HTTPStatus.BAD_REQUEST, "Invalid JSON request body.")
            return None

    def _send_json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        content = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(content))
        self.wfile.write(content)

    def _handle_explain_margin_change(self, *, as_xlsx: bool = False) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session. Start with .\\demo.ps1 -LiveSEC.")
            return
        data = self._read_json_body()
        if data is None:
            return
        try:
            payload = live_svc.explain_margin_change(
                question=data.get("question"),
                issuer=data.get("issuer"),
                accession=data.get("accession"),
                metric_id=data.get("metric_id"),
                segment_scope=data.get("segment_scope"),
                period_scope=data.get("period_scope"),
                period_label=data.get("period_label"),
                reporting_basis=data.get("reporting_basis"),
                knowledge_as_of=data.get("knowledge_as_of"),
                language=str(data.get("language", "auto")),
                policy=str(data.get("policy", "lexical")),
            )
            if as_xlsx:
                from src.runtime.peer_grid_export import export_peer_grid_xlsx

                if payload["status"] != "VERIFIED":
                    raise ValueError("An evidence-verified explanation is required for export.")
                expected = data.get("evidence_fingerprint")
                if expected and expected != payload["evidence_fingerprint"]:
                    self._error(HTTPStatus.CONFLICT, "Evidence changed. Refresh the explanation before exporting.")
                    return
                workbook = export_peer_grid_xlsx({
                    "knowledge_as_of": payload["knowledge_as_of"],
                    "evidence_fingerprint": payload["evidence_fingerprint"],
                    "cells": [], "sources": [],
                }, margin_bridge=payload)
                self._headers(
                    HTTPStatus.OK, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    len(workbook), disposition='attachment; filename="margin-bridge.xlsx"',
                )
                self.wfile.write(workbook)
            else:
                self._send_json(payload)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            LOGGER.error("Margin bridge explanation failed (%s)", type(exc).__name__)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Margin bridge explanation failed.")

    def _handle_peer_grid(self, *, as_xlsx: bool) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuers = data.get("issuers")
        if not isinstance(issuers, list) or not issuers or not all(isinstance(x, str) and x.strip() for x in issuers):
            self._error(HTTPStatus.BAD_REQUEST, "Provide a non-empty list of issuer tickers or CIKs.")
            return
        kpis = data.get("kpis")
        if kpis is not None and (not isinstance(kpis, list) or not all(isinstance(x, str) for x in kpis)):
            self._error(HTTPStatus.BAD_REQUEST, "kpis must be a list of KPI names.")
            return
        try:
            from src.runtime.market_provider import UnsupportedMarketError
            from src.runtime.scenarios import build_peer_trend_series

            grid = live_svc.build_peer_grid(
                issuers,
                kpis=kpis,
                display_quarters=int(data.get("display_quarters", 8)),
                history_quarters=int(data.get("history_quarters", 12)),
                knowledge_as_of=data.get("knowledge_as_of"),
                revision_policy=str(data.get("revision_policy", "latest_known_by_cutoff")),
                requested_currency=data.get("requested_currency"),
                market=data.get("market"),
            )
            if as_xlsx:
                xlsx_bytes = live_svc.export_peer_grid_xlsx(grid)
                self._headers(
                    HTTPStatus.OK,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    len(xlsx_bytes),
                    disposition='attachment; filename="fisco-peer-grid.xlsx"',
                )
                self.wfile.write(xlsx_bytes)
                return
            trend_metrics = tuple(k for k in (grid.get("kpis") or ()) if k in {"yoy_revenue_growth", "operating_margin", "gross_margin"})
            if not trend_metrics:
                trend_metrics = ("yoy_revenue_growth", "operating_margin")
            grid["trends"] = build_peer_trend_series(grid, metrics=trend_metrics)
            self._send_json(grid)
        except UnsupportedMarketError as exc:
            self._send_json(exc.to_error_payload(), status=HTTPStatus.BAD_REQUEST)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            LOGGER.error("Peer grid generation failed (%s)", type(exc).__name__)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Peer grid generation failed.")

    def _handle_list_watchlists(self) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        self._send_json({"watchlists": live_svc.watchlist_monitor().list_watchlists()})

    def _handle_save_watchlist(self) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        name = data.get("name")
        issuers = data.get("issuers")
        if not isinstance(name, str) or not name.strip() or not isinstance(issuers, list) or not issuers:
            self._error(HTTPStatus.BAD_REQUEST, "Provide watchlist name and a non-empty list of issuers.")
            return
        try:
            wl = live_svc.watchlist_monitor().save_watchlist(name, [str(x) for x in issuers])
            self._send_json(wl)
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_poll_watchlists(self) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        try:
            res = live_svc.watchlist_monitor().poll_watchlists(
                knowledge_as_of=data.get("knowledge_as_of"),
                force=bool(data.get("force", False)),
            )
            self._send_json(res)
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_watchlist_brief(self) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        wid = unquote(self.path.removeprefix("/api/watchlists/").removesuffix("/brief")).strip("/")
        try:
            brief = live_svc.watchlist_monitor().build_evidence_brief(wid)
            self._send_json(brief)
        except KeyError:
            self._error(HTTPStatus.NOT_FOUND, f"Watchlist not found: {wid}")

    def _handle_issuer_suggest(self) -> None:
        from urllib.parse import parse_qs, urlsplit
        from src.runtime.end_user_tools import search_issuers_autocomplete

        qs = parse_qs(urlsplit(self.path).query)
        query = (qs.get("q") or [""])[0]
        try:
            limit = int((qs.get("limit") or ["8"])[0])
        except ValueError:
            limit = 8
        ticker_map = None
        live_svc = self.server.live_sec_service
        if live_svc is not None:
            try:
                ticker_map, _ = live_svc._load_ticker_map(force_revalidate=False)
            except Exception:
                ticker_map = None
        matches = search_issuers_autocomplete(query, ticker_map_payload=ticker_map, limit=limit)
        self._send_json({"suggestions": matches})

    def _handle_read_evidence(self) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuer = str(data.get("issuer") or "").strip()
        accession = str(data.get("accession") or "").strip()
        if not issuer or not accession:
            self._error(HTTPStatus.BAD_REQUEST, "Provide issuer and accession.")
            return
        try:
            res = live_svc.read_evidence(
                issuer,
                accession,
                document=data.get("document"),
                query=data.get("query"),
                max_blocks=int(data.get("max_blocks", 8)),
                knowledge_as_of=data.get("knowledge_as_of"),
            )
            self._send_json(res)
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_scenarios(self, *, as_xlsx: bool = False) -> None:
        from decimal import Decimal
        from src.runtime.end_user_tools import build_scenario_sensitivity_matrix
        from src.runtime.peer_grid_export import export_peer_grid_xlsx
        from src.runtime.scenarios import evaluate_operating_margin_scenario

        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuer = str(data.get("issuer") or "").strip()
        if not issuer:
            self._error(HTTPStatus.BAD_REQUEST, "Provide an issuer ticker or CIK.")
            return
        try:
            rev_g = Decimal(str(data.get("revenue_growth_assumption", "0.08")))
            cost_g = Decimal(str(data.get("operating_cost_growth_assumption", "0.05")))
            grid = live_svc.build_peer_grid(
                [issuer],
                kpis=("revenue", "operating_income", "operating_margin"),
                display_quarters=8,
                knowledge_as_of=data.get("knowledge_as_of"),
            )
            verified = [c for c in (grid.get("cells") or []) if c.get("status") == "verified" and c.get("value") is not None]
            rev_cells = [c for c in verified if c.get("metric_id") == "revenue"]
            oi_by_fp = {str(c.get("fiscal_period") or ""): c for c in verified if c.get("metric_id") == "operating_income"}
            paired = [c for c in rev_cells if str(c.get("fiscal_period") or "") in oi_by_fp]
            base_period = data.get("base_period")
            if base_period:
                paired = [c for c in paired if str(c.get("fiscal_period") or "") == str(base_period)]
            if not paired:
                self._error(HTTPStatus.NOT_FOUND, "No verified revenue and operating income base period found for this issuer.")
                return
            paired.sort(key=lambda c: str(c.get("period_end") or ""))
            rev_cell = paired[-1]
            oi_cell = oi_by_fp[str(rev_cell["fiscal_period"])]
            src_ids = set(rev_cell.get("source_ids") or []) | set(oi_cell.get("source_ids") or [])
            base_sources = [s for s in (grid.get("sources") or []) if s.get("id") in src_ids]
            scenario = evaluate_operating_margin_scenario(
                issuer=str(rev_cell.get("ticker") or issuer),
                base_period=str(rev_cell["fiscal_period"]),
                base_revenue=str(rev_cell["value"]),
                base_operating_income=str(oi_cell["value"]),
                revenue_growth_assumption=rev_g,
                operating_cost_growth_assumption=cost_g,
                currency=str(rev_cell.get("unit") or "USD"),
                market=str(grid.get("market") or "US_SEC"),
                base_filing_id=(rev_cell.get("operand_accessions") or [None])[0],
                base_sources=base_sources,
                scenario_name=str(data.get("scenario_name") or "Analyst scenario"),
            )
            if as_xlsx:
                xlsx_bytes = export_peer_grid_xlsx(grid, scenario=scenario)
                self._headers(
                    HTTPStatus.OK,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    len(xlsx_bytes),
                    disposition='attachment; filename="fisco-scenario.xlsx"',
                )
                self.wfile.write(xlsx_bytes)
                return
            sensitivity = build_scenario_sensitivity_matrix(
                issuer=str(rev_cell.get("ticker") or issuer),
                base_period=str(rev_cell["fiscal_period"]),
                base_revenue=str(rev_cell["value"]),
                base_operating_income=str(oi_cell["value"]),
                center_revenue_growth=rev_g,
                center_cost_growth=cost_g,
                currency=str(rev_cell.get("unit") or "USD"),
                market=str(grid.get("market") or "US_SEC"),
                base_filing_id=(rev_cell.get("operand_accessions") or [None])[0],
            )
            self._send_json({"scenario": scenario, "sensitivity": sensitivity})
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_forecast(self) -> None:
        from decimal import Decimal
        from src.runtime.forecasting import QuarterRevenuePoint, forecast_next_quarter_revenue_growth
        from src.runtime.live_sec import parse_cutoff_date

        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuer = str(data.get("issuer") or "").strip()
        if not issuer:
            self._error(HTTPStatus.BAD_REQUEST, "Provide an issuer ticker or CIK.")
            return
        try:
            cutoff = parse_cutoff_date(data.get("knowledge_as_of"))
            grid = live_svc.build_peer_grid(
                [issuer],
                kpis=("revenue",),
                display_quarters=24,
                history_quarters=28,
                knowledge_as_of=cutoff,
            )
            src_by_id = {str(s["id"]): s for s in (grid.get("sources") or []) if s.get("id")}
            pts: list[QuarterRevenuePoint] = []
            for c in grid.get("cells") or []:
                if c.get("status") != "verified" or c.get("metric_id") != "revenue" or c.get("value") is None:
                    continue
                sids = list(c.get("source_ids") or [])
                src = src_by_id.get(sids[0]) if sids else None
                pub_date = str((src or {}).get("filed") or c.get("period_end") or cutoff.isoformat())
                filing_id = str((src or {}).get("accession") or ((c.get("operand_accessions") or [""])[0]))
                pts.append(
                    QuarterRevenuePoint(
                        fiscal_period=str(c.get("fiscal_period") or ""),
                        period_end=str(c.get("period_end") or ""),
                        publication_date=pub_date,
                        revenue=Decimal(str(c["value"])),
                        filing_id=filing_id,
                        currency=str(c.get("unit") or "USD"),
                    )
                )
            pts.sort(key=lambda p: (p.period_end, p.fiscal_period))
            min_q = int(data.get("min_quarters", 8))
            guidance = data.get("published_guidance_yoy")
            scenario_yoy = data.get("analyst_scenario_yoy")
            fc = forecast_next_quarter_revenue_growth(
                issuer=issuer.upper(),
                history=pts,
                publication_cutoff=cutoff.isoformat(),
                published_guidance_yoy=Decimal(str(guidance)) if guidance not in (None, "") else None,
                analyst_scenario_yoy=Decimal(str(scenario_yoy)) if scenario_yoy not in (None, "") else None,
                min_quarters=max(8, min_q),
            )
            # Attach historical YoY series using exact fiscal-quarter YoY matching (preserving missing-quarter gaps)
            from src.runtime.forecasting import _compute_yoy_series

            hist_yoy = []
            for pt, yoy in _compute_yoy_series(pts):
                if yoy is not None:
                    hist_yoy.append({
                        "fiscal_period": pt.fiscal_period,
                        "period_end": pt.period_end,
                        "yoy_growth": round(yoy, 6),
                        "filing_id": pt.filing_id,
                    })
            fc["historical_yoy"] = hist_yoy
            self._send_json(fc)
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_filing_diff(self) -> None:
        from decimal import Decimal
        from src.ingestion.sec_corpus import MAX_ARCHIVE_BYTES
        from src.runtime.end_user_tools import compute_filing_diff

        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuer = str(data.get("issuer") or "").strip()
        if not issuer:
            self._error(HTTPStatus.BAD_REQUEST, "Provide an issuer ticker or CIK.")
            return
        try:
            found = live_svc.find_filings(
                issuer,
                forms=("10-Q", "10-Q/A", "10-K", "10-K/A"),
                knowledge_as_of=data.get("knowledge_as_of"),
                limit=12,
            )
            filings = found.get("filings") or []
            if len(filings) < 2:
                self._error(HTTPStatus.NOT_FOUND, "At least two periodic SEC filings are required to run a diff.")
                return
            left_acc = data.get("left_accession")
            right_acc = data.get("right_accession")
            if left_acc and right_acc:
                right_f = next((f for f in filings if f.get("accession") == right_acc), None)
                left_f = next((f for f in filings if f.get("accession") == left_acc), None)
            else:
                # Default: compare newest periodic filing (right) against prior same-form filing (left)
                right_f = filings[0]
                base_form = str(right_f.get("form") or "").removesuffix("/A")
                left_f = next(
                    (f for f in filings[1:] if str(f.get("form") or "").removesuffix("/A") == base_form),
                    filings[1],
                )
            if left_f is None or right_f is None:
                self._error(HTTPStatus.NOT_FOUND, "Requested filing accessions not found on or before cutoff.")
                return
            l_path, l_rec = live_svc.cache.source(str(left_f["official_url"]), max_bytes=MAX_ARCHIVE_BYTES)
            r_path, r_rec = live_svc.cache.source(str(right_f["official_url"]), max_bytes=MAX_ARCHIVE_BYTES)
            left_f_with_sha = {**left_f, "content_sha256": l_rec.get("sha256")}
            right_f_with_sha = {**right_f, "content_sha256": r_rec.get("sha256")}

            # Pull verified KPIs for both filing report dates if available
            left_metrics: dict[str, tuple[Decimal, str]] = {}
            right_metrics: dict[str, tuple[Decimal, str]] = {}
            try:
                grid = live_svc.build_peer_grid(
                    [found["issuer"]["cik"]],
                    kpis=("revenue", "operating_income", "gross_margin", "operating_margin", "total_assets", "operating_cash_flow"),
                    display_quarters=8,
                    knowledge_as_of=data.get("knowledge_as_of"),
                )
                l_end = str(left_f.get("report_date") or "")
                r_end = str(right_f.get("report_date") or "")
                for c in grid.get("cells") or []:
                    if c.get("status") != "verified" or c.get("value") is None:
                        continue
                    c_end = str(c.get("period_end") or "")
                    if c_end == l_end:
                        left_metrics[str(c["metric_id"])] = (Decimal(str(c["value"])), str(c.get("unit") or "USD"))
                    if c_end == r_end:
                        right_metrics[str(c["metric_id"])] = (Decimal(str(c["value"])), str(c.get("unit") or "USD"))
            except Exception:
                pass

            diff = compute_filing_diff(
                issuer=str(found["issuer"]["ticker"]),
                left_filing=left_f_with_sha,
                right_filing=right_f_with_sha,
                left_html=l_path.read_bytes(),
                right_html=r_path.read_bytes(),
                left_metrics=left_metrics,
                right_metrics=right_metrics,
            )
            self._send_json(diff)
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_alert_rules_evaluate(self) -> None:
        from src.runtime.end_user_tools import evaluate_kpi_threshold_rules

        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuers = data.get("issuers")
        rules = data.get("rules")
        if not isinstance(issuers, list) or not issuers or not isinstance(rules, list) or not rules:
            self._error(HTTPStatus.BAD_REQUEST, "Provide non-empty issuers and rules lists.")
            return
        try:
            kpis = tuple(dict.fromkeys([str(r.get("metric_id")) for r in rules if r.get("metric_id")]))
            grid = live_svc.build_peer_grid(
                [str(x) for x in issuers],
                kpis=kpis or None,
                display_quarters=8,
                knowledge_as_of=data.get("knowledge_as_of"),
            )
            alerts = evaluate_kpi_threshold_rules(grid, rules)
            self._send_json({
                "status": "OK",
                "knowledge_as_of": grid.get("knowledge_as_of"),
                "evaluated_rules": len(rules),
                "triggered_count": len(alerts),
                "alerts": alerts,
            })
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_evaluation_scorecard(self, *, as_html: bool = False) -> None:
        from scripts.build_eval_scorecard import (
            DEFAULT_AUDIT,
            DEFAULT_FORECAST,
            DEFAULT_IR_SCORE,
            DEFAULT_M5,
            DEFAULT_M14_FALLBACK,
            DEFAULT_M14_POST,
            DEFAULT_PROD_BENCH,
        )
        from src.evaluation.scorecard import build_fisco_scorecard, render_scorecard_dashboard_html

        m14_path = DEFAULT_M14_POST if DEFAULT_M14_POST.is_file() else DEFAULT_M14_FALLBACK
        scorecard = build_fisco_scorecard(
            m5_analysis_path=DEFAULT_M5,
            m14_task_score_path=m14_path,
            m14_audit_path=DEFAULT_AUDIT,
            forecast_backtest_path=DEFAULT_FORECAST,
            ir_score_path=DEFAULT_IR_SCORE,
            production_benchmark_path=DEFAULT_PROD_BENCH,
        )
        if as_html:
            body = render_scorecard_dashboard_html(scorecard).encode("utf-8")
            self._headers(HTTPStatus.OK, "text/html; charset=utf-8", len(body))
            self.wfile.write(body)
            return
        self._send_json(scorecard)

    def _handle_export_one_pager(self) -> None:
        from src.runtime.end_user_tools import render_executive_one_pager_html

        data = self._read_json_body()
        if data is None:
            return
        html_doc = render_executive_one_pager_html(
            title=str(data.get("title") or "FiSco Financial Research Brief"),
            language=str(data.get("language") or "en"),
            summary_items=data.get("summary_items") or (),
            peer_grid=data.get("peer_grid"),
            margin_bridge=data.get("margin_bridge"),
            scenario=data.get("scenario"),
            sources=data.get("sources") or (),
        )
        body = html_doc.encode("utf-8")
        self._headers(HTTPStatus.OK, "text/html; charset=utf-8", len(body))
        self.wfile.write(body)

    def _handle_create_comparison(self) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuers = data.get("issuers")
        if not isinstance(issuers, list) or not issuers:
            self._error(HTTPStatus.BAD_REQUEST, "Provide a non-empty list of companies (up to 10).")
            return
        try:
            from src.runtime.sec_fact_engine import PEER_GRID_KPIS

            kpis = tuple(data["kpis"]) if isinstance(data.get("kpis"), list) and data["kpis"] else PEER_GRID_KPIS
            rev = self.server.comparison_store.create_comparison(
                live_svc,
                issuers=[str(x) for x in issuers],
                kpis=kpis,
                knowledge_as_of=data.get("knowledge_as_of"),
                display_quarters=int(data.get("display_quarters", 8)),
                revision_policy=str(data.get("revision_policy") or "latest_known_by_cutoff"),
                requested_currency=data.get("requested_currency", "USD"),
                requested_period=data.get("requested_period"),
                language=str(data.get("language") or "en"),
            )
            self._send_json(rev, status=HTTPStatus.CREATED)
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            LOGGER.error("On-demand comparison failed (%s)", type(exc).__name__)
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "On-demand comparison failed.")

    def _handle_get_comparison(self) -> None:
        path_only = urlsplit(self.path).path.removeprefix("/api/comparisons/").strip("/")
        parts = [p for p in path_only.split("/") if p]
        if not parts:
            self._error(HTTPStatus.NOT_FOUND, "Comparison not found.")
            return
        cid = unquote(parts[0])
        rev_num: int | None = None
        if len(parts) == 3 and parts[1] == "revisions":
            try:
                rev_num = int(parts[2])
            except ValueError:
                self._error(HTTPStatus.BAD_REQUEST, "Invalid revision number.")
                return
        elif len(parts) != 1:
            self._error(HTTPStatus.NOT_FOUND, "Comparison path not found.")
            return
        rec = self.server.comparison_store.get_comparison(cid, revision_number=rev_num)
        if rec is None:
            self._error(HTTPStatus.NOT_FOUND, f"Comparison not found: {cid}")
            return
        self._send_json(rec)

    def _handle_select_comparison_issuer(self) -> None:
        live_svc = self.server.live_sec_service
        if live_svc is None:
            self._error(HTTPStatus.BAD_REQUEST, "Live SEC mode is not enabled in this session.")
            return
        cid = unquote(self.path.removeprefix("/api/comparisons/").removesuffix("/select-issuer")).strip("/")
        data = self._read_json_body()
        if data is None:
            return
        query = str(data.get("query") or "").strip()
        selected_cik = str(data.get("selected_cik") or "").strip()
        if not query or not selected_cik:
            self._error(HTTPStatus.BAD_REQUEST, "Provide both query and selected_cik.")
            return
        try:
            rev = self.server.comparison_store.select_issuer(
                live_svc,
                cid,
                query=query,
                selected_cik=selected_cik,
            )
            self._send_json(rev, status=HTTPStatus.CREATED)
        except KeyError:
            self._error(HTTPStatus.NOT_FOUND, f"Comparison not found: {cid}")
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))

    def _handle_shock_radar(self) -> None:
        from src.runtime.shock_radar import evaluate_external_shock_events

        data = self._read_json_body()
        if data is None:
            return
        items = data.get("items")
        if not isinstance(items, list):
            self._error(HTTPStatus.BAD_REQUEST, "Provide a list of external news items under 'items'.")
            return
        min_sources = int(data.get("min_corroborating_sources", 2))
        result = evaluate_external_shock_events(items, min_corroborating_sources=max(1, min_sources))
        self._send_json(result)

    def _handle_vn_sources(self) -> None:
        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._send_json({"enabled": False, "sources": []})
            return
        items = []
        for ver in vn_prov.cache.versions:
            ev = vn_prov.cache.get_event(ver.event_id)
            local_path = vn_prov.cache.cached_pdf_path(ver)
            items.append({
                "source_id": ver.source_id,
                "version_id": ver.version_id,
                "issuer": ver.issuer,
                "venue": ev.venue_at_period_end if ev else None,
                "document_kind": ev.document_kind if ev else "",
                "scope": ev.scope if ev else "",
                "period_end": ev.period_end if ev else "",
                "published_on_vn": ev.published_on_vn if ev else None,
                "assurance_status": ver.assurance_status,
                "accounting_regime": ver.accounting_regime,
                "source_type": ev.source_type if ev else "official_ir",
                "content_sha256": ver.content_sha256,
                "pdf_pages": ver.pdf_pages,
                "cached_locally": local_path is not None,
                "local_pdf_url": f"/api/vn/pdf/{ver.source_id}.pdf" if local_path is not None else None,
                "official_url": ver.pdf_url,
            })
        self._send_json({"enabled": True, "sources": items})

    def _handle_vn_top50(self) -> None:
        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._send_json({"enabled": False, "companies": []})
            return
        self._send_json({"enabled": True, "companies": vn_prov.list_top50_catalog()})

    def _handle_vn_hose_filings(self) -> None:
        from urllib.parse import parse_qs

        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._send_json({"enabled": False, "filings": []})
            return
        qs = parse_qs(urlsplit(self.path).query)
        ticker = (qs.get("ticker") or [""])[0].strip().upper()
        if not ticker:
            self._error(HTTPStatus.BAD_REQUEST, "Provide ?ticker=FPT query parameter.")
            return
        try:
            filings = vn_prov.list_hose_filings(ticker, allow_network=True)
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, f"Could not list HOSE filings for {ticker}: {exc}")
            return
        self._send_json({"enabled": True, "ticker": ticker, "filings": filings})

    def _handle_vn_fetch(self) -> None:
        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._error(HTTPStatus.BAD_REQUEST, "Vietnam filings mode is not enabled.")
            return
        data = self._read_json_body()
        if data is None:
            return
        target = str(data.get("source_id") or data.get("ticker") or "").strip()
        if not target:
            self._error(HTTPStatus.BAD_REQUEST, "Provide 'ticker' or 'source_id' from the Top-50 Vietnam catalog.")
            return
        fy_raw = data.get("fiscal_year")
        fy = int(fy_raw) if fy_raw not in (None, "") else None
        try:
            ev, ver, _ = vn_prov.fetch_top50_filing(target, fiscal_year=fy)
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, f"Could not fetch official HOSE filing: {exc}")
            return
        self._send_json(
            {
                "event": ev.to_dict(),
                "version": ver.to_dict(),
                "local_pdf_url": f"/api/vn/pdf/{ver.source_id}.pdf",
            },
            status=HTTPStatus.OK,
        )

    def _handle_vn_pdf(self) -> None:
        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._error(HTTPStatus.NOT_FOUND, "Vietnam filings mode is not enabled.")
            return
        parsed = urlsplit(self.path)
        source_id = unquote(parsed.path.removeprefix("/api/vn/pdf/").removesuffix(".pdf"))
        ver = vn_prov.cache.get_version_by_source_id(source_id) or vn_prov.cache.get_version(source_id)
        if ver is not None:
            local_path, expected_sha = vn_prov.cache.cached_pdf_path(ver), ver.content_sha256
        else:
            resolve = getattr(vn_prov, "companion_pdf", None)
            companion = resolve(source_id) if callable(resolve) else None
            local_path, expected_sha = companion if companion else (None, None)
        if ver is None and local_path is None:
            self._error(HTTPStatus.NOT_FOUND, f"Vietnam PDF not found: {source_id}")
            return
        if local_path is None or not local_path.is_file():
            self._error(HTTPStatus.NOT_FOUND, f"PDF not cached locally yet for {source_id}.")
            return
        content = local_path.read_bytes()
        if expected_sha and hashlib.sha256(content).hexdigest() != expected_sha:
            self._error(HTTPStatus.CONFLICT, "Cached Vietnam PDF hash mismatch.")
            return
        self._headers(
            HTTPStatus.OK,
            "application/pdf",
            len(content),
            disposition=f'inline; filename="{source_id}.pdf"',
        )
        self.wfile.write(content)

    def _handle_vn_crop(self) -> None:
        from urllib.parse import parse_qs
        from src.ingestion.vn_pdf_parser import render_pdf_cell_crop_png

        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._error(HTTPStatus.NOT_FOUND, "Vietnam filings mode is not enabled.")
            return
        parsed = urlsplit(self.path)
        qs = parse_qs(parsed.query)
        source_id = (qs.get("source_id") or [""])[0].strip()
        page_raw = (qs.get("page") or ["1"])[0].strip()
        bbox_raw = (qs.get("bbox") or [""])[0].strip()
        if not source_id or not bbox_raw:
            self._error(HTTPStatus.BAD_REQUEST, "Provide source_id, page, and bbox query parameters.")
            return
        ver = vn_prov.cache.get_version_by_source_id(source_id) or vn_prov.cache.get_version(source_id)
        if ver is None:
            self._error(HTTPStatus.NOT_FOUND, f"Vietnam PDF not found: {source_id}")
            return
        local_path = vn_prov.cache.cached_pdf_path(ver)
        if local_path is None or not local_path.is_file():
            self._error(HTTPStatus.NOT_FOUND, f"PDF not cached locally yet for {source_id}.")
            return
        try:
            page_1based = int(page_raw)
            coords = [float(v) for v in bbox_raw.split(",")]
            if len(coords) != 4:
                raise ValueError("bbox must contain 4 numbers")
            png_bytes = render_pdf_cell_crop_png(
                local_path,
                page_1based=page_1based,
                bbox_pdf=(coords[0], coords[1], coords[2], coords[3]),
            )
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, f"Could not render cell crop: {exc}")
            return
        self._headers(HTTPStatus.OK, "image/png", len(png_bytes))
        self.wfile.write(png_bytes)

    def _handle_metadata_filings(self) -> None:
        from urllib.parse import parse_qs

        store = self.server.metadata_store
        if store is None:
            self._send_json({"backend": "local", "filings": []})
            return
        qs = parse_qs(urlsplit(self.path).query)
        filings = store.list_filings(
            market=(qs.get("market") or [None])[0] or None,
            issuer_id=(qs.get("issuer_id") or [None])[0] or None,
            fiscal_period=(qs.get("fiscal_period") or [None])[0] or None,
            reporting_scope=(qs.get("reporting_scope") or [None])[0] or None,
            published_by=(qs.get("published_by") or [None])[0] or None,
        )
        self._send_json({
            "backend": store.backend_name,
            "count": len(filings),
            "filings": [f.model_dump(mode="json") for f in filings],
        })

    def _handle_metadata_citation(self) -> None:
        from urllib.parse import parse_qs

        store = self.server.metadata_store
        if store is None:
            self._error(HTTPStatus.NOT_FOUND, "Metadata store is not configured.")
            return
        qs = parse_qs(urlsplit(self.path).query)
        chunk_id = ((qs.get("chunk_id") or [""])[0]).strip()
        if not chunk_id:
            self._error(HTTPStatus.BAD_REQUEST, "Provide ?chunk_id=... query parameter.")
            return
        prov = store.get_citation_provenance(chunk_id)
        if prov is None:
            self._error(HTTPStatus.NOT_FOUND, f"Citation provenance not found: {chunk_id}")
            return
        self._send_json({"backend": store.backend_name, "provenance": prov.model_dump(mode="json")})

    def _handle_metadata_search(self) -> None:
        retriever = self.server.postgres_retriever
        if retriever is None:
            self._error(HTTPStatus.BAD_REQUEST, "PostgreSQL hybrid retriever is not enabled on this server.")
            return
        data = self._read_json_body()
        if data is None:
            return
        query = str(data.get("query") or "").strip()
        if not query:
            self._error(HTTPStatus.BAD_REQUEST, "Provide a non-empty 'query' string.")
            return
        top_k = min(20, max(1, int(data.get("top_k") or 5)))
        mode = str(data.get("mode") or "hybrid").strip().lower()
        if mode not in {"hybrid", "dense", "fts"}:
            self._error(HTTPStatus.BAD_REQUEST, "mode must be 'hybrid', 'dense', or 'fts'.")
            return
        hits = retriever.retrieve(
            query,
            top_k=top_k,
            document_ids=data.get("document_ids") or None,
            market=data.get("market") or None,
            published_by=data.get("published_by") or None,
            reporting_scope=data.get("reporting_scope") or None,
            mode=mode,
        )
        self._send_json({
            "backend": "postgres",
            "mode": mode,
            "pgvector_enabled": retriever.pgvector_enabled,
            "count": len(hits),
            "hits": hits,
        })

    def _handle_vn_upload(self) -> None:
        import base64

        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._error(HTTPStatus.BAD_REQUEST, "Vietnam filings mode is not enabled.")
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 40 * 1024 * 1024:
                raise ValueError("Upload payload too large or empty")
            data = json.loads(self.rfile.read(size))
            pdf_b64 = str(data.get("pdf_base64") or "").strip()
            pdf_bytes = base64.b64decode(pdf_b64, validate=True)
            issuer = str(data.get("issuer") or "UPLOAD").strip()
            period_end = str(data.get("period_end") or "2024-12-31").strip()
            filename = str(data.get("filename") or f"{issuer}.pdf").strip()
            scope = str(data.get("scope") or "consolidated").strip()
            doc_kind = str(data.get("document_kind") or "financial_statements").strip()
            published_on_vn = data.get("published_on_vn")
            ev, ver, _ = vn_prov.cache.register_user_upload(
                pdf_bytes,
                filename=filename,
                issuer=issuer,
                period_end=period_end,
                scope=scope,
                document_kind=doc_kind,
                published_on_vn=str(published_on_vn).strip() if published_on_vn else None,
            )
            if self.server.metadata_store is not None and hasattr(self.server.metadata_store, "upsert_filings"):
                from src.storage.metadata_store import FilingMetadataRecord, _derive_vn_period

                self.server.metadata_store.upsert_filings([
                    FilingMetadataRecord(
                        filing_id=ver.source_id,
                        market="VN_VAS",
                        provider=ev.source_type,
                        issuer_id=ev.entity_id,
                        issuer_name=ver.issuer,
                        ticker=ver.issuer.upper(),
                        form_type=ev.document_kind,
                        fiscal_period=_derive_vn_period(ev.to_dict()),
                        period_start=ev.period_start,
                        period_end=ev.period_end,
                        reporting_scope=ev.scope,
                        filing_version_id=ver.version_id,
                        content_sha256=ver.content_sha256,
                        published_on=ev.published_on_vn,
                        published_at_precision=ev.published_at_precision,
                        accounting_regime=ver.accounting_regime,
                        assurance_status=ver.assurance_status,
                        currency="VND",
                        pdf_pages=ver.pdf_pages,
                        local_pdf_path=ver.local_path,
                        source_url=ver.pdf_url,
                        metadata={"event_id": ev.event_id, "filename": ev.filename},
                    )
                ])
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, f"Invalid Vietnam PDF upload: {exc}")
            return
        self._send_json(
            {
                "event": ev.to_dict(),
                "version": ver.to_dict(),
                "local_pdf_url": f"/api/vn/pdf/{ver.source_id}.pdf",
            },
            status=HTTPStatus.CREATED,
        )

    def _handle_vn_compare_versions(self) -> None:
        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._error(HTTPStatus.BAD_REQUEST, "Vietnam filings mode is not enabled.")
            return
        data = self._read_json_body()
        if data is None:
            return
        try:
            diff = vn_prov.compare_versions(
                str(data["issuer"]),
                period=str(data["period"]),
                cutoff_early=str(data["cutoff_early"]),
                cutoff_late=str(data["cutoff_late"]),
                metrics=data.get("metrics"),
                scope=str(data.get("scope") or "consolidated"),
            )
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._send_json(diff)

    def _handle_vn_export_xlsx(self) -> None:
        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._error(HTTPStatus.BAD_REQUEST, "Vietnam filings mode is not enabled.")
            return
        data = self._read_json_body()
        if data is None:
            return
        issuers = data.get("issuers")
        selected_source_id = str(data.get("selected_source_id") or "").strip() or None
        if (not isinstance(issuers, list) or not issuers) and not selected_source_id:
            self._error(HTTPStatus.BAD_REQUEST, "Provide a non-empty 'issuers' list or 'selected_source_id'.")
            return
        try:
            kpis = tuple(data.get("kpis") or ("revenue", "gross_margin", "operating_income", "operating_margin", "net_income"))
            xlsx_bytes = vn_prov.export_xlsx(
                [str(x) for x in (issuers or [])],
                kpis=kpis,
                knowledge_as_of=data.get("knowledge_as_of"),
                revision_policy=str(data.get("revision_policy") or "latest_known_by_cutoff"),
                selected_source_id=selected_source_id,
            )
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._headers(
            HTTPStatus.OK,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            len(xlsx_bytes),
            disposition='attachment; filename="fisco-vn-filings.xlsx"',
        )
        self.wfile.write(xlsx_bytes)

    def _handle_cross_market_compare(self, *, as_xlsx: bool = False) -> None:
        from src.runtime.cross_market import compare_cross_market, export_cross_market_xlsx

        vn_prov = self.server.vn_provider
        if vn_prov is None:
            self._error(HTTPStatus.BAD_REQUEST, "Vietnam filings mode is not enabled.")
            return
        data = self._read_json_body()
        if data is None:
            return
        vn_issuers = data.get("vn_issuers") or []
        us_issuers = data.get("us_issuers") or []
        if not isinstance(vn_issuers, list) or not isinstance(us_issuers, list) or (not vn_issuers and not us_issuers):
            self._error(HTTPStatus.BAD_REQUEST, "Provide non-empty 'vn_issuers' and/or 'us_issuers' lists.")
            return
        metrics = tuple(str(m) for m in (data.get("metrics") or ("gross_margin", "revenue", "net_income")))
        period = str(data.get("period") or "FY2024")
        scope = str(data.get("scope") or "consolidated")
        knowledge_as_of = data.get("knowledge_as_of")
        language = str(data.get("language") or "vi")
        try:
            result = compare_cross_market(
                vn_issuers=[str(x) for x in vn_issuers],
                us_issuers=[str(x) for x in us_issuers],
                vn_provider=vn_prov,
                sec_service=self.server.live_sec_service,
                metrics=metrics,
                period=period,
                scope=scope,
                knowledge_as_of=str(knowledge_as_of) if knowledge_as_of else None,
                language=language,
            )
            if as_xlsx:
                xlsx_bytes = export_cross_market_xlsx(result)
                self._headers(
                    HTTPStatus.OK,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    len(xlsx_bytes),
                    disposition='attachment; filename="fisco-cross-market.xlsx"',
                )
                self.wfile.write(xlsx_bytes)
                return
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, f"Cross-market comparison failed: {exc}")
            return
        self._send_json(result)

    def _handle_variance_explain(self) -> None:
        from src.runtime.variance_explainer import explain_metric_change

        data = self._read_json_body()
        if data is None:
            return
        ticker = str(data.get("ticker") or "").strip().upper()
        metric_id = str(data.get("metric_id") or "").strip().lower()
        if not ticker or not metric_id:
            self._error(HTTPStatus.BAD_REQUEST, "Provide 'ticker' and 'metric_id'.")
            return
        try:
            res = explain_metric_change(
                ticker=ticker,
                metric_id=metric_id,
                prior_period=str(data.get("prior_period") or "FY2023"),
                current_period=str(data.get("current_period") or "FY2024"),
                market=str(data.get("market") or "VN_HOSE"),
                scope=str(data.get("scope") or "consolidated"),
                revision_policy=str(data.get("revision_policy") or "latest_known_by_cutoff"),
                selected_source_id=str(data["selected_source_id"]) if data.get("selected_source_id") else None,
                require_explanation=bool(data.get("require_explanation", True)),
                vn_provider=self.server.vn_provider,
                sec_service=self.server.live_sec_service,
                knowledge_as_of=str(data["knowledge_as_of"]) if data.get("knowledge_as_of") else None,
                language=str(data.get("language") or "vi"),
                use_reranker=bool(data.get("use_reranker", False)),
            )
        except Exception as exc:
            self._error(HTTPStatus.BAD_REQUEST, f"Variance explanation failed: {exc}")
            return
        self._send_json(res)

    def _event(self, record: dict[str, Any]) -> None:
        body = json.dumps(record, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.wfile.write(body + b"\n")
        self.wfile.flush()


def main() -> None:
    from configs.financebench import (
        P1_CORPUS_FINGERPRINT, P1_EMBEDDING_REVISION, P1_INDEX_ID, P1_PAGE_CACHE, P1_RUN,
    )
    from configs.sec_snapshots import COMPANY_TICKERS, SEC_CUTOFF, SEC_ISSUERS
    from src.retrieval.frozen_artifacts import load_frozen_corpus, load_frozen_vectors

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    bundle_source = parser.add_mutually_exclusive_group()
    bundle_source.add_argument(
        "--bundle", type=Path,
        help="Load an allowlisted, label-free PG/Cisco runtime bundle instead of the historical P1 workspace",
    )
    bundle_source.add_argument(
        "--active-pointer", type=Path,
        help="Resolve the verified PG/Cisco demo generation once at startup",
    )
    parser.add_argument("--p1-run", type=Path, default=P1_RUN)
    parser.add_argument("--statement-pages", type=Path, help="Pinned pypdf page cache for table normalization")
    from src.retrieval.frozen_dense import RETRIEVAL_POLICIES

    parser.add_argument("--retrieval-policy", choices=tuple(sorted(RETRIEVAL_POLICIES)), default="statement",
                        help="Choose statement-aware dense, FTS5 hybrid, or Cross-Encoder retrieval")
    parser.add_argument("--retrieval-sidecar-dir", type=Path,
                        help="Verified FTS5 sidecar directory; SEC bundles default to bundle/index")
    parser.add_argument("--research-lab", action="store_true",
                        help="Enable live two-policy comparison (loads verified FTS5 sidecar and pinned MiniLM while keeping statement as default)")
    parser.add_argument("--lab-sidecar-dir", type=Path,
                        help="Explicit verified FTS5 sidecar directory for Research Lab comparisons")
    parser.add_argument("--live-sec", action="store_true",
                        help="Enable Live SEC EDGAR discovery and point-in-time filing acquisition (requires SEC_USER_AGENT)")
    parser.add_argument("--live-sec-dir", type=Path, default=Path(".local/filingscope/live-sec"),
                        help="Local workspace directory for Live SEC cache and atomic generations")
    parser.add_argument("--sec-dir", type=Path, default=Path("data/financebench/ablation_runs/m13-sec"))
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--provider-run", action="store_true", help="Enable the budgeted Groq narrative writer")
    parser.add_argument("--max-provider-calls", type=int)
    parser.add_argument("--max-provider-input-tokens", type=int)
    parser.add_argument("--max-provider-output-tokens", type=int)
    parser.add_argument("--max-provider-cost-usd", type=Decimal)
    parser.add_argument("--max-provider-evidence-tokens", type=int)
    parser.add_argument("--max-correction-passes", type=int, choices=(0, 1), default=1)
    parser.add_argument("--no-llm-nlu", action="store_true", help="Disable Groq structured NLU fallback for Live SEC")
    parser.add_argument("--stage-traces", action="store_true", help="Log typed research-stage metadata to stderr")
    parser.add_argument(
        "--metadata-backend",
        choices=("postgres", "local"),
        default=None,
        help="Filing/chunk metadata backend (defaults to METADATA_BACKEND env var, primary 'postgres')",
    )
    parser.add_argument(
        "--retrieval-backend",
        choices=("postgres", "local"),
        default=None,
        help="Chunk retrieval backend (defaults to RETRIEVAL_BACKEND env var, primary 'postgres')",
    )
    parser.add_argument(
        "--postgres-dsn",
        default=None,
        help="PostgreSQL DSN (falls back to METADATA_POSTGRES_DSN, FILINGSCOPE_DATABASE_URL, or PG* env vars)",
    )
    parser.add_argument(
        "--no-auto-backfill",
        action="store_true",
        help="Disable automatic first-boot backfill when PostgreSQL chunk_metadata is empty",
    )
    args = parser.parse_args()
    if not 1 <= args.threads <= 16 or not 0 <= args.port <= 65535:
        parser.error("use 1–16 threads and a valid loopback port")
    budget_options = {"max_calls": args.max_provider_calls, "max_input_tokens": args.max_provider_input_tokens,
                      "max_output_tokens": args.max_provider_output_tokens, "max_cost_usd": args.max_provider_cost_usd}
    provider_limits = None
    generator = None
    if args.provider_run:
        from pydantic import ValidationError

        try:
            provider_limits = ProviderLimits(
                **budget_options, max_evidence_tokens=args.max_provider_evidence_tokens or 4096,
            )
        except ValidationError:
            parser.error("--provider-run requires positive call, input, output, and finite cost limits")
        from configs.end_to_end import GENERATOR_MAX_OUTPUT_TOKENS
        from configs.settings import settings
        from src.generation.answer_generator import GroqAnswerGenerator

        key = settings.groq_api_key.get_secret_value()
        if not key:
            parser.error("--provider-run requires GROQ_API_KEY in the local environment")
        generator = GroqAnswerGenerator(
            api_key=key, max_output_tokens=min(GENERATOR_MAX_OUTPUT_TOKENS, provider_limits.max_output_tokens),
            timeout_seconds=10.0,
        )
    elif any(value is not None for value in budget_options.values()) or args.max_provider_evidence_tokens is not None:
        parser.error("provider limits require --provider-run")
    if args.provider_run or args.stage_traces:
        LOGGER.setLevel(logging.INFO)
        LOGGER.addHandler(logging.StreamHandler())
    if generator is not None:
        LOGGER.info("Enabled provider groq model=%s", generator.model_id)
        translator = GroqTranslator(client=generator.client)
    else:
        translator = None

    try:
        bundle_path = _resolve_demo_bundle_arg(args.bundle, args.active_pointer)
    except (OSError, ValueError) as error:
        parser.error(f"demo bundle is invalid: {error}")

    import torch

    from src.agent.complexity_router import ComplexityRouter
    from src.runtime.company_facts_replay import CompanyFactsReplay
    from src.research.corpus_map import CorpusMap
    from src.retrieval.embedder import Embedder
    from src.retrieval.financial_statement_ranker import FinancialStatementRanker
    from src.retrieval.frozen_dense import FrozenDenseRetriever
    from src.retrieval.pdf_page_cache import FrozenPdfPages

    torch.set_num_threads(args.threads)
    filing_runtime = None
    if bundle_path is not None:
        from src.runtime.filing_bundle import load_filing_runtime

        print("Loading the verified filing bundle…", flush=True)
        filing_runtime = load_filing_runtime(
            bundle_path, retrieval_policy=args.retrieval_policy, generator=generator, provider_limits=provider_limits,
            retrieval_sidecar_dir=args.retrieval_sidecar_dir,
            max_correction_passes=args.max_correction_passes,
        )
        graph = filing_runtime.graph
    else:
        print("Loading the frozen FinanceBench index and SEC snapshots…", flush=True)
        chunks = load_frozen_corpus(args.p1_run)
        vectors = load_frozen_vectors(args.p1_run, chunks)
        sec = CompanyFactsReplay(args.sec_dir, SEC_ISSUERS, latest_filed=SEC_CUTOFF)
        page_path = args.statement_pages or (P1_PAGE_CACHE if P1_PAGE_CACHE.is_file() else None)
        pages = FrozenPdfPages.from_run(page_path, args.p1_run) if page_path is not None else None
        if args.retrieval_policy != "dense" and pages is None:
            parser.error("statement-aware retrieval requires --statement-pages or the pinned FinanceBench page cache")
        router = ComplexityRouter(CorpusMap.from_chunks(chunks, index_generation_id=P1_INDEX_ID))
        statement_ranker = FinancialStatementRanker(
            pages, router.extractor,
        ) if pages and args.retrieval_policy != "dense" else None
        sparse_index = None
        if args.retrieval_policy in {"hybrid_statement", "hybrid_statement_rerank"}:
            from src.retrieval.canonical_json import sha256_file
            from src.retrieval.sparse_fts5 import SparseFts5Index

            sidecar_dir = args.retrieval_sidecar_dir or args.p1_run
            sparse_index = SparseFts5Index(
                sidecar_dir, index_id=P1_INDEX_ID,
            corpus_fingerprint_value=P1_CORPUS_FINGERPRINT,
                chunks_sha256=sha256_file(args.p1_run / "corpus_chunks.jsonl"),
                pages_sha256=sha256_file(page_path),
            )
        reranker = None
        if args.retrieval_policy in {"statement_rerank", "hybrid_statement_rerank"}:
            from sentence_transformers import CrossEncoder
            from src.retrieval.frozen_dense import CROSS_ENCODER_MODEL, CROSS_ENCODER_REVISION

            reranker = CrossEncoder(CROSS_ENCODER_MODEL, revision=CROSS_ENCODER_REVISION, device="cpu")
        graph = SpecialistResearchGraph(
            router=router,
            retriever=FrozenDenseRetriever(
                chunks, vectors, Embedder(device="cpu", revision=P1_EMBEDDING_REVISION),
                pdf_pages=pages, statement_ranker=statement_ranker, retrieval_policy=args.retrieval_policy,
                sparse_index=sparse_index, reranker=reranker,
            ),
            sec_client=sec,
            generator=generator,
            provider_limits=provider_limits,
            max_correction_passes=args.max_correction_passes,
            ticker_by_company=COMPANY_TICKERS,
        )
    lab_sparse_index = None
    lab_reranker = None
    if args.research_lab:
        from sentence_transformers import CrossEncoder
        from src.retrieval.frozen_dense import CROSS_ENCODER_MODEL, CROSS_ENCODER_REVISION
        from src.retrieval.sparse_fts5 import SparseFts5Index

        if filing_runtime is not None and bundle_path is not None:
            from src.runtime.research_lab import ensure_lab_sidecar

            sidecar_dir = args.lab_sidecar_dir or ensure_lab_sidecar(bundle_path)
            lab_sparse_index = SparseFts5Index(
                sidecar_dir,
                index_id=filing_runtime.corpus.index_id,
                corpus_fingerprint_value=filing_runtime.corpus.fingerprint,
                chunks_sha256=filing_runtime.corpus.chunks_sha256,
                pages_sha256=filing_runtime.corpus.pages_sha256,
            )
        elif args.lab_sidecar_dir is not None or args.retrieval_sidecar_dir is not None:
            from src.retrieval.canonical_json import sha256_file

            sidecar_dir = args.lab_sidecar_dir or args.retrieval_sidecar_dir
            page_path = args.statement_pages or (P1_PAGE_CACHE if P1_PAGE_CACHE.is_file() else None)
            if sidecar_dir is not None and page_path is not None:
                lab_sparse_index = SparseFts5Index(
                    sidecar_dir,
                    index_id=P1_INDEX_ID,
                    corpus_fingerprint_value=P1_CORPUS_FINGERPRINT,
                    chunks_sha256=sha256_file(args.p1_run / "corpus_chunks.jsonl"),
                    pages_sha256=sha256_file(page_path),
                )
        lab_reranker = getattr(graph.retriever, "reranker", None) or CrossEncoder(
            CROSS_ENCODER_MODEL, revision=CROSS_ENCODER_REVISION, device="cpu",
        )
    from src.runtime.neuro_symbolic import build_env_intent_llm
    from src.runtime.vietnam_provider import VietnamVasProvider

    vn_intent_llm = None if args.no_llm_nlu else build_env_intent_llm(offline=False)
    vn_provider = VietnamVasProvider(intent_fallback_llm=vn_intent_llm, auto_fetch_top50=True, auto_fetch_hose=True)
    live_sec_service = None
    if args.live_sec:
        from configs.settings import settings
        from src.ingestion.sec_client import SECEdgarClient
        from src.runtime.neuro_symbolic import build_env_intent_llm

        ua = settings.sec_user_agent.strip()
        if "@" not in ua:
            parser.error("--live-sec requires SEC_USER_AGENT with a real contact email in the environment or .env")
        intent_llm = None if args.no_llm_nlu else build_env_intent_llm(offline=False)
        live_sec_service = LiveSecService(
            root=args.live_sec_dir,
            client=SECEdgarClient(ua),
            intent_fallback_llm=intent_llm,
            vn_provider=vn_provider,
        )
    metadata_store, postgres_retriever = _init_postgres_backends(
        metadata_backend=args.metadata_backend,
        retrieval_backend=args.retrieval_backend,
        dsn=args.postgres_dsn,
        graph=graph,
        bundle_path=bundle_path,
        vn_provider=vn_provider,
        auto_backfill=not args.no_auto_backfill,
    )
    if postgres_retriever is not None:
        graph.retriever = postgres_retriever
    with LocalResearchServer(
        args.port,
        graph,
        stage_traces=args.stage_traces,
        filing_runtime=filing_runtime,
        translator=translator,
        lab_sparse_index=lab_sparse_index,
        lab_reranker=lab_reranker,
        research_lab=args.research_lab,
        live_sec_service=live_sec_service,
        vn_provider=vn_provider,
        metadata_store=metadata_store,
        postgres_retriever=postgres_retriever,
    ) as server:
        print(f"FiSco is ready at {server.url}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def _init_postgres_backends(
    *,
    metadata_backend: str | None,
    retrieval_backend: str | None,
    dsn: str | None,
    graph: Any,
    bundle_path: Path | None = None,
    vn_provider: Any | None = None,
    auto_backfill: bool = True,
) -> tuple[Any | None, Any | None]:
    """Initialize primary PostgreSQL 17 metadata & hybrid retrieval backends (reversible to `local`)."""
    from configs.settings import settings
    from src.storage.metadata_store import (
        LocalMetadataStore,
        PostgresMetadataStore,
        load_sec_texts_and_embeddings,
        resolve_metadata_postgres_dsn,
    )

    eff_meta = metadata_backend or settings.metadata_backend
    eff_ret = retrieval_backend or settings.retrieval_backend
    if eff_meta != "postgres" and eff_ret != "postgres":
        return None, None
    resolved_dsn = resolve_metadata_postgres_dsn(dsn or settings.metadata_postgres_dsn or None)
    if not resolved_dsn:
        raise ValueError(
            "PostgreSQL backend is active (primary default) but no DSN was found. "
            "Set --postgres-dsn, METADATA_POSTGRES_DSN, FILINGSCOPE_DATABASE_URL, or PG* env vars "
            "(or pass --metadata-backend local --retrieval-backend local for offline file mode)."
        )

    store = PostgresMetadataStore(resolved_dsn)
    store.migrate()

    # Auto-bootstrap an empty PostgreSQL database from the active local bundle + VN cache on first boot
    if auto_backfill and store.counts().get("chunks_total", 0) == 0:
        sec_paths: list[Path] = []
        if bundle_path is not None:
            cand = bundle_path / "index" / "corpus_chunks.jsonl"
            if cand.is_file():
                sec_paths.append(cand)
        vn_dir: Path | None = None
        if vn_provider is not None and hasattr(vn_provider, "cache"):
            cand_vn = Path(getattr(vn_provider.cache, "root", ""))
            if cand_vn.is_dir() and (cand_vn / "registry.json").is_file():
                vn_dir = cand_vn
        if sec_paths or vn_dir is not None:
            local_seed = LocalMetadataStore.from_local_paths(
                sec_chunks_paths=tuple(sec_paths),
                vn_cache_dir=vn_dir,
            )
            store.upsert_filings(local_seed.list_filings())
            texts: dict[str, str] = {}
            vecs: dict[str, list[float]] = {}
            emb_rev: str | None = None
            for sp in sec_paths:
                t_part, v_part, rev_part = load_sec_texts_and_embeddings(sp)
                texts.update(t_part)
                vecs.update(v_part)
                if rev_part:
                    emb_rev = rev_part
            stats = store.upsert_chunks_with_text_and_embeddings(
                local_seed.list_chunks(),
                texts_by_chunk_id=texts,
                embeddings_by_chunk_id=vecs,
                embedding_model_revision=emb_rev,
            )
            LOGGER.info(
                "Bootstrapped empty PostgreSQL store: filings=%d chunks=%d pgvector_rows=%d",
                len(local_seed.list_filings()),
                stats["chunks_upserted"],
                stats["pgvector_indexed_rows"],
            )

    pg_retriever = None
    if eff_ret == "postgres":
        from src.retrieval.postgres_retriever import PostgresHybridRetriever

        base_ret = getattr(graph, "retriever", None)
        pg_retriever = PostgresHybridRetriever(
            store=store,
            embedder=getattr(base_ret, "embedder", None),
            reranker=getattr(base_ret, "reranker", None),
            pdf_pages=getattr(base_ret, "pdf_pages", None),
            filing_inventory=getattr(base_ret, "filing_inventory", None),
            trusted_statement_documents=getattr(base_ret, "trusted_statement_documents", frozenset()),
        )
    return store, pg_retriever


def _resolve_demo_bundle_arg(bundle: Path | None, active_pointer: Path | None) -> Path | None:
    if bundle is not None and active_pointer is not None:
        raise ValueError("choose either --bundle or --active-pointer")
    if active_pointer is not None:
        from src.runtime.demo_bundle import ActiveDemoBundle

        return ActiveDemoBundle(pointer_path=active_pointer).resolve_current_bundle()
    if bundle is not None:
        from src.runtime.demo_bundle import validate_demo_runtime_bundle

        resolved = bundle.resolve()
        validate_demo_runtime_bundle(resolved)
        return resolved
    return None


if __name__ == "__main__":
    main()
