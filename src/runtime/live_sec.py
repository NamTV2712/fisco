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
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.agent.research_progress import ResearchProgress
from src.generation.translation_common import is_vietnamese
from src.ingestion.company_facts import (
    CompanyFactsResolver,
    METRIC_CONCEPTS,
    RevisionKind,
    normalize_cik,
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
    extract_credit_facility_change,
    parse_sec_html_blocks,
    search_html_blocks,
)
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file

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
    ):
        self.root = root
        self.client = client
        self.cache = SourceCache(root / "cache", client)
        self.metadata_ttl_seconds = metadata_ttl_seconds
        self.efts = efts_adapter if efts_adapter is not None else SecEftsAdapter(client)
        self._publish_lock = threading.Lock()
        self.generations_dir = root / "generations"
        self.pointer_path = root / "active_live.json"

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
    ) -> dict[str, Any]:
        """Discover point-in-time SEC filings for any EDGAR issuer (excluding reserved PFGC)."""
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
    ) -> dict[str, Any]:
        """Bounded topical SEC search (EFTS -> official metadata -> official HTML fetch -> explicit locators)."""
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
    ) -> dict[str, Any]:
        """Read verified HTML sections/blocks from one official SEC filing accession."""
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

    # --- End-to-End Live SEC Question Answering (Cisco + PepsiCo + General EDGAR) ---

    def answer_live_question(
        self,
        question: str,
        *,
        knowledge_as_of: date | str | None = None,
        language: str = "auto",
        on_progress: Callable[[ResearchProgress], None] | None = None,
    ) -> dict[str, Any]:
        """Run one financial question directly through live SEC discovery + official evidence verification."""
        started = time.perf_counter()
        cutoff = parse_cutoff_date(knowledge_as_of)
        input_vi = is_vietnamese(question)
        out_lang = ("vi" if input_vi else "en") if language == "auto" else language

        def _emit(stage: ResearchProgress) -> None:
            if on_progress is not None:
                on_progress(stage)

        _emit(ResearchProgress.UNDERSTANDING_QUESTION)
        latest_req = is_latest_requested(question)
        is_credit_facility = bool(_CREDIT_FACILITY_RE.search(question))
        event_date = _extract_event_date(question)

        # 1. Resolve issuer
        _emit(ResearchProgress.IDENTIFYING_REQUIREMENTS)
        candidate_queries = _extract_candidate_issuer_queries(question)
        resolution: IssuerResolution | None = None
        for cand in candidate_queries:
            try:
                res = self.resolve_issuer(cand, force_revalidate=False)
            except SecUnavailableWithCacheError as exc:
                return self._unavailable_result(
                    question=question,
                    cutoff=cutoff,
                    last_checked_at=exc.cached_record.get("checked_at"),
                    cached_note="SEC issuer directory revalidation failed.",
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    out_lang=out_lang,
                )
            except (EdgarClientError, Exception) as exc:
                return self._unavailable_result(
                    question=question,
                    cutoff=cutoff,
                    last_checked_at=None,
                    cached_note=f"SEC EDGAR unavailable ({type(exc).__name__}).",
                    elapsed_ms=int((time.perf_counter() - started) * 1000),
                    out_lang=out_lang,
                )
            if res.status in {"resolved", "ambiguous", "reserved"}:
                resolution = res
                break

        if resolution is None or resolution.status == "not_found":
            return self._abstain_result(
                question=question,
                status="UNSUPPORTED",
                cutoff=cutoff,
                freshness_outcome="issuer_not_resolved",
                reason_codes=("company_not_resolved",),
                message_en="Could not identify a unique SEC EDGAR issuer from the question.",
                message_vi="Không thể xác định doanh nghiệp SEC EDGAR duy nhất từ câu hỏi.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )

        if resolution.status == "reserved":
            return self._abstain_result(
                question=question,
                status="UNSUPPORTED",
                cutoff=cutoff,
                freshness_outcome="reserved_issuer_excluded",
                reason_codes=(resolution.reason_code or "pfgc_reserved_for_independent_acceptance",),
                message_en="Performance Food Group (PFGC) is reserved for independent acceptance evaluation and excluded from live SEC discovery.",
                message_vi="Performance Food Group (PFGC) được giữ riêng cho kiểm định độc lập và không thuộc phạm vi truy xuất SEC trực tiếp.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )

        if resolution.status == "ambiguous" or resolution.match is None:
            opts = "; ".join(f"{m.title} ({m.ticker}, CIK {normalize_cik(m.cik)})" for m in resolution.matches)
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="ambiguous_issuer_clarification_required",
                reason_codes=("ambiguous_issuer_clarification_required",),
                message_en=f"Multiple SEC registrants match '{resolution.query}'. Please specify a ticker or CIK: {opts}.",
                message_vi=f"Có nhiều doanh nghiệp SEC trùng khớp với '{resolution.query}'. Vui lòng chỉ rõ mã cổ phiếu hoặc CIK: {opts}.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                extra={"issuer_candidates": [asdict(m) for m in resolution.matches]},
            )

        issuer = resolution.match

        # 2. Topical 8-K credit-facility route (e.g., PepsiCo May 26, 2023 five-year credit facility increase)
        if is_credit_facility:
            return self._answer_credit_facility_question(
                question=question,
                issuer=issuer,
                cutoff=cutoff,
                event_date=event_date,
                out_lang=out_lang,
                started=started,
                emit=_emit,
            )

        # 3. Latest periodic financial statement metric route (e.g., Cisco latest reported total assets)
        detected_metric: tuple[str, str, str] | None = None
        for metric_id, label_en, label_vi, pat in _LIVE_METRIC_PATTERNS:
            if pat.search(question):
                detected_metric = (metric_id, label_en, label_vi)
                break

        if detected_metric is not None and detected_metric[0] in METRIC_CONCEPTS:
            return self._answer_latest_periodic_metric(
                question=question,
                issuer=issuer,
                metric_id=detected_metric[0],
                label_en=detected_metric[1],
                label_vi=detected_metric[2],
                cutoff=cutoff,
                force_revalidate=latest_req,
                out_lang=out_lang,
                started=started,
                emit=_emit,
            )

        return self._abstain_result(
            question=question,
            status="UNSUPPORTED",
            cutoff=cutoff,
            freshness_outcome="unsupported_live_question_route",
            reason_codes=("metric_not_recognized",),
            message_en="Live SEC mode currently verifies periodic financial statement metrics and bounded credit-facility filing disclosures.",
            message_vi="Chế độ Live SEC hiện hỗ trợ các chỉ tiêu báo cáo tài chính định kỳ và công bố hạn mức tín dụng có giới hạn.",
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            out_lang=out_lang,
        )

    def _answer_latest_periodic_metric(
        self,
        *,
        question: str,
        issuer: IssuerMatch,
        metric_id: str,
        label_en: str,
        label_vi: str,
        cutoff: date,
        force_revalidate: bool,
        out_lang: str,
        started: float,
        emit: Callable[[ResearchProgress], None],
    ) -> dict[str, Any]:
        emit(ResearchProgress.CHECKING_SEC)
        try:
            sub_payload, sub_rec, hist_tables, _ = self._load_submissions(
                issuer.cik,
                force_revalidate=force_revalidate,
                knowledge_as_of=cutoff,
            )
            facts_payload, facts_rec = self._load_company_facts(
                issuer.cik,
                force_revalidate=force_revalidate,
            )
        except SecUnavailableWithCacheError as exc:
            # Show last successful check and cached filing date honestly without claiming figures are current.
            cached_filing_date = None
            try:
                cached_sub = json.loads(exc.cached_path.read_text(encoding="utf-8"))
                dates = cached_sub.get("filings", {}).get("recent", {}).get("filingDate") or []
                if dates:
                    cached_filing_date = max(d for d in dates if d <= cutoff.isoformat())
            except Exception:
                pass
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=exc.cached_record.get("checked_at"),
                cached_filing_date=cached_filing_date,
                cached_note="SEC EDGAR could not be revalidated; cached filing figures are not asserted as current.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )
        except (EdgarClientError, Exception) as exc:
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=None,
                cached_note=f"SEC EDGAR is unavailable ({type(exc).__name__}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )

        checked_at = sub_rec.get("checked_at") or datetime.now(UTC).isoformat()

        # Periodic filings ONLY (10-K, 10-Q, /A) — a newer unrelated 8-K must NEVER supersede a periodic balance sheet!
        periodic_filings = discover_filings(
            sub_payload,
            cik=issuer.cik,
            ticker=issuer.ticker,
            cutoff=cutoff,
            forms=PERIODIC_FORMS,
            first_filed=None,
            historical_tables=hist_tables,
        )
        if not periodic_filings:
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="no_periodic_filing_on_or_before_cutoff",
                reason_codes=("no_filing_on_or_before_cutoff",),
                message_en=f"No periodic 10-K or 10-Q filing for {issuer.title} was filed on or before {cutoff.isoformat()}.",
                message_vi=f"Không có báo cáo định kỳ 10-K hoặc 10-Q nào của {issuer.title} được nộp trước hoặc vào ngày {cutoff.isoformat()}.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                checked_at=checked_at,
            )

        links = revision_links(periodic_filings)
        report_dates = {f.accession_number: f.report_date for f in periodic_filings if f.report_date}
        allowed_accessions = frozenset(f.accession_number for f in periodic_filings)

        emit(ResearchProgress.SEARCHING_STRUCTURED_FACTS)
        resolver = CompanyFactsResolver(
            facts_payload,
            expected_cik=issuer.cik,
            report_dates=report_dates,
        )
        resolution = resolver.resolve_latest(
            metric_id,
            knowledge_as_of=cutoff,
            form_types=("10-K", "10-Q", "10-K/A", "10-Q/A"),
            allowed_accessions=allowed_accessions,
        )
        if resolution.fact is None:
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="structured_fact_unresolved",
                reason_codes=(resolution.reason,),
                message_en=f"Could not verify {label_en} for {issuer.title} as of {cutoff.isoformat()} ({resolution.reason}).",
                message_vi=f"Không thể xác minh {label_vi} của {issuer.title} tính đến ngày {cutoff.isoformat()} ({resolution.reason}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                checked_at=checked_at,
            )

        fact = resolution.fact
        selected_meta = next((f for f in periodic_filings if f.accession_number == fact.provenance.accession), None)
        if selected_meta is None:
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="accession_metadata_missing",
                reason_codes=("accession_metadata_missing",),
                message_en=f"Selected accession {fact.provenance.accession} is absent from verified submissions metadata.",
                message_vi=f"Hồ sơ {fact.provenance.accession} không tồn tại trong siêu dữ liệu SEC đã xác minh.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                checked_at=checked_at,
            )

        # Check amendment ambiguity explicitly.
        amendment_info = links.get(selected_meta.accession_number)
        if selected_meta.form_type.endswith("/A") and amendment_info and amendment_info.get("status") == "AMBIGUOUS_MULTIPLE_ORIGINALS":
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="ambiguous_amendment",
                reason_codes=("ambiguous_amendment",),
                message_en=(
                    f"Amendment {selected_meta.accession_number} ({selected_meta.form_type}) matches multiple prior filings "
                    f"for period ending {selected_meta.report_date}; withholding until amendment scope is resolved."
                ),
                message_vi=(
                    f"Báo cáo sửa đổi {selected_meta.accession_number} ({selected_meta.form_type}) khớp với nhiều hồ sơ gốc; "
                    f"tạm dừng trả lời do phạm vi sửa đổi chưa rõ ràng."
                ),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                checked_at=checked_at,
            )

        # Acquire official primary HTML filing & stage atomic generation snapshot so app/CLI/MCP share exact source hash.
        emit(ResearchProgress.ACQUIRING_FILING)
        try:
            html_bytes, doc_rec, official_url = self._acquire_filing_document(selected_meta)
        except Exception as exc:
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=checked_at,
                cached_note=f"Could not acquire official filing HTML ({type(exc).__name__}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )

        emit(ResearchProgress.INDEXING_FILING)
        html_blocks = parse_sec_html_blocks(
            html_bytes,
            accession=selected_meta.accession_number,
            form=selected_meta.form_type,
            filing_date=selected_meta.filing_date,
            report_date=selected_meta.report_date,
            official_url=official_url,
            content_sha256=doc_rec["sha256"],
            checked_at=doc_rec.get("checked_at") or checked_at,
        )
        matched_html = search_html_blocks(html_blocks, f"{label_en} balance sheet", max_blocks=1)
        html_loc = matched_html[0] if matched_html else (html_blocks[0] if html_blocks else None)

        snap = self.publish_snapshot(
            issuer=issuer,
            knowledge_as_of=cutoff,
            checked_at=checked_at,
            filings=[{
                "accession": selected_meta.accession_number,
                "form": selected_meta.form_type,
                "filing_date": selected_meta.filing_date,
                "report_date": selected_meta.report_date,
                "document": selected_meta.primary_document,
                "official_url": official_url,
                "content_sha256": doc_rec["sha256"],
                "amendment_relationship": amendment_info,
            }],
            company_facts_record=facts_rec,
            submissions_record=sub_rec,
        )

        emit(ResearchProgress.CHECKING_CLAIMS)
        human_amount = _format_usd_human(fact.value) if fact.currency == "USD" else f"{fact.currency} {fact.value:,}"
        amend_note_en = ""
        amend_note_vi = ""
        if fact.provenance.revision_kind == RevisionKind.AMENDMENT and fact.provenance.original_accession != fact.provenance.accession:
            orig_row = fact.provenance.history[0] if fact.provenance.history else None
            orig_val = _format_usd_human(Decimal(orig_row.raw_value)) if orig_row else "prior reported value"
            amend_note_en = (
                f" This {selected_meta.form_type} amended original accession {fact.provenance.original_accession}"
                f" (originally {orig_val})."
            )
            amend_note_vi = (
                f" Báo cáo {selected_meta.form_type} này sửa đổi hồ sơ gốc {fact.provenance.original_accession}"
                f" (giá trị ban đầu {orig_val})."
            )

        if out_lang == "vi":
            answer_text = (
                f"{label_vi.capitalize()} mới nhất được báo cáo của {issuer.title} tính đến "
                f"{_format_vietnamese_date(fact.provenance.period_end)} là {human_amount} "
                f"(theo Form {selected_meta.form_type} nộp ngày {selected_meta.filing_date}, "
                f"mã hồ sơ {selected_meta.accession_number}).{amend_note_vi} [Source 1]"
            )
        else:
            answer_text = (
                f"{issuer.title}'s latest reported {label_en} as of {_format_english_date(fact.provenance.period_end)} "
                f"was {human_amount}, reported in Form {selected_meta.form_type} filed on {selected_meta.filing_date} "
                f"(accession {selected_meta.accession_number}).{amend_note_en} [Source 1]"
            )

        source_xbrl = {
            "id": "live_xbrl_1",
            "citation": 1,
            "company": issuer.title,
            "document": f"{issuer.ticker}_{selected_meta.form_type}_{selected_meta.filing_date}",
            "type": "xbrl_fact",
            "locator_type": "xbrl_fact",
            "form": selected_meta.form_type,
            "page": None,
            "period": fact.fiscal_period,
            "filed": selected_meta.filing_date,
            "section": html_loc.section_heading if html_loc else f"Form {selected_meta.form_type}",
            "section_path": None,
            "quoted_span": html_loc.quoted_span if html_loc else None,
            "metric": label_en,
            "value": human_amount,
            "raw_value": fact.raw_value,
            "unit": fact.currency,
            "original_scale": None,
            "table_title": None,
            "row_label": html_loc.row_label if html_loc else None,
            "row_group": None,
            "table_row": html_loc.table_row if html_loc else None,
            "table_column": html_loc.table_column if html_loc else None,
            "unit_source_page": None,
            "url": official_url,
            "accession": selected_meta.accession_number,
            "original_accession": fact.provenance.original_accession,
            "revision": str(fact.provenance.revision_kind),
            "revision_policy": str(fact.provenance.revision_policy),
            "tag": fact.provenance.tag,
            "start": fact.provenance.period_start,
            "end": fact.provenance.period_end,
            "facts_url": fact.provenance.company_facts_url,
            "content_sha256": doc_rec["sha256"],
            "checked_at": checked_at,
        }

        emit(ResearchProgress.CLAIM_CHECKS_COMPLETE)
        emit(ResearchProgress.FINALIZING_ANSWER)
        return {
            "status": "VERIFIED",
            "route": "live_sec_xbrl",
            "source_mode": "live_sec",
            "knowledge_as_of": cutoff.isoformat(),
            "freshness_outcome": "revalidated_live_sec" if force_revalidate else "fresh_live_sec",
            "checked_at": checked_at,
            "selected_accession": selected_meta.accession_number,
            "original_accession": fact.provenance.original_accession,
            "source_sha256": doc_rec["sha256"],
            "snapshot_id": snap["snapshot_id"],
            "source_capability": "live_sec_edgar",
            "answer": answer_text,
            "sources": [source_xbrl],
            "coverage": [{
                "id": "req_live_1",
                "company": issuer.title,
                "metric": label_en,
                "period": fact.fiscal_period,
                "status": "found",
                "reason": None,
                "source_ids": ["live_xbrl_1"],
            }],
            "coverage_sufficient": True,
            "coverage_issues": (),
            "calculations": [],
            "verification": {
                "disposition": "VERIFIED",
                "reason_codes": ("all_claims_supported", "numeric_claim_matches_cited_fact"),
                "claims": [{
                    "id": "claim_live_1",
                    "statement": answer_text,
                    "status": "SUPPORTED",
                    "type": "numeric",
                    "citation_status": "VALID",
                    "source_ids": ["live_xbrl_1"],
                    "requirement_ids": ["req_live_1"],
                    "calculation_id": None,
                    "reason_codes": ("numeric_claim_matches_cited_fact",),
                }],
            },
            "attempts": [{
                "stage": "Live SEC EDGAR",
                "status": "succeeded",
                "searches": 1,
                "tools": 3,
                "candidates": len(periodic_filings),
                "issues": [],
            }],
            "scopes": [{
                "company": issuer.title,
                "metric": label_en,
                "period": fact.fiscal_period,
                "availability": "live_sec",
                "documents": 1,
            }],
            "usage": {
                "retrieval_calls": 0,
                "tool_calls": 3,
                "llm_calls": 0,
                "wall_time_ms": int((time.perf_counter() - started) * 1000),
            },
        }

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
    ) -> dict[str, Any]:
        emit(ResearchProgress.CHECKING_SEC)
        if event_date is not None and event_date > cutoff:
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="event_after_knowledge_cutoff",
                reason_codes=("no_filing_on_or_before_cutoff",),
                message_en=f"The requested event date {event_date.isoformat()} is after the knowledge cutoff {cutoff.isoformat()}.",
                message_vi=f"Ngày sự kiện {event_date.isoformat()} nằm sau mốc thông tin {cutoff.isoformat()}.",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )

        start_window = (event_date - timedelta(days=7)) if event_date is not None else date(cutoff.year - 2, 1, 1)
        end_window = min(cutoff, event_date + timedelta(days=30)) if event_date is not None else cutoff
        qualifier = (
            r"five[- ]year" if _FIVE_YEAR_RE.search(question)
            else r"364[- ]day" if _364_DAY_RE.search(question)
            else None
        )
        efts_query = '"five-year credit agreement"' if qualifier == r"five[- ]year" else '"credit agreement"'

        emit(ResearchProgress.ACQUIRING_FILING)
        try:
            search_res = self.search_evidence(
                issuer.ticker,
                efts_query,
                forms=("8-K", "8-K/A", "10-Q", "10-K"),
                knowledge_as_of=end_window,
                start_date=start_window,
                max_accessions=MAX_QUESTION_ACCESSIONS,
                max_exhibits=MAX_QUESTION_EXHIBITS,
                max_blocks_per_filing=20,
            )
        except (EdgarClientError, Exception) as exc:
            return self._unavailable_result(
                question=question,
                cutoff=cutoff,
                last_checked_at=None,
                cached_note=f"SEC EDGAR search failed ({type(exc).__name__}).",
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
            )

        checked_at = search_res.get("checked_at") or datetime.now(UTC).isoformat()
        acquired = search_res.get("filings_acquired") or []
        if not acquired:
            return self._abstain_result(
                question=question,
                status="ABSTAIN",
                cutoff=cutoff,
                freshness_outcome="no_filing_on_or_before_cutoff",
                reason_codes=("no_filing_on_or_before_cutoff",),
                message_en=(
                    f"No {issuer.title} filing disclosing a credit facility update was filed on or before "
                    f"{cutoff.isoformat()} within the search window."
                ),
                message_vi=(
                    f"Không tìm thấy hồ sơ SEC nào của {issuer.title} công bố điều chỉnh hạn mức tín dụng "
                    f"nộp trước hoặc vào ngày {cutoff.isoformat()}."
                ),
                elapsed_ms=int((time.perf_counter() - started) * 1000),
                out_lang=out_lang,
                checked_at=checked_at,
            )

        emit(ResearchProgress.INDEXING_FILING)
        target_iso = event_date.isoformat() if event_date else None
        for filing_info in acquired:
            blob_sha = filing_info["content_sha256"]
            blob_path = self.cache.root / "sha256" / f"{blob_sha[7:]}.blob"
            html_bytes = blob_path.read_bytes()
            blocks = parse_sec_html_blocks(
                html_bytes,
                accession=filing_info["accession"],
                form=filing_info["form"],
                filing_date=filing_info["filing_date"],
                report_date=filing_info["report_date"],
                official_url=filing_info["official_url"],
                content_sha256=blob_sha,
                checked_at=checked_at,
            )
            extracted = extract_credit_facility_change(
                blocks,
                target_date=target_iso,
                facility_qualifier=qualifier,
            )
            if extracted is None:
                continue

            emit(ResearchProgress.CALCULATIONS_VERIFIED)
            emit(ResearchProgress.CHECKING_CLAIMS)
            increase_human = _format_usd_human(extracted.increase_usd)
            old_human = _format_usd_human(extracted.old_commitment_usd)
            new_human = _format_usd_human(extracted.new_commitment_usd)
            eff_date = extracted.effective_date or filing_info["report_date"]

            if out_lang == "vi":
                answer_text = (
                    f"Vào {_format_vietnamese_date(eff_date)}, {issuer.title} đã tăng hạn mức tín dụng cam kết "
                    f"({extracted.facility_name}) thêm {increase_human} (từ {old_human} lên {new_human}), "
                    f"theo Form {filing_info['form']} nộp ngày {filing_info['filing_date']} "
                    f"(mã hồ sơ {filing_info['accession']}). [Source 1]"
                )
            else:
                answer_text = (
                    f"On {_format_english_date(eff_date)}, {issuer.title} increased its {extracted.facility_name} "
                    f"committed borrowing capacity by {increase_human}, from {old_human} ({extracted.old_raw}) "
                    f"to {new_human} ({extracted.new_raw}), as disclosed in Form {filing_info['form']} "
                    f"filed on {filing_info['filing_date']} (accession {filing_info['accession']}, "
                    f"{extracted.source_block.section_heading}). [Source 1]"
                )

            cit = extracted.source_block.to_citation_dict()
            source_html = {
                "id": "live_html_1",
                "citation": 1,
                "company": issuer.title,
                "document": f"{issuer.ticker}_{filing_info['form']}_{filing_info['filing_date']}",
                "type": "html_disclosure",
                "locator_type": cit["locator_type"],
                "block_id": cit["block_id"],
                "form": filing_info["form"],
                "page": None,
                "period": eff_date,
                "filed": filing_info["filing_date"],
                "section": cit["section"],
                "section_path": None,
                "quoted_span": cit["quoted_span"],
                "metric": "credit_facility_commitment_change",
                "value": increase_human,
                "unit": extracted.currency,
                "original_scale": None,
                "table_title": None,
                "row_label": cit["row_label"],
                "row_group": None,
                "table_row": cit["table_row"],
                "table_column": cit["table_column"],
                "unit_source_page": None,
                "url": filing_info["official_url"],
                "accession": filing_info["accession"],
                "revision": None,
                "revision_policy": None,
                "tag": None,
                "start": None,
                "end": eff_date,
                "facts_url": None,
                "content_sha256": blob_sha,
                "checked_at": checked_at,
            }

            emit(ResearchProgress.CLAIM_CHECKS_COMPLETE)
            emit(ResearchProgress.FINALIZING_ANSWER)
            return {
                "status": "VERIFIED",
                "route": "live_sec_disclosure",
                "source_mode": "live_sec",
                "knowledge_as_of": cutoff.isoformat(),
                "freshness_outcome": "acquired_live_sec_filing",
                "checked_at": checked_at,
                "selected_accession": filing_info["accession"],
                "source_sha256": blob_sha,
                "snapshot_id": search_res.get("snapshot_id"),
                "source_capability": "live_sec_edgar",
                "answer": answer_text,
                "sources": [source_html],
                "coverage": [{
                    "id": "req_cf_1",
                    "company": issuer.title,
                    "metric": "credit facility commitment increase",
                    "period": eff_date,
                    "status": "found",
                    "reason": None,
                    "source_ids": ["live_html_1"],
                }],
                "coverage_sufficient": True,
                "coverage_issues": (),
                "calculations": [{
                    "id": "calc_cf_1",
                    "operation": "difference",
                    "formula": f"{extracted.new_commitment_usd} - {extracted.old_commitment_usd}",
                    "result": str(extracted.increase_usd),
                    "unit": "USD",
                    "period": eff_date,
                    "status": "VERIFIED",
                    "rounding": "exact_decimal",
                    "inputs": [
                        {"value": str(extracted.new_commitment_usd), "source_id": "live_html_1"},
                        {"value": str(extracted.old_commitment_usd), "source_id": "live_html_1"},
                    ],
                }],
                "verification": {
                    "disposition": "VERIFIED",
                    "reason_codes": ("all_claims_supported", "numeric_claim_matches_cited_fact"),
                    "claims": [{
                        "id": "claim_cf_1",
                        "statement": answer_text,
                        "status": "SUPPORTED",
                        "type": "calculated",
                        "citation_status": "VALID",
                        "source_ids": ["live_html_1"],
                        "requirement_ids": ["req_cf_1"],
                        "calculation_id": "calc_cf_1",
                        "reason_codes": ("numeric_claim_matches_cited_fact",),
                    }],
                },
                "attempts": [{
                    "stage": "Live SEC Disclosure Search",
                    "status": "succeeded",
                    "searches": 1,
                    "tools": 2 + len(acquired),
                    "candidates": search_res.get("candidates_inspected", len(acquired)),
                    "issues": [],
                }],
                "scopes": [{
                    "company": issuer.title,
                    "metric": "credit facility commitment increase",
                    "period": eff_date,
                    "availability": "live_sec",
                    "documents": len(acquired),
                }],
                "usage": {
                    "retrieval_calls": 0,
                    "tool_calls": 2 + len(acquired),
                    "llm_calls": 0,
                    "wall_time_ms": int((time.perf_counter() - started) * 1000),
                },
            }

        return self._abstain_result(
            question=question,
            status="ABSTAIN",
            cutoff=cutoff,
            freshness_outcome="disclosure_not_verified_within_budget",
            reason_codes=("credit_facility_change_not_found_in_acquired_filings",),
            message_en=(
                f"Inspected {len(acquired)} official {issuer.title} filing(s) up to {cutoff.isoformat()} "
                f"without finding both prior and new committed borrowing capacities for the requested date."
            ),
            message_vi=(
                f"Đã kiểm tra {len(acquired)} hồ sơ SEC chính thức của {issuer.title} đến ngày {cutoff.isoformat()} "
                f"nhưng không tìm thấy đủ hạn mức tín dụng cam kết cũ và mới cho ngày yêu cầu."
            ),
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            out_lang=out_lang,
            checked_at=checked_at,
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
    ) -> dict[str, Any]:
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
            "answer": message_vi if out_lang == "vi" else message_en,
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
        )
