"""Wrapper for SEC EDGAR's public APIs with shared rate-limiting, Retry-After handling, and issuer resolution."""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import requests

from src.ingestion.company_facts import normalize_cik

logger = logging.getLogger(__name__)

# Process-shared SEC EDGAR rate limiter (2 req/s across app + MCP).
_GLOBAL_RATE_LOCK = threading.Lock()
_GLOBAL_LAST_REQUEST_TIME: float = 0.0

# Sealed acceptance issuer reserved until independent reviewer sign-off.
RESERVED_ACCEPTANCE_CIKS: frozenset[int] = frozenset({1618673})
RESERVED_ACCEPTANCE_TICKERS: frozenset[str] = frozenset({"PFGC"})
_RESERVED_ACCEPTANCE_NAME_RE = re.compile(r"\bperformance\s+food\s+group\b", re.I)
_CORP_SUFFIX_RE = re.compile(
    r"\b(?:inc\.?|incorporated|corp\.?|corporation|co\.?|company|ltd\.?|limited|plc|llc|l\.?p\.?|holdings?|group|systems?)\b",
    re.I,
)


# --- Domain-specific exceptions, not general request exceptions ---

class EdgarClientError(Exception):
    """Base exception for SEC EDGAR client errors."""


class EdgarRateLimitError(EdgarClientError):
    """SEC returned 429 — rate limited."""

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class EdgarNotFoundError(EdgarClientError):
    """SEC returned 404 — ticker/CIK/filing does not exist."""


class ReservedIssuerError(EdgarClientError):
    """Issuer is sealed for independent acceptance and excluded from live SEC discovery."""

    def __init__(
        self,
        message: str = "Performance Food Group (PFGC) is reserved for independent acceptance.",
        *,
        reason_code: str = "pfgc_reserved_for_independent_acceptance",
    ):
        super().__init__(message)
        self.reason_code = reason_code


@dataclass(frozen=True)
class IssuerMatch:
    cik: int
    ticker: str
    title: str


@dataclass(frozen=True)
class IssuerResolution:
    status: str  # "resolved" | "ambiguous" | "not_found" | "reserved"
    query: str
    matches: tuple[IssuerMatch, ...] = ()
    reason_code: str | None = None

    @property
    def match(self) -> IssuerMatch | None:
        return self.matches[0] if self.status == "resolved" and len(self.matches) == 1 else None


def assert_issuer_not_reserved(
    *,
    cik: int | str | None = None,
    ticker: str | None = None,
    query: str | None = None,
) -> None:
    if cik is not None:
        try:
            if int(str(cik).strip()) in RESERVED_ACCEPTANCE_CIKS:
                raise ReservedIssuerError()
        except ValueError:
            pass
    if ticker and ticker.strip().upper() in RESERVED_ACCEPTANCE_TICKERS:
        raise ReservedIssuerError()
    if query:
        cleaned = query.strip()
        if cleaned.upper() in RESERVED_ACCEPTANCE_TICKERS or _RESERVED_ACCEPTANCE_NAME_RE.search(cleaned):
            raise ReservedIssuerError()
        if re.fullmatch(r"0*1618673", cleaned):
            raise ReservedIssuerError()


def _normalize_company_title(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", value.casefold())
    return " ".join(cleaned.split())


def _strip_corporate_suffixes(normalized: str) -> str:
    stripped = _CORP_SUFFIX_RE.sub(" ", normalized)
    return " ".join(stripped.split())


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
        if seconds >= 0:
            return min(seconds, 15.0)
    except ValueError:
        return None
    return None


@dataclass
class FilingMetadata:
    """Structured representation for a single SEC filing."""

    ticker: str
    cik: int
    form_type: str
    accession_number: str
    filing_date: str
    report_date: str
    primary_document: str
    acceptance_datetime: str = ""
    items: tuple[str, ...] = ()
    primary_doc_description: str = ""

    @property
    def accession_nodash(self) -> str:
        return self.accession_number.replace("-", "")

    @property
    def filing_url(self) -> str:
        return (
            f"https://www.sec.gov/Archives/edgar/data/"
            f"{self.cik}/{self.accession_nodash}/{self.primary_document}"
        )

    @property
    def index_json_url(self) -> str:
        return (
            f"https://www.sec.gov/Archives/edgar/data/"
            f"{self.cik}/{self.accession_nodash}/index.json"
        )


class SECEdgarClient:
    """Client to interact with the SEC EDGAR public APIs at a shared 2 req/s pace."""

    TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"
    SUBMISSIONS_URL_TEMPLATE = "https://data.sec.gov/submissions/CIK{cik}.json"
    SUBMISSIONS_HISTORY_URL_TEMPLATE = "https://data.sec.gov/submissions/{name}"
    COMPANY_FACTS_URL_TEMPLATE = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
    EFTS_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"
    MIN_REQUEST_INTERVAL_SECONDS = 0.5
    MAX_RETRY_AFTER_SLEEP_SECONDS = 10.0

    def __init__(self, user_agent: str, ticker_cik_overrides: dict[str, int] | None = None):
        if "@" not in user_agent:
            raise ValueError(
                "user_agent must contain a real contact email, "
                "e.g., 'FiSco Research contact@example.com'"
            )
        self.user_agent = user_agent
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})
        self._last_request_time: float = 0.0
        self._request_count = 0
        self._ticker_to_cik: Optional[dict[str, int]] = None
        self._issuer_directory: Optional[tuple[IssuerMatch, ...]] = None
        self._ticker_cik_overrides = {
            ticker.upper(): cik for ticker, cik in (ticker_cik_overrides or {}).items()
        }

    @property
    def request_count(self) -> int:
        """Number of HTTP requests attempted by this client instance."""
        return self._request_count

    def estimated_company_facts_requests(self, ticker: str) -> int:
        """Return a conservative request estimate for ticker resolution + facts."""
        normalized = ticker.upper()
        if normalized in self._ticker_cik_overrides:
            return 1
        if self._ticker_to_cik is not None and normalized in self._ticker_to_cik:
            return 1
        return 2

    def _acquire_rate_slot(self) -> None:
        global _GLOBAL_LAST_REQUEST_TIME
        with _GLOBAL_RATE_LOCK:
            now = time.monotonic()
            last = max(self._last_request_time, _GLOBAL_LAST_REQUEST_TIME)
            elapsed = now - last
            if elapsed < self.MIN_REQUEST_INTERVAL_SECONDS:
                time.sleep(self.MIN_REQUEST_INTERVAL_SECONDS - elapsed)
            stamp = time.monotonic()
            self._last_request_time = stamp
            _GLOBAL_LAST_REQUEST_TIME = stamp

    def _throttled_get(self, url: str, timeout: int = 15, **options) -> requests.Response:
        """All outgoing requests MUST go through this function."""
        self._acquire_rate_slot()
        logger.debug("GET %s", url)
        self._request_count += 1
        response = self.session.get(url, timeout=timeout, **options)

        if response.status_code == 404:
            response.close()
            raise EdgarNotFoundError(f"Resource not found: {url}")
        if response.status_code == 429:
            headers = getattr(response, "headers", None)
            retry_after_raw = (
                headers.get("Retry-After")
                if headers is not None and hasattr(headers, "get")
                else None
            )
            retry_after = _parse_retry_after(retry_after_raw)
            response.close()
            raise EdgarRateLimitError(
                f"Rate-limited when calling: {url}",
                retry_after=retry_after,
            )
        try:
            response.raise_for_status()
        except requests.HTTPError:
            response.close()
            raise
        return response

    def fetch_bounded(self, url: str, *, max_bytes: int) -> bytes:
        """Fetch one official SEC source, honoring Retry-After with bounded retries."""
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.netloc not in {"www.sec.gov", "data.sec.gov"}
                or parts.query or parts.fragment or max_bytes <= 0):
            raise ValueError("Expected an official SEC URL and a positive size limit")
        for attempt in range(2):
            try:
                with self._throttled_get(url, stream=True, allow_redirects=False) as response:
                    if response.status_code != 200:
                        raise EdgarClientError(f"Unexpected SEC response status: {response.status_code}")
                    size = response.headers.get("Content-Length")
                    if size is not None and int(size) > max_bytes:
                        raise EdgarClientError("SEC source exceeds byte limit")
                    started = time.monotonic()
                    content = bytearray()
                    for chunk in response.iter_content(64 * 1024):
                        content.extend(chunk)
                        if len(content) > max_bytes or time.monotonic() - started > 60:
                            raise EdgarClientError("SEC transfer exceeds byte or time limit")
                    return bytes(content)
            except EdgarRateLimitError as error:
                if attempt:
                    raise
                delay = (
                    min(error.retry_after, self.MAX_RETRY_AFTER_SLEEP_SECONDS)
                    if error.retry_after is not None
                    else 2.0
                )
                if delay > 0:
                    time.sleep(delay)
            except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as error:
                if attempt or (isinstance(error, requests.HTTPError) and
                               (error.response is None or error.response.status_code not in {500, 502, 503, 504})):
                    raise
                time.sleep(2)
        raise AssertionError("SEC retry loop exhausted")

    def fetch_efts_json(self, params: dict[str, Any], *, timeout: int = 15) -> dict[str, Any]:
        """Isolated EFTS search-index query sharing rate-limit and User-Agent controls."""
        query = urlencode({k: v for k, v in params.items() if v is not None and v != ""})
        url = f"{self.EFTS_SEARCH_URL}?{query}" if query else self.EFTS_SEARCH_URL
        for attempt in range(2):
            try:
                with self._throttled_get(url, timeout=timeout, allow_redirects=False) as response:
                    return response.json()
            except EdgarRateLimitError as error:
                if attempt:
                    raise
                delay = (
                    min(error.retry_after, self.MAX_RETRY_AFTER_SLEEP_SECONDS)
                    if error.retry_after is not None
                    else 2.0
                )
                if delay > 0:
                    time.sleep(delay)
            except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as error:
                if attempt or (isinstance(error, requests.HTTPError) and
                               (error.response is None or error.response.status_code not in {500, 502, 503, 504})):
                    raise
                time.sleep(1.0)
        raise AssertionError("EFTS retry loop exhausted")

    def _load_issuer_directory(self, ticker_map_payload: dict[str, Any] | None = None) -> tuple[IssuerMatch, ...]:
        if ticker_map_payload is not None:
            entries = [
                IssuerMatch(
                    cik=int(entry["cik_str"]),
                    ticker=str(entry["ticker"]).upper(),
                    title=str(entry.get("title") or "").strip(),
                )
                for entry in ticker_map_payload.values()
                if isinstance(entry, dict) and entry.get("cik_str") and entry.get("ticker")
            ]
            return tuple(entries)
        if self._issuer_directory is None:
            response = self._throttled_get(self.TICKER_MAP_URL)
            data = response.json()
            self._issuer_directory = self._load_issuer_directory(data)
            self._ticker_to_cik = {item.ticker: item.cik for item in self._issuer_directory}
            logger.info("Ticker map downloaded: %d companies", len(self._issuer_directory))
        return self._issuer_directory

    def resolve_issuer(
        self,
        query: str,
        *,
        ticker_map_payload: dict[str, Any] | None = None,
    ) -> IssuerResolution:
        """Resolve a ticker, CIK, or company name against official SEC company_tickers.json."""
        cleaned = query.strip()
        if not cleaned:
            return IssuerResolution("not_found", query, reason_code="empty_issuer_query")
        try:
            assert_issuer_not_reserved(query=cleaned)
        except ReservedIssuerError as exc:
            return IssuerResolution("reserved", query, reason_code=exc.reason_code)

        directory = self._load_issuer_directory(ticker_map_payload)
        # 1. Exact numeric CIK
        if re.fullmatch(r"(?:CIK)?0*\d{1,10}", cleaned, re.I):
            cik_num = int(re.sub(r"^CIK", "", cleaned, flags=re.I))
            try:
                assert_issuer_not_reserved(cik=cik_num)
            except ReservedIssuerError as exc:
                return IssuerResolution("reserved", query, reason_code=exc.reason_code)
            cik_matches = [item for item in directory if item.cik == cik_num]
            if cik_matches:
                # Multiple share classes for one CIK share the same SEC registrant.
                return IssuerResolution("resolved", query, matches=(cik_matches[0],))
            return IssuerResolution("not_found", query, reason_code="cik_not_found")

        # 2. Exact ticker (case-insensitive, only when query looks like a ticker token)
        _COMMON_ISSUER_ACRONYMS = {
            "AMEX": "AXP",
            "3M": "MMM",
            "J&J": "JNJ",
            "P&G": "PG",
            "BOFA": "BAC",
            "COKE": "KO",
            "GOOGLE": "GOOGL",
            "FACEBOOK": "META",
            "FB": "META",
        }
        upper = _COMMON_ISSUER_ACRONYMS.get(cleaned.upper(), cleaned.upper())
        if re.fullmatch(r"[A-Z]{1,5}(?:[.-][A-Z])?", upper):
            ticker_matches = [item for item in directory if item.ticker == upper]
            if len(ticker_matches) == 1:
                try:
                    assert_issuer_not_reserved(cik=ticker_matches[0].cik, ticker=ticker_matches[0].ticker)
                except ReservedIssuerError as exc:
                    return IssuerResolution("reserved", query, reason_code=exc.reason_code)
                return IssuerResolution("resolved", query, matches=(ticker_matches[0],))

        # 3. Company title matching (exact normalized -> exact suffix-stripped -> word/prefix)
        norm_query = _normalize_company_title(cleaned)
        base_query = _strip_corporate_suffixes(norm_query) or norm_query

        def _dedupe_by_cik(items: list[IssuerMatch]) -> tuple[IssuerMatch, ...]:
            seen: dict[int, IssuerMatch] = {}
            for item in items:
                seen.setdefault(item.cik, item)
            return tuple(seen.values())

        exact_title = _dedupe_by_cik([
            item for item in directory if _normalize_company_title(item.title) == norm_query
        ])
        if len(exact_title) == 1:
            match = exact_title[0]
            try:
                assert_issuer_not_reserved(cik=match.cik, ticker=match.ticker)
            except ReservedIssuerError as exc:
                return IssuerResolution("reserved", query, reason_code=exc.reason_code)
            return IssuerResolution("resolved", query, matches=(match,))

        exact_base = _dedupe_by_cik([
            item for item in directory
            if _strip_corporate_suffixes(_normalize_company_title(item.title)) == base_query
        ])
        if len(exact_base) == 1:
            match = exact_base[0]
            try:
                assert_issuer_not_reserved(cik=match.cik, ticker=match.ticker)
            except ReservedIssuerError as exc:
                return IssuerResolution("reserved", query, reason_code=exc.reason_code)
            return IssuerResolution("resolved", query, matches=(match,))
        if len(exact_base) > 1:
            return IssuerResolution("ambiguous", query, matches=exact_base[:5], reason_code="ambiguous_issuer_name")

        # Prefix / whole-word containment
        query_tokens = base_query.split()
        if query_tokens:
            prefix_matches = _dedupe_by_cik([
                item for item in directory
                if _normalize_company_title(item.title).startswith(base_query + " ")
                or _normalize_company_title(item.title) == base_query
            ])
            if len(prefix_matches) == 1:
                match = prefix_matches[0]
                try:
                    assert_issuer_not_reserved(cik=match.cik, ticker=match.ticker)
                except ReservedIssuerError as exc:
                    return IssuerResolution("reserved", query, reason_code=exc.reason_code)
                return IssuerResolution("resolved", query, matches=(match,))
            if len(prefix_matches) > 1:
                return IssuerResolution("ambiguous", query, matches=prefix_matches[:5], reason_code="ambiguous_issuer_name")

            token_set = set(query_tokens)
            word_matches = _dedupe_by_cik([
                item for item in directory
                if token_set.issubset(set(_normalize_company_title(item.title).split()))
            ])
            if len(word_matches) == 1:
                match = word_matches[0]
                try:
                    assert_issuer_not_reserved(cik=match.cik, ticker=match.ticker)
                except ReservedIssuerError as exc:
                    return IssuerResolution("reserved", query, reason_code=exc.reason_code)
                return IssuerResolution("resolved", query, matches=(match,))
            if len(word_matches) > 1:
                return IssuerResolution("ambiguous", query, matches=word_matches[:5], reason_code="ambiguous_issuer_name")

        return IssuerResolution("not_found", query, reason_code="issuer_not_found")

    def get_cik(self, ticker: str) -> int:
        """Get CIK from ticker using cached company_tickers.json."""
        ticker = ticker.upper()
        if ticker in self._ticker_cik_overrides:
            return self._ticker_cik_overrides[ticker]

        if self._ticker_to_cik is None:
            directory = self._load_issuer_directory()
            self._ticker_to_cik = {item.ticker: item.cik for item in directory}

        if ticker not in self._ticker_to_cik:
            raise EdgarNotFoundError(f"Ticker '{ticker}' not found in SEC EDGAR")
        return self._ticker_to_cik[ticker]

    def get_filings(
        self, ticker: str, form_type: str = "10-K", limit: int = 1
    ) -> list[FilingMetadata]:
        """Get the N most recent filings for a company, filtered by form type."""
        cik = self.get_cik(ticker)
        url = self.SUBMISSIONS_URL_TEMPLATE.format(cik=str(cik).zfill(10))
        submissions = self._throttled_get(url).json()
        recent = submissions["filings"]["recent"]

        results: list[FilingMetadata] = []
        for i, form in enumerate(recent["form"]):
            if form == form_type:
                results.append(FilingMetadata(
                    ticker=ticker.upper(),
                    cik=cik,
                    form_type=form,
                    accession_number=recent["accessionNumber"][i],
                    filing_date=recent["filingDate"][i],
                    report_date=recent["reportDate"][i],
                    primary_document=recent["primaryDocument"][i],
                ))
            if len(results) >= limit:
                break

        if not results:
            raise EdgarNotFoundError(
                f"Resource not found: No filings of type '{form_type}' for {ticker}"
            )
        return results

    def get_company_facts(self, cik: int | str) -> dict:
        """Fetch the official SEC Company Facts JSON for one filer."""
        url = self.COMPANY_FACTS_URL_TEMPLATE.format(cik=normalize_cik(cik))
        return self._throttled_get(url).json(parse_float=Decimal)

    def get_company_report_dates(self, cik: int | str) -> dict[str, str]:
        """Read accession-to-report-date hints from recent SEC submissions."""
        normalized = normalize_cik(cik)
        url = self.SUBMISSIONS_URL_TEMPLATE.format(cik=normalized)
        payload = self._throttled_get(url).json()
        if normalize_cik(payload.get("cik")) != normalized:
            raise ValueError("SEC Submissions CIK mismatch")
        recent = payload["filings"]["recent"]
        return {
            accession: report_date
            for accession, report_date in zip(
                recent["accessionNumber"], recent["reportDate"], strict=True,
            )
            if isinstance(accession, str) and isinstance(report_date, str) and report_date
        }

    def download_filing(self, filing: FilingMetadata, save_path: Path) -> Path:
        response = self._throttled_get(filing.filing_url)
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_bytes(response.content)
        logger.info("Resource saved: %s -> %s", filing.accession_number, save_path)
        return save_path
