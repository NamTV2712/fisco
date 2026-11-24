"""Bounded acquisition and content-addressed replay of SEC filing sources."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from src.ingestion.company_facts import normalize_cik
from src.ingestion.sec_client import EdgarClientError, FilingMetadata, SECEdgarClient
from src.retrieval.canonical_json import canonical_json_bytes, sha256_file

SEC_FIRST_FILED = date(2025, 1, 1)
FORMS = frozenset({"10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "8-K/A"})
ACCESSION = re.compile(r"[0-9]{10}-[0-9]{2}-[0-9]{6}")
PRIMARY_DOCUMENT = re.compile(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.html?")
MAX_METADATA_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_BYTES = 25 * 1024 * 1024
DEFAULT_METADATA_TTL_SECONDS = 15 * 60


class SecUnavailableWithCacheError(EdgarClientError):
    """Live revalidation failed while a verified local cached copy exists."""

    def __init__(self, message: str, *, cached_path: Path, cached_record: dict, cause: Exception):
        super().__init__(message)
        self.cached_path = cached_path
        self.cached_record = cached_record
        self.cause = cause


_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_EVENTS: dict[tuple[str, str], threading.Event] = {}


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


class SourceCache:
    def __init__(self, root: Path, client: SECEdgarClient | None):
        self.root = root
        self.client = client
        self._telemetry_lock = threading.Lock()
        self._last_events: dict[str, dict] = {}

    def _record_event(self, url: str, *, cache_event: str, network_fetched: bool, sha256: str) -> None:
        with self._telemetry_lock:
            self._last_events[url] = {
                "url": url,
                "sha256": sha256,
                "cache_event": cache_event,
                "network_fetched": network_fetched,
            }

    def last_event_for(self, url: str) -> dict:
        with self._telemetry_lock:
            ev = self._last_events.get(url)
            if ev is not None:
                return dict(ev)
        return {
            "url": url,
            "sha256": None,
            "cache_event": "offline_cache_replay" if self.client is None else "cache_hit",
            "network_fetched": False,
        }

    @staticmethod
    def _atomic_write(path: Path, payload: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(payload)
                stream.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)

    def _read_verified_cached(self, url: str, max_bytes: int) -> tuple[Path, dict] | None:
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        extension = ".zip" if url.endswith(".zip") else ".blob"
        receipt = self.root / "urls" / f"{key}.json"
        if not receipt.is_file():
            return None
        record = json.loads(receipt.read_bytes())
        digest = record.get("sha256")
        if record.get("url") != url or not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
            raise ValueError(f"Invalid cache receipt for {url}")
        path = self.root / "sha256" / f"{digest[7:]}{extension}"
        if (not path.is_file() or path.stat().st_size > max_bytes
                or path.stat().st_size != record["size"] or sha256_file(path) != digest):
            raise ValueError(f"Corrupt or oversized cached SEC source: {url}")
        return path, record

    def _is_fresh(self, record: dict, max_age_seconds: int | None) -> bool:
        if max_age_seconds is None:
            return True
        checked = _parse_iso_utc(record.get("checked_at"))
        if checked is None:
            return False
        age = (datetime.now(UTC) - checked).total_seconds()
        return age <= max_age_seconds

    def source(
        self,
        url: str,
        max_bytes: int,
        *,
        max_age_seconds: int | None = None,
        force_revalidate: bool = False,
    ) -> tuple[Path, dict]:
        cached = self._read_verified_cached(url, max_bytes)
        if cached is not None and not force_revalidate and self._is_fresh(cached[1], max_age_seconds):
            self._record_event(
                url,
                cache_event="offline_cache_replay" if self.client is None else "cache_hit",
                network_fetched=False,
                sha256=str(cached[1]["sha256"]),
            )
            return cached
        if self.client is None:
            if cached is not None:
                self._record_event(
                    url,
                    cache_event="offline_cache_replay",
                    network_fetched=False,
                    sha256=str(cached[1]["sha256"]),
                )
                return cached
            raise FileNotFoundError(f"SEC source is absent from the offline cache: {url}")

        # Shared in-flight deduplication across concurrent app / MCP callers.
        inflight_key = (str(self.root.resolve()), url)
        owner = False
        with _INFLIGHT_LOCK:
            event = _INFLIGHT_EVENTS.get(inflight_key)
            if event is None:
                event = threading.Event()
                _INFLIGHT_EVENTS[inflight_key] = event
                owner = True
        if not owner:
            event.wait(timeout=65.0)
            after = self._read_verified_cached(url, max_bytes)
            if after is not None and self._is_fresh(after[1], max_age_seconds if max_age_seconds is not None else 60):
                self._record_event(
                    url,
                    cache_event="inflight_shared",
                    network_fetched=False,
                    sha256=str(after[1]["sha256"]),
                )
                return after

        try:
            key = hashlib.sha256(url.encode("utf-8")).hexdigest()
            extension = ".zip" if url.endswith(".zip") else ".blob"
            receipt = self.root / "urls" / f"{key}.json"
            try:
                payload = self.client.fetch_bounded(url, max_bytes=max_bytes)
            except Exception as exc:
                if cached is not None:
                    raise SecUnavailableWithCacheError(
                        f"SEC revalidation failed for {url}: {exc}",
                        cached_path=cached[0],
                        cached_record=cached[1],
                        cause=exc,
                    ) from exc
                raise
            digest = hashlib.sha256(payload).hexdigest()
            path = self.root / "sha256" / f"{digest}{extension}"
            record = {
                "url": url,
                "sha256": f"sha256:{digest}",
                "size": len(payload),
                "checked_at": datetime.now(UTC).isoformat(),
            }
            if not path.is_file() or sha256_file(path) != f"sha256:{digest}":
                self._atomic_write(path, payload)
            self._atomic_write(receipt, canonical_json_bytes(record))
            if cached is not None:
                ev_name = (
                    "revalidated_not_modified"
                    if cached[1].get("sha256") == record["sha256"]
                    else "revalidated_updated"
                )
            else:
                ev_name = "fetched_live"
            self._record_event(url, cache_event=ev_name, network_fetched=True, sha256=record["sha256"])
            return path, record
        finally:
            if owner:
                with _INFLIGHT_LOCK:
                    done = _INFLIGHT_EVENTS.pop(inflight_key, None)
                    if done is not None:
                        done.set()


def _extract_table_filings(
    table: dict,
    *,
    cik: int,
    ticker: str,
    cutoff: date,
    forms: frozenset[str],
    first_filed: date | None,
    current_report_item: str | None,
) -> list[FilingMetadata]:
    form_col = table.get("form") or []
    acc_col = table.get("accessionNumber") or []
    filed_col = table.get("filingDate") or []
    report_col = table.get("reportDate") or [""] * len(form_col)
    primary_col = table.get("primaryDocument") or []
    items_col = table.get("items") or [""] * len(form_col)
    accept_col = table.get("acceptanceDateTime") or [""] * len(form_col)
    desc_col = table.get("primaryDocDescription") or [""] * len(form_col)
    rows: list[FilingMetadata] = []
    for form, accession, filed, report, primary, item_raw, accept_dt, desc in zip(
        form_col, acc_col, filed_col, report_col, primary_col, items_col, accept_col, desc_col,
        strict=True,
    ):
        if form not in forms:
            continue
        try:
            filed_date = date.fromisoformat(filed)
        except ValueError:
            continue
        if filed_date > cutoff:
            continue
        if first_filed is not None and filed_date < first_filed:
            continue
        if isinstance(item_raw, list):
            parsed_items = tuple(str(x).strip() for x in item_raw if str(x).strip())
        elif isinstance(item_raw, str):
            parsed_items = tuple(x.strip() for x in item_raw.split(",") if x.strip())
        else:
            parsed_items = ()
        if (current_report_item is not None and form in {"8-K", "8-K/A"}
                and current_report_item not in set(parsed_items)):
            continue
        if not ACCESSION.fullmatch(accession) or not PRIMARY_DOCUMENT.fullmatch(primary):
            continue
        effective_report = report or filed
        try:
            if date.fromisoformat(effective_report) > filed_date:
                continue
        except ValueError:
            continue
        rows.append(
            FilingMetadata(
                ticker=ticker,
                cik=cik,
                form_type=form,
                accession_number=accession,
                filing_date=filed,
                report_date=effective_report,
                primary_document=primary,
                acceptance_datetime=str(accept_dt or ""),
                items=parsed_items,
                primary_doc_description=str(desc or ""),
            )
        )
    return rows


def discover_filings(
    payload: dict,
    *,
    cik: int,
    ticker: str,
    cutoff: date,
    forms: frozenset[str] = FORMS,
    first_filed: date | None = None,
    current_report_item: str | None = None,
    historical_tables: Sequence[dict] = (),
) -> list[FilingMetadata]:
    """Discover point-in-time filings from recent + historical SEC submission tables."""
    if normalize_cik(payload["cik"]) != normalize_cik(cik):
        raise ValueError("SEC Submissions CIK mismatch")
    seen: dict[str, FilingMetadata] = {}
    recent = payload["filings"]["recent"]
    for table in (recent, *historical_tables):
        for item in _extract_table_filings(
            table,
            cik=cik,
            ticker=ticker,
            cutoff=cutoff,
            forms=forms,
            first_filed=first_filed,
            current_report_item=current_report_item,
        ):
            seen.setdefault(item.accession_number, item)
    return sorted(seen.values(), key=lambda row: (row.filing_date, row.accession_number), reverse=True)


def filings_from_submissions(
    payload: dict, *, cik: int, ticker: str, cutoff: date, forms: frozenset[str], current_report_item: str | None = None,
) -> list[FilingMetadata]:
    if normalize_cik(payload["cik"]) != normalize_cik(cik):
        raise ValueError("SEC Submissions CIK mismatch")
    recent = payload["filings"]["recent"]
    rows = []
    items = recent["items"] if current_report_item is not None else [""] * len(recent["form"])
    for form, accession, filed, report, primary, item_list in zip(
        recent["form"], recent["accessionNumber"], recent["filingDate"],
        recent["reportDate"], recent["primaryDocument"], items, strict=True,
    ):
        if form not in forms or not SEC_FIRST_FILED <= date.fromisoformat(filed) <= cutoff:
            continue
        if (current_report_item is not None and form in {"8-K", "8-K/A"}
                and current_report_item not in {item.strip() for item in item_list.split(",")}):
            continue
        if not ACCESSION.fullmatch(accession) or not PRIMARY_DOCUMENT.fullmatch(primary):
            continue
        if not report or date.fromisoformat(report) > date.fromisoformat(filed):
            continue
        rows.append(FilingMetadata(ticker, cik, form, accession, filed, report, primary))
    return sorted(rows, key=lambda row: (row.filing_date, row.accession_number), reverse=True)


def revision_links(filings: list[FilingMetadata]) -> dict[str, dict]:
    result = {}
    for filing in filings:
        if not filing.form_type.endswith("/A"):
            continue
        candidates = [
            row for row in filings if row.cik == filing.cik and row.report_date == filing.report_date
            and row.form_type == filing.form_type.removesuffix("/A") and row.filing_date <= filing.filing_date
        ]
        if len(candidates) == 1:
            status = "UNIQUE_SAME_PERIOD_FORM"
            orig = candidates[0].accession_number
        elif len(candidates) > 1:
            status = "AMBIGUOUS_MULTIPLE_ORIGINALS"
            orig = None
        else:
            status = "UNRESOLVED"
            orig = None
        entry: dict = {
            "status": status,
            "original_accession": orig,
        }
        if len(candidates) > 1:
            entry["candidate_accessions"] = [row.accession_number for row in candidates]
        result[filing.accession_number] = entry
    return result


def filing_record(filing: FilingMetadata, archive: dict, links: dict) -> dict:
    return {
        **asdict(filing), "source_url": filing.filing_url, "archive": archive,
        "amendment_relationship": links.get(filing.accession_number),
    }
