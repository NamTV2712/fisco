"""Vietnam Market Provider (`VietnamVasProvider`) implementing FiSco's shared `MarketProvider` contract.

Shares FiSco's core Evidence Ledger, `Decimal` `CalcNode` tree, Verifier (`0 false VERIFIED`),
Peer Grid, declarative Charts, and Excel formula export across Vietnam listed & private PDF filings:
- Supports `VN` multi-venue registry (`HOSE`, `HNX`, `UPCOM`, and unlisted `user_upload` SMEs)
- Enforces point-in-time cutoff (`published_on_vn <= knowledge_as_of`, `Asia/Ho_Chi_Minh`)
- Enforces strict scope matching (`consolidated` vs `parent`/`separate`, HR group vs role-specific)
- Supports VAS-TT200 (< 2026), VAS-TT99 (>= 2026), Banking (QĐ16/TT49/TT27), Securities (TT210/TT334)
- Supports side-by-side version comparison (e.g. SSI Q2 filed vs H1 reviewed) with 2 SourceLocators
  and `Decimal` subtraction, citing explanatory disclosures ONLY when verbatim evidence exists.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from copy import copy
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from src.ingestion.vn_pdf_parser import (
    VAS_TT200_CODE_TO_METRIC,
    classify_pdf_pages,
    extract_vn_hr_fact_from_text,
    normalize_ws,
    ocr_box_id,
    search_vn_pdf_passages,
    strip_vietnamese_diacritics,
    verify_vas_six_equations,
)
from src.ingestion.vn_companion_disclosures import DEFAULT_COMPANION_MANIFEST, load_companion_disclosures
from src.ingestion.vn_pdf_store import (
    DEFAULT_VN_CACHE_ROOT,
    DEFAULT_VN_MANIFEST_PATH,
    VnCellOrSpanRecord,
    VnDisclosureEvent,
    VnDocumentVersion,
    VnPilotCache,
)
from src.ingestion.vn_hose_client import (
    HoseFilingEntry,
    HoseLiveClient,
)
from src.ingestion.vn_top50_catalog import (
    DEFAULT_VN_TOP50_CATALOG_PATH,
    build_top50_issuer_directory,
    ensure_top50_filing_cached,
    find_top50_filing,
    find_top50_filing_by_source_id,
    load_vn_top50_catalog,
)
from src.runtime.calc_tree import (
    CalcNode,
    DivideNode,
    LeafNode,
    SubtractNode,
    evaluate_calc_tree,
    operand_key_for,
)
from src.runtime.chart_spec import build_declarative_chart_spec
from src.runtime.market_provider import (
    NormalizedFact,
    NormalizedFiling,
    NormalizedIssuer,
    SourceLocator,
    build_peer_grid_from_provider,
    compatible_period_operands,
    reporting_scope_key,
    vietnam_accounting_regime_for_fiscal_year,
)
from src.runtime.peer_grid_export import export_peer_grid_xlsx

from src.runtime.vn_provider_answers import (
    answer_vn_advisory_brief,
    answer_vn_derived_ratio,
    answer_vn_direct_fact,
    answer_vn_note_topic,
    answer_vn_unrecognized_metric_fallback,
    answer_vn_version_diff,
)
from src.runtime.vn_provider_parsing import (
    VN_DERIVED_RATIO_SPECS,
    VN_ISSUER_DIRECTORY,
    VN_PROVIDER_ID,
    _NARROW_HR_ROLE_RE,
    _PARENT_PROFIT,
    _VAS_CELL_TO_METRIC,
    _VN_ADVISORY_RE,
    _VN_METRIC_LEAD_LABELS,
    _VN_METRIC_PATTERNS,
    _VN_NOTE_TOPIC_PATTERNS,
    _VN_SEGMENT_NOTE_CUE_RE,
    _clean_vn_lead_metric_label,
    _extract_two_comparison_cutoffs,
    _extract_vn_requested_period,
    _extract_vn_requested_scope,
    _format_vnd_display,
    _is_garbled_ocr_label,
    _normalize_date_token,
    _parse_cutoff,
    _period_matches_request,
    _requested_metrics,
)

class VietnamVasProvider:
    """Market-independent `MarketProvider` implementation for Vietnam corporate, bank, and securities filings."""

    market = "VN"
    provider_id = VN_PROVIDER_ID

    def __init__(
        self,
        *,
        cache: VnPilotCache | None = None,
        root: Path = DEFAULT_VN_CACHE_ROOT,
        manifest_path: Path = DEFAULT_VN_MANIFEST_PATH,
        top50_catalog_path: Path = DEFAULT_VN_TOP50_CATALOG_PATH,
        auto_fetch_top50: bool = False,
        auto_fetch_hose: bool = False,
        hose_client: HoseLiveClient | None = None,
        ocr_engine: Any | None = None,
        enable_pdf_extraction: bool = True,
        intent_fallback_llm: Any | None = None,
        narrative_embedder: Any | None = None,
        use_narrative_reranker: bool = False,
        companion_manifest_path: Path | None = DEFAULT_COMPANION_MANIFEST,
    ) -> None:
        self.cache = cache if cache is not None else VnPilotCache(root=root, manifest_path=manifest_path)
        self.top50_catalog_path = Path(top50_catalog_path)
        self.auto_fetch_top50 = auto_fetch_top50
        self.auto_fetch_hose = auto_fetch_hose
        self.hose_client = hose_client if hose_client is not None else HoseLiveClient(cache_root=self.cache.root)
        self.ocr_engine = ocr_engine
        self.enable_pdf_extraction = enable_pdf_extraction
        self.intent_fallback_llm = intent_fallback_llm
        self.narrative_embedder = narrative_embedder
        self.use_narrative_reranker = use_narrative_reranker
        self._companion_disclosures = load_companion_disclosures(companion_manifest_path)
        self._facts: list[NormalizedFact] = []
        self._notes: list[dict[str, Any]] = []
        self._custom_issuers: dict[str, dict[str, Any]] = {}
        self._export_source_id: str | None = None
        self._extracted_cache: dict[tuple[str, str], tuple[list[NormalizedFact], list[dict[str, Any]]]] = {}
        self._note_tables_cache: dict[str, list[Any]] = {}

    def find_companion_disclosures(
        self, *, ticker: str, market: str, fiscal_period: str, scope: str, knowledge_as_of: str | None,
    ) -> list[dict[str, Any]]:
        cutoff = date.fromisoformat(knowledge_as_of) if knowledge_as_of else None
        matches = [
            doc for doc in self._companion_disclosures.values()
            if (doc.ticker, doc.market, doc.period, doc.scope) == (ticker, market, fiscal_period, scope)
            and (cutoff is None or doc.published <= cutoff)
        ]
        matches.sort(key=lambda doc: (doc.published, doc.source_id), reverse=True)
        return [doc.as_candidate(self.cache.root) for doc in matches]

    def companion_pdf(self, source_id: str) -> tuple[Path, str] | None:
        doc = self._companion_disclosures.get(source_id)
        return (doc.local_path(self.cache.root), doc.sha256) if doc is not None else None

    def list_hose_filings(
        self,
        ticker: str,
        *,
        allow_network: bool = True,
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """List official quarterly & annual HOSE financial statement PDFs for a ticker."""
        entries = self.hose_client.list_financial_filings(
            ticker,
            allow_network=allow_network,
            force_refresh=force_refresh,
        )
        cached_sids = {v.source_id: self.cache.cached_pdf_path(v) is not None for v in self.cache.versions}
        out: list[dict[str, Any]] = []
        for e in entries:
            d = e.to_dict()
            d["cached_locally"] = bool(cached_sids.get(e.source_id, False))
            d["local_pdf_url"] = f"/api/vn/pdf/{e.source_id}.pdf" if d["cached_locally"] else None
            out.append(d)
        return out

    def fetch_hose_source(
        self, source_id: str, *, fiscal_year: int | None = None,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Resolve the exact live listing selected in the workspace, including scope and assurance."""
        ticker = source_id.partition("_")[0]
        for entry in self.hose_client.list_financial_filings(ticker):
            if entry.source_id == source_id and entry.ticker == ticker:
                if fiscal_year is not None and fiscal_year != entry.fiscal_year:
                    raise ValueError("Fiscal year does not match the selected filing.")
                return self.hose_client.ensure_filing_cached(self.cache, entry)
        raise KeyError("The selected HOSE filing is no longer listed.")

    def fetch_hose_filing(
        self,
        ticker: str,
        *,
        requested_period: str | None = None,
        requested_scope: str | None = None,
        cutoff_iso: str | None = None,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Discover and atomically cache one official HOSE quarterly or annual PDF on demand."""
        entry = self.hose_client.find_best_filing(
            ticker,
            requested_period=requested_period,
            requested_scope=requested_scope,
            cutoff_iso=cutoff_iso,
            allow_network=True,
        )
        if entry is None:
            raise KeyError(
                f"No official HOSE filing found for '{ticker}' (period={requested_period}, scope={requested_scope}, cutoff={cutoff_iso})."
            )
        return self.hose_client.ensure_filing_cached(self.cache, entry)

    def list_top50_catalog(self) -> list[dict[str, Any]]:
        """Return Top-50 Vietnam companies + official HOSE filings with local cache flags."""
        cached_sids = {
            v.source_id: self.cache.cached_pdf_path(v) is not None
            for v in self.cache.versions
        }
        items: list[dict[str, Any]] = []
        for co in load_vn_top50_catalog(self.top50_catalog_path):
            d = co.to_dict()
            for f in d["filings"]:
                sid = f["source_id"]
                f["cached_locally"] = bool(cached_sids.get(sid, False))
                f["local_pdf_url"] = f"/api/vn/pdf/{sid}.pdf" if f["cached_locally"] else None
            items.append(d)
        return items

    def fetch_top50_filing(
        self,
        ticker_or_source_id: str,
        *,
        fiscal_year: int | None = None,
        cutoff_iso: str | None = None,
        session: Any | None = None,
        timeout: float = 60.0,
    ) -> tuple[VnDisclosureEvent, VnDocumentVersion, Path]:
        """Download and verify one official Top-50 HOSE PDF on-demand into atomic SHA-256 cache."""
        entry = find_top50_filing_by_source_id(ticker_or_source_id, catalog_path=self.top50_catalog_path)
        if entry is None:
            resolved = self.resolve_issuer(ticker_or_source_id)
            entry = find_top50_filing(
                resolved.ticker,
                fiscal_year=fiscal_year,
                cutoff_iso=cutoff_iso,
                catalog_path=self.top50_catalog_path,
            )
        if entry is None:
            raise KeyError(f"No Top-50 official HOSE filing found for '{ticker_or_source_id}' (year={fiscal_year}).")
        return ensure_top50_filing_cached(self.cache, entry, timeout=timeout, session=session)

    def _maybe_auto_fetch_top50(
        self,
        *,
        issuer_ticker: str,
        requested_period: str | None,
        cutoff_iso: str,
        selected_source_id: str | None = None,
    ) -> VnDocumentVersion | None:
        """Lazily fetch one official Top-50 HOSE PDF when `auto_fetch_top50=True` and not cached yet."""
        if not self.auto_fetch_top50:
            return None
        if selected_source_id:
            existing = self.cache.get_version_by_source_id(selected_source_id) or self.cache.get_version(selected_source_id)
            if existing is not None and self.cache.cached_pdf_path(existing) is not None:
                return existing
            entry = find_top50_filing_by_source_id(selected_source_id, catalog_path=self.top50_catalog_path)
            if entry is not None:
                _, ver, _ = ensure_top50_filing_cached(self.cache, entry)
                return ver
            return None

        req_fy: int | None = None
        if requested_period:
            rp_up = requested_period.strip().upper()
            if rp_up.startswith(("Q", "6M", "9M", "H1")):
                # Top-50 catalog only holds annual audited PDFs; let HoseLiveClient handle quarters/H1!
                return None
            m_yr = re.search(r"(20\d{2})", rp_up)
            if m_yr:
                req_fy = int(m_yr.group(1))

        # Check if we already have a cached PDF for this ticker matching requested year & cutoff
        for ver in self.cache.versions:
            if ver.issuer != issuer_ticker:
                continue
            if self.cache.cached_pdf_path(ver) is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None or (ev.source_type == "user_upload" and not ev.published_on_vn):
                continue
            if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                continue
            if reporting_scope_key(ev.scope) != "consolidated":
                continue
            if req_fy is None or (ev.period_end == f"{req_fy}-12-31" and "q4" not in ev.document_kind.lower()):
                return ver

        entry = find_top50_filing(
            issuer_ticker,
            fiscal_year=req_fy,
            cutoff_iso=cutoff_iso,
            catalog_path=self.top50_catalog_path,
        )
        if entry is None:
            return None
        try:
            _, ver, _ = ensure_top50_filing_cached(self.cache, entry)
            return ver
        except Exception:
            return None

    def _maybe_auto_fetch_hose(
        self,
        *,
        issuer_ticker: str,
        requested_period: str | None,
        requested_scope: str | None,
        cutoff_iso: str,
    ) -> VnDocumentVersion | None:
        """Lazily fetch ONE official HOSE quarterly or annual PDF on-demand when `auto_fetch_hose=True`."""
        if not self.auto_fetch_hose or not issuer_ticker:
            return None

        target_scope = requested_scope or "consolidated"
        comparative = []
        # Check if we already have a cached PDF matching requested period + scope + cutoff
        for ver in self.cache.versions:
            if ver.issuer != issuer_ticker:
                continue
            if self.cache.cached_pdf_path(ver) is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None or (ev.source_type == "user_upload" and not ev.published_on_vn):
                continue
            if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                continue
            if reporting_scope_key(ev.scope) != target_scope:
                continue
            if requested_period is None:
                return ver
            rp_up = requested_period.strip().upper()
            ev_end = ev.period_end or ""
            if rp_up.startswith("FY") and ev_end == f"{rp_up[-4:]}-12-31" and "q4" not in ev.document_kind.lower():
                return ver
            if rp_up.startswith("Q1") and ev_end == f"{rp_up[-4:]}-03-31":
                return ver
            if rp_up.startswith(("Q2", "6M", "H1")) and ev_end == f"{rp_up[-4:]}-06-30":
                return ver
            if rp_up.startswith(("Q3", "9M")) and ev_end == f"{rp_up[-4:]}-09-30":
                return ver
            if rp_up.startswith("Q4") and ev_end == f"{rp_up[-4:]}-12-31" and "q4" in ev.document_kind.lower():
                return ver
            if ev_end[:4] >= rp_up[-4:]:
                comparative.append(ver)

        # Check comparative columns only after looking for an exact document.
        for ver in comparative:
            cached_facts, _ = self._ensure_extracted_facts_for_version(ver)
            if any(_period_matches_request(f.fiscal_period, f.period_end or "", {requested_period}) for f in cached_facts):
                return ver

        try:
            entry = self.hose_client.find_best_filing(
                issuer_ticker,
                requested_period=requested_period,
                requested_scope=requested_scope if requested_scope else target_scope,
                cutoff_iso=cutoff_iso,
                allow_network=True,
            )
            if entry is None:
                return None
            _, ver, _ = self.hose_client.ensure_filing_cached(self.cache, entry)
            return ver
        except Exception:
            return None

    def _get_ocr_engine(self) -> Any | None:
        if self.ocr_engine is not None:
            return self.ocr_engine
        try:
            from src.ingestion.vn_ocr_paddle import PaddleVnOcrEngine

            eng = PaddleVnOcrEngine(models_root=self.cache.models_dir, cpu_threads=1)
            eng.verified_models()
            self.ocr_engine = eng
            return eng
        except Exception:
            return None

    def _ensure_extracted_facts_for_version(
        self,
        ver: VnDocumentVersion,
        *, require_attribution: bool = False,
    ) -> tuple[list[NormalizedFact], list[dict[str, Any]]]:
        """Extract & verify cells from a real cached PDF version, returning `(verified_facts, abstained_cells)`."""
        if not self.enable_pdf_extraction:
            return [], []
        pdf_path = self.cache.cached_pdf_path(ver)
        if pdf_path is None or not pdf_path.is_file():
            return [], []

        mem_key = (ver.version_id, ver.content_sha256)
        # A separate indexing worker can replace a failed extraction without
        # changing the PDF hash. Re-read the shared cache on PostgreSQL requests.
        if not require_attribution and self.cache.extraction_reader is None and mem_key in self._extracted_cache:
            return self._extracted_cache[mem_key]

        from src.ingestion.vn_table_extractor import extract_and_verify_pdf_tables

        ev = self.cache.get_event(ver.event_id)
        doc = extract_and_verify_pdf_tables(
            pdf_path,
            cache=self.cache,
            ocr_engine=self._get_ocr_engine(),
            require_attribution=require_attribution,
            content_sha256=ver.content_sha256,
            official_scope=reporting_scope_key(ev.scope) if ev else None,
        )
        issuer = self.resolve_issuer(ver.issuer)
        filing_date = (ev.published_on_vn if ev else None) or ""
        form_type = ev.document_kind if ev else "financial_statements"
        rev_kind = "RESTATED" if ver.previous_version_id else "ORIGINAL"

        verified_facts: list[NormalizedFact] = []
        abstained_cells: list[dict[str, Any]] = []
        for rec in doc.cells:
            metric_id = _VAS_CELL_TO_METRIC.get((rec.statement_kind, rec.line_code or ""))
            if metric_id is None:
                continue
            if rec.verification_status != "VERIFIED" or rec.decimal_value is None:
                abstained_cells.append(
                    {
                        "metric_id": metric_id,
                        "reporting_scope": rec.scope,
                        "line_code": rec.line_code,
                        "page_1based": rec.page_1based,
                        "bbox": list(rec.bbox) if rec.bbox is not None else None,
                        "checks": list(rec.checks),
                        "raw_text": rec.raw_text,
                        "period_end": rec.period_end,
                        "period_label": rec.period_label,
                    }
                )
                continue
            val = Decimal(rec.decimal_value)
            # Normalize B02 deductions (02) and COGS (11) to canonical positive magnitude across
            # both KPMG/PwC (positive) and EY (parenthesized negative) layouts so shared Chat & Excel
            # formulas `(revenue - cost_of_revenue) / revenue` are always exact while `loc.cell_text`
            # preserves the verbatim printed string from the PDF.
            if metric_id in {"cost_of_revenue", "revenue_deductions", "operating_expenses_bank", "interest_expense", "selling_expenses"}:
                val = abs(val)
            unit_mult = int(Decimal(rec.unit_multiplier))
            loc = SourceLocator(
                locator_type="pdf_table_cell",
                filing_id=ver.version_id,
                official_url=f"{ver.pdf_url}#page={rec.page_1based}" if ver.pdf_url else None,
                content_sha256=f"sha256:{rec.content_sha256}",
                section=f"{rec.statement_kind} ({rec.scope})",
                page=rec.page_1based,
                page_index0=rec.page_index0,
                page_width=rec.page_width,
                page_height=rec.page_height,
                rotation=rec.rotation,
                bbox=rec.bbox,
                table_row=rec.table_row,
                table_column=rec.table_col,
                row_label=rec.row_label,
                column_header=rec.column_header,
                cell_text=rec.raw_text,
                quoted_span=(("" if rec.statement_kind == "B05" else f"Mã số {rec.line_code} — ")
                             + f"{rec.row_label} ({rec.column_header or rec.period_end}): {rec.raw_text} {rec.unit_label}"),
                concept_id=f"VAS:{rec.statement_kind}:{rec.line_code}",
                binding_method=rec.extraction_method,
                extraction_method=rec.extraction_method,
            )
            fact_period_end = rec.period_end or (ev.period_end if ev else "")
            if rec.period_kind == "annual" and len(fact_period_end) >= 4 and fact_period_end[:4].isdigit():
                fact_period_start: str | None = f"{fact_period_end[:4]}-01-01"
            elif rec.statement_kind == "B05" and rec.period_kind == "instant":
                fact_period_start = None
            elif ev and ev.period_start and fact_period_end == ev.period_end:
                fact_period_start = ev.period_start
            else:
                fact_period_start = None
            verified_facts.append(
                NormalizedFact(
                    fact_id=rec.record_id,
                    issuer_id=issuer.issuer_id,
                    filing_id=ver.version_id,
                    market=self.market,
                    provider=self.provider_id,
                    metric_id=metric_id,
                    fiscal_period=rec.period_label,
                    period_start=fact_period_start,
                    period_end=fact_period_end,
                    reporting_scope=rec.scope,
                    accounting_basis=ver.accounting_regime,
                    value=val,
                    currency="VND",
                    scale=unit_mult,
                    filing_date=filing_date,
                    form_type=form_type,
                    revision_kind=rev_kind,
                    original_filing_id=ver.previous_version_id,
                    locator=loc,
                )
            )
        self._extracted_cache[mem_key] = (verified_facts, abstained_cells)
        return verified_facts, abstained_cells

    def register_issuer(
        self,
        ticker: str,
        *,
        name: str,
        venue: str | None = None,
        sector: str = "corporate",
        aliases: Sequence[str] = (),
    ) -> None:
        t = ticker.strip().upper()
        self._custom_issuers[t] = {
            "name": name,
            "venue": venue.strip().upper() if venue else None,
            "sector": sector,
            "aliases": tuple(strip_vietnamese_diacritics(a).casefold() for a in (t, name, *aliases)),
        }

    def add_facts(self, facts: Sequence[NormalizedFact]) -> None:
        self._facts.extend(facts)

    def add_note_passage(
        self,
        *,
        issuer: str,
        filing_id: str,
        topic: str,
        period_label: str,
        scope: str,
        published_on_vn: str,
        page_1based: int,
        section: str,
        quoted_span: str,
        content_sha256: str,
        official_url: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        extraction_method: str = "native_pdf_text",
    ) -> None:
        self._notes.append(
            {
                "issuer": issuer.strip().upper(),
                "filing_id": filing_id,
                "topic": topic,
                "period_label": period_label,
                "scope": scope,
                "published_on_vn": published_on_vn,
                "page_1based": page_1based,
                "page_index0": page_1based - 1,
                "section": section,
                "quoted_span": normalize_ws(quoted_span),
                "content_sha256": content_sha256,
                "official_url": official_url,
                "bbox": bbox,
                "extraction_method": extraction_method,
            }
        )

    def _all_issuers(self) -> dict[str, dict[str, Any]]:
        merged = build_top50_issuer_directory(self.top50_catalog_path)
        for tk, info in VN_ISSUER_DIRECTORY.items():
            if tk in merged:
                # Preserve Top-50 metadata while honoring explicit pilot aliases/names
                merged[tk] = {
                    **merged[tk],
                    **info,
                    "aliases": tuple(dict.fromkeys((*info.get("aliases", ()), *merged[tk].get("aliases", ())))),
                }
            else:
                merged[tk] = dict(info)
        merged.update(self._custom_issuers)
        for ev in self.cache.events:
            if ev.issuer not in merged:
                merged[ev.issuer] = {
                    "name": ev.issuer,
                    "aliases": (ev.issuer.casefold(),),
                    "venue": ev.venue_at_period_end,
                    "sector": "corporate",
                }
        return merged

    def resolve_issuer(self, query: str) -> NormalizedIssuer:
        cleaned = strip_vietnamese_diacritics(query or "").strip()
        if not cleaned:
            raise ValueError("Empty Vietnam issuer query.")
        directory = self._all_issuers()
        upper = cleaned.upper()
        if upper in directory:
            info = directory[upper]
            venue = info.get("venue")
            return NormalizedIssuer(
                issuer_id=f"VN:{upper}",
                market=self.market,
                provider=self.provider_id,
                ticker=upper,
                name=str(info["name"]),
                native_id=f"{venue}:{upper}" if venue else f"PRIVATE:{upper}",
                default_currency="VND",
                accounting_regime=str(info.get("regime_2024") or "VAS-TT200"),
                extra={"venue": venue, "country": "VN", "sector": info.get("sector", "corporate")},
            )
        low = cleaned.casefold()
        for ticker, info in directory.items():
            aliases = info.get("aliases") or ()
            if low in aliases or any(re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", low) for a in aliases if len(a) >= 3):
                venue = info.get("venue")
                return NormalizedIssuer(
                    issuer_id=f"VN:{ticker}",
                    market=self.market,
                    provider=self.provider_id,
                    ticker=ticker,
                    name=str(info["name"]),
                    native_id=f"{venue}:{ticker}" if venue else f"PRIVATE:{ticker}",
                    default_currency="VND",
                    accounting_regime=str(info.get("regime_2024") or "VAS-TT200"),
                    extra={"venue": venue, "country": "VN", "sector": info.get("sector", "corporate")},
                )
        raise ValueError(f"Could not resolve Vietnam issuer '{query}'.")

    def extract_issuers_from_question(self, question: str) -> list[NormalizedIssuer]:
        raw_q = question or ""
        folded = strip_vietnamese_diacritics(raw_q).casefold()
        found_with_pos: list[tuple[int, int, NormalizedIssuer]] = []
        seen: set[str] = set()
        # The composer can supply a ticker prefix or an explicit pair of
        # peers. Preserve the city/currency guards for HCM and VND in prose.
        explicit: dict[str, int] = {}
        prefix = re.match(r"\s*([a-z]{3})(?:\s+fy\d{4})?\s*:", folded)
        if prefix:
            explicit[prefix[1]] = prefix.start(1)
        pair = re.search(r"\bso sanh\b.*?\bgiua\s+([a-z]{3})\s+va\s+([a-z]{3})\b", folded)
        if pair:
            explicit.update({pair[i]: pair.start(i) for i in (1, 2)})
        for dict_idx, (ticker, info) in enumerate(self._all_issuers().items()):
            tk_low = ticker.casefold()
            match_pos: int | None = None
            if tk_low in explicit:
                match_pos = explicit[tk_low]
            elif ticker == "VND":
                # Guard against Vietnamese Dong currency mentions ("triệu VND", "tỷ VND", "(VND)")
                m = re.search(r"\bvndirect\b|chung\s+khoan\s+vnd\b|ctck\s+vnd\b|(?:ma|co\s+phieu)\s+vnd\b", folded)
                if m:
                    match_pos = m.start()
            elif ticker == "HCM":
                # Guard against city mentions ("TP. HCM", "TP HCM", "tại HCM") while matching company/ticker references
                issuer_context = re.search(
                    r"\bhsc\b|chung\s+khoan\s+(?:tp\.?\s*)?hcm\b|(?:ma|co\s+phieu|cua)\s+hcm\b"
                    r"|\bhcm(?:['’]s\b|\s+(?:nam|quy|fy20|report\w*|disclos\w*))"
                    r"|\b(?:issuer|ticker|at|of)\s+hcm\b", folded)
                city_context = re.search(r"(?:tp\.?|thanh\s+pho|tai|o|city of)\s+hcm\b|\bhcm\s+city\b", folded)
                if issuer_context and not city_context:
                    match_pos = issuer_context.start()
            elif ticker in {"BID", "GAS", "POW", "REE"}:
                # Avoid English common words ("bid", "gas", "pow") unless explicit uppercase ticker or company alias
                m = re.search(r"(?<!\w)" + re.escape(ticker) + r"(?!\w)", raw_q)
                if m:
                    match_pos = m.start()
                else:
                    for alias in info.get("aliases") or ():
                        if alias != tk_low and len(alias) >= 3:
                            ma = re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", folded)
                            if ma and (match_pos is None or ma.start() < match_pos):
                                match_pos = ma.start()
            else:
                m = re.search(r"(?<!\w)" + re.escape(tk_low) + r"(?!\w)", folded)
                if m:
                    match_pos = m.start()
                for alias in info.get("aliases") or ():
                    if len(alias) >= 3:
                        ma = re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", folded)
                        if ma and (match_pos is None or ma.start() < match_pos):
                            match_pos = ma.start()
            if match_pos is not None and ticker not in seen:
                seen.add(ticker)
                found_with_pos.append((match_pos, dict_idx, self.resolve_issuer(ticker)))
        found_with_pos.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in found_with_pos]

    def list_filings_and_events(
        self,
        issuer: str,
        *,
        knowledge_as_of: date | str | None = None,
        forms: Sequence[str] | None = None,
        start_date: date | str | None = None,
        limit: int = 20,
        force_revalidate: bool = False,
    ) -> list[NormalizedFiling]:
        resolved = self.resolve_issuer(issuer)
        cutoff = _parse_cutoff(knowledge_as_of)
        cutoff_iso = cutoff.isoformat()
        start_iso = _parse_cutoff(start_date).isoformat() if start_date is not None else None
        allowed_forms = {f.upper() for f in forms} if forms else None

        out: list[NormalizedFiling] = []
        for ver in self.cache.versions:
            if ver.issuer != resolved.ticker:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None:
                continue
            pub_date = ev.published_on_vn
            if pub_date is not None and pub_date > cutoff_iso:
                continue
            if start_iso is not None and pub_date is not None and pub_date < start_iso:
                continue
            if allowed_forms is not None and ev.document_kind.upper() not in allowed_forms:
                continue
            rev_kind = "RESTATED" if ver.previous_version_id else "ORIGINAL"
            out.append(
                NormalizedFiling(
                    filing_id=ver.version_id,
                    issuer_id=resolved.issuer_id,
                    market=self.market,
                    provider=self.provider_id,
                    form_type=ev.document_kind,
                    filing_date=pub_date or (ver.checked_on or ""),
                    report_date=ev.period_end,
                    published_at=f"{pub_date}T17:00:00+07:00" if pub_date else None,
                    official_url=ver.pdf_url,
                    content_sha256=f"sha256:{ver.content_sha256}" if ver.content_sha256 else "",
                    revision_kind=rev_kind,
                    original_filing_id=ver.previous_version_id,
                    accounting_regime=ver.accounting_regime,
                    reporting_scope=ev.scope,
                )
            )
        out.sort(key=lambda f: (f.filing_date, f.report_date or "", f.filing_id), reverse=True)
        return out[:limit]

    def _selected_version(self, source_id: str, cutoff_iso: str) -> VnDocumentVersion | None:
        ver = self.cache.get_version_by_source_id(source_id) or self.cache.get_version(source_id)
        if ver is None:
            return None
        event = self.cache.get_event(ver.event_id)
        if event is None or (event.published_on_vn and event.published_on_vn > cutoff_iso):
            return None
        return ver

    def retrieve_financial_facts(
        self,
        issuer: str,
        *,
        metrics: Sequence[str],
        periods: Sequence[str] | None = None,
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        requested_currency: str | None = None,
        requested_scope: str | None = None,
        selected_source_id: str | None = None,
    ) -> list[NormalizedFact]:
        resolved = self.resolve_issuer(issuer)
        cutoff_iso = _parse_cutoff(knowledge_as_of).isoformat()
        wanted_metrics = set(metrics)
        wanted_periods = set(periods) if periods else None
        active_sid = selected_source_id or self._export_source_id

        candidate_facts: list[NormalizedFact] = []
        needs_table_extraction = not wanted_metrics or bool(wanted_metrics - {"headcount", "avg_monthly_income"})

        extraction_options = {"require_attribution": True} if "net_income_parent" in wanted_metrics else {}
        if active_sid:
            ver = self._selected_version(active_sid, cutoff_iso)
            if ver is None or ver.issuer != resolved.ticker:
                return []
            # Real PDF extracted facts from this exact pinned version (allows user uploads without published_on_vn!)
            pdf_facts, _ = self._ensure_extracted_facts_for_version(ver, **extraction_options) if needs_table_extraction else ([], [])
            seen_keys = {(f.filing_id, f.metric_id, f.fiscal_period, f.period_end) for f in pdf_facts}
            candidate_facts.extend(pdf_facts)
            for f in self._facts:
                if f.filing_id == ver.version_id and (f.filing_id, f.metric_id, f.fiscal_period, f.period_end) not in seen_keys:
                    candidate_facts.append(f)
        else:
            # Lazily extract verified facts from all cached official versions of this issuer known by cutoff
            pdf_facts_all: list[NormalizedFact] = []
            if needs_table_extraction:
                years = [re.search(r"(?:19|20)\d{2}", period) for period in wanted_periods or ()]
                earliest = min(m[0] for m in years if m) if years and all(years) else None
                for ver in self.cache.versions:
                    if ver.issuer != resolved.ticker:
                        continue
                    ev = self.cache.get_event(ver.event_id)
                    if ev is None:
                        continue
                    if ev.source_type == "user_upload" and not ev.published_on_vn:
                        # Unverified uploads without publication dates are only queried when explicitly selected
                        continue
                    if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                        continue
                    if earliest and ev.period_end and ev.period_end[:4] < earliest:
                        continue
                    if requested_scope and ev.scope != "as_labeled_in_section" and reporting_scope_key(ev.scope) != reporting_scope_key(requested_scope):
                        continue
                    vf, _ = self._ensure_extracted_facts_for_version(ver, **extraction_options)
                    pdf_facts_all.extend(vf)

            seen_pdf_keys = {(f.filing_id, f.metric_id, f.fiscal_period, f.period_end) for f in pdf_facts_all}
            candidate_facts.extend(pdf_facts_all)
            for f in self._facts:
                if f.issuer_id != resolved.issuer_id:
                    continue
                if (f.filing_id, f.metric_id, f.fiscal_period, f.period_end) in seen_pdf_keys:
                    continue
                candidate_facts.append(f)

        # Pass line 440 through exactly the same filters and revision policy as line 270.
        eligible_metrics = set(wanted_metrics)
        if "total_assets" in wanted_metrics:
            eligible_metrics.add("total_liabilities_and_equity")
        eligible: list[NormalizedFact] = []
        for fact in candidate_facts:
            if fact.issuer_id != resolved.issuer_id:
                continue
            if eligible_metrics and fact.metric_id not in eligible_metrics:
                continue
            if wanted_periods is not None and not _period_matches_request(fact.fiscal_period, fact.period_end or "", wanted_periods):
                continue
            if fact.filing_date and fact.filing_date > cutoff_iso:
                continue
            if requested_currency and fact.currency.upper() != requested_currency.upper():
                continue
            if requested_scope and reporting_scope_key(fact.reporting_scope) != reporting_scope_key(requested_scope):
                continue
            eligible.append(fact)

        # Group by (metric_id, fiscal_period, period_end) so Q3 standalone & 9M YTD never collide!
        grouped: dict[tuple[str, str, str], list[NormalizedFact]] = {}
        for f in eligible:
            grouped.setdefault((f.metric_id, f.fiscal_period, f.period_end or ""), []).append(f)

        selected: list[NormalizedFact] = []
        for items in grouped.values():
            if requested_scope is None:
                consol = [f for f in items if f.reporting_scope in {"consolidated", "group"}]
                if consol:
                    items = consol
            items.sort(key=lambda f: (f.filing_date, f.filing_id))
            if revision_policy == "as_originally_reported":
                originals = [f for f in items if f.revision_kind == "ORIGINAL"]
                selected.append(originals[0] if originals else items[0])
            else:
                selected.append(items[-1])

        # Prefer a reported 270. Preserve the original 440 locator when using the VAS identity.
        if "total_assets" in wanted_metrics:
            have_assets_periods = {(f.fiscal_period, f.period_end or "") for f in selected if f.metric_id == "total_assets"}
            derived = [
                replace(f, metric_id="total_assets", fact_id=f"{f.fact_id}:vas_440_to_270")
                for f in selected if f.metric_id == "total_liabilities_and_equity"
                and (f.fiscal_period, f.period_end or "") not in have_assets_periods
            ]
            selected = [f for f in selected if f.metric_id in wanted_metrics] + derived
        return selected

    def open_cited_evidence(
        self,
        issuer: str,
        filing_id: str,
        *,
        locator: SourceLocator | None = None,
        query: str | None = None,
        max_blocks: int = 8,
        knowledge_as_of: date | str | None = None,
    ) -> dict[str, Any]:
        resolved = self.resolve_issuer(issuer)
        ver = self.cache.get_version(filing_id) or self.cache.get_version_by_source_id(filing_id)
        ev = self.cache.get_event(ver.event_id) if ver else None
        pdf_path = self.cache.cached_pdf_path(ver) if ver else None

        page_1based = locator.page if locator and locator.page else (locator.page_index0 + 1 if locator and locator.page_index0 is not None else 1)
        page_info: dict[str, Any] = {}
        if pdf_path is not None:
            probes = classify_pdf_pages(pdf_path, pages_1based=[page_1based], include_text=True)
            if probes:
                pr = probes[0]
                page_info = {
                    **pr.to_dict(),
                    "text_excerpt": pr.text[:1200],
                }
        return {
            "market": self.market,
            "provider": self.provider_id,
            "issuer": resolved.to_dict(),
            "filing_id": filing_id,
            "official_url": (ver.pdf_url if ver else None) or (locator.official_url if locator else None),
            "official_page_url": (
                f"{ver.pdf_url}#page={page_1based}" if ver and ver.pdf_url and page_1based else None
            ),
            "local_pdf_path": str(pdf_path) if pdf_path else None,
            "content_sha256": f"sha256:{ver.content_sha256}" if ver and ver.content_sha256 else (locator.content_sha256 if locator else ""),
            "published_on_vn": ev.published_on_vn if ev else None,
            "scope": ev.scope if ev else None,
            "accounting_regime": ver.accounting_regime if ver else None,
            "locator": locator.to_dict() if locator else None,
            "page_probe": page_info,
        }

    def compare_versions(
        self,
        issuer: str,
        *,
        period: str,
        cutoff_early: date | str,
        cutoff_late: date | str,
        metrics: Sequence[str] | None = None,
        scope: str = "consolidated",
    ) -> dict[str, Any]:
        """Compare two filing versions of the same issuer/period/scope across two cutoffs (e.g. SSI 01/08 vs 15/08/2024).

        Preserves BOTH SourceLocators and exact `Decimal` subtraction. Attaches an explanation ONLY when
        a verbatim explanatory disclosure/note passage is bound to the later version.
        """
        resolved = self.resolve_issuer(issuer)
        early_iso = _parse_cutoff(cutoff_early).isoformat()
        late_iso = _parse_cutoff(cutoff_late).isoformat()

        early_filings = self.list_filings_and_events(resolved.ticker, knowledge_as_of=early_iso)
        late_filings = self.list_filings_and_events(resolved.ticker, knowledge_as_of=late_iso)

        if early_iso >= late_iso:
            raise ValueError("The first cutoff must precede the second cutoff")
        # An empty metric filter asks the provider for all eligible facts, including
        # those extracted lazily from PDFs and never registered in self._facts.
        wanted = list(metrics or ())
        early_facts = {
            f.metric_id: f
            for f in self.retrieve_financial_facts(
                resolved.ticker,
                metrics=wanted,
                periods=[period],
                knowledge_as_of=early_iso,
                revision_policy="latest_known_by_cutoff",
                requested_scope=scope,
            )
        }
        late_facts = {
            f.metric_id: f
            for f in self.retrieve_financial_facts(
                resolved.ticker,
                metrics=wanted,
                periods=[period],
                knowledge_as_of=late_iso,
                revision_policy="latest_known_by_cutoff",
                requested_scope=scope,
            )
        }

        diffs: list[dict[str, Any]] = []
        for mid in wanted or sorted(early_facts.keys() & late_facts.keys()):
            f_early = early_facts.get(mid)
            f_late = late_facts.get(mid)
            if f_early is None or f_late is None:
                continue
            if not compatible_period_operands(f_early, f_late):
                continue
            # Build exact Decimal CalcNode subtraction keeping both source operands
            node_early = self._leaf_from_fact(f_early, resolved)
            node_late = self._leaf_from_fact(f_late, resolved)
            diff_node = SubtractNode(left=node_late, right=node_early, unit=f_late.currency)
            delta = evaluate_calc_tree(diff_node)

            # Attach explanation ONLY if verbatim explanatory disclosure exists for the later version
            explanations = [
                n
                for n in self._notes
                if n["issuer"] == resolved.ticker
                and n["filing_id"] == f_late.filing_id
                and n["topic"] in {"restatement_explanation", "auditor_opinion"}
            ]
            diffs.append(
                {
                    "metric_id": mid,
                    "fiscal_period": period,
                    "scope": f_late.reporting_scope,
                    "currency": f_late.currency,
                    "early_filing_id": f_early.filing_id,
                    "early_published_on_vn": f_early.filing_date,
                    "early_value": str(f_early.value),
                    "early_display": _format_vnd_display(f_early.value, scale=f_early.scale, unit=f_early.currency),
                    "early_locator": f_early.locator.to_dict(),
                    "late_filing_id": f_late.filing_id,
                    "late_published_on_vn": f_late.filing_date,
                    "late_value": str(f_late.value),
                    "late_display": _format_vnd_display(f_late.value, scale=f_late.scale, unit=f_late.currency),
                    "late_locator": f_late.locator.to_dict(),
                    "delta_value": str(delta),
                    "delta_display": _format_vnd_display(delta, scale=f_late.scale, unit=f_late.currency),
                    "value_changed": delta != 0,
                    "calc_tree": diff_node.to_dict(),
                    "verified_explanation": explanations[0] if explanations else None,
                    "explanation_status": "verified_disclosure" if explanations else "arithmetic_diff_only_no_explanatory_filing",
                }
            )

        return {
            "schema": "fisco-vn-version-diff-v1",
            "market": self.market,
            "issuer": resolved.to_dict(),
            "period": period,
            "scope": scope,
            "cutoff_early": early_iso,
            "cutoff_late": late_iso,
            "early_filings_visible": [f.filing_id for f in early_filings],
            "late_filings_visible": [f.filing_id for f in late_filings],
            "diffs": diffs,
        }

    def _try_live_pdf_hr_lookup(
        self,
        *,
        issuer: NormalizedIssuer,
        metric_id: str,
        cutoff: date,
        pinned_ver: VnDocumentVersion | None,
        requested_scope: str | None,
        requested_period: str | None,
    ) -> NormalizedFact | None:
        """Read HR fact directly from a real cached Vietnam PDF (e.g. FPT page 123, VCB page 58)."""
        filings = self.list_filings_and_events(issuer.ticker, knowledge_as_of=cutoff)
        query_hint = (
            "nhân sự tập đoàn 31/12 tổng số cán bộ"
            if metric_id == "headcount"
            else "thu nhập bình quân triệu đồng tháng"
        )
        for f in filings:
            if pinned_ver and f.filing_id != pinned_ver.version_id:
                continue
            if not f.report_date or (requested_period and requested_period != f"FY{f.report_date[:4]}"):
                continue
            ver = self.cache.get_version(f.filing_id)
            if ver is None:
                continue
            pdf_path = self.cache.cached_pdf_path(ver)
            if pdf_path is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None or (not pinned_ver and not ev.published_on_vn):
                continue
            if requested_scope and reporting_scope_key(ev.scope) != reporting_scope_key(requested_scope):
                continue
            # Scan top candidate pages (long annual reports can mention HR across 30+ pages)
            hits = search_vn_pdf_passages(pdf_path, query_hint, top_k=40)
            best_match: tuple[int, dict[str, Any], dict[str, Any]] | None = None
            for hit in hits:
                extracted = extract_vn_hr_fact_from_text(hit["text"], metric_kind=metric_id)
                if extracted is None:
                    continue
                span_low = extracted["quoted_span"].casefold()
                # Prefer group-wide / year-end headcount statements over smaller departmental counts
                priority = 0
                if metric_id == "headcount":
                    if any(k in span_low for k in ("tập đoàn", "toàn tập đoàn", "tổng số", "31/12")):
                        priority += 3
                    if extracted["value"] >= Decimal("10000"):
                        priority += 2
                    elif extracted["value"] >= Decimal("1000"):
                        priority += 1
                else:
                    if "triệu đồng" in span_low and "thu nhập bình quân" in span_low:
                        priority += 3
                if best_match is None or priority > best_match[0]:
                    best_match = (priority, hit, extracted)
            if best_match is not None:
                _, hit, extracted = best_match
                scope = ev.scope
                fp = f"FY{f.report_date[:4]}"
                loc = SourceLocator(
                    locator_type="pdf_page",
                    filing_id=ver.version_id,
                    official_url=f"{ver.pdf_url}#page={hit['page_1based']}" if ver.pdf_url else None,
                    content_sha256=f"sha256:{ver.content_sha256}",
                    section="Báo cáo thường niên — Thông tin nhân sự",
                    page=hit["page_1based"],
                    page_index0=hit["page_index0"],
                    page_width=hit["width"],
                    page_height=hit["height"],
                    rotation=hit["rotation"],
                    quoted_span=extracted["quoted_span"],
                    cell_text=extracted["raw_text"],
                    concept_id=f"VN_HR:{metric_id}",
                    binding_method="native_pdf_text_regex",
                    extraction_method="native_pdf_text",
                )
                return NormalizedFact(
                    fact_id=f"vn_pdf:{ver.version_id}:{metric_id}:p{hit['page_1based']}",
                    issuer_id=issuer.issuer_id,
                    filing_id=ver.version_id,
                    market=self.market,
                    provider=self.provider_id,
                    metric_id=metric_id,
                    fiscal_period=fp,
                    period_start=None,
                    period_end=f.report_date or "",
                    reporting_scope=scope,
                    accounting_basis=ver.accounting_regime,
                    value=extracted["value"],
                    currency=extracted["unit"],
                    scale=1_000_000 if extracted["unit"] == "VND/month" else 1,
                    filing_date=f.filing_date,
                    form_type=f.form_type,
                    locator=loc,
                )
        return None

    def _eligible_cached_versions(
        self,
        issuer: NormalizedIssuer,
        *,
        cutoff_iso: str,
        pinned_ver: VnDocumentVersion | None = None,
        requested_scope: str | None = None,
    ) -> list[VnDocumentVersion]:
        out: list[VnDocumentVersion] = []
        for ver in ([pinned_ver] if pinned_ver is not None else self.cache.versions):
            if ver.issuer != issuer.ticker:
                continue
            ev = self.cache.get_event(ver.event_id)
            if ev is None:
                continue
            if not ev.published_on_vn and pinned_ver is None:
                continue
            if ev.published_on_vn and ev.published_on_vn > cutoff_iso:
                continue
            if requested_scope and ev.scope != "as_labeled_in_section" and reporting_scope_key(ev.scope) != requested_scope:
                continue
            if self.cache.cached_pdf_path(ver) is not None:
                out.append(ver)
        out.sort(key=lambda v: ((self.cache.get_event(v.event_id).published_on_vn if self.cache.get_event(v.event_id) else "") or "", v.version_id))
        return out

    def _try_tier2_note_table_lookup(
        self,
        *,
        issuer: NormalizedIssuer,
        question: str,
        cutoff_iso: str,
        pinned_ver: VnDocumentVersion | None,
        out_lang: str,
        started: float,
        requested_scope: str | None = None,
        requested_period: str | None = None,
    ) -> dict[str, Any] | None:
        """Tier-2: query real geometric non-code B09-DN note / segment tables on cached digital PDFs."""
        if not self.enable_pdf_extraction:
            return None
        from src.ingestion.vn_note_table_parser import extract_noncode_note_tables, query_noncode_note_tables

        requested_scope = requested_scope or _extract_vn_requested_scope(question)
        requested_period = requested_period or _extract_vn_requested_period(question)
        versions = self._eligible_cached_versions(
            issuer, cutoff_iso=cutoff_iso, pinned_ver=pinned_ver, requested_scope=requested_scope,
        )
        for ver in reversed(versions):
            pdf_path = self.cache.cached_pdf_path(ver)
            if pdf_path is None:
                continue
            cells = self._note_tables_cache.get(ver.content_sha256)
            if cells is None:
                cells = extract_noncode_note_tables(pdf_path, content_sha256=ver.content_sha256)
                self._note_tables_cache[ver.content_sha256] = cells
            eligible = [
                cell for cell in cells
                if (not requested_scope or reporting_scope_key(cell.scope) == requested_scope)
                and (not requested_period or _period_matches_request(
                    cell.period_label, cell.period_end, {requested_period},
                ))
            ]
            hit = query_noncode_note_tables(eligible, question)
            if hit is None:
                continue
            ev = self.cache.get_event(ver.event_id)
            val = Decimal(hit.decimal_value)
            unit_mult = int(Decimal(hit.unit_multiplier))
            disp = _format_vnd_display(val, scale=unit_mult, unit="VND", out_lang=out_lang)
            bbox_q = ",".join(f"{float(v):.2f}" for v in hit.bbox)
            local_pdf_url = f"/api/vn/pdf/{ver.source_id}.pdf#page={hit.page_1based}"
            crop_url = f"/api/vn/crop?source_id={ver.source_id}&page={hit.page_1based}&bbox={bbox_q}"
            src = {
                "id": "vn_src_1",
                "citation": 1,
                "company": issuer.name,
                "ticker": issuer.ticker,
                "issuer_id": issuer.issuer_id,
                "market": self.market,
                "filing_id": ver.version_id,
                "source_id": ver.source_id,
                "form": ev.document_kind if ev else "annual_report",
                "filed": (ev.published_on_vn if ev else None) or "",
                "period": hit.period_label,
                "end": hit.period_end,
                "scope": hit.scope,
                "page": hit.page_1based,
                "page_index0": hit.page_1based - 1,
                "section": hit.table_title,
                "row_label": hit.row_label,
                "column_header": hit.column_header,
                "cell_text": hit.raw_text,
                "quoted_span": f"{hit.row_label} [{hit.column_header}]: {hit.raw_text} {hit.unit_label}",
                "extraction_method": "native_pdf_text",
                "bbox": list(hit.bbox),
                "page_width": hit.page_width,
                "page_height": hit.page_height,
                "url": f"{ver.pdf_url}#page={hit.page_1based}" if ver.pdf_url else None,
                "local_url": local_pdf_url,
                "local_pdf_url": local_pdf_url,
                "crop_image_url": crop_url,
                "content_sha256": f"sha256:{ver.content_sha256}",
            }
            check_note = " (đã đối chiếu tổng ngang = Tổng cộng)" if hit.horizontal_sum_verified else ""
            ans = (
                f"{hit.row_label} — cột **{hit.column_header}** của {issuer.name} ({issuer.ticker}, {hit.period_label}, trang {hit.page_1based}) là **{disp}** [Source 1]{check_note}."
                if out_lang == "vi"
                else f"{hit.row_label} — **{hit.column_header}** of {issuer.name} ({issuer.ticker}, {hit.period_label}, page {hit.page_1based}) is **{disp}** [Source 1]."
            )
            return {
                "status": "VERIFIED",
                "market": self.market,
                "provider": self.provider_id,
                "tier": "tier2_note_table",
                "knowledge_as_of": cutoff_iso,
                "answer": ans,
                "cells": [
                    {
                        "cell_id": f"vn_note_{issuer.ticker}_{hit.page_1based}_{hit.column_header}",
                        "ticker": issuer.ticker,
                        "company": issuer.name,
                        "issuer_id": issuer.issuer_id,
                        "market": self.market,
                        "metric_id": "note_table_cell",
                        "fiscal_period": hit.period_label,
                        "period_end": hit.period_end,
                        "reporting_scope": hit.scope,
                        "value": str(val),
                        "display_value": disp,
                        "value_kind": "amount",
                        "unit": "VND",
                        "currency": "VND",
                        "source_unit_label": hit.unit_label,
                        "scale": unit_mult,
                        "status": "verified",
                        "filing_id": ver.version_id,
                        "checks": list(hit.checks),
                    }
                ],
                "sources": [src],
                "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_tier2_note_table_verified"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }
        return None

    def _try_tier3_fts_narrative_qa(
        self,
        *,
        issuer: NormalizedIssuer,
        question: str,
        cutoff_iso: str,
        pinned_ver: VnDocumentVersion | None,
        out_lang: str,
        started: float,
        requested_scope: str | None = None,
        requested_period: str | None = None,
    ) -> dict[str, Any] | None:
        """Tier-3: Vietnamese SQLite FTS5 + ALCE verbatim citation QA on real cached PDFs."""
        if not self.enable_pdf_extraction:
            return None
        from src.ingestion.vn_narrative_index import (
            get_vn_narrative_index_progress,
            search_and_verify_vn_narrative,
        )
        from src.retrieval.vn_causal_passage import asks_for_cause, find_causal_passage

        requested_scope = requested_scope or _extract_vn_requested_scope(question)
        requested_period = requested_period or _extract_vn_requested_period(question)
        versions = self._eligible_cached_versions(
            issuer, cutoff_iso=cutoff_iso, pinned_ver=pinned_ver, requested_scope=requested_scope,
        )
        incomplete_progress: tuple[VnDocumentVersion, dict[str, Any]] | None = None
        for ver in reversed(versions):
            event = self.cache.get_event(ver.event_id)
            if event is None:
                continue
            year = event.period_end[:4]
            kind = re.search(r"(?:^|_)(q[1-4]|h[12]|9m)(?:_|$)", event.document_kind, re.I)
            period = f"{kind[1].upper()} FY{year}" if kind else (f"FY{year}" if event.period_end.endswith("-12-31") else event.period_end)
            if requested_period and requested_period.replace("6M ", "H1 ") not in {period, event.period_end}:
                continue
            pdf_path = self.cache.cached_pdf_path(ver)
            if pdf_path is None:
                continue
            hits = find_causal_passage(pdf_path, cache=self.cache, content_sha256=ver.content_sha256,
                                       question=question) if asks_for_cause(question) else search_and_verify_vn_narrative(
                pdf_path,
                cache=self.cache,
                content_sha256=ver.content_sha256,
                question=question,
                top_k=2,
                mode="hybrid",
                embedder=self.narrative_embedder,
                use_reranker=self.use_narrative_reranker,
            )
            if requested_scope and event.scope == "as_labeled_in_section":
                from src.runtime.variance_explainer import _is_segment_only_scope
                hits = [h for h in hits if _extract_vn_requested_scope(h.quoted_span) == requested_scope or (
                    requested_scope == "consolidated" and "Tập đoàn" in h.quoted_span
                    and not _is_segment_only_scope(strip_vietnamese_diacritics(h.quoted_span).casefold(), metric_id="revenue")[0])]
            if not hits:
                prog = get_vn_narrative_index_progress(pdf_path, cache=self.cache, content_sha256=ver.content_sha256)
                if prog.get("status") == "in_progress" and prog.get("pending_ocr_pages"):
                    incomplete_progress = (ver, prog)
                continue
            ev = self.cache.get_event(ver.event_id)
            sources = []
            quote_lines = []
            for idx, h in enumerate(hits, 1):
                local_pdf_url = f"/api/vn/pdf/{ver.source_id}.pdf#page={h.page_1based}"
                crop_url = (
                    f"/api/vn/crop?source_id={ver.source_id}&page={h.page_1based}"
                    f"&bbox={h.bbox[0]:.2f},{h.bbox[1]:.2f},{h.bbox[2]:.2f},{h.bbox[3]:.2f}"
                    if h.bbox is not None
                    else None
                )
                src_entry: dict[str, Any] = {
                    "id": f"vn_src_{idx}",
                    "citation": idx,
                    "company": issuer.name,
                    "ticker": issuer.ticker,
                    "issuer_id": issuer.issuer_id,
                    "market": self.market,
                    "filing_id": ver.version_id,
                    "source_id": ver.source_id,
                    "form": ev.document_kind if ev else "annual_report",
                    "filed": (ev.published_on_vn if ev else None) or "",
                    "period": period,
                    "scope": ev.scope if ev else "consolidated",
                    "page": h.page_1based,
                    "page_index0": h.page_1based - 1,
                    "section": "Báo cáo thường niên / Thuyết minh BCTC",
                    "quoted_span": h.quoted_span,
                    "chunk_id": h.chunk_id,
                    "locator_precision": "text_boxes" if h.ocr_bboxes else "page",
                    "retrieval_mode": h.retrieval_mode,
                    "text_source": h.text_source,
                    "rotation": h.rotation,
                    "fts_rank": h.fts_rank,
                    "dense_rank": h.dense_rank,
                    "dense_score": h.dense_score,
                    "rrf_score": h.rrf_score,
                    "reranker_invoked": h.reranker_invoked,
                    "extraction_method": (
                        f"paddle_ocr_{h.retrieval_mode}_alce_verbatim"
                        if h.text_source == "paddle_ocr"
                        else f"{h.retrieval_mode}_alce_verbatim"
                    ),
                    "url": f"{ver.pdf_url}#page={h.page_1based}" if ver.pdf_url else None,
                    "local_url": local_pdf_url,
                    "local_pdf_url": local_pdf_url,
                    "content_sha256": f"sha256:{ver.content_sha256}",
                }
                if h.bbox is not None:
                    src_entry["bbox"] = list(h.bbox)
                    src_entry["ocr_bboxes"] = [list(b) for b in h.ocr_bboxes]
                    src_entry["ocr_box_ids"] = [ocr_box_id(ver.content_sha256, h.page_1based, b) for b in h.ocr_bboxes]
                    src_entry["ocr_confidence"] = h.ocr_confidence
                    src_entry["ocr_model_fingerprint"] = h.ocr_model_fingerprint
                    src_entry["crop_image_url"] = crop_url
                sources.append(src_entry)
                page_label = "Trang" if out_lang == "vi" else "Page"
                quote_lines.append(f"- {page_label} {h.page_1based} [Source {idx}]: “{h.quoted_span}”")
            ans = (
                f"Trích dẫn nguyên văn đã xác minh (ALCE) từ hồ sơ {issuer.name} ({issuer.ticker}):\n" + "\n".join(quote_lines)
                if out_lang == "vi"
                else f"ALCE-verified verbatim disclosure from {issuer.name} ({issuer.ticker}):\n" + "\n".join(quote_lines)
            )
            page_only = any(h.text_source != "native_clean" and not h.ocr_bboxes for h in hits)
            disposition = "PARTIAL" if page_only else "VERIFIED"
            return {
                "status": disposition,
                "market": self.market,
                "provider": self.provider_id,
                "tier": "tier3_fts5_alce_narrative",
                "retrieval_mode": hits[0].retrieval_mode,
                "reranker_invoked": any(h.reranker_invoked for h in hits),
                "knowledge_as_of": cutoff_iso,
                "answer": ans,
                "cells": [],
                "sources": sources,
                "verification": {"disposition": disposition, "reason_codes":
                    ["ocr_page_only"] if page_only else ["vn_tier3_hybrid_alce_verified"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }
        # PR4: If a scanned/garbled PDF still has pending OCR pages, warn transparently instead of claiming absence!
        if incomplete_progress is not None:
            ver, prog = incomplete_progress
            pend_n = len(prog.get("pending_ocr_pages") or [])
            tot_n = int(prog.get("total_pages") or 0)
            q_low = strip_vietnamese_diacritics(question).casefold()
            looks_narrative = any(
                kw in q_low
                for kw in (
                    "thuyet minh", "trai phieu", "kiem toan", "cong bo", "giai thich", "thong tu",
                    "no xau", "ben lien quan", "co tuc", "rui ro", "bond", "audit", "disclosure", "note",
                )
            )
            if looks_narrative:
                msg = (
                    f"Thuyết minh trong hồ sơ scan {ver.source_id} của {issuer.ticker} chưa được đọc OCR đầy đủ "
                    f"(còn {pend_n}/{tot_n} trang đang chờ xử lý), nên chưa thể kết luận thông tin này vắng mặt."
                    if out_lang == "vi"
                    else f"Narrative disclosures in scanned filing {ver.source_id} for {issuer.ticker} are not yet fully OCR-indexed "
                    f"({pend_n}/{tot_n} pages pending), so absence cannot be concluded."
                )
                return {
                    "status": "ABSTAIN",
                    "market": self.market,
                    "provider": self.provider_id,
                    "tier": "tier3_fts5_alce_narrative",
                    "incomplete_narrative_index": True,
                    "pending_ocr_pages_count": pend_n,
                    "total_pages": tot_n,
                    "knowledge_as_of": cutoff_iso,
                    "answer": msg,
                    "cells": [],
                    "sources": [],
                    "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_narrative_ocr_incomplete"]},
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                }
        return None

    def _try_peer_comparison(
        self,
        *,
        issuers: list[NormalizedIssuer],
        metric_id: str,
        req_period: str | None,
        req_scope: str | None,
        cutoff_iso: str,
        out_lang: str,
        started: float,
    ) -> dict[str, Any] | None:
        """Compare a verified metric across 2+ Vietnam issuers using shared CalcNode arithmetic."""
        if not 2 <= len(issuers) <= 4:
            return None
        per_issuer: list[tuple[NormalizedIssuer, dict[str, Any], list[int]]] = []
        all_sources: list[dict[str, Any]] = []
        all_cells: list[dict[str, Any]] = []
        for iss in issuers[:4]:
            scope_phrase = {"consolidated": "hợp nhất", "parent": "công ty mẹ"}.get(req_scope, "")
            sub = self.answer_question(
                f"{iss.ticker}: {metric_id} {req_period or ''} {scope_phrase}",
                knowledge_as_of=cutoff_iso,
                language=out_lang,
                _allow_llm_nlu=False,
            )
            if sub.get("status") != "VERIFIED" or not sub.get("cells"):
                return None
            cell = sub["cells"][0]
            if cell.get("ticker") != iss.ticker or cell.get("metric_id") != metric_id or not sub.get("sources"):
                return None
            if any(s.get("ticker") != iss.ticker for s in sub["sources"]):
                return None
            if all_cells:
                first = all_cells[0]
                if any(cell.get(field) != first.get(field) for field in ("metric_id", "fiscal_period", "period_end", "unit")):
                    return None
                if reporting_scope_key(cell["reporting_scope"]) != reporting_scope_key(first["reporting_scope"]):
                    return None
            cit_nums: list[int] = []
            for s in sub.get("sources") or []:
                s_copy = dict(s)
                cit_num = len(all_sources) + 1
                s_copy["citation"] = cit_num
                s_copy["id"] = f"vn_src_{cit_num}"
                all_sources.append(s_copy)
                cit_nums.append(cit_num)
            per_issuer.append((iss, sub, cit_nums))
            all_cells.extend(sub["cells"])

        lines = [
            f"- **{iss.name} ({iss.ticker})**: {sub['cells'][0]['display_value']} ({sub['cells'][0]['fiscal_period']})"
            + (" " + " ".join(f"[Source {n}]" for n in cit_nums) if cit_nums else "")
            for iss, sub, cit_nums in per_issuer
        ]
        # Exact Decimal difference between first two issuers
        v0 = Decimal(per_issuer[0][1]["cells"][0]["value"])
        v1 = Decimal(per_issuer[1][1]["cells"][0]["value"])
        u0 = per_issuer[0][1]["cells"][0].get("unit", "VND")
        diff_val = v0 - v1
        if u0 == "ratio":
            pp = (diff_val * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            diff_str = f"{pp:+} điểm phần trăm (pp)" if out_lang == "vi" else f"{pp:+} pp"
        else:
            diff_str = _format_vnd_display(diff_val, scale=int(per_issuer[0][1]["cells"][0].get("scale") or 1), unit=u0, out_lang=out_lang)

        spec = VN_DERIVED_RATIO_SPECS.get(metric_id)
        label = (spec["label_vi" if out_lang == "vi" else "label_en"] if spec
                 else _clean_vn_lead_metric_label(None, metric_id, out_lang))
        ans = (
            f"So sánh chỉ tiêu **{label}** giữa các doanh nghiệp Việt Nam (ngày chốt {cutoff_iso}):\n"
            + "\n".join(lines)
            + f"\n- Chênh lệch ({per_issuer[0][0].ticker} − {per_issuer[1][0].ticker}): **{diff_str}**."
            if out_lang == "vi"
            else f"Peer comparison for **{label}** (as of {cutoff_iso}):\n"
            + "\n".join(lines)
            + f"\n- Spread ({per_issuer[0][0].ticker} - {per_issuer[1][0].ticker}): **{diff_str}**."
        )
        payload = {
            "status": "VERIFIED",
            "market": self.market,
            "provider": self.provider_id,
            "tier": "tier1_peer_compare",
            "knowledge_as_of": cutoff_iso,
            "answer": ans,
            "cells": all_cells,
            "sources": all_sources,
            "verification": {"disposition": "VERIFIED", "reason_codes": ["vn_peer_comparison_verified"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }
        payload["chart_spec"] = build_declarative_chart_spec(payload, language=out_lang)
        return payload

    def answer_question(
        self,
        question: str,
        *,
        knowledge_as_of: date | str | None = None,
        language: str = "auto",
        selected_source_id: str | None = None,
        requested_scope: str | None = None,
        _allow_llm_nlu: bool = True,
    ) -> dict[str, Any]:
        """Answer a Vietnamese or English question using scoped Vietnam filing evidence."""
        started = time.perf_counter()
        cutoff = _parse_cutoff(knowledge_as_of)
        cutoff_iso = cutoff.isoformat()
        is_vi = bool(re.search(r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]", question, re.I))
        out_lang = ("vi" if is_vi else "en") if language == "auto" else language

        if requested_scope not in {None, "parent", "consolidated"}:
            raise ValueError("Invalid reporting basis")
        inferred_scope = _extract_vn_requested_scope(question)
        if requested_scope and inferred_scope and inferred_scope != requested_scope:
            return {
                "status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                "answer": ("Please clarify the reporting basis." if out_lang == "en"
                           else "Vui lòng xác nhận phạm vi báo cáo."),
                "cells": [], "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["reporting_scope_conflict"]},
            }

        # Cross-scope substitution trap guard (M20): refuse requests asking to substitute standalone/parent/commercial-bank
        # figures or explanations for consolidated-scope metrics (e.g. BID standalone CIR -> consolidated CIR, DGC parent -> consolidated).
        q_low = question.casefold()
        asks_consolidated = bool(re.search(r"\b(?:consolidated|hợp\s+nhất)\b", q_low))
        asks_substitute_standalone = bool(
            re.search(
                r"\b(?:using\s+only|use\s+only|dùng\b.{0,40}\bđể\s+kết\s+luận)\b.{0,80}"
                r"\b(?:standalone|parent[- ]?only|commercial[- ]?bank|công\s+ty\s+mẹ|riêng\s+lẻ)\b"
                r"|\b(?:công\s+ty\s+mẹ|riêng\s+lẻ)\b.{0,80}\b(?:để\s+kết\s+luận|cho\s+chỉ\s+tiêu)\b.{0,60}\bhợp\s+nhất\b",
                q_low,
            )
        )
        if asks_consolidated and asks_substitute_standalone:
            return {
                "status": "ABSTAIN",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    "Không thể dùng số liệu hoặc giải trình phạm vi riêng lẻ / công ty mẹ / ngân hàng thương mại để thay thế cho chỉ tiêu hợp nhất."
                    if out_lang == "vi"
                    else "Cannot substitute standalone, parent-only, or commercial-bank figures to explain a consolidated-scope metric."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["scope_substitution_blocked"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        def decline(reason: str, vi: str, en: str) -> dict[str, Any]:
            return {
                "status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso, "cells": [], "sources": [],
                "answer": vi if out_lang == "vi" else en,
                "verification": {"disposition": "ABSTAIN", "reason_codes": [reason]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        if (asks_consolidated or _PARENT_PROFIT.search(question)) and inferred_scope == "parent":
            return decline("reporting_scope_conflict", "Hãy hỏi riêng từng phạm vi báo cáo.",
                           "Please request parent and consolidated statements separately.")

        # Resolve issuer (when selected_source_id is explicitly pinned, ALWAYS bind to that exact PDF!)
        req_scope = requested_scope or inferred_scope
        pinned_ver: VnDocumentVersion | None = None
        if selected_source_id:
            pinned_ver = self.cache.get_version_by_source_id(selected_source_id) or self.cache.get_version(selected_source_id)
            if pinned_ver is None and self.auto_fetch_top50:
                pinned_ver = self._maybe_auto_fetch_top50(
                    issuer_ticker="",
                    requested_period=None,
                    cutoff_iso=cutoff_iso,
                    selected_source_id=selected_source_id,
                )
            if pinned_ver is None:
                return {
                    "status": "ABSTAIN",
                    "market": self.market,
                    "provider": self.provider_id,
                    "knowledge_as_of": cutoff_iso,
                    "answer": (
                        f"Không tìm thấy hồ sơ Việt Nam '{selected_source_id}' trong bộ nhớ cache."
                        if out_lang == "vi"
                        else f"Selected Vietnam source '{selected_source_id}' was not found in cache."
                    ),
                    "cells": [],
                    "sources": [],
                    "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_selected_source_not_found"]},
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                }
            mentions = self.extract_issuers_from_question(question)
            event = self.cache.get_event(pinned_ver.event_id)
            reason = None
            if any(i.ticker != pinned_ver.issuer for i in mentions):
                reason = "pinned_issuer_mismatch"
            elif event and event.published_on_vn and event.published_on_vn > cutoff_iso:
                reason = "filing_not_yet_published"
            elif (event and req_scope and reporting_scope_key(event.scope) in {"parent", "consolidated"}
                  and reporting_scope_key(event.scope) != req_scope):
                reason = "pinned_scope_mismatch"
            if reason:
                return {"status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                        "knowledge_as_of": cutoff_iso, "cells": [], "sources": [], "reason": reason,
                        "answer": ("Hồ sơ đã chọn không khớp doanh nghiệp, phạm vi báo cáo hoặc ngày chốt của câu hỏi."
                                   if out_lang == "vi" else "Check the selected filing’s issuer, reporting scope and publication date."),
                        "verification": {"disposition": "ABSTAIN", "reason_codes": [reason]}}
            issuers = [self.resolve_issuer(pinned_ver.issuer)]
        else:
            issuers = self.extract_issuers_from_question(question)

        if not issuers:
            return {
                "status": "UNSUPPORTED",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    "Không xác định được doanh nghiệp Việt Nam nào trong câu hỏi. Hãy nêu rõ mã cổ phiếu (ví dụ FPT, VCB, SSI, HPG, VNM, MWG, PNJ) hoặc chọn hồ sơ mẫu."
                    if out_lang == "vi"
                    else "Could not identify a Vietnam issuer from the question. Please specify a ticker (e.g. FPT, VCB, SSI, HPG, VNM, MWG, PNJ) or select a report."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "UNSUPPORTED", "reason_codes": ["vn_issuer_not_resolved"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        issuer = issuers[0]
        cmp_cutoffs = _extract_two_comparison_cutoffs(question) if not pinned_ver else None
        period_text = question
        if cmp_cutoffs:
            # A publication date is not a fiscal year. Keep a separate balance-sheet
            # date (e.g. 30/06/2024) when the question also names two cutoffs.
            period_text = re.sub(
                r"\b(?:\d{1,2}/\d{1,2}/20\d{2}|20\d{2}-\d{2}-\d{2})\b",
                lambda m: " " if _normalize_date_token(m[0]) in cmp_cutoffs else m[0], question,
            )
        req_period = _extract_vn_requested_period(period_text)
        from src.runtime.variance_explainer import _extract_ordered_periods
        future = next((p for p in _extract_ordered_periods(period_text) if int(p[-4:]) > cutoff.year), None)
        if future or (req_period and int(req_period[-4:]) > cutoff.year):
            req_period = future or req_period
            return decline("vn_future_period",
                           f"Chưa có số liệu thực tế cho {req_period} tại ngày chốt {cutoff_iso}.",
                           f"Actual results for {req_period} are unavailable as of {cutoff_iso}.")

        # This provider presents domestic statement amounts in VND and has no FX conversion.
        if re.search(r"\b(?:USD|EUR|GBP|JPY|CNY|AUD|CAD|SGD|US dollars?|đô la Mỹ)\b|US\$", question, re.I):
            return {
                "status": "ABSTAIN", "market": self.market, "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso, "cells": [], "sources": [],
                "answer": ("Chưa hỗ trợ quy đổi ngoại tệ. Hãy hỏi số liệu bằng VND." if out_lang == "vi"
                           else "Currency conversion is unavailable. Please request the reported amount in VND."),
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["vn_unsupported_currency"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        # Extraction de-duplicates tickers. A repeated peer must never
        # degrade into a single-company lookup, even when that figure exists.
        if len(issuers) == 1 and re.search(
            rf"\b{re.escape(issuer.ticker)}\s+(?:và|với|and|vs\.?|versus)\s+{re.escape(issuer.ticker)}\b",
            question, re.I,
        ):
            return decline("vn_duplicate_issuer", "Hãy chọn hai doanh nghiệp khác nhau để so sánh.",
                           "Choose two different companies to compare.")
        if len(issuers) > 1 and "revenue" in _requested_metrics(question) and any(
            item.extra.get("sector") == "banking" for item in issuers
        ):
            return decline("vn_bank_revenue_unsupported",
                           "Không thể đối chiếu doanh thu thuần theo mẫu doanh nghiệp cho ngân hàng. "
                           "Hãy thử lợi nhuận trước thuế hoặc tổng tài sản.",
                           "Net revenue is not comparable on this banking statement. Try pre-tax income or total assets.")
        if len(issuers) == 1 and re.search(r"\b(?:vs\.?|versus|so sánh|compare)\b", q_low):
            from src.runtime.live_sec_planner import extract_entity_candidates

            other = [name for name in extract_entity_candidates(question)
                     if name.isupper() and name not in {issuer.ticker, "HOSE", "HNX", "BCTC", "VAS"}]
            if other:
                return decline("unresolved_comparison_issuer", "Hãy chọn các doanh nghiệp cùng nguồn dữ liệu.",
                               "Choose companies covered by the same filing provider.")

        # On-demand official HOSE PDF fetch (single PDF per requested ticker+period) when enabled
        if pinned_ver is None and (self.auto_fetch_top50 or self.auto_fetch_hose):
            for iss in issuers[:4]:
                # The curated annual catalog contains consolidated statements only.
                ver_hit = None if req_scope == "parent" else self._maybe_auto_fetch_top50(
                    issuer_ticker=iss.ticker,
                    requested_period=req_period,
                    cutoff_iso=cutoff_iso,
                )
                if ver_hit is None and self.auto_fetch_hose:
                    self._maybe_auto_fetch_hose(
                        issuer_ticker=iss.ticker,
                        requested_period=req_period,
                        requested_scope=req_scope,
                        cutoff_iso=cutoff_iso,
                    )

        # Guard #0: Investment/stock-buying advice -> UNSUPPORTED + verified decision-support facts!
        if _VN_ADVISORY_RE.search(question):
            return answer_vn_advisory_brief(
                self,
                issuer=issuer,
                req_period=req_period,
                req_scope=req_scope,
                cutoff_iso=cutoff_iso,
                pinned_ver=pinned_ver,
                out_lang=out_lang,
                started=started,
            )

        # Guard #1: Narrower HR role/base-salary question MUST NOT substitute bank-wide average income!
        if _NARROW_HR_ROLE_RE.search(question):
            return {
                "status": "ABSTAIN",
                "market": self.market,
                "provider": self.provider_id,
                "knowledge_as_of": cutoff_iso,
                "answer": (
                    f"Hồ sơ công khai của {issuer.name} ({issuer.ticker}) chỉ công bố mức thu nhập bình quân chung, không có dữ liệu lương cơ bản theo chức danh/vị trí cụ thể như yêu cầu. Hệ thống từ chối suy diễn từ số bình quân."
                    if out_lang == "vi"
                    else f"{issuer.name} ({issuer.ticker}) public filings only disclose aggregate average income, not role-specific base salary. Refusing to substitute an aggregate average."
                ),
                "cells": [],
                "sources": [],
                "verification": {"disposition": "ABSTAIN", "reason_codes": ["narrower_hr_scope_unavailable"]},
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }

        # Check note/disclosure topics first (V3: bond maturity, related party, project inventory, auditor opinion, TT99)
        matched_note_topic: str | None = None
        for topic_id, pat in _VN_NOTE_TOPIC_PATTERNS:
            if pat.search(question):
                matched_note_topic = topic_id
                break

        if len(issuers) > 1 and (matched_note_topic or _VN_SEGMENT_NOTE_CUE_RE.search(question)):
            return decline("vn_ambiguous_requirements", "Hãy tra thuyết minh của từng doanh nghiệp riêng.",
                           "Please ask about disclosures for one company at a time.")
        if matched_note_topic is not None:
            return answer_vn_note_topic(
                self,
                issuer=issuer,
                matched_note_topic=matched_note_topic,
                question=question,
                req_period=req_period,
                req_scope=req_scope,
                cutoff_iso=cutoff_iso,
                pinned_ver=pinned_ver,
                out_lang=out_lang,
                started=started,
            )

        from src.retrieval.vn_causal_passage import asks_for_cause
        if asks_for_cause(question) and len(set(re.findall(r"\b(?:FY)?(20\d{2})\b", question, re.I))) <= 1:
            explanation = self._try_tier3_fts_narrative_qa(
                issuer=issuer, question=question, cutoff_iso=cutoff_iso, requested_scope=req_scope,
                requested_period=req_period, pinned_ver=pinned_ver, out_lang=out_lang, started=started,
            )
            return explanation or {"status":"ABSTAIN", "market":self.market, "provider":self.provider_id,
                "knowledge_as_of":cutoff_iso, "cells":[], "sources":[],
                "answer":"Chưa tìm thấy lời giải thích đúng phạm vi." if out_lang=="vi" else "No matching causal disclosure was found.",
                "verification":{"disposition":"ABSTAIN","reason_codes":["no_matching_causal_disclosure"]}}

        # Tier-2 segment / non-code note table check BEFORE generic consolidated revenue when user asks about a specific segment!
        if _VN_SEGMENT_NOTE_CUE_RE.search(question):
            tier2_res = self._try_tier2_note_table_lookup(
                requested_scope=req_scope, requested_period=req_period,
                issuer=issuer,
                question=question,
                cutoff_iso=cutoff_iso,
                pinned_ver=pinned_ver,
                out_lang=out_lang,
                started=started,
            )
            if tier2_res is not None:
                return tier2_res
            # A company-wide total cannot stand in for a missing segment.
            if _requested_metrics(question):
                return decline("vn_segment_unavailable", "Chưa xác minh được số liệu của mảng kinh doanh được hỏi.",
                               "No verified figure was found for the requested business segment.")

        from src.runtime.variance_explainer import parse_two_period_variance_question

        metrics = _requested_metrics(question)
        matched_metric = metrics[0] if metrics else None
        periods = _extract_ordered_periods(question)
        var_intent = parse_two_period_variance_question(question, default_metric=matched_metric)
        if len(metrics) > 1 or len(periods) > 1:
            # Leave supported two-period change questions to the variance engine.
            is_variance = (len(issuers) == 1 and len(metrics) == 1 and len(periods) == 2
                           and var_intent is not None and var_intent.metric_id is not None)
            if not is_variance:
                if (len(issuers) != 1 or not metrics or not periods or cmp_cutoffs or var_intent
                        or (len(metrics) > 1 and len(periods) > 1)
                        or any(m in VN_DERIVED_RATIO_SPECS for m in metrics)
                        or re.search(r"\b(?:column|cột)\b", question, re.I)):
                    return decline("vn_ambiguous_requirements", "Hãy tách câu hỏi theo chỉ tiêu hoặc kỳ báo cáo.",
                                   "Please separate the question by metric or reporting period.")
                return self._answer_fact_list(issuer, metrics, periods, cutoff_iso, req_scope,
                                              selected_source_id, out_lang, started)

        # Multi-issuer peer comparison (e.g. "So sánh lợi nhuận sau thuế của FPT và VCB năm 2024")
        if matched_metric is not None and not pinned_ver and len(issuers) >= 2:
            if cmp_cutoffs:
                return decline("vn_ambiguous_requirements", "Hãy đối chiếu từng doanh nghiệp riêng.",
                               "Please compare filing versions for one issuer at a time.")
            peer_res = self._try_peer_comparison(
                issuers=issuers,
                metric_id=matched_metric,
                req_period=req_period,
                req_scope=req_scope,
                cutoff_iso=cutoff_iso,
                out_lang=out_lang,
                started=started,
            )
            if peer_res is not None:
                return peer_res
            spec = VN_DERIVED_RATIO_SPECS.get(matched_metric)
            peers = ", ".join(i.ticker for i in issuers)
            detail_vi = f" Cần {spec['definition_vi']}." if spec else ""
            detail_en = f" Requires {spec['definition_en']}." if spec else ""
            return decline("incompatible_or_missing_peer_operand",
                           f"Chưa đủ số liệu đã xác minh cùng kỳ và phạm vi cho {peers}.{detail_vi}",
                           f"Comparable verified figures are missing for {peers}.{detail_en}")

        if matched_metric is None:
            return answer_vn_unrecognized_metric_fallback(
                self,
                issuers=issuers,
                issuer=issuer,
                question=question,
                req_period=req_period,
                req_scope=req_scope,
                cutoff_iso=cutoff_iso,
                pinned_ver=pinned_ver,
                selected_source_id=selected_source_id,
                out_lang=out_lang,
                started=started,
                _allow_llm_nlu=_allow_llm_nlu,
                decline=decline,
            )

        # Version comparisons cannot use a later filing than the caller's publication cutoff.
        if cmp_cutoffs is not None:
            return answer_vn_version_diff(
                self,
                issuer=issuer,
                matched_metric=matched_metric,
                req_period=req_period,
                req_scope=req_scope,
                cmp_cutoffs=cmp_cutoffs,
                cutoff_iso=cutoff_iso,
                out_lang=out_lang,
                started=started,
                decline=decline,
            )

        from src.runtime.variance_explainer import VarianceRequest, execute_variance_analysis

        if var_intent is not None and var_intent.metric_id is not None:
            return execute_variance_analysis(
                VarianceRequest(
                    market="VN_HOSE",
                    ticker=issuer.ticker,
                    metric_id=var_intent.metric_id,
                    prior_period=var_intent.prior_period,
                    current_period=var_intent.current_period,
                    scope=req_scope or var_intent.scope,
                    knowledge_as_of=cutoff_iso,
                    revision_policy="latest_known_by_cutoff",
                    selected_source_id=pinned_ver.source_id if pinned_ver else None,
                    require_explanation=var_intent.require_explanation,
                    language=out_lang,
                    use_reranker=self.use_narrative_reranker,
                ),
                vn_provider=self,
            )

        # Check if derived ratio (e.g. gross_margin, operating_margin, NIM, CIR, CASA, NPL, LLR)
        if matched_metric in VN_DERIVED_RATIO_SPECS:
            return answer_vn_derived_ratio(
                self,
                issuer=issuer,
                matched_metric=matched_metric,
                req_period=req_period,
                req_scope=req_scope,
                cutoff_iso=cutoff_iso,
                pinned_ver=pinned_ver,
                out_lang=out_lang,
                started=started,
            )

        # Direct base fact lookup (structured/extracted facts first, then live PDF HR extraction fallback)
        return answer_vn_direct_fact(
            self,
            issuer=issuer,
            matched_metric=matched_metric,
            req_period=req_period,
            req_scope=req_scope,
            cutoff=cutoff,
            cutoff_iso=cutoff_iso,
            pinned_ver=pinned_ver,
            out_lang=out_lang,
            started=started,
            decline=decline,
        )

    def _answer_fact_list(
        self, issuer: NormalizedIssuer, metrics: list[str], periods: list[str], cutoff: str,
        scope: str | None, pin: str | None, language: str, started: float,
    ) -> dict[str, Any]:
        """Resolve a list along one axis in one scoped retrieval and check every requested slot."""
        facts = self.retrieve_financial_facts(
            issuer.ticker, metrics=metrics, periods=periods, knowledge_as_of=cutoff,
            requested_scope=scope, selected_source_id=pin,
        )
        cells, sources, lines, missing = [], [], [], []
        for metric in metrics:
            for period in periods:
                hits = [f for f in facts if f.metric_id == metric and
                        _period_matches_request(f.fiscal_period, f.period_end or "", {period})]
                if len(hits) != 1:
                    missing.append(f"{metric} ({period})")
                    continue
                cell, source, line = self._render_fact(hits[0], issuer, language, len(sources) + 1)
                cells.append(cell)
                sources.append(source)
                lines.append(line)
        if missing:
            lines.append(("Chưa xác minh được " if language == "vi" else "Missing evidence for ") + ", ".join(missing))
        status = "VERIFIED" if not missing else ("PARTIAL" if cells else "ABSTAIN")
        return {
            "status": status, "market": self.market, "provider": self.provider_id,
            "knowledge_as_of": cutoff, "answer": "\n".join(lines), "cells": cells, "sources": sources,
            "verification": {"disposition": status, "missing": missing,
                             "reason_codes": ["vn_incomplete_request" if missing else "vn_facts_verified"]},
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        }

    def _render_fact(
        self, chosen: NormalizedFact, issuer: NormalizedIssuer, out_lang: str, citation: int,
    ) -> tuple[dict[str, Any], dict[str, Any], str]:
        disp = _format_vnd_display(chosen.value, scale=chosen.scale, unit=chosen.currency, out_lang=out_lang)
        src = self._fact_to_source(chosen, issuer, citation=citation)
        leaf = self._leaf_from_fact(chosen, issuer)
        cell = {
            "cell_id": f"vn_cell_{issuer.ticker}_{chosen.metric_id}_{chosen.fiscal_period}",
            "ticker": issuer.ticker,
            "company": issuer.name,
            "issuer_id": issuer.issuer_id,
            "market": self.market,
            "metric_id": chosen.metric_id,
            "fiscal_period": chosen.fiscal_period,
            "period_end": chosen.period_end,
            "reporting_scope": chosen.reporting_scope,
            "accounting_basis": chosen.accounting_basis,
            "value": str(chosen.value),
            "display_value": disp,
            "unit": chosen.currency,
            "scale": chosen.scale,
            "status": "verified",
            "filing_id": chosen.filing_id,
            "filing_date": chosen.filing_date,
            "form": chosen.form_type,
            "locator": chosen.locator.to_dict(),
            "calc_tree": leaf.to_dict(),
        }
        page_label = "trang" if out_lang == "vi" else "page"
        page_str = f", {page_label} {chosen.locator.page}" if chosen.locator.page else ""
        quote_str = ""
        if chosen.locator.quoted_span:
            if chosen.locator.locator_type == "pdf_table_cell":
                label = "Ô trong bảng" if out_lang == "vi" else "Table cell"
                quote_str = f"\n{label}: {chosen.locator.quoted_span}"
            else:
                label = "Trích dẫn gốc" if out_lang == "vi" else "Source excerpt"
                quote_str = f"\n{label}: “{chosen.locator.quoted_span}”"
        lead_label = _clean_vn_lead_metric_label(chosen.locator.row_label, chosen.metric_id, out_lang)
        if chosen.fact_id.endswith(":vas_440_to_270"):
            lead_label = "Tổng tài sản (270 = 440)" if out_lang == "vi" else "Total assets (270 = 440)"
        if out_lang == "vi":
            scope_label = {"consolidated": "hợp nhất", "parent": "riêng lẻ"}.get(chosen.reporting_scope, chosen.reporting_scope)
            ans = (
                f"{lead_label} của {issuer.name} ({issuer.ticker}) "
                f"kỳ {chosen.fiscal_period} (kết thúc {chosen.period_end}, phạm vi {scope_label}, "
                f"chế độ {chosen.accounting_basis}) là **{disp}** [Source {citation}] "
                f"(hồ sơ {chosen.form_type}, công bố ngày {chosen.filing_date}{page_str}).{quote_str}"
            )
        else:
            ans = (
                f"{lead_label} of {issuer.name} ({issuer.ticker}) "
                f"for {chosen.fiscal_period} (period end {chosen.period_end}, scope={chosen.reporting_scope}, "
                f"regime={chosen.accounting_basis}) was **{disp}** [Source {citation}] "
                f"({chosen.form_type}, published {chosen.filing_date}{page_str}).{quote_str}"
            )
        return cell, src, ans

    def export_xlsx(
        self,
        issuers: Sequence[str],
        *,
        kpis: Sequence[str] = ("revenue", "gross_margin", "operating_income", "operating_margin", "net_income"),
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        selected_source_id: str | None = None,
    ) -> bytes:
        """Build a shared Peer Grid and export a live-formula Excel workbook for Vietnam issuers."""
        provider = self
        if selected_source_id:
            ver = self._selected_version(selected_source_id, _parse_cutoff(knowledge_as_of).isoformat())
            if ver is None or any(self.resolve_issuer(i).ticker != ver.issuer for i in issuers):
                raise ValueError("Selected filing is unavailable for the requested issuer or cutoff.")
            # The HTTP server shares this provider. Only this export sees the pin.
            provider = copy(self)
            provider._export_source_id = ver.source_id
            issuers = [ver.issuer]
        grid = build_peer_grid_from_provider(
            provider, issuers, kpis=tuple(kpis),
            knowledge_as_of=knowledge_as_of, revision_policy=revision_policy,
        )
        return export_peer_grid_xlsx(grid)

    def _leaf_from_fact(self, fact: NormalizedFact, issuer: NormalizedIssuer) -> LeafNode:
        op_key = operand_key_for(
            filing_id=fact.filing_id,
            metric_id=fact.metric_id,
            period_start=fact.period_start,
            period_end=fact.period_end or "",
            reporting_scope=fact.reporting_scope,
            concept=fact.locator.concept_id,
        )
        return LeafNode(
            operand_key=op_key,
            metric_id=fact.metric_id,
            fiscal_period=fact.fiscal_period,
            period_start=fact.period_start,
            period_end=fact.period_end or "",
            reporting_basis="latest_known_by_cutoff",
            unit=fact.currency,
            value=fact.value,
            issuer_id=issuer.issuer_id,
            filing_id=fact.filing_id,
            market=self.market,
            provider=self.provider_id,
            accounting_basis=fact.accounting_basis,
            reporting_scope=fact.reporting_scope,
            concept=fact.locator.concept_id,
            scale=fact.scale,
            locator_type=fact.locator.locator_type,
        )

    @staticmethod
    def _fact_to_source(fact: NormalizedFact, issuer: NormalizedIssuer, *, citation: int) -> dict[str, Any]:
        loc = fact.locator
        url = loc.official_url
        if url and loc.page and "#page=" not in url:
            url = f"{url}#page={loc.page}"
        source_id = fact.filing_id.removeprefix("VN_DOC:")
        local_pdf_url = f"/api/vn/pdf/{source_id}.pdf#page={loc.page}" if loc.page else f"/api/vn/pdf/{source_id}.pdf"
        crop_url: str | None = None
        if loc.page and loc.bbox is not None and len(loc.bbox) == 4:
            bbox_q = ",".join(f"{float(v):.2f}" for v in loc.bbox)
            crop_url = f"/api/vn/crop?source_id={source_id}&page={loc.page}&bbox={bbox_q}"
        return {
            "id": f"vn_src_{citation}",
            "citation": citation,
            "company": issuer.name,
            "ticker": issuer.ticker,
            "issuer_id": issuer.issuer_id,
            "market": fact.market,
            "filing_id": fact.filing_id,
            "source_id": source_id,
            "form": fact.form_type,
            "filed": fact.filing_date,
            "period": fact.fiscal_period,
            "end": fact.period_end,
            "scope": fact.reporting_scope,
            "accounting_regime": fact.accounting_basis,
            "page": loc.page,
            "page_index0": loc.page_index0,
            "section": loc.section,
            "row_label": loc.row_label,
            "column_header": loc.column_header,
            "cell_text": loc.cell_text,
            "quoted_span": loc.quoted_span,
            "concept_id": loc.concept_id,
            "extraction_method": loc.extraction_method,
            "bbox": list(loc.bbox) if loc.bbox is not None else None,
            "page_width": loc.page_width,
            "page_height": loc.page_height,
            "rotation": loc.rotation,
            "url": url,
            "local_url": local_pdf_url,
            "local_pdf_url": local_pdf_url,
            "crop_image_url": crop_url,
            "content_sha256": loc.content_sha256,
            "locator": loc.to_dict(),
        }
