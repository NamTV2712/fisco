"""Unified Live SEC discovery, acquisition, staging, and evidence service shared by App, CLI, and MCP."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.agent.research_progress import ResearchProgress
from src.generation.translation_common import is_vietnamese
from src.ingestion.company_facts import (
    CompanyFactsResolver,
    INSTANT_METRICS,
    METRIC_CONCEPTS,
    ResolvedCompanyFact,
    RevisionKind,
    RevisionPolicy,
    normalize_cik,
    normalize_currency,
)
from src.ingestion.sec_client import (
    EdgarClientError,
    FilingMetadata,
    IssuerMatch,
    IssuerResolution,
    ReservedIssuerError,
    SECEdgarClient,
    assert_issuer_not_reserved,
)
from src.ingestion.sec_corpus import (
    DEFAULT_METADATA_TTL_SECONDS,
    FORMS,
    MAX_ARCHIVE_BYTES,
    MAX_METADATA_BYTES,
    SecUnavailableWithCacheError,
    SourceCache,
    discover_filings,
    revision_links,
)
from src.ingestion.sec_efts import DEFAULT_EFTS_FORMS, SecEftsAdapter
from src.ingestion.sec_html_live import (
    HtmlEvidenceBlock,
    bind_fact_to_html_cell,
    extract_credit_facility_change,
    parse_sec_html_blocks,
    search_html_blocks,
)
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file
from src.runtime.live_sec_planner import (
    DERIVED_METRICS,
    LiveSecCellPlan,
    LiveSecPeriodSpec,
    LiveSecPlan,
    METRIC_LABELS,
    compute_evidence_fingerprint,
    detect_reporting_basis,
    extract_entity_candidates,
    extract_metrics_from_question,
    extract_periods_from_question,
    extract_requested_currency,
    is_comparison_question,
    is_credit_facility_question,
)
from src.runtime.sec_fact_engine import (
    BoundOperand,
    ResolvedCell,
    build_revision_info,
    compute_duration_days,
    cross_entity_comparability_flags,
    detect_period_comparability_flags,
    extract_filing_html_table_fallback,
    format_kpi_value,
    resolve_standalone_or_derived_period,
)

logger = logging.getLogger(__name__)

PERIODIC_FORMS = frozenset({"10-K", "10-K/A", "10-Q", "10-Q/A"})
ALL_LIVE_FORMS = FORMS
MAX_QUESTION_ACCESSIONS = 2
MAX_QUESTION_EXHIBITS = 2
MAX_HISTORICAL_SUBMISSION_FILES = 6

_LATEST_EN_RE = re.compile(r"\b(?:latest|most\s+recent|current|newest)\b", re.I)
_LATEST_VI_RE = re.compile(r"\b(?:mới\s+nhất|gần\s+nhất|hiện\s+tại)\b", re.I)
_CREDIT_FACILITY_RE = re.compile(r"\b(?:credit\s+facilit(?:y|ies)|credit\s+agreement|revolving\s+credit)\b", re.I)
_FIVE_YEAR_RE = re.compile(r"\b(?:five[- ]year|5[- ]year)\b", re.I)
_364_DAY_RE = re.compile(r"\b364[- ]day\b", re.I)
_EXPLICIT_DATE_RE = re.compile(
    r"\b(?P<month>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),\s+(?P<year>(?:19|20)\d{2})\b",
    re.I,
)
_ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2}-\d{2}-\d{2})\b")
_MONTH_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}
_MONTH_NAMES_EN = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

# Bilingual deterministic metric recognizer for live SEC probes (works with or without Groq translator).
_LIVE_METRIC_PATTERNS: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    ("total_assets", "total assets", "tổng tài sản", re.compile(r"\b(?:total\s+assets|tổng\s+tài\s+sản)\b", re.I)),
    ("total_liabilities", "total liabilities", "tổng nợ phải trả", re.compile(r"\b(?:total\s+liabilities|tổng\s+nợ\s+phải\s+trả)\b", re.I)),
    ("cash_and_equivalents", "cash and cash equivalents", "tiền và tương đương tiền", re.compile(r"\b(?:cash\s+and\s+(?:cash\s+)?equivalents|tiền\s+và\s+tương\s+đương\s+tiền)\b", re.I)),
    ("current_assets", "current assets", "tài sản ngắn hạn", re.compile(r"\b(?:current\s+assets|tài\s+sản\s+ngắn\s+hạn)\b", re.I)),
    ("current_liabilities", "current liabilities", "nợ ngắn hạn", re.compile(r"\b(?:current\s+liabilities|nợ\s+ngắn\s+hạn)\b", re.I)),
    ("stockholders_equity", "stockholders' equity", "vốn chủ sở hữu", re.compile(r"\b(?:stockholders['’]?\s+equity|shareholders['’]?\s+equity|vốn\s+chủ\s+sở\s+hữu)\b", re.I)),
    ("revenue", "revenue", "doanh thu", re.compile(r"\b(?:total\s+revenue|net\s+sales|revenues?|doanh\s+thu)\b", re.I)),
    ("net_income", "net income", "lợi nhuận ròng", re.compile(r"\b(?:net\s+income|net\s+earnings|lợi\s+nhuận\s+(?:ròng|thuần))\b", re.I)),
    ("operating_income", "operating income", "lợi nhuận hoạt động", re.compile(r"\b(?:operating\s+income|income\s+from\s+operations|lợi\s+nhuận\s+hoạt\s+động)\b", re.I)),
    ("operating_cash_flow", "operating cash flow", "dòng tiền hoạt động", re.compile(r"\b(?:operating\s+cash\s+flow|cash\s+flow\s+from\s+operations|dòng\s+tiền\s+hoạt\s+động)\b", re.I)),
    ("capital_expenditures", "capital expenditures", "chi phí vốn", re.compile(r"\b(?:capital\s+expenditures?|capex|chi\s+phí\s+vốn)\b", re.I)),
    ("cost_of_revenue", "cost of revenue", "giá vốn hàng bán", re.compile(r"\b(?:cost\s+of\s+(?:revenue|goods\s+sold|sales)|cogs|giá\s+vốn)\b", re.I)),
)

_COMMON_ISSUER_HINTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcisco(?:\s+systems)?\b|\bCSCO\b", re.I), "CSCO"),
    (re.compile(r"\bpepsico\b|\bPEP\b", re.I), "PEP"),
    (re.compile(r"\bprocter\s*(?:&|and)\s*gamble\b|\bP&G\b", re.I), "PG"),
    (re.compile(r"\bperformance\s+food\s+group\b|\bPFGC\b", re.I), "PFGC"),
)


def is_latest_requested(question: str) -> bool:
    return bool(_LATEST_EN_RE.search(question) or _LATEST_VI_RE.search(question))


def parse_cutoff_date(knowledge_as_of: date | str | None) -> date:
    if knowledge_as_of is None or knowledge_as_of == "":
        return datetime.now(UTC).date()
    if isinstance(knowledge_as_of, date) and not isinstance(knowledge_as_of, datetime):
        return knowledge_as_of
    if isinstance(knowledge_as_of, str):
        return date.fromisoformat(knowledge_as_of.strip())
    raise ValueError("knowledge_as_of must be an ISO date YYYY-MM-DD")


def _extract_event_date(question: str) -> date | None:
    m_iso = _ISO_DATE_RE.search(question)
    if m_iso:
        try:
            return date.fromisoformat(m_iso.group(1))
        except ValueError:
            pass
    m = _EXPLICIT_DATE_RE.search(question)
    if m:
        try:
            return date(int(m.group("year")), _MONTH_MAP[m.group("month").casefold()], int(m.group("day")))
        except ValueError:
            pass
    return None


def _format_usd_human(amount: Decimal) -> str:
    abs_val = abs(amount)
    sign = "-" if amount < 0 else ""
    if abs_val >= Decimal("1000000") and abs_val % Decimal("1000000") == 0:
        millions = int(abs_val // Decimal("1000000"))
        return f"USD {sign}{millions:,} million"
    if abs_val >= Decimal("1000000"):
        millions_dec = (abs_val / Decimal("1000000")).quantize(Decimal("0.01"))
        txt = f"{millions_dec:,.2f}".rstrip("0").rstrip(".")
        return f"USD {sign}{txt} million"
    return f"USD {sign}{abs_val:,.2f}".rstrip("0").rstrip(".")


def _format_english_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{_MONTH_NAMES_EN[d.month - 1]} {d.day}, {d.year}"


def _format_vietnamese_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"ngày {d.day} tháng {d.month} năm {d.year}"


def _extract_candidate_issuer_queries(question: str) -> list[str]:
    for pat, ticker in _COMMON_ISSUER_HINTS:
        if pat.search(question):
            return [ticker]
    candidates: list[str] = []
    # Possessive entity e.g. "Apple's", "Microsoft’s", "Delta's"
    for m in re.finditer(r"\b([A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,3})(?:'s|’s)\b", question):
        cand = m.group(1).strip()
        if cand.casefold() not in {"what", "how", "when", "where", "which", "who", "sec", "form"}:
            candidates.append(cand)
    # Explicit ticker in parentheses or uppercase token
    for m in re.finditer(r"\(([A-Z]{1,5})\)|\bCIK\s*0*(\d{1,10})\b", question):
        val = m.group(1) or m.group(2)
        if val:
            candidates.append(val)
    # "for <Company>" / "of <Company>" / "của <Company>"
    for m in re.finditer(r"\b(?:for|of|did|does|của)\s+([A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*){0,3})\b", question):
        cand = m.group(1).strip()
        if cand.casefold() not in {"what", "the", "its", "sec", "form", "item", "may", "june", "july", "april", "march"}:
            candidates.append(cand)
    return list(dict.fromkeys(candidates))


class LiveSecService:
    """Single SEC discovery, bounded acquisition, and evidence service shared by App, CLI, and MCP."""

    def __init__(
        self,
        *,
        root: Path = Path(".local/filingscope/live-sec"),
        client: SECEdgarClient | None = None,
        metadata_ttl_seconds: int = DEFAULT_METADATA_TTL_SECONDS,
        efts_adapter: SecEftsAdapter | None = None,
        intent_fallback_llm: Callable[[str, str], str] | None = None,
        vn_provider: Any | None = None,
    ):
        self.root = root
        self.client = client
        self.cache = SourceCache(root / "cache", client)
        self.metadata_ttl_seconds = metadata_ttl_seconds
        self.efts = efts_adapter if efts_adapter is not None else SecEftsAdapter(client)
        self.intent_fallback_llm = intent_fallback_llm
        self._publish_lock = threading.Lock()
        self.generations_dir = root / "generations"
        self.pointer_path = root / "active_live.json"
        from src.runtime.market_provider import DEFAULT_MARKET, MarketProviderRegistry, SecEdgarProvider

        self.sec_provider = SecEdgarProvider(self)
        self.vn_provider = vn_provider
        self.provider_registry = MarketProviderRegistry(
            {DEFAULT_MARKET: self.sec_provider},
            default_market=DEFAULT_MARKET,
        )
        if vn_provider is not None:
            self.register_vn_provider(vn_provider)

    def register_vn_provider(self, vn_provider: Any) -> None:
        """Register one shared Vietnam MarketProvider across HOSE, HNX, UPCoM, and unlisted PDFs."""
        self.vn_provider = vn_provider
        for code in ("VN", "VN_HOSE", "VN_HNX", "VN_UPCOM", "VN_PRIVATE"):
            self.provider_registry.register(vn_provider, market=code)

    def require_market(self, market: str | None = None) -> str:
        """Validate requested market through the MarketProviderRegistry (defaults to US_SEC)."""
        return self.provider_registry.require_supported_market(market)

    # --- Atomic generation staging & publication ---

    def current_snapshot_id(self) -> str | None:
        if not self.pointer_path.is_file():
            return None
        try:
            data = json.loads(self.pointer_path.read_text(encoding="utf-8"))
            sid = data.get("snapshot_id")
            return str(sid) if isinstance(sid, str) and sid else None
        except (OSError, ValueError):
            return None

    def publish_snapshot(
        self,
        *,
        issuer: IssuerMatch,
        knowledge_as_of: date,
        checked_at: str,
        filings: list[dict[str, Any]],
        company_facts_record: dict[str, Any] | None = None,
        submissions_record: dict[str, Any] | None = None,
        stage_hook: Callable[[Path], None] | None = None,
    ) -> dict[str, Any]:
        """Stage a verified live snapshot and atomically publish active_live.json."""
        manifest_body = {
            "schema": "filingscope-live-sec-snapshot-v1",
            "cik": normalize_cik(issuer.cik),
            "ticker": issuer.ticker,
            "company": issuer.title,
            "knowledge_as_of": knowledge_as_of.isoformat(),
            "checked_at": checked_at,
            "submissions": submissions_record,
            "company_facts": company_facts_record,
            "filings": sorted(filings, key=lambda f: (f.get("filing_date", ""), f.get("accession", ""))),
        }
        digest = hashlib.sha256(canonical_json_bytes({
            k: v for k, v in manifest_body.items() if k != "checked_at"
        })).hexdigest()[:16]
        snapshot_id = f"live-{issuer.ticker.lower()}-{knowledge_as_of.isoformat()}-{digest}"
        manifest_body["snapshot_id"] = snapshot_id

        with self._publish_lock:
            self.generations_dir.mkdir(parents=True, exist_ok=True)
            final_dir = self.generations_dir / snapshot_id
            staging_dir = self.generations_dir / f".staging-{snapshot_id}-{time.time_ns()}"
            staging_dir.mkdir(parents=True, exist_ok=True)
            try:
                # Verify every referenced blob exists and matches SHA-256 before publish.
                for item in filings:
                    blob_sha = item.get("content_sha256")
                    if isinstance(blob_sha, str) and blob_sha.startswith("sha256:"):
                        blob_path = self.cache.root / "sha256" / f"{blob_sha[7:]}.blob"
                        if not blob_path.is_file() or sha256_file(blob_path) != blob_sha:
                            raise ValueError(f"Staged filing blob missing or corrupt: {blob_sha}")
                if stage_hook is not None:
                    stage_hook(staging_dir)
                manifest_bytes = canonical_json_bytes(manifest_body)
                (staging_dir / "manifest.json").write_bytes(manifest_bytes)
                if not final_dir.exists():
                    staging_dir.replace(final_dir)
                else:
                    shutil.rmtree(staging_dir, ignore_errors=True)
                pointer = {
                    "schema": "filingscope-live-sec-pointer-v1",
                    "snapshot_id": snapshot_id,
                    "manifest_path": str((final_dir / "manifest.json").resolve()),
                    "published_at": datetime.now(UTC).isoformat(),
                    "knowledge_as_of": knowledge_as_of.isoformat(),
                }
                SourceCache._atomic_write(self.pointer_path, canonical_json_bytes(pointer))
                return manifest_body
            except Exception:
                shutil.rmtree(staging_dir, ignore_errors=True)
                raise

    # --- Cached SEC metadata helpers ---

    def _load_ticker_map(self, *, force_revalidate: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
        path, record = self.cache.source(
            SECEdgarClient.TICKER_MAP_URL,
            MAX_METADATA_BYTES,
            max_age_seconds=self.metadata_ttl_seconds,
            force_revalidate=force_revalidate,
        )
        return json.loads(path.read_text(encoding="utf-8")), record

    def resolve_issuer(self, query: str, *, force_revalidate: bool = False) -> IssuerResolution:
        cleaned = query.strip()
        try:
            assert_issuer_not_reserved(query=cleaned)
        except ReservedIssuerError as exc:
            return IssuerResolution("reserved", query, reason_code=exc.reason_code)
        ticker_map, _ = self._load_ticker_map(force_revalidate=force_revalidate)
        helper = self.client or SECEdgarClient("FilingScope Offline offline@filingscope.local")
        return helper.resolve_issuer(cleaned, ticker_map_payload=ticker_map)

    def _load_submissions(
        self,
        cik: int,
        *,
        force_revalidate: bool = False,
        start_date: date | None = None,
        knowledge_as_of: date | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], list[str]]:
        assert_issuer_not_reserved(cik=cik)
        norm_cik = normalize_cik(cik)
        url = SECEdgarClient.SUBMISSIONS_URL_TEMPLATE.format(cik=norm_cik)
        path, record = self.cache.source(
            url,
            MAX_METADATA_BYTES,
            max_age_seconds=self.metadata_ttl_seconds,
            force_revalidate=force_revalidate,
        )
        payload = json.loads(path.read_text(encoding="utf-8"))
        historical_tables: list[dict[str, Any]] = []
        historical_files_checked: list[str] = []

        # Determine whether historical filings.files pagination is needed.
        recent_dates = payload.get("filings", {}).get("recent", {}).get("filingDate") or []
        oldest_recent = min(recent_dates) if recent_dates else "9999-12-31"
        need_older = False
        if start_date is not None and start_date.isoformat() < oldest_recent:
            need_older = True
        if knowledge_as_of is not None and knowledge_as_of.isoformat() < oldest_recent:
            need_older = True

        if need_older:
            files = payload.get("filings", {}).get("files") or []
            for entry in files:
                if len(historical_files_checked) >= MAX_HISTORICAL_SUBMISSION_FILES:
                    break
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("name") or "").strip()
                if not re.fullmatch(r"CIK\d{10}-submissions-\d+\.json", name):
                    continue
                f_from = str(entry.get("filingFrom") or "0000-01-01")
                f_to = str(entry.get("filingTo") or "9999-12-31")
                if knowledge_as_of is not None and f_from > knowledge_as_of.isoformat():
                    continue
                if start_date is not None and f_to < start_date.isoformat():
                    continue
                hist_url = SECEdgarClient.SUBMISSIONS_HISTORY_URL_TEMPLATE.format(name=name)
                try:
                    hist_path, _ = self.cache.source(
                        hist_url,
                        MAX_METADATA_BYTES,
                        max_age_seconds=None,  # Historical archive files are immutable slices
                        force_revalidate=False,
                    )
                    historical_tables.append(json.loads(hist_path.read_text(encoding="utf-8")))
                    historical_files_checked.append(name)
                except Exception as exc:
                    logger.warning("Skipping historical submissions archive %s: %s", name, type(exc).__name__)
        return payload, record, historical_tables, historical_files_checked

    def _load_company_facts(
        self,
        cik: int,
        *,
        force_revalidate: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        assert_issuer_not_reserved(cik=cik)
        norm_cik = normalize_cik(cik)
        url = SECEdgarClient.COMPANY_FACTS_URL_TEMPLATE.format(cik=norm_cik)
        path, record = self.cache.source(
            url,
            MAX_METADATA_BYTES,
            max_age_seconds=self.metadata_ttl_seconds,
            force_revalidate=force_revalidate,
        )
        payload = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
        return payload, record

    def _acquire_filing_document(
        self,
        filing: FilingMetadata,
        *,
        document_name: str | None = None,
    ) -> tuple[bytes, dict[str, Any], str]:
        assert_issuer_not_reserved(cik=filing.cik, ticker=filing.ticker)
        doc = document_name or filing.primary_document
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", doc):
            raise ValueError(f"Unsupported SEC HTML document filename: {doc}")
        url = f"https://www.sec.gov/Archives/edgar/data/{filing.cik}/{filing.accession_nodash}/{doc}"
        path, record = self.cache.source(url, MAX_ARCHIVE_BYTES)
        return path.read_bytes(), record, url

    # --- Public Tool 1: sec_find_filings ---

    def find_filings(
        self,
        issuer: str,
        *,
        forms: tuple[str, ...] | None = None,
        knowledge_as_of: date | str | None = None,
        start_date: date | str | None = None,
        limit: int = 10,
        force_revalidate: bool = False,
        market: str | None = None,
    ) -> dict[str, Any]:
        """Discover point-in-time SEC filings for any EDGAR issuer (excluding reserved PFGC)."""
        self.require_market(market)
        cutoff = parse_cutoff_date(knowledge_as_of)
        start = parse_cutoff_date(start_date) if start_date else None
        allowed_forms = frozenset(forms) if forms else ALL_LIVE_FORMS

        resolution = self.resolve_issuer(issuer, force_revalidate=force_revalidate)
        if resolution.status != "resolved" or resolution.match is None:
            return {
                "status": resolution.status,
                "reason_code": resolution.reason_code,
                "query": issuer,
                "knowledge_as_of": cutoff.isoformat(),
                "matches": [asdict(m) for m in resolution.matches],
                "filings": [],
            }
        match = resolution.match
        payload, sub_rec, hist_tables, hist_checked = self._load_submissions(
            match.cik,
            force_revalidate=force_revalidate,
            start_date=start,
            knowledge_as_of=cutoff,
        )
        found = discover_filings(
            payload,
            cik=match.cik,
            ticker=match.ticker,
            cutoff=cutoff,
            forms=allowed_forms,
            first_filed=start,
            historical_tables=hist_tables,
        )
        links = revision_links(found)
        bounded = found[: max(1, min(limit, 50))]
        return {
            "status": "ok",
            "issuer": {
                "cik": normalize_cik(match.cik),
                "ticker": match.ticker,
                "title": match.title,
            },
            "knowledge_as_of": cutoff.isoformat(),
            "checked_at": sub_rec.get("checked_at") or datetime.now(UTC).isoformat(),
            "submissions_sha256": sub_rec["sha256"],
            "historical_files_checked": hist_checked,
            "total_matching_filings": len(found),
            "filings": [
                {
                    "accession": f.accession_number,
                    "form": f.form_type,
                    "filing_date": f.filing_date,
                    "report_date": f.report_date,
                    "acceptance_datetime": f.acceptance_datetime,
                    "primary_document": f.primary_document,
                    "items": list(f.items),
                    "official_url": f.filing_url,
                    "amendment_relationship": links.get(f.accession_number),
                }
                for f in bounded
            ],
        }

    # --- Public Tool 2: sec_search_evidence ---

    def search_evidence(
        self,
        issuer: str,
        query: str,
        *,
        forms: tuple[str, ...] | None = None,
        knowledge_as_of: date | str | None = None,
        start_date: date | str | None = None,
        max_accessions: int = MAX_QUESTION_ACCESSIONS,
        max_exhibits: int = MAX_QUESTION_EXHIBITS,
        max_blocks_per_filing: int = 5,
        market: str | None = None,
    ) -> dict[str, Any]:
        """Bounded topical SEC search (EFTS -> official metadata -> official HTML fetch -> explicit locators)."""
        self.require_market(market)
        cutoff = parse_cutoff_date(knowledge_as_of)
        start = parse_cutoff_date(start_date) if start_date else None
        acc_budget = max(1, min(max_accessions, MAX_QUESTION_ACCESSIONS))
        exhibit_budget = max(0, min(max_exhibits, MAX_QUESTION_EXHIBITS))
        target_forms = tuple(forms) if forms else DEFAULT_EFTS_FORMS

        resolution = self.resolve_issuer(issuer)
        if resolution.status != "resolved" or resolution.match is None:
            return {
                "status": resolution.status,
                "reason_code": resolution.reason_code,
                "query": query,
                "knowledge_as_of": cutoff.isoformat(),
                "matches": [asdict(m) for m in resolution.matches],
                "hits": [],
            }
        match = resolution.match

        # 1. Load official submissions metadata (including historical archives for start_date).
        payload, sub_rec, hist_tables, hist_checked = self._load_submissions(
            match.cik,
            start_date=start,
            knowledge_as_of=cutoff,
        )
        official_filings = discover_filings(
            payload,
            cik=match.cik,
            ticker=match.ticker,
            cutoff=cutoff,
            forms=frozenset(target_forms),
            first_filed=start,
            historical_tables=hist_tables,
        )
        by_accession = {f.accession_number: f for f in official_filings}

        # 2. Query isolated EFTS adapter for candidate accessions/exhibits.
        efts_res = self.efts.search_candidates(
            cik=match.cik,
            query=query,
            knowledge_as_of=cutoff,
            forms=target_forms,
            start_date=start,
        )

        # 3. Resolve candidates strictly against official submissions metadata; fallback if EFTS empty/unavailable.
        chosen_accessions: list[tuple[FilingMetadata, str | None, bool]] = []
        seen_acc: set[str] = set()
        exhibit_count = 0
        fallback_used = efts_res.fallback_used

        for cand in efts_res.candidates:
            meta = by_accession.get(cand.accession)
            if meta is None:
                continue
            if cand.is_exhibit:
                if exhibit_count >= exhibit_budget:
                    continue
                doc_name = cand.document_name if (cand.document_name and re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", cand.document_name)) else None
                if doc_name is None:
                    continue
                chosen_accessions.append((meta, doc_name, True))
                exhibit_count += 1
            else:
                if cand.accession in seen_acc or len(seen_acc) >= acc_budget:
                    continue
                seen_acc.add(cand.accession)
                chosen_accessions.append((meta, meta.primary_document, False))

        if not chosen_accessions:
            fallback_used = True
            # Bounded official submissions fallback prioritizing 8-K items (8.01 / 1.01) or newest filings in window.
            ranked_fallback = sorted(
                official_filings,
                key=lambda f: (
                    "8.01" in f.items or "1.01" in f.items,
                    f.filing_date,
                    f.accession_number,
                ),
                reverse=True,
            )
            for meta in ranked_fallback[:acc_budget]:
                chosen_accessions.append((meta, meta.primary_document, False))
                seen_acc.add(meta.accession_number)

        acquired_filings: list[dict[str, Any]] = []
        evidence_hits: list[dict[str, Any]] = []
        checked_at = sub_rec.get("checked_at") or datetime.now(UTC).isoformat()

        for meta, doc_name, is_exhibit in chosen_accessions:
            html_bytes, doc_rec, official_url = self._acquire_filing_document(meta, document_name=doc_name)
            blocks = parse_sec_html_blocks(
                html_bytes,
                accession=meta.accession_number,
                form=meta.form_type,
                filing_date=meta.filing_date,
                report_date=meta.report_date,
                official_url=official_url,
                content_sha256=doc_rec["sha256"],
                checked_at=doc_rec.get("checked_at") or checked_at,
            )
            top_blocks = search_html_blocks(blocks, query, max_blocks=max_blocks_per_filing)
            acquired_filings.append({
                "accession": meta.accession_number,
                "form": meta.form_type,
                "filing_date": meta.filing_date,
                "report_date": meta.report_date,
                "document": doc_name or meta.primary_document,
                "is_exhibit": is_exhibit,
                "official_url": official_url,
                "content_sha256": doc_rec["sha256"],
            })
            for blk in top_blocks:
                evidence_hits.append(blk.to_citation_dict())

        snapshot_id = None
        if acquired_filings:
            snap = self.publish_snapshot(
                issuer=match,
                knowledge_as_of=cutoff,
                checked_at=checked_at,
                filings=acquired_filings,
                submissions_record=sub_rec,
            )
            snapshot_id = snap["snapshot_id"]

        return {
            "status": "ok",
            "issuer": {"cik": normalize_cik(match.cik), "ticker": match.ticker, "title": match.title},
            "query": query,
            "knowledge_as_of": cutoff.isoformat(),
            "search_window": {"start_date": start.isoformat() if start else None, "end_date": cutoff.isoformat()},
            "checked_at": checked_at,
            "snapshot_id": snapshot_id,
            "candidates_inspected": len(chosen_accessions),
            "accessions_budget": acc_budget,
            "exhibits_budget": exhibit_budget,
            "truncated": efts_res.truncated or len(official_filings) > acc_budget,
            "fallback_used": fallback_used,
            "historical_files_checked": hist_checked,
            "filings_acquired": acquired_filings,
            "hits": evidence_hits,
        }

    # --- Public Tool 3: sec_read_evidence ---

    def read_evidence(
        self,
        issuer_or_cik: str | int,
        accession: str,
        *,
        document: str | None = None,
        query: str | None = None,
        max_blocks: int = 8,
        knowledge_as_of: date | str | None = None,
        market: str | None = None,
    ) -> dict[str, Any]:
        """Read verified HTML sections/blocks from one official SEC filing accession."""
        self.require_market(market)
        cutoff = parse_cutoff_date(knowledge_as_of)
        resolution = self.resolve_issuer(str(issuer_or_cik))
        if resolution.status != "resolved" or resolution.match is None:
            return {
                "status": resolution.status,
                "reason_code": resolution.reason_code,
                "accession": accession,
                "blocks": [],
            }
        match = resolution.match
        payload, sub_rec, hist_tables, _ = self._load_submissions(
            match.cik,
            start_date=date(2000, 1, 1),
            knowledge_as_of=cutoff,
        )
        all_filings = discover_filings(
            payload,
            cik=match.cik,
            ticker=match.ticker,
            cutoff=cutoff,
            forms=ALL_LIVE_FORMS,
            first_filed=None,
            historical_tables=hist_tables,
        )
        target = next((f for f in all_filings if f.accession_number == accession), None)
        if target is None:
            return {
                "status": "not_found",
                "reason_code": "accession_not_found_on_or_before_cutoff",
                "accession": accession,
                "knowledge_as_of": cutoff.isoformat(),
                "blocks": [],
            }
        html_bytes, doc_rec, official_url = self._acquire_filing_document(target, document_name=document)
        checked_at = doc_rec.get("checked_at") or sub_rec.get("checked_at") or datetime.now(UTC).isoformat()
        blocks = parse_sec_html_blocks(
            html_bytes,
            accession=target.accession_number,
            form=target.form_type,
            filing_date=target.filing_date,
            report_date=target.report_date,
            official_url=official_url,
            content_sha256=doc_rec["sha256"],
            checked_at=checked_at,
        )
        selected = search_html_blocks(blocks, query, max_blocks=max_blocks) if query else blocks[:max_blocks]
        return {
            "status": "ok",
            "issuer": {"cik": normalize_cik(match.cik), "ticker": match.ticker, "title": match.title},
            "accession": target.accession_number,
            "form": target.form_type,
            "filing_date": target.filing_date,
            "report_date": target.report_date,
            "official_url": official_url,
            "content_sha256": doc_rec["sha256"],
            "checked_at": checked_at,
            "knowledge_as_of": cutoff.isoformat(),
            "blocks": [b.to_citation_dict() for b in selected],
        }

    # --- Truthful Telemetry & Fact Binding Helpers (M6.3 & M6.4) ---

    def _summarize_freshness(self, cache_events: list[dict[str, Any]], *, fallback: str = "served_from_cache") -> str:
        if self.client is None:
            return "offline_cache_replay"
        events = [str(e.get("cache_event") or "") for e in cache_events]
        if any(ev in {"revalidated_not_modified", "revalidated_updated"} for ev in events):
            return "revalidated_live_sec"
        if any(ev == "fetched_live" for ev in events):
            return "fresh_from_sec"
        if any(ev in {"cache_hit", "inflight_shared"} for ev in events):
            return "served_from_cache"
        return fallback

    def _bind_company_fact(
        self,
        *,
        fact: ResolvedCompanyFact,
        metric_id: str,
        periodic_filings: list[FilingMetadata],
        cache_events: list[dict[str, Any]],
        acquired_filings: dict[str, dict[str, Any]],
        amendment_links: dict[str, dict[str, Any]],
        emit: Callable[[ResearchProgress], None],
    ) -> tuple[BoundOperand | None, str | None]:
        """Acquire official filing HTML and strictly bind fact -> HTML cell or explicit XBRL-only locator."""
        selected_meta = next((f for f in periodic_filings if f.accession_number == fact.provenance.accession), None)
        if selected_meta is None:
            return None, "accession_metadata_missing"

        amendment_info = amendment_links.get(selected_meta.accession_number)
        if (
            selected_meta.form_type.endswith("/A")
            and amendment_info
            and amendment_info.get("status") == "AMBIGUOUS_MULTIPLE_ORIGINALS"
        ):
            return None, "ambiguous_amendment"

        acc = selected_meta.accession_number
        if acc not in acquired_filings:
            emit(ResearchProgress.ACQUIRING_FILING)
            html_bytes, doc_rec, official_url = self._acquire_filing_document(selected_meta)
            cache_events.append(self.cache.last_event_for(str(doc_rec.get("url") or official_url)))
            acquired_filings[acc] = {
                "meta": selected_meta,
                "html_bytes": html_bytes,
                "doc_rec": doc_rec,
                "official_url": official_url,
                "amendment_info": amendment_info,
            }
        acq = acquired_filings[acc]
        doc_rec = acq["doc_rec"]
        official_url = acq["official_url"]
        html_bytes = acq["html_bytes"]

        emit(ResearchProgress.INDEXING_FILING)
        label_en = METRIC_LABELS.get(metric_id, (metric_id, metric_id))[0]
        xbrl_concept = f"{fact.provenance.taxonomy}:{fact.provenance.tag}"
        html_loc = bind_fact_to_html_cell(
            html_bytes,
            accession=selected_meta.accession_number,
            form=selected_meta.form_type,
            filing_date=selected_meta.filing_date,
            report_date=selected_meta.report_date,
            official_url=official_url,
            content_sha256=doc_rec["sha256"],
            xbrl_concept=xbrl_concept,
            metric_id=metric_id,
            metric_label=label_en,
            period_start=fact.provenance.period_start,
            period_end=fact.provenance.period_end,
            unit=fact.currency,
            normalized_value=fact.value,
        )

        hist = tuple(
            {
                "accession": h.accession,
                "filing_date": h.filing_date,
                "form": h.form,
                "raw_value": h.raw_value,
            }
            for h in fact.provenance.history
        )
        return (
            BoundOperand(
                metric_id=metric_id,
                fiscal_period=fact.fiscal_period,
                value=fact.value,
                raw_value=fact.raw_value,
                unit=fact.currency,
                period_start=fact.provenance.period_start,
                period_end=fact.provenance.period_end,
                duration_days=compute_duration_days(fact.provenance.period_start, fact.provenance.period_end),
                accession=selected_meta.accession_number,
                original_accession=fact.provenance.original_accession,
                form=selected_meta.form_type,
                filing_date=selected_meta.filing_date,
                official_url=official_url,
                content_sha256=doc_rec["sha256"],
                taxonomy=fact.provenance.taxonomy,
                tag=fact.provenance.tag,
                label=fact.provenance.label,
                revision_kind=str(fact.provenance.revision_kind),
                revision_policy=str(fact.provenance.revision_policy),
                facts_url=fact.provenance.company_facts_url,
                history=hist,
                html_locator=html_loc,
            ),
            None,
        )

    def plan_live_question(
        self,
        question: str,
        *,
        knowledge_as_of: date | str | None = None,
    ) -> tuple[LiveSecPlan, dict[str, IssuerMatch], list[IssuerResolution], dict[str, Any]]:
        """Build a language-independent typed LiveSecPlan across all requested entities, metrics, and periods."""
        cutoff = parse_cutoff_date(knowledge_as_of)
        candidate_queries = extract_entity_candidates(question)
        resolved_by_cik: dict[str, IssuerMatch] = {}
        ambiguous_resolutions: list[IssuerResolution] = []
        reserved_resolution: IssuerResolution | None = None
        unresolved_entities: list[str] = []
        cache_events: list[dict[str, Any]] = []

        for cand in candidate_queries:
            res = self.resolve_issuer(cand, force_revalidate=False)
            if res.status == "reserved":
                reserved_resolution = res
                break
            if res.status == "ambiguous":
                ambiguous_resolutions.append(res)
            elif res.status == "resolved" and res.match is not None:
                norm_cik = normalize_cik(res.match.cik)
                resolved_by_cik.setdefault(norm_cik, res.match)
            else:
                # Preserve missing/unknown peer query so comparisons never silently drop it.
                if cand not in unresolved_entities:
                    unresolved_entities.append(cand)

        if reserved_resolution is not None:
            plan = LiveSecPlan(
                operation="unsupported",
                entities=(),
                metrics=(),
                periods=(),
                requested_currency=None,
                reporting_basis="latest_known_by_cutoff",
                knowledge_as_of=cutoff.isoformat(),
                required_cells=(),
                unresolved_entities=(),
            )
            return plan, {}, [], {"reserved": reserved_resolution, "cache_events": cache_events}

        # Canonical entity ordering so EN/VI paraphrases produce identical plans.
        ordered_issuers = sorted(resolved_by_cik.values(), key=lambda m: (m.ticker, normalize_cik(m.cik)))
        resolved_by_ticker = {m.ticker: m for m in ordered_issuers}
        canonical_entities = tuple([m.ticker for m in ordered_issuers] + sorted(unresolved_entities))

        if is_credit_facility_question(question):
            plan = LiveSecPlan(
                operation="disclosure_credit_facility",
                entities=canonical_entities,
                metrics=("credit_facility_commitment_change",),
                periods=(),
                requested_currency=extract_requested_currency(question),
                reporting_basis="latest_known_by_cutoff",
                knowledge_as_of=cutoff.isoformat(),
                required_cells=(),
                unresolved_entities=tuple(sorted(unresolved_entities)),
            )
            return plan, resolved_by_ticker, ambiguous_resolutions, {"cache_events": cache_events}

        from src.runtime.live_sec_planner import (
            assess_question_accounting,
            extract_accounting_basis,
            extract_narrative_topic,
            extract_requested_scopes,
            independent_narrative_metrics,
            requested_aggregation,
            extract_window_quarters,
        )

        metrics = extract_metrics_from_question(question)
        periods = extract_periods_from_question(question)
        requested_ccy = extract_requested_currency(question)
        reporting_basis, rev_policy = detect_reporting_basis(question)
        dimensions = extract_requested_scopes(question)
        scope, scope_label = dimensions[0] if dimensions else ("consolidated", None)
        aggregation = requested_aggregation(question, metrics)
        if aggregation == "rolling_4q_sum":
            metrics = ("ttm_free_cash_flow",)
        form_match = re.search(r"\b(10-[KQ]|8-K)(?:/A)?\b", question, re.I)
        requested_form = form_match[0].upper() if form_match else None
        issuer_defined = "free_cash_flow" in metrics and re.search(
            r"issuer[- ](?:defined|reported)|company[- ](?:defined|reported)|as defined by|theo định nghĩa|do (?:công ty|doanh nghiệp) công bố",
            question, re.I,
        )
        topic = extract_narrative_topic(question)
        window_quarters = extract_window_quarters(question)
        accounting_basis = extract_accounting_basis(question)
        total_entity_count = len(ordered_issuers) + len(unresolved_entities)
        question_fully_accounted, unaccounted_clauses = assess_question_accounting(
            question,
            metrics=metrics,
            scope=scope,
            topic=topic,
            window_quarters=window_quarters,
            accounting_basis=accounting_basis,
            entity_count=total_entity_count,
            period_count=len(periods),
        )
        if topic is not None:
            operation = "narrative_qa"
            metrics = independent_narrative_metrics(question)
        elif is_comparison_question(question, total_entity_count):
            operation = "compare"
        elif metrics and total_entity_count > 0:
            operation = "lookup"
        else:
            operation = "unsupported"

        cells: list[LiveSecCellPlan] = []
        cell_idx = 0
        for ticker in [m.ticker for m in ordered_issuers]:
            issuer = resolved_by_ticker[ticker]
            norm_cik = normalize_cik(issuer.cik)
            for metric_id in metrics:
                label_en, label_vi = METRIC_LABELS.get(metric_id, (metric_id, metric_id))
                for pspec in periods:
                    cell_idx += 1
                    cells.append(
                        LiveSecCellPlan(
                            cell_id=f"cell_{cell_idx}",
                            issuer_query=ticker,
                            cik=norm_cik,
                            ticker=ticker,
                            company=issuer.title,
                            metric_id=metric_id,
                            metric_label_en=label_en,
                            metric_label_vi=label_vi,
                            period=pspec,
                            requested_currency=requested_ccy,
                            revision_policy=str(rev_policy),
                            entity_status="resolved",
                        )
                    )
        for missing_ent in sorted(unresolved_entities):
            for metric_id in metrics:
                label_en, label_vi = METRIC_LABELS.get(metric_id, (metric_id, metric_id))
                for pspec in periods:
                    cell_idx += 1
                    cells.append(
                        LiveSecCellPlan(
                            cell_id=f"cell_{cell_idx}",
                            issuer_query=missing_ent,
                            cik=None,
                            ticker=None,
                            company=None,
                            metric_id=metric_id,
                            metric_label_en=label_en,
                            metric_label_vi=label_vi,
                            period=pspec,
                            requested_currency=requested_ccy,
                            revision_policy=str(rev_policy),
                            entity_status="missing",
                            entity_reason="missing_peer" if operation == "compare" else "issuer_not_resolved",
                        )
                    )

        plan = LiveSecPlan(
            operation=operation,
            entities=canonical_entities,
            metrics=metrics,
            periods=periods,
            requested_currency=requested_ccy,
            reporting_basis=reporting_basis,
            knowledge_as_of=cutoff.isoformat(),
            required_cells=tuple(cells),
            unresolved_entities=tuple(sorted(unresolved_entities)),
            scope=scope,
            scope_label=scope_label,
            dimensions=dimensions,
            aggregation=aggregation,
            definition_basis="issuer_defined" if issuer_defined else "standardized",
            requested_form=requested_form,
            topic=topic,
            window_quarters=window_quarters,
            accounting_basis=accounting_basis,
            question_fully_accounted=question_fully_accounted,
            unaccounted_clauses=unaccounted_clauses,
        )
        return plan, resolved_by_ticker, ambiguous_resolutions, {"cache_events": cache_events}

    def _build_plan_from_compiled_intent(
        self,
        compiled: Any,
        *,
        cutoff: date,
        question: str = "",
    ) -> tuple[LiveSecPlan, dict[str, IssuerMatch], list[IssuerResolution], dict[str, Any]]:
        """Convert a validated `CompiledLiveIntent` directly into a typed `LiveSecPlan`.

        Re-resolves every issuer through official SEC directories, preserves ambiguous and missing
        issuers without silently dropping them, and preserves strict fail-closed verification guards.
        """
        resolved_by_cik: dict[str, IssuerMatch] = {}
        ambiguous_resolutions: list[IssuerResolution] = []
        reserved_resolution: IssuerResolution | None = None
        unresolved_entities: list[str] = []

        for cand in compiled.issuers:
            res = self.resolve_issuer(cand, force_revalidate=False)
            if res.status == "reserved":
                reserved_resolution = res
                break
            if res.status == "ambiguous":
                ambiguous_resolutions.append(res)
            elif res.status == "resolved" and res.match is not None:
                norm_cik = normalize_cik(res.match.cik)
                resolved_by_cik.setdefault(norm_cik, res.match)
            else:
                if cand not in unresolved_entities:
                    unresolved_entities.append(cand)

        if reserved_resolution is not None:
            plan = LiveSecPlan(
                operation="unsupported",
                entities=(),
                metrics=(),
                periods=(),
                requested_currency=None,
                reporting_basis="latest_known_by_cutoff",
                knowledge_as_of=cutoff.isoformat(),
                required_cells=(),
                unresolved_entities=(),
            )
            return plan, {}, [], {"reserved": reserved_resolution, "cache_events": []}

        ordered_issuers = sorted(resolved_by_cik.values(), key=lambda m: (m.ticker, normalize_cik(m.cik)))
        resolved_by_ticker = {m.ticker: m for m in ordered_issuers}
        canonical_entities = tuple([m.ticker for m in ordered_issuers] + sorted(unresolved_entities))

        dimensions = tuple(compiled.dimensions)
        scope, scope_label = dimensions[0] if dimensions else ("consolidated", None)
        metrics = tuple(compiled.metrics)
        concept_query = compiled.concept_query
        if (
            question
            and "total_liabilities" in metrics
            and re.search(r"\bdebt\b|nợ\s+vay", question, re.I)
            and not re.search(r"\bliabilit(?:y|ies)\b|nợ\s+phải\s+trả", question, re.I)
        ):
            metrics = tuple(m for m in metrics if m != "total_liabilities")
            concept_query = concept_query or "total debt"
        periods = tuple(compiled.periods) or (LiveSecPeriodSpec(mode="latest"),)
        rev_policy = (
            RevisionPolicy.AS_REPORTED
            if compiled.reporting_basis == "as_originally_reported"
            else RevisionPolicy.LATEST
        )

        cells: list[LiveSecCellPlan] = []
        cell_idx = 0
        for ticker in [m.ticker for m in ordered_issuers]:
            issuer = resolved_by_ticker[ticker]
            norm_cik = normalize_cik(issuer.cik)
            for metric_id in metrics:
                label_en, label_vi = METRIC_LABELS.get(metric_id, (metric_id, metric_id))
                for pspec in periods:
                    cell_idx += 1
                    cells.append(
                        LiveSecCellPlan(
                            cell_id=f"cell_{cell_idx}",
                            issuer_query=ticker,
                            cik=norm_cik,
                            ticker=ticker,
                            company=issuer.title,
                            metric_id=metric_id,
                            metric_label_en=label_en,
                            metric_label_vi=label_vi,
                            period=pspec,
                            requested_currency=compiled.requested_currency,
                            revision_policy=str(rev_policy),
                            entity_status="resolved",
                        )
                    )
        for missing_ent in sorted(unresolved_entities):
            for metric_id in metrics:
                label_en, label_vi = METRIC_LABELS.get(metric_id, (metric_id, metric_id))
                for pspec in periods:
                    cell_idx += 1
                    cells.append(
                        LiveSecCellPlan(
                            cell_id=f"cell_{cell_idx}",
                            issuer_query=missing_ent,
                            cik=None,
                            ticker=None,
                            company=None,
                            metric_id=metric_id,
                            metric_label_en=label_en,
                            metric_label_vi=label_vi,
                            period=pspec,
                            requested_currency=compiled.requested_currency,
                            revision_policy=str(rev_policy),
                            entity_status="missing",
                            entity_reason="missing_peer" if compiled.operation == "compare" else "issuer_not_resolved",
                        )
                    )

        unaccounted: list[str] = []
        if compiled.accounting_basis != "GAAP":
            unaccounted.append(f"accounting_basis:{compiled.accounting_basis}")
        if compiled.window_quarters > 1 and "ttm_free_cash_flow" not in metrics:
            unaccounted.append(f"multi_quarter_window:{compiled.window_quarters}")
        if question and compiled.narrative_topic is None and metrics:
            from src.runtime.live_sec_planner import _UNHANDLED_COMPOSITE_METRIC_RE

            if _UNHANDLED_COMPOSITE_METRIC_RE.search(question):
                unaccounted.append("unhandled_composite_formula")

        plan = LiveSecPlan(
            operation=compiled.operation,
            entities=canonical_entities,
            metrics=metrics,
            periods=periods,
            requested_currency=compiled.requested_currency,
            reporting_basis=compiled.reporting_basis,
            knowledge_as_of=cutoff.isoformat(),
            required_cells=tuple(cells),
            unresolved_entities=tuple(sorted(unresolved_entities)),
            scope=scope,
            scope_label=scope_label,
            dimensions=dimensions,
            aggregation=compiled.aggregation,
            definition_basis=compiled.definition_basis,
            requested_form=compiled.requested_form,
            topic=compiled.narrative_topic,
            window_quarters=compiled.window_quarters,
            accounting_basis=compiled.accounting_basis,
            question_fully_accounted=len(unaccounted) == 0,
            unaccounted_clauses=tuple(unaccounted),
            concept_query=concept_query,
            narrative_query=compiled.narrative_query,
        )
        return plan, resolved_by_ticker, ambiguous_resolutions, {"cache_events": []}

    # --- End-to-End Live SEC Question Answering (M3 + M6 Multi-Issuer/Explicit-Period) ---

    def answer_live_question(
        self,
        question: str,
        *,
        knowledge_as_of: date | str | None = None,
        language: str = "auto",
        on_progress: Callable[[ResearchProgress], None] | None = None,
        market: str | None = None,
        intent_fallback_llm: Callable[[str, str], str] | None = None,
        selected_source_id: str | None = None,
    ) -> dict[str, Any]:
        """Run one financial question through market-first routing, typed planning, and strict verification."""
        from src.runtime.market_provider import DEFAULT_MARKET, UnsupportedMarketError

        try:
            resolved_market = self.require_market(market)
        except UnsupportedMarketError as exc:
            return exc.to_error_payload()
        if resolved_market != DEFAULT_MARKET:
            provider = self.provider_registry.get(resolved_market)
            if provider is not None and hasattr(provider, "answer_question"):
                return provider.answer_question(
                    question,
                    knowledge_as_of=knowledge_as_of,
                    language=language,
                    selected_source_id=selected_source_id,
                )
        started = time.perf_counter()
        cutoff = parse_cutoff_date(knowledge_as_of)
        input_vi = is_vietnamese(question)
        out_lang = ("vi" if input_vi else "en") if language == "auto" else language
        active_llm = intent_fallback_llm if intent_fallback_llm is not None else self.intent_fallback_llm
        nlu_meta: dict[str, Any] | None = None

        def _finish(payload: dict[str, Any]) -> dict[str, Any]:
            if nlu_meta is not None:
                payload["nlu_compiler"] = nlu_meta
                if isinstance(payload.get("usage"), dict):
                    payload["usage"]["intent_attempts"] = 1
            return payload

        def _emit(stage: ResearchProgress) -> None:
            if on_progress is not None:
                on_progress(stage)

        _emit(ResearchProgress.UNDERSTANDING_QUESTION)
        _emit(ResearchProgress.IDENTIFYING_REQUIREMENTS)
        try:
            plan, resolved_by_ticker, ambiguous_resolutions, plan_meta = self.plan_live_question(
                question,
                knowledge_as_of=cutoff,
            )
            needs_llm_compile = (
                active_llm is not None
                and "reserved" not in plan_meta
                and not ambiguous_resolutions
                and (
                    not resolved_by_ticker
                    or (not plan.metrics and plan.topic is None and plan.operation != "disclosure_credit_facility")
                    or (
                        not plan.question_fully_accounted
                        and plan.topic is None
                        and not plan.dimensions
                        and plan.operation != "disclosure_credit_facility"
                    )
                    or plan.operation == "unsupported"
                    or (plan.operation in {"lookup", "compare"} and any(p.mode == "unspecified" for p in plan.periods)
                        and bool(re.search(r"\b(?:19|20)\d{2}\b", question)))
                    or (plan.topic == "general_disclosure" and input_vi and not plan.narrative_query)
                )
            )
            if needs_llm_compile and active_llm is not None:
                from src.runtime.neuro_symbolic import compile_structured_live_intent

                compiled = compile_structured_live_intent(
                    question,
                    llm_fn=active_llm,
                    knowledge_as_of=cutoff.isoformat(),
                    language=out_lang,
                )
                nlu_meta = {
                    "used_llm": True,
                    "status": compiled.status,
                    "reason": compiled.reason,
                    "model": compiled.model_id,
                }
                if compiled.status == "blocked_reserved":
                    return _finish(
                        self._abstain_result(
                            question=question,
                            status="UNSUPPORTED",
                            cutoff=cutoff,
                            freshness_outcome="reserved_issuer_excluded",
                            reason_codes=("pfgc_reserved_for_independent_acceptance",),
                            message_en="Performance Food Group (PFGC) is reserved for independent acceptance evaluation and excluded from live SEC discovery.",
                            message_vi="Performance Food Group (PFGC) được giữ riêng cho kiểm định độc lập và không thuộc phạm vi truy xuất SEC trực tiếp.",
                            elapsed_ms=int((time.perf_counter() - started) * 1000),
                            out_lang=out_lang,
                            plan=plan.to_canonical_dict(),
                        )
                    )
                if compiled.status == "unsupported":
                    support_issuers: list[IssuerMatch] = list(resolved_by_ticker.values())
                    seen_ciks = {normalize_cik(m.cik) for m in support_issuers}
                    for raw_iss in compiled.issuers:
                        ires = self.resolve_issuer(raw_iss, force_revalidate=False)
                        if ires.status == "reserved":
                            return _finish(
                                self._abstain_result(
                                    question=question,
                                    status="UNSUPPORTED",
                                    cutoff=cutoff,
                                    freshness_outcome="reserved_issuer_excluded",
                                    reason_codes=("pfgc_reserved_for_independent_acceptance",),
                                    message_en="Performance Food Group (PFGC) is reserved for independent acceptance evaluation and excluded from live SEC discovery.",
                                    message_vi="Performance Food Group (PFGC) được giữ riêng cho kiểm định độc lập và không thuộc phạm vi truy xuất SEC trực tiếp.",
                                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                                    out_lang=out_lang,
                                    plan=plan.to_canonical_dict(),
                                )
                            )
                        if ires.status == "resolved" and ires.match is not None:
                            nc = normalize_cik(ires.match.cik)
                            if nc not in seen_ciks:
                                seen_ciks.add(nc)
                                support_issuers.append(ires.match)
                    payload = self._abstain_result(
                        question=question,
                        status="UNSUPPORTED",
                        cutoff=cutoff,
                        freshness_outcome="unsupported_live_question_route",
                        reason_codes=("llm_classified_unsupported",),
                        message_en="This question falls outside verified SEC EDGAR filing research (for example, investment advice or price forecasts).",
                        message_vi="Câu hỏi này nằm ngoài phạm vi tra cứu hồ sơ SEC EDGAR được xác minh (ví dụ: khuyến nghị đầu tư hoặc dự báo giá cổ phiếu).",
                        elapsed_ms=int((time.perf_counter() - started) * 1000),
                        out_lang=out_lang,
                        plan=plan.to_canonical_dict(),
                    )
                    return _finish(
                        self._enrich_unsupported_with_decision_support(
                            payload,
                            issuers=support_issuers,
                            cutoff=cutoff,
                            out_lang=out_lang,
                            is_advisory=True,
                        )
                    )
                if compiled.status == "compiled":
                    from src.runtime.live_sec_planner import intent_conflicts

                    candidate = self._build_plan_from_compiled_intent(compiled, cutoff=cutoff, question=question)
                    conflicts = intent_conflicts(plan, candidate[0])
                    if conflicts and "reserved" not in candidate[3]:
                        nlu_meta.update(status="conflict", reason=",".join(conflicts))
                        return _finish(self._abstain_result(
                            question=question, status="ABSTAIN", cutoff=cutoff,
                            freshness_outcome="intent_conflict", reason_codes=("intent_conflict", *conflicts),
                            message_en="The interpretation conflicts with your question. Please clarify the issuer, metric and reporting period.",
                            message_vi="Cách diễn giải chưa khớp với câu hỏi. Vui lòng xác nhận doanh nghiệp, chỉ tiêu và kỳ báo cáo.",
                            elapsed_ms=int((time.perf_counter() - started) * 1000), out_lang=out_lang,
                            plan=plan.to_canonical_dict(),
                        ))
                    plan, resolved_by_ticker, ambiguous_resolutions, plan_meta = candidate
        except SecUnavailableWithCacheError as exc:
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=exc.cached_record.get("checked_at"),
                cached_note="SEC issuer directory revalidation failed.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )
        except EdgarClientError as exc:
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=None,
                cached_note=f"SEC EDGAR unavailable ({type(exc).__name__}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )
        except Exception as exc:
            return _finish(self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="internal_planning_error",
                reason_codes=("internal_planning_error",),
                message_en=f"Internal planning error while parsing the question ({type(exc).__name__}).",
                message_vi=f"Lỗi nội bộ khi phân tích câu hỏi ({type(exc).__name__}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                extra={"internal_error_type": type(exc).__name__},
            ))

        if "reserved" in plan_meta:
            res_reserved: IssuerResolution = plan_meta["reserved"]
            return self._abstain_result(
                question=question,
                status="UNSUPPORTED",
                cutoff=cutoff,
                freshness_outcome="reserved_issuer_excluded",
                reason_codes=(res_reserved.reason_code or "pfgc_reserved_for_independent_acceptance",),
                message_en="Performance Food Group (PFGC) is reserved for independent acceptance evaluation and excluded from live SEC discovery.",
                message_vi="Performance Food Group (PFGC) được giữ riêng cho kiểm định độc lập và không thuộc phạm vi truy xuất SEC trực tiếp.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            )

        if ambiguous_resolutions and not resolved_by_ticker:
            amb = ambiguous_resolutions[0]
            opts = "; ".join(f"{m.title} ({m.ticker}, CIK {normalize_cik(m.cik)})" for m in amb.matches)
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="ambiguous_issuer_clarification_required",
                reason_codes=("ambiguous_issuer_clarification_required",),
                message_en=f"Multiple SEC registrants match '{amb.query}'. Please specify a ticker or CIK: {opts}.",
                message_vi=f"Có nhiều doanh nghiệp SEC trùng khớp với '{amb.query}'. Vui lòng chỉ rõ mã cổ phiếu hoặc CIK: {opts}.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                extra={"issuer_candidates": [asdict(m) for m in amb.matches]},
                plan=plan.to_canonical_dict(),
            )

        if not resolved_by_ticker:
            return _finish(self._abstain_result(
                question=question,
                status="UNSUPPORTED",
                cutoff=cutoff,
                freshness_outcome="issuer_not_resolved",
                reason_codes=("company_not_resolved",),
                message_en="Could not identify a unique SEC EDGAR issuer from the question.",
                message_vi="Không thể xác định doanh nghiệp SEC EDGAR duy nhất từ câu hỏi.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            ))

        if selected_source_id is not None and (
            not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", selected_source_id)
            or plan.operation != "lookup" or len(resolved_by_ticker) != 1 or plan.unresolved_entities
            or len(plan.required_cells) != 1 or len(plan.periods) != 1 or plan.periods[0].mode != "explicit"
            or plan.topic or plan.dimensions or plan.definition_basis == "issuer_defined"
            or plan.window_quarters > 1 or not plan.question_fully_accounted
        ):
            return self._abstain_result(
                question=question, status="ABSTAIN", cutoff=cutoff, freshness_outcome="unsupported_pinned_lookup",
                reason_codes=("unsupported_pinned_lookup",),
                message_en="Use one SEC accession, one issuer, one metric and an explicit fiscal period.",
                message_vi="Ch\u1ecdn m\u1ed9t m\u00e3 h\u1ed3 s\u01a1 SEC, m\u1ed9t doanh nghi\u1ec7p, m\u1ed9t ch\u1ec9 ti\u00eau v\u00e0 ghi r\u00f5 k\u1ef3.",
                elapsed_ms=int((time.perf_counter() - started) * 1000), out_lang=out_lang, plan=plan.to_canonical_dict(),
            )

        # PR2: Route explicit two-period single-issuer variance questions BEFORE single-period lookup!
        if (selected_source_id is None and not plan.aggregation and not plan.topic and not plan.dimensions
                and len(plan.metrics) <= 1 and len(plan.periods) <= 2 and len(plan.entities) == 1
                and plan.operation in {"lookup", "compare"} and not plan.requested_currency
                and not plan.requested_form and plan.question_fully_accounted):
            from src.runtime.variance_explainer import (
                VarianceRequest,
                execute_variance_analysis,
                parse_two_period_variance_question,
            )

            default_m = plan.metrics[0] if getattr(plan, "metrics", None) else None
            var_intent = parse_two_period_variance_question(question, default_metric=default_m)
            if var_intent is not None and var_intent.metric_id is not None:
                sole_match = next(iter(resolved_by_ticker.values()))
                return _finish(
                    execute_variance_analysis(
                        VarianceRequest(
                            market="US_SEC",
                            ticker=sole_match.ticker,
                            metric_id=var_intent.metric_id,
                            prior_period=var_intent.prior_period,
                            current_period=var_intent.current_period,
                            scope=var_intent.scope,
                            knowledge_as_of=cutoff.isoformat(),
                            revision_policy="latest_known_by_cutoff",
                            selected_source_id=selected_source_id,
                            require_explanation=var_intent.require_explanation,
                            language=out_lang,
                        ),
                        sec_service=self,
                    )
                )

        def withheld(reason: str, en: str, vi: str) -> dict[str, Any]:
            return self._abstain_result(
                question=question, status="ABSTAIN", cutoff=cutoff, freshness_outcome=reason,
                reason_codes=(reason,), message_en=en, message_vi=vi,
                elapsed_ms=int((time.perf_counter() - started) * 1000), out_lang=out_lang, plan=plan.to_canonical_dict(),
            )

        if plan.aggregation == "cagr":
            from src.runtime.live_sec_planner import DERIVED_METRICS
            if (len(plan.entities) != 1 or len(plan.metrics) != 1 or plan.metrics[0] in DERIVED_METRICS
                    or len(plan.periods) != 2 or len(plan.required_cells) != 2
                    or any(p.mode != "explicit" or p.quarter or p.year_to_date for p in plan.periods)):
                return _finish(withheld("cagr_endpoints_required",
                    "Specify one reported amount for one issuer and two distinct fiscal years.",
                    "Cần một chỉ tiêu tiền tệ của một doanh nghiệp và hai năm tài chính khác nhau để tính CAGR."))

        # A strategy keyword match cannot substantiate the rationale behind numeric differences.
        if plan.topic == "business_strategy" and plan.metrics and not plan.dimensions:
            if (plan.aggregation or plan.accounting_basis != "GAAP" or plan.window_quarters != 1
                    or plan.definition_basis != "standardized"
                    or set(plan.unaccounted_clauses) - {"narrative_topic:business_strategy"}):
                return _finish(withheld("mixed_plan_incomplete", "Please separate the financial and strategy questions.",
                                        "Vui lòng tách câu hỏi về chỉ tiêu tài chính và chiến lược."))
            result = self._execute_metric_plan(
                question=question, plan=plan, resolved_by_ticker=resolved_by_ticker,
                cutoff=cutoff, out_lang=out_lang, started=started, emit=_emit, strategy_requested=True,
            )
            return _finish(self._attach_chart(result, out_lang))

        specialized = plan.topic or plan.dimensions or plan.operation == "disclosure_credit_facility"
        if specialized:
            from src.runtime.dimensional_facts import resolve_dimensional_metric_question
            from src.runtime.narrative_qa import answer_narrative_question
            from src.runtime.question_coverage import combine_question_parts

            parts = []
            for entity in plan.entities:
                issuer = resolved_by_ticker.get(entity)
                for period in plan.periods or (LiveSecPeriodSpec(mode="latest"),):
                    for intent in (*((plan.topic,) if plan.topic else ()), *plan.metrics):
                        label = f"{entity} · {period.fiscal_period or period.mode} · {intent}"
                        selected = tuple(c for c in plan.required_cells if c.issuer_query == entity and c.period == period and c.metric_id == intent)
                        sub = replace(plan, entities=(entity,), periods=(period,), required_cells=selected,
                                      unresolved_entities=(), metrics=() if intent == plan.topic else (intent,),
                                      topic=plan.topic if intent == plan.topic else None)
                        args = dict(question=question, issuer=issuer, cutoff=cutoff, out_lang=out_lang,
                                    started_perf=started, emit=_emit)
                        if issuer is None:
                            result = withheld("issuer_not_resolved", f"Unresolved issuer {entity}.", f"Chưa xác định doanh nghiệp {entity}.")
                        elif plan.operation == "disclosure_credit_facility":
                            result = self._answer_credit_facility_question(
                                question=question, issuer=issuer, cutoff=cutoff, event_date=_extract_event_date(question),
                                out_lang=out_lang, started=started, emit=_emit, plan_dict=sub.to_canonical_dict(),
                            )
                        elif plan.aggregation or plan.accounting_basis != "GAAP" or plan.definition_basis != "standardized":
                            result = withheld("unsupported_scoped_definition", "Requested definition unavailable.", "Chưa xác minh được định nghĩa yêu cầu.")
                        elif intent == plan.topic:
                            if plan.dimensions:
                                result = withheld("narrative_dimension_unverified", "Unverified disclosure scope.", "Chưa xác minh được phạm vi thuyết minh.")
                            else:
                                result = answer_narrative_question(self, plan=sub, **args)
                        elif plan.dimensions:
                            result = resolve_dimensional_metric_question(self, plan=sub, **args)
                        else:
                            result = self._execute_metric_plan(question=question, plan=sub, resolved_by_ticker={entity: issuer},
                                                               cutoff=cutoff, out_lang=out_lang, started=started, emit=_emit)
                        parts.append((label, result))
            if parts:
                return _finish(self._attach_chart(combine_question_parts(plan, parts, language=out_lang), out_lang))
            return _finish(withheld("metric_not_recognized", "Requested measure unavailable.", "Chưa xác định được chỉ tiêu."))

        if plan.definition_basis == "issuer_defined":
            return _finish(self._answer_issuer_fcf(question, plan, resolved_by_ticker, cutoff, out_lang, started))

        if plan.aggregation == "mean_of_ratios" and (len(plan.periods) < 2 or
                any(p.mode != "explicit" or p.year_to_date for p in plan.periods)
                or len({bool(p.quarter) for p in plan.periods}) > 1):
            return _finish(withheld("mean_periods_required", "Specify the fiscal years or quarters to average.",
                                    "Cần xác định các năm hoặc quý tài chính để tính trung bình."))

        if plan.window_quarters > 1 and "ttm_free_cash_flow" not in plan.metrics:
            return _finish(self._abstain_result(
                question=question,
                status="UNSUPPORTED",
                cutoff=cutoff,
                freshness_outcome="multi_quarter_window_required",
                reason_codes=("multi_quarter_window_required", *(plan.unaccounted_clauses or ())),
                message_en=(
                    f"This question requests a {plan.window_quarters}-quarter rolling total/window; "
                    "a single-quarter value was not substituted."
                ),
                message_vi=(
                    f"Câu hỏi này yêu cầu tổng/cửa sổ {plan.window_quarters} quý liên tiếp; "
                    "hệ thống không thay thế bằng số liệu của một quý đơn lẻ."
                ),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            ))

        if not plan.question_fully_accounted:
            return _finish(self._abstain_result(
                question=question,
                status="UNSUPPORTED",
                cutoff=cutoff,
                freshness_outcome="question_not_fully_accounted",
                reason_codes=("question_not_fully_accounted", *(plan.unaccounted_clauses or ())),
                message_en=(
                    "The deterministic lookup did not account for every clause in the question "
                    f"({', '.join(plan.unaccounted_clauses)}); refusing to release an incomplete VERIFIED figure."
                ),
                message_vi=(
                    "Bộ tra cứu chưa bao quát hết mọi yêu cầu trong câu hỏi "
                    f"({', '.join(plan.unaccounted_clauses)}); từ chối gắn nhãn VERIFIED chưa đầy đủ."
                ),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                plan=plan.to_canonical_dict(),
            ))

        # 2. Periodic financial metrics (single or multi-issuer, explicit period or latest)
        if plan.required_cells:
            result = self._execute_metric_plan(
                pinned_accession=selected_source_id,
                question=question,
                plan=plan,
                resolved_by_ticker=resolved_by_ticker,
                cutoff=cutoff,
                out_lang=out_lang,
                started=started,
                emit=_emit,
            )

            return _finish(self._attach_chart(result, out_lang))

        # 3. Dynamic XBRL concept discovery for valid SEC line items not in static alias tables
        from src.runtime.live_sec_planner import is_advisory_question

        advisory_q = is_advisory_question(question)
        if (
            not advisory_q
            and not plan.metrics
            and plan.topic is None
            and plan.scope == "consolidated"
            and plan.accounting_basis == "GAAP"
            and plan.aggregation is None
            and plan.periods
            and any(p.mode in {"explicit", "latest"} for p in plan.periods)
        ):
            from src.runtime.concept_discovery import resolve_discovered_concept_question
            from src.runtime.question_coverage import combine_question_parts

            disc_parts: list[tuple[str, dict[str, Any]]] = []
            for entity in plan.entities:
                issuer = resolved_by_ticker.get(entity)
                if issuer is None:
                    continue
                for period in plan.periods:
                    sub = replace(plan, entities=(entity,), periods=(period,), required_cells=(), unresolved_entities=())
                    disc_res = resolve_discovered_concept_question(
                        self,
                        question=question,
                        plan=sub,
                        issuer=issuer,
                        cutoff=cutoff,
                        out_lang=out_lang,
                        started_perf=started,
                        emit=_emit,
                    )
                    if disc_res is not None:
                        disc_parts.append((f"{entity} · {period.fiscal_period or period.mode}", disc_res))
            if disc_parts:
                return _finish(self._attach_chart(combine_question_parts(plan, disc_parts, language=out_lang), out_lang))

        unsupported_payload = self._abstain_result(
            question=question,
            status="UNSUPPORTED",
            cutoff=cutoff,
            freshness_outcome="unsupported_live_question_route",
            reason_codes=("advisory_request_unsupported",) if advisory_q else ("metric_not_recognized",),
            message_en=(
                "FiSco does not provide buy/sell investment advice or price forecasts."
                if advisory_q
                else "Live SEC mode currently verifies periodic financial statement metrics, peer comparisons, and bounded credit-facility filing disclosures."
            ),
            message_vi=(
                "FiSco không đưa ra khuyến nghị mua/bán cổ phiếu hay dự báo giá."
                if advisory_q
                else "Chế độ Live SEC hiện hỗ trợ các chỉ tiêu báo cáo tài chính định kỳ, so sánh doanh nghiệp cùng ngành và công bố hạn mức tín dụng có giới hạn."
            ),
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            out_lang=out_lang,
            plan=plan.to_canonical_dict(),
        )
        return _finish(
            self._enrich_unsupported_with_decision_support(
                unsupported_payload,
                issuers=list(resolved_by_ticker.values()),
                cutoff=cutoff,
                out_lang=out_lang,
                is_advisory=advisory_q,
            )
        )

    def _enrich_unsupported_with_decision_support(
        self,
        payload: dict[str, Any],
        *,
        issuers: list[IssuerMatch],
        cutoff: date,
        out_lang: str,
        is_advisory: bool,
    ) -> dict[str, Any]:
        """Attach verified multi-year SEC fundamentals, chart, and follow-ups to an UNSUPPORTED response.

        Never alters `status` (remains `UNSUPPORTED`) or verification disposition (0 false VERIFIED).
        """
        if not issuers:
            return payload
        try:
            from src.runtime.advisory_brief import build_decision_support_brief

            brief = build_decision_support_brief(
                self,
                issuers=issuers,
                cutoff=cutoff,
                out_lang=out_lang,
                is_advisory=is_advisory,
            )
        except Exception:
            brief = None
        if not brief:
            return payload
        payload["answer"] = brief["answer_markdown"]
        payload["sources"] = brief["sources"]
        payload["decision_support"] = brief["decision_support"]
        if brief.get("chart_spec"):
            payload["chart_spec"] = brief["chart_spec"]
        return payload

    def _answer_issuer_fcf(self, question, plan, issuers, cutoff, language, started):
        from src.runtime.issuer_fcf import find_issuer_fcf
        from src.runtime.question_coverage import combine_question_parts

        parts = []
        for cp in plan.required_cells:
            issuer = issuers.get(cp.ticker)
            match = None
            if issuer and cp.metric_id == "free_cash_flow" and plan.aggregation is None:
                one = replace(plan, required_cells=(cp,), entities=(cp.issuer_query,), periods=(cp.period,))
                standard = self._execute_metric_plan(question=question, plan=one, resolved_by_ticker={issuer.ticker: issuer},
                                                     cutoff=cutoff, out_lang=language, started=started, emit=lambda _: None)
                if standard["status"] == "VERIFIED":
                    match = find_issuer_fcf(self, issuer, cp.period, standard["cells"][0], cutoff, plan.reporting_basis)
            if match:
                cell, sources = match
                label = "Dòng tiền tự do theo định nghĩa của doanh nghiệp" if language == "vi" else "Issuer-defined free cash flow"
                answer = f"{issuer.ticker} · {cp.period.fiscal_period} · {label} = {cell['display_value']} [1][2][3]"
                part = {"status": "VERIFIED", "cells": [cell], "sources": sources, "answer": answer,
                        "knowledge_as_of": plan.knowledge_as_of, "route": "issuer_fcf", "source_mode": "live_sec",
                        "verification": {"disposition": "VERIFIED", "reason_codes": ["issuer_reconciliation_verified"]}}
            else:
                part = self._abstain_result(
                    question=question, status="ABSTAIN", cutoff=cutoff, freshness_outcome="issuer_reconciliation_required",
                    reason_codes=("issuer_reconciliation_required",), message_en="No verified issuer reconciliation for this period.",
                    message_vi="Chưa xác minh được bảng đối soát của doanh nghiệp cho kỳ này.",
                    elapsed_ms=int((time.perf_counter() - started) * 1000), out_lang=language, plan=plan.to_canonical_dict())
            parts.append((f"{cp.issuer_query} · {cp.period.fiscal_period}", part))
        return self._attach_chart(combine_question_parts(plan, parts, language=language), language)

    @staticmethod
    def _attach_chart(result: dict[str, Any], language: str) -> dict[str, Any]:
        cells = result.get("cells") or []
        if cells:
            from src.runtime.chart_spec import build_declarative_chart_spec

            v_count = sum(c.get("status") == "verified" for c in cells)
            req_count = len(cells)
            cov = result.setdefault("request_coverage", {"verified": v_count, "requested": req_count})
            result.setdefault("verified_cells", int(cov["verified"]))
            result.setdefault("requested_cells", int(cov["requested"]))
            result.setdefault(
                "status_label",
                f"{result.get('status', 'ABSTAIN')} · {cov['verified']}/{cov['requested']} cells",
            )
            result["chart_spec"] = build_declarative_chart_spec(result, language=language)
        return result

    def _resolve_single_metric_operand(
        self,
        *,
        resolver: CompanyFactsResolver,
        metric_id: str,
        period_spec: LiveSecPeriodSpec,
        cutoff: date,
        revision: RevisionPolicy,
        requested_currency: str | None,
        periodic_filings: list[FilingMetadata],
        allowed_accessions: frozenset[str],
        amendment_links: dict[str, dict[str, Any]],
        cache_events: list[dict[str, Any]],
        acquired_filings: dict[str, dict[str, Any]],
        emit: Callable[[ResearchProgress], None],
    ) -> Any:
        from src.runtime.live_sec_metrics import resolve_single_metric_operand

        return resolve_single_metric_operand(
            self,
            resolver=resolver,
            metric_id=metric_id,
            period_spec=period_spec,
            cutoff=cutoff,
            revision=revision,
            requested_currency=requested_currency,
            periodic_filings=periodic_filings,
            allowed_accessions=allowed_accessions,
            amendment_links=amendment_links,
            cache_events=cache_events,
            acquired_filings=acquired_filings,
            emit=emit,
        )

    def _resolve_cell_plan(
        self,
        *,
        cell_plan: LiveSecCellPlan,
        issuer: IssuerMatch,
        resolver: CompanyFactsResolver,
        periodic_filings: list[FilingMetadata],
        allowed_accessions: frozenset[str],
        amendment_links: dict[str, dict[str, Any]],
        cutoff: date,
        cache_events: list[dict[str, Any]],
        acquired_filings: dict[str, dict[str, Any]],
        emit: Callable[[ResearchProgress], None],
    ) -> ResolvedCell:
        from src.runtime.live_sec_metrics import resolve_cell_plan

        return resolve_cell_plan(
            self,
            cell_plan=cell_plan,
            issuer=issuer,
            resolver=resolver,
            periodic_filings=periodic_filings,
            allowed_accessions=allowed_accessions,
            amendment_links=amendment_links,
            cutoff=cutoff,
            cache_events=cache_events,
            acquired_filings=acquired_filings,
            emit=emit,
        )

    def _execute_metric_plan(
        self,
        *,
        question: str,
        plan: LiveSecPlan,
        resolved_by_ticker: dict[str, IssuerMatch],
        cutoff: date,
        out_lang: str,
        started: float,
        emit: Callable[[ResearchProgress], None],
        pinned_accession: str | None = None,
        strategy_requested: bool = False,
    ) -> dict[str, Any]:
        from src.runtime.live_sec_metrics import execute_metric_plan

        return execute_metric_plan(
            self,
            question=question,
            plan=plan,
            resolved_by_ticker=resolved_by_ticker,
            cutoff=cutoff,
            out_lang=out_lang,
            started=started,
            emit=emit,
            pinned_accession=pinned_accession,
            strategy_requested=strategy_requested,
        )

    def _render_verified_cells_answer(
        self,
        *,
        resolved_cells: list[ResolvedCell],
        plan: LiveSecPlan,
        source_id_map: dict[tuple[str, str, str], str],
        sources: list[dict[str, Any]],
        cross_flags: tuple[str, ...],
        ranking_suppressed: bool,
        out_lang: str,
    ) -> str:
        from src.runtime.live_sec_metrics import render_verified_cells_answer

        return render_verified_cells_answer(
            self,
            resolved_cells=resolved_cells,
            plan=plan,
            source_id_map=source_id_map,
            sources=sources,
            cross_flags=cross_flags,
            ranking_suppressed=ranking_suppressed,
            out_lang=out_lang,
        )

    def _answer_credit_facility_question(
        self,
        *,
        question: str,
        issuer: IssuerMatch,
        cutoff: date,
        event_date: date | None,
        out_lang: str,
        started: float,
        emit: Callable[[ResearchProgress], None],
        plan_dict: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from src.runtime.live_sec_credit_and_margin import answer_credit_facility_question

        return answer_credit_facility_question(
            self,
            question=question,
            issuer=issuer,
            cutoff=cutoff,
            event_date=event_date,
            out_lang=out_lang,
            started=started,
            emit=emit,
            plan_dict=plan_dict,
        )

    @staticmethod
    def _abstain_result(
        *,
        question: str,
        status: str,
        cutoff: date,
        freshness_outcome: str,
        reason_codes: tuple[str, ...],
        message_en: str,
        message_vi: str,
        elapsed_ms: int,
        out_lang: str,
        checked_at: str | None = None,
        extra: dict[str, Any] | None = None,
        plan: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        answer_text = message_vi if out_lang == "vi" else message_en
        fp = compute_evidence_fingerprint(
            status=status,
            plan=plan,
            answer=answer_text,
            cells=[],
            sources=[],
            knowledge_as_of=cutoff.isoformat(),
            policy="live_sec",
            revision_policy=None,
        )
        telemetry = {
            "wall_time_ms": elapsed_ms,
            "checked_at": checked_at,
            "freshness_label": freshness_outcome,
            "network_checks": [],
            "cache_events": [],
            "retrieval_calls": 0,
            "tool_calls": 1,
            "llm_calls": 0,
        }
        payload: dict[str, Any] = {
            "status": status,
            "route": "live_sec",
            "source_mode": "live_sec",
            "knowledge_as_of": cutoff.isoformat(),
            "freshness_outcome": freshness_outcome,
            "checked_at": checked_at,
            "selected_accession": None,
            "source_sha256": None,
            "snapshot_id": None,
            "source_capability": "live_sec_edgar",
            "plan": plan,
            "plan_sha256": (
                f"sha256:{hashlib.sha256(canonical_json_bytes(plan)).hexdigest()}"
                if plan is not None
                else None
            ),
            "cells": [],
            "comparability_flags": [],
            "ranking_suppressed": False,
            "evidence_fingerprint": fp,
            "telemetry": telemetry,
            "answer": answer_text,
            "sources": [],
            "coverage": [],
            "coverage_sufficient": False,
            "coverage_issues": reason_codes,
            "calculations": [],
            "verification": {
                "disposition": status,
                "reason_codes": reason_codes,
                "claims": [],
            },
            "attempts": [],
            "scopes": [],
            "usage": {
                "retrieval_calls": 0,
                "tool_calls": 1,
                "llm_calls": 0,
                "wall_time_ms": elapsed_ms,
            },
        }
        if extra:
            payload.update(extra)
        return payload

    def _unavailable_result(
        self,
        *,
        question: str,
        cutoff: date,
        last_checked_at: str | None,
        cached_note: str,
        elapsed_ms: int,
        out_lang: str,
        cached_filing_date: str | None = None,
        plan: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        details = []
        if last_checked_at:
            details.append(f"last successful check: {last_checked_at}")
        if cached_filing_date:
            details.append(f"latest cached filing date: {cached_filing_date}")
        suffix = f" ({'; '.join(details)})" if details else ""
        return self._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="sec_unavailable",
            reason_codes=("sec_unavailable",),
            message_en=f"{cached_note}{suffix}",
            message_vi=f"Không thể kết nối SEC EDGAR để xác nhận dữ liệu mới nhất{suffix}. Không sử dụng số liệu cũ như dữ liệu hiện tại.",
            elapsed_ms=elapsed_ms,
            out_lang=out_lang,
            checked_at=last_checked_at,
            extra={
                "last_checked_at": last_checked_at,
                "cached_filing_date": cached_filing_date,
            },
            plan=plan,
        )

    # --- M7 Eight-Quarter Peer Grid & XLSX Export ---

    def build_peer_grid(
        self,
        issuers: list[str] | tuple[str, ...],
        *,
        kpis: list[str] | tuple[str, ...] | None = None,
        display_quarters: int = 8,
        history_quarters: int = 12,
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        requested_currency: str | None = None,
        fiscal_periods: list[str] | tuple[str, ...] | None = None,
        market: str | None = None,
    ) -> dict[str, Any]:
        """Build a verified multi-issuer 8-quarter (12-quarter history) peer grid."""
        from src.runtime.market_provider import DEFAULT_MARKET, build_peer_grid_from_provider
        from src.runtime.peer_grid import build_peer_grid as _build_peer_grid
        from src.runtime.sec_fact_engine import PEER_GRID_KPIS

        resolved_market = self.require_market(market)
        if resolved_market != DEFAULT_MARKET:
            provider = self.provider_registry.get(resolved_market)
            return build_peer_grid_from_provider(
                provider,
                issuers,
                kpis=tuple(kpis) if kpis else PEER_GRID_KPIS,
                knowledge_as_of=knowledge_as_of,
                revision_policy=revision_policy,
                requested_currency=requested_currency,
                fiscal_periods=fiscal_periods,
            )

        return _build_peer_grid(
            self,
            issuers,
            kpis=tuple(kpis) if kpis else PEER_GRID_KPIS,
            display_quarters=display_quarters,
            history_quarters=history_quarters,
            knowledge_as_of=knowledge_as_of,
            revision_policy=revision_policy,
            requested_currency=requested_currency,
            fiscal_periods=fiscal_periods,
        )

    @staticmethod
    def export_peer_grid_xlsx(
        grid: dict[str, Any],
        output_path: Path | None = None,
        *,
        margin_bridge: dict[str, Any] | None = None,
    ) -> bytes:
        from src.runtime.peer_grid_export import export_peer_grid_xlsx as _export_xlsx

        return _export_xlsx(grid, output_path=output_path, margin_bridge=margin_bridge)

    # --- M12 Auditable Margin-Change Explanation ---

    def explain_margin_change(
        self,
        *,
        question: str | None = None,
        issuer: str | None = None,
        accession: str | None = None,
        metric_id: str | None = None,
        segment_scope: str | None = None,
        period_scope: str | None = None,
        period_label: str | None = None,
        reporting_basis: str | None = None,
        knowledge_as_of: date | str | None = None,
        language: str = "auto",
        policy: str = "lexical",
        context_budget: int = 5,
        rerank_cap: int = 4,
        reviewer_selected_ids: list[str] | None = None,
        embedder: Any | None = None,
        reranker_fn: Any | None = None,
        llm_selector_fn: Any | None = None,
        driver_proposer: Any | None = None,
        allow_neural_models: bool = True,
        force_rerank: bool = False,
        market: str | None = None,
    ) -> dict[str, Any]:
        """Explain why a company's margin changed, by how many basis points, and cite the exact SEC MD&A disclosure."""
        from src.runtime.live_sec_credit_and_margin import explain_margin_change_live

        return explain_margin_change_live(
            self,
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
            context_budget=context_budget,
            rerank_cap=rerank_cap,
            reviewer_selected_ids=reviewer_selected_ids,
            embedder=embedder,
            reranker_fn=reranker_fn,
            llm_selector_fn=llm_selector_fn,
            driver_proposer=driver_proposer,
            allow_neural_models=allow_neural_models,
            force_rerank=force_rerank,
            market=market,
        )

    # --- M8 Watchlists & Filing Monitor ---

    def watchlist_monitor(self, *, poll_interval_seconds: int = 15 * 60) -> Any:
        from src.runtime.watchlist_monitor import WatchlistMonitor

        return WatchlistMonitor(self, poll_interval_seconds=poll_interval_seconds)
