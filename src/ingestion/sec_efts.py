"""Isolated SEC EDGAR Full Text Search (EFTS) adapter with strict official-source verification."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from src.ingestion.company_facts import normalize_cik
from src.ingestion.sec_client import EdgarClientError, SECEdgarClient, assert_issuer_not_reserved

logger = logging.getLogger(__name__)

_ACCESSION_RE = re.compile(r"\d{10}-\d{2}-\d{6}")
DEFAULT_EFTS_FORMS = ("10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A")


@dataclass(frozen=True)
class EftsCandidate:
    accession: str
    form: str
    filing_date: str
    report_date: str
    cik: int
    document_name: str | None = None
    file_description: str = ""
    items: tuple[str, ...] = ()
    is_exhibit: bool = False


@dataclass(frozen=True)
class EftsSearchResult:
    query: str
    cik: int
    forms: tuple[str, ...]
    start_date: str | None
    end_date: str
    checked_at: str
    candidates: tuple[EftsCandidate, ...]
    total_hits: int
    truncated: bool
    fallback_used: bool = False
    error: str | None = None


class SecEftsAdapter:
    """Thin isolated adapter for SEC EFTS returning candidate accessions/exhibits only.

    Evidence is NEVER extracted from EFTS snippets directly; callers must verify
    candidates against official SEC submissions metadata and fetch official source
    bytes from www.sec.gov/Archives/edgar/data/... before reading evidence.
    """

    def __init__(self, client: SECEdgarClient | None):
        self.client = client

    def search_candidates(
        self,
        *,
        cik: int,
        query: str,
        knowledge_as_of: date,
        forms: tuple[str, ...] = DEFAULT_EFTS_FORMS,
        start_date: date | None = None,
        max_candidates: int = 10,
    ) -> EftsSearchResult:
        assert_issuer_not_reserved(cik=cik)
        norm_cik = normalize_cik(cik)
        end_iso = knowledge_as_of.isoformat()
        start_iso = start_date.isoformat() if start_date else None
        checked_at = datetime.now(UTC).isoformat()

        if self.client is None:
            return EftsSearchResult(
                query=query,
                cik=cik,
                forms=forms,
                start_date=start_iso,
                end_date=end_iso,
                checked_at=checked_at,
                candidates=(),
                total_hits=0,
                truncated=False,
                fallback_used=True,
                error="sec_client_unavailable",
            )

        params: dict[str, Any] = {
            "q": query,
            "ciks": norm_cik,
            "forms": ",".join(forms),
            "dateRange": "custom",
            "enddt": end_iso,
        }
        if start_iso:
            params["startdt"] = start_iso

        try:
            payload = self.client.fetch_efts_json(params)
        except (EdgarClientError, Exception) as exc:
            logger.warning("EFTS search failed for CIK %s (%s); falling back to submissions metadata", norm_cik, type(exc).__name__)
            return EftsSearchResult(
                query=query,
                cik=cik,
                forms=forms,
                start_date=start_iso,
                end_date=end_iso,
                checked_at=checked_at,
                candidates=(),
                total_hits=0,
                truncated=False,
                fallback_used=True,
                error=type(exc).__name__,
            )

        hits_block = payload.get("hits") or {}
        total_raw = hits_block.get("total")
        total_hits = int(total_raw.get("value", 0)) if isinstance(total_raw, dict) else int(total_raw or 0)
        raw_hits = hits_block.get("hits") or []

        candidates: list[EftsCandidate] = []
        seen_keys: set[tuple[str, str | None]] = set()
        for hit in raw_hits:
            if not isinstance(hit, dict):
                continue
            source = hit.get("_source") or {}
            accession = str(source.get("adsh") or "").strip()
            if not _ACCESSION_RE.fullmatch(accession):
                continue
            file_date = str(source.get("file_date") or "").strip()
            if not file_date or file_date > end_iso:
                continue
            if start_iso and file_date < start_iso:
                continue
            form = str(source.get("form") or "").strip().upper()
            if forms and form not in set(forms):
                continue
            raw_ciks = source.get("ciks") or []
            matched_cik = any(str(c).zfill(10) == norm_cik for c in raw_ciks) if raw_ciks else True
            if not matched_cik:
                continue
            doc_id = str(hit.get("_id") or "")
            doc_name = doc_id.split(":", 1)[1] if ":" in doc_id else None
            file_desc = str(source.get("file_description") or "").strip()
            file_type = str(source.get("file_type") or form).strip().upper()
            is_exhibit = file_type.startswith("EX-") or "EXHIBIT" in file_desc.upper()
            raw_items = source.get("items") or []
            items = tuple(str(x).strip() for x in raw_items if str(x).strip()) if isinstance(raw_items, list) else ()
            key = (accession, doc_name)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            candidates.append(
                EftsCandidate(
                    accession=accession,
                    form=form,
                    filing_date=file_date,
                    report_date=str(source.get("period_ending") or file_date),
                    cik=cik,
                    document_name=doc_name,
                    file_description=file_desc,
                    items=items,
                    is_exhibit=is_exhibit,
                )
            )
            if len(candidates) >= max_candidates:
                break

        return EftsSearchResult(
            query=query,
            cik=cik,
            forms=forms,
            start_date=start_iso,
            end_date=end_iso,
            checked_at=checked_at,
            candidates=tuple(candidates),
            total_hits=total_hits,
            truncated=total_hits > len(candidates),
            fallback_used=False,
        )
