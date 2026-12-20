"""Live Official HOSE Public Disclosure Client (`HoseLiveClient` — Vietnam's "HOSE EDGAR").

Connects directly to the Ho Chi Minh Stock Exchange public web APIs (`api.hsx.vn` +
`staticfile.hsx.vn`, no authentication or API key required) to provide:
1. Live directory of all ~412 HOSE listed stocks (`ticker -> official HOSE security id`,
   Vietnamese name, sector inference), persisted locally in `.local/vn-pilot/hose_stocks.json`.
2. Full quarterly (`Q1`, `Q2`, `6M/H1 reviewed`, `Q3`, `Q4`) and annual audited (`FY`)
   official financial statement PDF discovery for BOTH `consolidated` (`hợp nhất`) and
   `parent` (`riêng / công ty mẹ`) scopes via `/m/api/v1/1/mediafiles/5/{hose_id}`.
3. Atomic SHA-256 on-demand PDF caching into `VnPilotCache` (`raw/<sha256>.pdf`) with
   authentic HOSE publication dates (`published_on_vn`) for point-in-time cutoff fidelity.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from src.ingestion.vn_pdf_parser import strip_vietnamese_diacritics
from src.ingestion.vn_pdf_store import (
    DEFAULT_VN_CACHE_ROOT,
    VN_TIMEZONE,
    VnDisclosureEvent,
    VnDocumentVersion,
    VnPilotCache,
    _default_vn_regime,
    sha256_hex_file,
    validated_pdf_page_count,
)

HOSE_STOCK_LIST_URL = "https://api.hsx.vn/l/api/v1/1/securities/stock"
HOSE_MEDIAFILES_URL = "https://api.hsx.vn/m/api/v1/1/mediafiles/5/{hose_id}"
HOSE_STATICFILE_BASE = "https://staticfile.hsx.vn"
HOSE_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; FiSco-VN-HOSE/1.0)",
    "Accept": "application/json",
    "Referer": "https://www.hsx.vn/",
    "Origin": "https://www.hsx.vn",
}

_STOCK_CACHE_TTL_SECONDS = 24 * 3600
_FILING_CACHE_TTL_SECONDS = 6 * 3600


@dataclass(frozen=True)
class HoseStockInfo:
    hose_id: int
    ticker: str
    name: str
    brief: str
    sector: str
    venue: str = "HOSE"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class HoseFilingEntry:
    source_id: str
    ticker: str
    hose_id: int
    company_name: str
    sector: str
    file_name: str
    pdf_url: str
    published_on_vn: str | None
    fiscal_year: int
    period_kind: str  # "quarter" | "ytd_6m" | "annual"
    fiscal_period: str  # "Q1 FY2026" | "Q2 FY2026" | "6M FY2026" | "Q3 FY2026" | "Q4 FY2026" | "FY2025"
    period_start: str | None
    period_end: str
    scope: str  # "consolidated" | "parent"
    assurance_status: str  # "audited" | "reviewed" | "as_filed_quarter" | "as_filed_annual"
    document_kind: str

    @property
    def accounting_regime(self) -> str:
        if self.sector == "banking":
            return "VAS-TT49"
        if self.sector == "securities":
            return "VAS-TT210-TT334"
        return "VAS-TT99" if self.fiscal_year >= 2026 else "VAS-TT200"

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "accounting_regime": self.accounting_regime}


def infer_vn_sector_from_name(ticker: str, company_name: str) -> str:
    tk = (ticker or "").strip().upper()
    folded = strip_vietnamese_diacritics(company_name or "").casefold()
    if "ngan hang" in folded or tk in {
        "ACB", "BID", "CTG", "EIB", "HDB", "LPB", "MBB", "MSB", "NAB",
        "OCB", "SHB", "SSB", "STB", "TCB", "TPB", "VCB", "VIB", "VPB",
    }:
        return "banking"
    if "chung khoan" in folded or tk in {
        "AGR", "APG", "BSI", "CTS", "DSC", "DSE", "FTS", "HCM", "ORS",
        "SSI", "TVS", "VCI", "VDS", "VIX", "VND",
    }:
        return "securities"
    if "bao hiem" in folded or tk in {"BIC", "BMI", "BVH", "MIG", "PGI"}:
        return "insurance"
    return "corporate"


def _build_staticfile_url(file_path: str) -> str:
    cleaned = (file_path or "").strip()
    if cleaned.startswith("http://") or cleaned.startswith("https://"):
        return cleaned
    rel = cleaned.lstrip("~")
    if not rel.startswith("/"):
        rel = "/" + rel
    return HOSE_STATICFILE_BASE + quote(rel, safe="/")


def parse_hose_financial_filename(
    file_name: str,
    file_path: str,
    *,
    ticker: str,
    hose_id: int,
    company_name: str,
    sector: str,
) -> HoseFilingEntry | None:
    """Deterministically parse a HOSE mediafiles/5 filename into a typed `HoseFilingEntry`."""
    fname = (file_name or "").strip()
    if not fname.lower().endswith(".pdf"):
        return None
    folded = strip_vietnamese_diacritics(fname).casefold()

    # Exclude pure cover letters, correction notices, board resolutions, or standalone explanations
    if re.search(r"\b(?:cbtt|dinh\s+chinh|cong\s+van|thong\s+bao|nghi\s+quyet|bien\s+ban|tom\s+tat)\b", folded):
        return None
    has_bctc = bool(re.search(r"\bbctc\b|bao\s+cao\s+tai\s+chinh", folded))
    if not has_bctc:
        return None
    # Skip standalone English-only translation if explicitly marked "(TA)" or "English" without Vietnamese
    if re.search(r"\benglish\b|\btieng\s+anh\b", folded) and not re.search(r"tv\s*\+\s*ta|song\s+ngu", folded):
        return None

    # Published date from leading YYYYMMDD
    pub_iso: str | None = None
    pub_year: int | None = None
    pub_month: int | None = None
    m_pub = re.match(r"^(20\d{2})(\d{2})(\d{2})\b", fname)
    if m_pub:
        py, pm, pd = int(m_pub.group(1)), int(m_pub.group(2)), int(m_pub.group(3))
        if 1 <= pm <= 12 and 1 <= pd <= 31:
            pub_iso = f"{py:04d}-{pm:02d}-{pd:02d}"
            pub_year, pub_month = py, pm

    # Scope detection (`consolidated` vs `parent`)
    if re.search(r"hop\s+nhat|\bhn\b", folded):
        scope = "consolidated"
    elif re.search(r"\brieng\b|rieng\s+le|cong\s+ty\s+me|cty\s+me|\bme\b", folded):
        scope = "parent"
    else:
        scope = "consolidated"

    # Assurance status
    is_audited = bool(re.search(r"kiem\s+toan|\bkt\b", folded))
    is_reviewed = bool(re.search(r"soat\s+xet|\bsx\b", folded))

    # Fiscal year from body (after leading YYYYMMDD date prefix)
    body_folded = re.sub(r"^20\d{6}\s*[-_]?\s*", "", folded)
    body_years = [int(m.group(1)) for m in re.finditer(r"(?:^|[^\d])(20\d{2})(?:[^\d]|$)", body_folded)]
    fy = body_years[-1] if body_years else None

    # Period detection (Q1, Q2, H1/6M, Q3, Q4, FY)
    period_kind = "annual"
    fiscal_period = ""
    period_start: str | None = None
    period_end = ""
    doc_kind = "annual_audited_financial_statements" if is_audited else "annual_financial_statements"
    assurance = "audited" if is_audited else "as_filed_annual"

    m_q = re.search(r"(?:quy|q)\s*[._-]?\s*([1-4])\b", body_folded)
    is_h1 = bool(re.search(r"ban\s+nien|6\s*thang|\b6t\b|\bh1\b|giua\s+nien\s+do", body_folded))

    if is_h1 and (is_reviewed or not m_q):
        if fy is None:
            fy = pub_year if pub_year else datetime.now(UTC).year
        period_kind = "ytd_6m"
        fiscal_period = f"6M FY{fy}"
        period_start = f"{fy}-01-01"
        period_end = f"{fy}-06-30"
        assurance = "reviewed" if is_reviewed else "as_filed_quarter"
        doc_kind = "h1_reviewed_financial_statements" if is_reviewed else "h1_financial_statements"
    elif m_q:
        q_num = int(m_q.group(1))
        if fy is None:
            if pub_year is not None:
                fy = pub_year - 1 if (q_num == 4 and (pub_month or 12) <= 4) else pub_year
            else:
                fy = datetime.now(UTC).year
        q_bounds = {
            1: ("01-01", "03-31"),
            2: ("04-01", "06-30"),
            3: ("07-01", "09-30"),
            4: ("10-01", "12-31"),
        }
        s_md, e_md = q_bounds[q_num]
        period_kind = "quarter"
        fiscal_period = f"Q{q_num} FY{fy}"
        period_start = f"{fy}-{s_md}"
        period_end = f"{fy}-{e_md}"
        assurance = "reviewed" if is_reviewed else "as_filed_quarter"
        doc_kind = f"q{q_num}_financial_statements"
    else:
        if fy is None:
            if pub_year is not None:
                fy = pub_year - 1 if (pub_month or 12) <= 6 else pub_year
            else:
                fy = datetime.now(UTC).year
        period_kind = "annual"
        fiscal_period = f"FY{fy}"
        period_start = f"{fy}-01-01"
        period_end = f"{fy}-12-31"
        assurance = "audited" if is_audited else ("reviewed" if is_reviewed else "as_filed_annual")
        doc_kind = "annual_audited_financial_statements" if is_audited else "annual_financial_statements"

    # Build deterministic collision-free source_id
    p_tag = fiscal_period.replace(" ", "_")
    s_tag = "CONSOL" if scope == "consolidated" else "PARENT"
    a_tag = "AUDITED" if assurance == "audited" else ("REVIEWED" if assurance == "reviewed" else "FILED")
    source_id = f"{ticker.upper()}_{p_tag}_{s_tag}_{a_tag}_HOSE"

    return HoseFilingEntry(
        source_id=source_id,
        ticker=ticker.upper(),
        hose_id=hose_id,
        company_name=company_name,
        sector=sector,
        file_name=fname,
        pdf_url=_build_staticfile_url(file_path),
        published_on_vn=pub_iso,
        fiscal_year=fy,
        period_kind=period_kind,
        fiscal_period=fiscal_period,
        period_start=period_start,
        period_end=period_end,
        scope=scope,
        assurance_status=assurance,
        document_kind=doc_kind,
    )


class HoseLiveClient:
    """Official HOSE (`api.hsx.vn` + `staticfile.hsx.vn`) live directory and quarterly/annual filing client."""

    def __init__(
        self,
        *,
        cache_root: Path = DEFAULT_VN_CACHE_ROOT,
        timeout: float = 20.0,
        session: Any | None = None,
    ) -> None:
        self.cache_root = Path(cache_root)
        self.stocks_cache_path = self.cache_root / "hose_stocks.json"
        self.filings_cache_dir = self.cache_root / "hose_filings"
        self.timeout = timeout
        self._session = session
        self._stocks_mem: dict[str, HoseStockInfo] | None = None

    def _get_json(self, url: str, *, params: dict[str, Any] | None = None) -> dict[str, Any]:
        http = self._session or requests
        resp = http.get(url, params=params, headers=HOSE_DEFAULT_HEADERS, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def load_cached_stocks(self) -> dict[str, HoseStockInfo]:
        """Load HOSE stock directory from local disk cache ONLY (zero network calls)."""
        if self._stocks_mem is not None:
            return self._stocks_mem
        if not self.stocks_cache_path.is_file():
            return {}
        try:
            raw = json.loads(self.stocks_cache_path.read_text(encoding="utf-8"))
            out: dict[str, HoseStockInfo] = {}
            for item in raw.get("stocks", []):
                info = HoseStockInfo(
                    hose_id=int(item["hose_id"]),
                    ticker=str(item["ticker"]).upper(),
                    name=str(item["name"]),
                    brief=str(item.get("brief") or ""),
                    sector=str(item.get("sector") or "corporate"),
                )
                out[info.ticker] = info
            self._stocks_mem = out
            return out
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def sync_stocks(self, *, force_refresh: bool = False) -> dict[str, HoseStockInfo]:
        """Return all ~412 HOSE listed stocks, refreshing from `api.hsx.vn` if cache is missing or stale."""
        if not force_refresh and self.stocks_cache_path.is_file():
            age = time.time() - self.stocks_cache_path.stat().st_mtime
            if age < _STOCK_CACHE_TTL_SECONDS:
                cached = self.load_cached_stocks()
                if cached:
                    return cached

        payload = self._get_json(HOSE_STOCK_LIST_URL, params={"pageIndex": 1, "pageSize": 1000})
        raw_list = (payload.get("data") or {}).get("list") or []
        out: dict[str, HoseStockInfo] = {}
        for row in raw_list:
            tk = str(row.get("code") or "").strip().upper()
            hid = row.get("id")
            if not tk or hid is None:
                continue
            name = str(row.get("name") or tk).strip()
            brief = str(row.get("brief") or "").strip()
            sector = infer_vn_sector_from_name(tk, name)
            out[tk] = HoseStockInfo(
                hose_id=int(hid),
                ticker=tk,
                name=name,
                brief=brief,
                sector=sector,
            )

        if out:
            self.cache_root.mkdir(parents=True, exist_ok=True)
            self.stocks_cache_path.write_text(
                json.dumps(
                    {
                        "schema": "fisco-hose-stocks-v1",
                        "synced_at": datetime.now(UTC).isoformat(),
                        "count": len(out),
                        "stocks": [v.to_dict() for v in sorted(out.values(), key=lambda x: x.ticker)],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            self._stocks_mem = out
        return out

    def resolve_stock(self, ticker: str, *, allow_network: bool = True) -> HoseStockInfo | None:
        tk = (ticker or "").strip().upper()
        if not tk:
            return None
        cached = self.load_cached_stocks()
        if tk in cached:
            return cached[tk]
        if not allow_network:
            return None
        synced = self.sync_stocks(force_refresh=False)
        return synced.get(tk)

    def list_financial_filings(
        self,
        ticker: str,
        *,
        page_size: int = 40,
        max_pages: int = 2,
        force_refresh: bool = False,
        allow_network: bool = True,
    ) -> list[HoseFilingEntry]:
        """List official quarterly & annual financial statement PDFs for any HOSE ticker."""
        tk = (ticker or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{1,12}", tk):
            raise ValueError("Invalid HOSE ticker")
        cache_file = self.filings_cache_dir / f"{tk}.json"
        if not force_refresh and cache_file.is_file():
            age = time.time() - cache_file.stat().st_mtime
            if age < _FILING_CACHE_TTL_SECONDS or not allow_network:
                try:
                    raw = json.loads(cache_file.read_text(encoding="utf-8"))
                    return [
                        HoseFilingEntry(**{k: v for k, v in item.items() if k != "accounting_regime"})
                        for item in raw.get("filings", [])
                    ]
                except (OSError, ValueError, TypeError):
                    pass

        if not allow_network:
            return []

        stock = self.resolve_stock(tk, allow_network=True)
        if stock is None:
            return []

        entries: list[HoseFilingEntry] = []
        seen_sids: set[str] = set()
        for page_idx in range(1, max_pages + 1):
            data = self._get_json(
                HOSE_MEDIAFILES_URL.format(hose_id=stock.hose_id),
                params={"pageIndex": page_idx, "pageSize": page_size},
            )
            rows = (data.get("data") or {}).get("list") or []
            if not rows:
                break
            for row in rows:
                parsed = parse_hose_financial_filename(
                    str(row.get("fileName") or ""),
                    str(row.get("filePath") or ""),
                    ticker=stock.ticker,
                    hose_id=stock.hose_id,
                    company_name=stock.name,
                    sector=stock.sector,
                )
                if parsed is not None and parsed.source_id not in seen_sids:
                    seen_sids.add(parsed.source_id)
                    entries.append(parsed)
            paging = (data.get("data") or {}).get("paging") or {}
            if page_idx >= int(paging.get("totalPages") or 1):
                break

        entries.sort(key=lambda e: (e.published_on_vn or "", e.period_end, e.source_id), reverse=True)
        self.filings_cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps(
                {
                    "schema": "fisco-hose-filings-v1",
                    "ticker": stock.ticker,
                    "hose_id": stock.hose_id,
                    "synced_at": datetime.now(UTC).isoformat(),
                    "filings": [e.to_dict() for e in entries],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return entries

    def find_best_filing(
        self,
        ticker: str,
        *,
        requested_period: str | None = None,
        requested_scope: str | None = None,
        cutoff_iso: str | None = None,
        allow_network: bool = True,
    ) -> HoseFilingEntry | None:
        """Select the best official HOSE filing matching requested period/scope and point-in-time cutoff."""
        filings = self.list_financial_filings(ticker, allow_network=allow_network)
        if not filings:
            return None

        target_scope = requested_scope or "consolidated"
        candidates = [
            f
            for f in filings
            if (cutoff_iso is None or f.published_on_vn is None or f.published_on_vn <= cutoff_iso)
        ]
        scoped = [f for f in candidates if f.scope == target_scope]
        if scoped:
            candidates = scoped
        elif requested_scope is not None:
            # Strict scope guard: if caller explicitly asked for parent/separate, do NOT substitute consolidated!
            return None

        if requested_period:
            rp = requested_period.strip().upper()
            # Map H1 FY2025 <-> 6M FY2025 <-> Q2 FY2025 appropriately
            m_q = re.fullmatch(r"Q([1-4])\s+FY(20\d{2})", rp)
            m_6m = re.fullmatch(r"(?:6M|H1)\s+FY(20\d{2})", rp)
            m_9m = re.fullmatch(r"9M\s+FY(20\d{2})", rp)
            m_fy = re.fullmatch(r"FY(20\d{2})", rp)
            if m_q:
                q_target = f"Q{m_q.group(1)} FY{m_q.group(2)}"
                exact = [f for f in candidates if f.fiscal_period.upper() == q_target]
                candidates = exact
            elif m_6m:
                yr = m_6m.group(1)
                exact = [f for f in candidates if f.fiscal_period.upper() in {f"6M FY{yr}", f"Q2 FY{yr}"}]
                candidates = exact
            elif m_9m:
                yr = m_9m.group(1)
                exact = [f for f in candidates if f.fiscal_period.upper() == f"Q3 FY{yr}"]
                candidates = exact
            elif m_fy:
                yr = m_fy.group(1)
                exact = [f for f in candidates if f.fiscal_period.upper() == f"FY{yr}"]
                candidates = exact

        if not candidates:
            return None

        assurance_rank = {"audited": 3, "reviewed": 2, "as_filed_annual": 1, "as_filed_quarter": 0}
        candidates.sort(
            key=lambda f: (
                f.period_end,
                assurance_rank.get(f.assurance_status, 0),
                f.published_on_vn or "",
            ),
            reverse=True,
        )
        return candidates[0]

    def ensure_filing_cached(
        self,
        cache: VnPilotCache,
        entry: HoseFilingEntry,
        *,
        timeout: float = 60.0,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Download an official HOSE quarterly/annual PDF atomically into SHA-256 cache and register it."""
        existing_ver = cache.get_version_by_source_id(entry.source_id)
        if existing_ver is not None:
            existing_path = cache.cached_pdf_path(existing_ver)
            existing_ev = cache.get_event(existing_ver.event_id)
            if existing_path is not None and existing_ev is not None:
                if existing_ver.content_sha256 and sha256_hex_file(existing_path) != existing_ver.content_sha256:
                    raise ValueError(f"Cached PDF SHA-256 mismatch for {entry.source_id}")
                return existing_ev, existing_ver, existing_path

        http = self._session or requests
        resp = http.get(
            entry.pdf_url,
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 (compatible; FiSco-VN-HOSE/1.0)"},
        )
        resp.raise_for_status()
        pdf_bytes = resp.content
        n_pages = validated_pdf_page_count(pdf_bytes)
        target, actual_sha = cache.store_verified_pdf_bytes(pdf_bytes)

        now_iso = datetime.now(UTC).isoformat()
        event_id = f"VN_EVT:{entry.source_id}"
        version_id = f"VN_DOC:{entry.source_id}"
        ev = VnDisclosureEvent(
            event_id=event_id,
            entity_id=f"VN:{entry.ticker}",
            issuer=entry.ticker,
            venue_at_period_end="HOSE",
            announcement_url=entry.pdf_url,
            filename=entry.file_name,
            document_kind=entry.document_kind,
            scope=entry.scope,
            period_start=entry.period_start,
            period_end=entry.period_end,
            signed_on=None,
            published_on_vn=entry.published_on_vn,
            published_at_precision="date" if entry.published_on_vn else "unknown",
            timezone=VN_TIMEZONE,
            first_observed_at=now_iso,
            source_type="hose_portal",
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
            accounting_regime=entry.accounting_regime or _default_vn_regime(entry.ticker, entry.period_end),
            local_path=str(target),
            checked_on=now_iso[:10],
        )
        cache.register_official_version(ev, ver)
        return ev, ver, target
