"""Top-50 Famous Vietnam Listed Companies Official HOSE PDF Catalog & On-Demand SHA-256 Fetcher.

Covers VN30 + 20 major HOSE leaders (50 companies total, 147 official audited consolidated
PDF filings across FY2023–FY2025 hosted on `staticfile.hsx.vn`, indexed via F-Fin CC BY 4.0).

Design principles aligned with FiSco:
1. Laptop-friendly storage: only the ~92 KB JSON catalog lives in Git; PDFs (~6–12 MB each)
   are downloaded strictly on demand into `.local/vn-pilot/raw/<sha256>.pdf` and reused offline.
2. Zero false VERIFIED: every downloaded PDF passes atomic SHA-256 storage, `%PDF` validation,
   page counting, and authentic HOSE publication-date binding (`published_on_vn`) before entering
   FiSco's 4-tier verification pipeline (`VnTableExtractor` + `VnNoteTableParser` + Hybrid RRF).
3. Offline-safe: loading the catalog never performs network I/O; network fetch only runs when
   explicitly invoked via `ensure_top50_filing_cached(...)` or `auto_fetch_top50=True`.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from src.ingestion.vn_pdf_store import (
    VN_TIMEZONE,
    VnDisclosureEvent,
    VnDocumentVersion,
    VnPilotCache,
    _default_vn_regime,
    sha256_hex_file,
    validated_pdf_page_count,
)

DEFAULT_VN_TOP50_CATALOG_PATH = Path("docs/examples/vn_top50_catalog.json")


@dataclass(frozen=True)
class VnTop50FilingEntry:
    ticker: str
    company_name: str
    sector: str
    venue: str
    basket: str
    fiscal_year: int
    period_end: str
    published_on_vn: str | None
    pdf_url: str
    source_host: str
    scope: str = "consolidated"
    assurance_status: str = "audited"
    document_kind: str = "annual_audited_financial_statements"

    @property
    def source_id(self) -> str:
        return f"{self.ticker}_FY{self.fiscal_year}_HOSE_AUDITED"

    @property
    def accounting_regime(self) -> str:
        if self.sector == "banking":
            return "VAS-TT49"
        if self.sector == "securities":
            return "VAS-TT210-TT334"
        return "VAS-TT99" if self.fiscal_year >= 2026 else "VAS-TT200"

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "source_id": self.source_id,
            "accounting_regime": self.accounting_regime,
        }


@dataclass(frozen=True)
class VnTop50Company:
    rank: int
    ticker: str
    name: str
    industry_vi: str
    venue: str
    basket: str
    sector: str
    regime_2024: str
    aliases: tuple[str, ...]
    filings: tuple[VnTop50FilingEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "ticker": self.ticker,
            "name": self.name,
            "industry_vi": self.industry_vi,
            "venue": self.venue,
            "basket": self.basket,
            "sector": self.sector,
            "regime_2024": self.regime_2024,
            "aliases": list(self.aliases),
            "filings": [f.to_dict() for f in self.filings],
        }


@lru_cache(maxsize=4)
def _load_catalog_cached(resolved_path: str) -> tuple[VnTop50Company, ...]:
    path = Path(resolved_path)
    if not path.is_file():
        return ()
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: list[VnTop50Company] = []
    for item in raw.get("companies", []):
        ticker = str(item.get("ticker") or "").strip().upper()
        if not ticker:
            continue
        name = str(item.get("name") or ticker).strip()
        sector = str(item.get("sector") or "corporate").strip()
        venue = str(item.get("venue") or "HOSE").strip().upper()
        basket = str(item.get("basket") or "VN100_LEADER").strip()
        filings: list[VnTop50FilingEntry] = []
        for f in item.get("filings", []):
            pdf_url = str(f.get("pdf_url") or "").strip()
            if not pdf_url:
                continue
            fy = int(f.get("fiscal_year") or 0)
            filings.append(
                VnTop50FilingEntry(
                    ticker=ticker,
                    company_name=name,
                    sector=sector,
                    venue=venue,
                    basket=basket,
                    fiscal_year=fy,
                    period_end=str(f.get("period_end") or f"{fy}-12-31"),
                    published_on_vn=str(f.get("published_on_vn")).strip() if f.get("published_on_vn") else None,
                    pdf_url=pdf_url,
                    source_host=str(f.get("source_host") or "HOSE"),
                    scope=str(f.get("scope") or "consolidated"),
                    assurance_status=str(f.get("assurance_status") or "audited"),
                    document_kind=str(f.get("document_kind") or "annual_audited_financial_statements"),
                )
            )
        filings.sort(key=lambda e: e.fiscal_year, reverse=True)
        out.append(
            VnTop50Company(
                rank=int(item.get("rank") or len(out) + 1),
                ticker=ticker,
                name=name,
                industry_vi=str(item.get("industry_vi") or "").strip(),
                venue=venue,
                basket=basket,
                sector=sector,
                regime_2024=str(item.get("regime_2024") or _default_vn_regime(ticker, "2024-12-31")),
                aliases=tuple(str(a).strip().casefold() for a in item.get("aliases", (ticker.lower(),)) if str(a).strip()),
                filings=tuple(filings),
            )
        )
    return tuple(out)


def load_vn_top50_catalog(
    catalog_path: Path = DEFAULT_VN_TOP50_CATALOG_PATH,
) -> tuple[VnTop50Company, ...]:
    """Load the Top-50 Vietnam official HOSE catalog from disk (cached, zero network calls)."""
    return _load_catalog_cached(str(Path(catalog_path).resolve()))


def build_top50_issuer_directory(
    catalog_path: Path = DEFAULT_VN_TOP50_CATALOG_PATH,
) -> dict[str, dict[str, Any]]:
    """Return issuer directory entries compatible with `VietnamVasProvider.VN_ISSUER_DIRECTORY`."""
    directory: dict[str, dict[str, Any]] = {}
    for co in load_vn_top50_catalog(catalog_path):
        directory[co.ticker] = {
            "name": co.name,
            "aliases": co.aliases,
            "venue": co.venue,
            "sector": co.sector,
            "industry_vi": co.industry_vi,
            "basket": co.basket,
            "rank": co.rank,
            "regime_2024": co.regime_2024,
        }
    return directory


def get_top50_company(
    ticker: str,
    *,
    catalog_path: Path = DEFAULT_VN_TOP50_CATALOG_PATH,
) -> VnTop50Company | None:
    t = (ticker or "").strip().upper()
    for co in load_vn_top50_catalog(catalog_path):
        if co.ticker == t:
            return co
    return None


def find_top50_filing(
    ticker: str,
    *,
    fiscal_year: int | None = None,
    cutoff_iso: str | None = None,
    catalog_path: Path = DEFAULT_VN_TOP50_CATALOG_PATH,
) -> VnTop50FilingEntry | None:
    """Find the best matching official HOSE audited consolidated filing for a Top-50 ticker."""
    co = get_top50_company(ticker, catalog_path=catalog_path)
    if co is None:
        return None
    candidates = list(co.filings)
    if fiscal_year is not None:
        candidates = [f for f in candidates if f.fiscal_year == fiscal_year]
    if cutoff_iso:
        candidates = [f for f in candidates if f.published_on_vn is None or f.published_on_vn <= cutoff_iso]
    if not candidates:
        return None
    candidates.sort(key=lambda f: (f.fiscal_year, f.published_on_vn or ""), reverse=True)
    return candidates[0]


def find_top50_filing_by_source_id(
    source_id: str,
    *,
    catalog_path: Path = DEFAULT_VN_TOP50_CATALOG_PATH,
) -> VnTop50FilingEntry | None:
    sid = (source_id or "").strip().upper()
    for co in load_vn_top50_catalog(catalog_path):
        for f in co.filings:
            if f.source_id.upper() == sid:
                return f
    return None


def ensure_top50_filing_cached(
    cache: VnPilotCache,
    entry: VnTop50FilingEntry,
    *,
    timeout: float = 60.0,
    session: Any | None = None,
) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
    """Download one official Top-50 HOSE PDF on-demand into atomic SHA-256 cache and register it."""
    existing_ver = cache.get_version_by_source_id(entry.source_id)
    if existing_ver is not None:
        existing_path = cache.cached_pdf_path(existing_ver)
        existing_ev = cache.get_event(existing_ver.event_id)
        if existing_path is not None and existing_ev is not None:
            if existing_ver.content_sha256 and sha256_hex_file(existing_path) != existing_ver.content_sha256:
                raise ValueError(f"Cached PDF SHA-256 mismatch for {entry.source_id}")
            return existing_ev, existing_ver, existing_path

    http = session or requests
    resp = http.get(
        entry.pdf_url,
        timeout=timeout,
        headers={"User-Agent": "Mozilla/5.0 (compatible; FiSco-VN/1.0)"},
    )
    resp.raise_for_status()
    pdf_bytes = resp.content
    try:
        n_pages = validated_pdf_page_count(pdf_bytes)
    except ValueError as exc:
        # Some official annual reports exceed pypdf's page-tree depth.
        # Keep its limits for uploads and use the extraction reader here only.
        from pypdf.errors import LimitReachedError

        if not isinstance(exc.__cause__, LimitReachedError):
            raise
        import pypdfium2 as pdfium

        try:
            with pdfium.PdfDocument(pdf_bytes) as document:
                n_pages = len(document)
                if n_pages < 1:
                    raise ValueError("Empty PDF")
                for page_num in (0, n_pages - 1):
                    document[page_num].close()
        except Exception as error:
            raise ValueError("Official PDF could not be read") from error
    target, actual_sha = cache.store_verified_pdf_bytes(pdf_bytes)

    now_iso = datetime.now(UTC).isoformat()
    filename = Path(urlsplit(entry.pdf_url).path).name or f"{entry.source_id}.pdf"
    if not filename.lower().endswith(".pdf"):
        filename = f"{entry.source_id}.pdf"

    event_id = f"VN_EVT:{entry.source_id}"
    version_id = f"VN_DOC:{entry.source_id}"
    ev = VnDisclosureEvent(
        event_id=event_id,
        entity_id=f"VN:{entry.ticker}",
        issuer=entry.ticker,
        venue_at_period_end=entry.venue,
        announcement_url=entry.pdf_url,
        filename=filename,
        document_kind=entry.document_kind,
        scope=entry.scope,
        period_start=f"{entry.fiscal_year}-01-01",
        period_end=entry.period_end,
        signed_on=None,
        published_on_vn=entry.published_on_vn,
        published_at_precision="date" if entry.published_on_vn else "unknown",
        timezone=VN_TIMEZONE,
        first_observed_at=now_iso,
        source_type="hose_portal" if entry.source_host.upper() == "HOSE" else "official_ir",
        date_evidence_url=entry.pdf_url,
    )
    ver = VnDocumentVersion(
        version_id=version_id,
        event_id=event_id,
        source_id=entry.source_id,
        issuer=entry.ticker,
        pdf_url=entry.pdf_url,
        content_sha256=actual_sha,
        byte_count=len(pdf_bytes),
        pdf_pages=n_pages,
        language="vi",
        assurance_status=entry.assurance_status,
        accounting_regime=entry.accounting_regime,
        local_path=str(target),
        checked_on=now_iso[:10],
    )
    cache.register_official_version(ev, ver)
    return ev, ver, target
