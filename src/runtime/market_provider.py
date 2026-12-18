"""Market-independent financial evidence contract and SEC EDGAR adapter.

Defines:
- `MarketProvider`: shared protocol for issuer resolution, point-in-time filing & event
  discovery, normalized financial fact retrieval, and cited evidence opening.
- `NormalizedIssuer`, `NormalizedFiling`, `SourceLocator`, `NormalizedFact`: market-,
  currency-, and accounting-regime-independent evidence records.
- `SecEdgarProvider`: wraps `LiveSecService` (owning CIKs, accessions, SEC forms,
  US-GAAP taxonomies, and HTML/XBRL locators).
- `MarketProviderRegistry`: routes explicit market requests (defaulting to `US_SEC`) and
  raises `UnsupportedMarketError` (`unsupported_market`) for unavailable markets.
- `StaticFixtureProvider` & `build_peer_grid_from_provider`: proves end-to-end portability
  for non-SEC markets (e.g. synthetic VND filings in millions with restatements and
  fiscal-year-versioned TT200 / TT99 accounting regimes) through Peer Grid, CalcNode,
  Verifier, chart series, and Excel export.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Protocol, runtime_checkable

from src.runtime.calc_tree import (
    CalcNode,
    DivideNode,
    GrowthNode,
    LeafNode,
    MarginChangePpNode,
    SubtractNode,
    evaluate_calc_tree,
    operand_key_for,
)
from src.runtime.live_sec_planner import compute_evidence_fingerprint
from src.runtime.sec_fact_engine import (
    PEER_GRID_KPIS,
    compute_duration_days,
    cross_entity_comparability_by_column,
    cross_entity_comparability_flags,
    detect_period_comparability_flags,
    format_kpi_value,
)

DEFAULT_MARKET = "US_SEC"

_MARKET_ALIASES: dict[str, str] = {
    "us": "US_SEC",
    "usa": "US_SEC",
    "sec": "US_SEC",
    "us_sec": "US_SEC",
    "us-sec": "US_SEC",
    "edgar": "US_SEC",
    "vn": "VN_HOSE",
    "vietnam": "VN_HOSE",
    "hose": "VN_HOSE",
    "vn_hose": "VN_HOSE",
    "vn-hose": "VN_HOSE",
    "hnx": "VN_HNX",
    "vn_hnx": "VN_HNX",
    "vn-hnx": "VN_HNX",
    "upcom": "VN_UPCOM",
    "vn_upcom": "VN_UPCOM",
}


def normalize_market_code(market: str | None) -> str:
    """Normalize a user-supplied market identifier, defaulting to `US_SEC`."""
    if not market or not market.strip():
        return DEFAULT_MARKET
    cleaned = market.strip().casefold()
    if cleaned in _MARKET_ALIASES:
        return _MARKET_ALIASES[cleaned]
    return market.strip().upper()


def vietnam_accounting_regime_for_fiscal_year(
    fiscal_year: int,
    *,
    fiscal_start: date | str | None = None,
) -> str:
    """Version Vietnamese accounting regimes by fiscal year start date.

    Circular 99/2025/TT-BTC (`VAS-TT99`) applies to fiscal years beginning on or after
    2026-01-01; historical fiscal years use Circular 200/2014/TT-BTC (`VAS-TT200`).
    """
    if fiscal_start is not None:
        start_dt = date.fromisoformat(fiscal_start) if isinstance(fiscal_start, str) else fiscal_start
        return "VAS-TT99" if start_dt >= date(2026, 1, 1) else "VAS-TT200"
    return "VAS-TT99" if fiscal_year >= 2026 else "VAS-TT200"


class UnsupportedMarketError(ValueError):
    """Raised when a caller explicitly requests a market with no registered provider."""

    code = "unsupported_market"

    def __init__(self, market: str, *, available_markets: Sequence[str] = (DEFAULT_MARKET,)) -> None:
        self.market = market
        self.available_markets = tuple(available_markets)
        super().__init__(
            f"unsupported_market: market '{market}' is not available in this release "
            f"(available: {', '.join(self.available_markets)})."
        )

    def to_error_payload(self) -> dict[str, Any]:
        return {
            "status": "UNSUPPORTED",
            "error": self.code,
            "reason": self.code,
            "market": self.market,
            "available_markets": list(self.available_markets),
            "message": str(self),
        }


@dataclass(frozen=True)
class SourceLocator:
    """Market-independent pointer to the exact cited evidence behind a fact."""

    locator_type: str  # "html_table_cell" | "xbrl_fact" | "pdf_table_cell" | "pdf_page" | "fixture_fact"
    filing_id: str
    official_url: str | None = None
    content_sha256: str = ""
    section: str | None = None
    table_index: int | None = None
    table_row: int | None = None
    table_column: int | None = None
    row_label: str | None = None
    column_header: str | None = None
    cell_text: str | None = None
    page: int | None = None
    quoted_span: str | None = None
    concept_id: str | None = None
    binding_method: str | None = None
    page_index0: int | None = None
    page_label: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    page_width: float | None = None
    page_height: float | None = None
    rotation: int | None = None
    extraction_method: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "locator_type": self.locator_type,
            "filing_id": self.filing_id,
            "official_url": self.official_url,
            "content_sha256": self.content_sha256,
            "section": self.section,
            "table_index": self.table_index,
            "table_row": self.table_row,
            "table_column": self.table_column,
            "row_label": self.row_label,
            "column_header": self.column_header,
            "cell_text": self.cell_text,
            "page": self.page,
            "quoted_span": self.quoted_span,
            "concept_id": self.concept_id,
            "binding_method": self.binding_method,
        }
        if self.page_index0 is not None:
            out["page_index0"] = self.page_index0
        if self.page_label is not None:
            out["page_label"] = self.page_label
        if self.bbox is not None:
            out["bbox"] = [float(v) for v in self.bbox]
        if self.page_width is not None:
            out["page_width"] = float(self.page_width)
        if self.page_height is not None:
            out["page_height"] = float(self.page_height)
        if self.rotation is not None:
            out["rotation"] = int(self.rotation)
        if self.extraction_method is not None:
            out["extraction_method"] = self.extraction_method
        return out


@dataclass(frozen=True)
class NormalizedIssuer:
    """Market-independent issuer identity returned by any `MarketProvider`."""

    issuer_id: str
    market: str
    provider: str
    ticker: str
    name: str
    native_id: str
    default_currency: str
    accounting_regime: str
    extra: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "issuer_id": self.issuer_id,
            "market": self.market,
            "provider": self.provider,
            "ticker": self.ticker,
            "company": self.name,
            "name": self.name,
            "native_id": self.native_id,
            "default_currency": self.default_currency,
            "accounting_regime": self.accounting_regime,
        }
        if self.market == "US_SEC":
            out["cik"] = self.native_id
        if self.extra:
            out["extra"] = dict(self.extra)
        return out


@dataclass(frozen=True)
class NormalizedFiling:
    """Market-independent filing or corporate event available as of a cutoff."""

    filing_id: str
    issuer_id: str
    market: str
    provider: str
    form_type: str
    filing_date: str
    report_date: str | None
    published_at: str | None
    official_url: str | None
    content_sha256: str | None = None
    revision_kind: str = "ORIGINAL"
    original_filing_id: str | None = None
    event_role: str = "periodic_filing"
    accounting_regime: str = "US-GAAP"
    reporting_scope: str = "consolidated"
    summary: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "filing_id": self.filing_id,
            "accession": self.filing_id if self.market == "US_SEC" else None,
            "issuer_id": self.issuer_id,
            "market": self.market,
            "provider": self.provider,
            "form": self.form_type,
            "form_type": self.form_type,
            "filing_date": self.filing_date,
            "report_date": self.report_date,
            "published_at": self.published_at,
            "official_url": self.official_url,
            "content_sha256": self.content_sha256,
            "revision_kind": self.revision_kind,
            "original_filing_id": self.original_filing_id or self.filing_id,
            "event_role": self.event_role,
            "accounting_regime": self.accounting_regime,
            "reporting_scope": self.reporting_scope,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class NormalizedFact:
    """Market-independent financial fact consumed by Peer Grid, CalcNode, Verifier, and Excel."""

    fact_id: str
    issuer_id: str
    filing_id: str
    market: str
    provider: str
    metric_id: str
    fiscal_period: str
    period_start: str | None
    period_end: str
    reporting_scope: str  # "consolidated" | "standalone"
    accounting_basis: str  # "US-GAAP" | "IFRS" | "VAS-TT200" | "VAS-TT99"
    value: Decimal
    currency: str  # "USD" | "VND" | "EUR" | ...
    scale: int  # 1 | 1_000 | 1_000_000
    filing_date: str
    form_type: str
    revision_kind: str = "ORIGINAL"  # "ORIGINAL" | "RESTATED" | "REVISED" | "AMENDED"
    revision_policy: str = "AS_REPORTED"  # "AS_REPORTED" | "LATEST"
    original_filing_id: str | None = None
    locator: SourceLocator | None = None
    history: tuple[dict[str, Any], ...] = ()

    @property
    def normalized_value(self) -> Decimal:
        """Exact Decimal value in base currency units (value * scale when value is reported in scaled units)."""
        return self.value

    def to_leaf_node(self) -> LeafNode:
        return LeafNode(
            operand_key=operand_key_for(
                filing_id=self.filing_id,
                metric_id=self.metric_id,
                period_start=self.period_start,
                period_end=self.period_end,
            ),
            issuer_id=self.issuer_id,
            filing_id=self.filing_id,
            cik=self.issuer_id,
            accession=self.filing_id,
            market=self.market,
            provider=self.provider,
            accounting_basis=self.accounting_basis,
            reporting_scope=self.reporting_scope,
            scale=self.scale,
            metric_id=self.metric_id,
            fiscal_period=self.fiscal_period,
            period_start=self.period_start,
            period_end=self.period_end,
            reporting_basis=self.revision_policy,
            unit=self.currency,
            value=self.value,
            locator_type=self.locator.locator_type if self.locator else "fixture_fact",
        )

    def to_source_dict(self, *, source_id: str, citation: int, issuer: NormalizedIssuer, checked_at: str) -> dict[str, Any]:
        loc = self.locator
        context_period = f"{self.period_start}..{self.period_end}" if self.period_start else self.period_end
        return {
            "id": source_id,
            "citation": citation,
            "market": self.market,
            "provider": self.provider,
            "issuer_id": self.issuer_id,
            "company": issuer.name,
            "cik": issuer.native_id if self.market == "US_SEC" else None,
            "ticker": issuer.ticker,
            "document": f"{issuer.ticker}_{self.form_type}_{self.filing_date}",
            "type": loc.locator_type if loc else "normalized_fact",
            "locator_type": loc.locator_type if loc else "normalized_fact",
            "binding_method": loc.binding_method if loc else "provider_fact",
            "form": self.form_type,
            "page": loc.page if loc else None,
            "period": self.fiscal_period,
            "context_period": context_period,
            "filed": self.filing_date,
            "section": loc.section if loc else f"Form {self.form_type}",
            "quoted_span": loc.quoted_span if loc else None,
            "metric": self.metric_id,
            "metric_id": self.metric_id,
            "value": format_kpi_value(self.metric_id, self.value, self.currency),
            "raw_value": str(self.value),
            "normalized_value": str(self.value),
            "unit": self.currency,
            "original_scale": self.scale,
            "accounting_basis": self.accounting_basis,
            "reporting_scope": self.reporting_scope,
            "table_index": loc.table_index if loc else None,
            "table_row": loc.table_row if loc else None,
            "table_column": loc.table_column if loc else None,
            "row_label": loc.row_label if loc else None,
            "column_header": loc.column_header if loc else None,
            "cell_text": loc.cell_text if loc else None,
            "url": loc.official_url if loc else None,
            "filing_id": self.filing_id,
            "original_filing_id": self.original_filing_id or self.filing_id,
            "accession": self.filing_id,
            "original_accession": self.original_filing_id or self.filing_id,
            "revision": self.revision_kind,
            "revision_policy": self.revision_policy,
            "xbrl_concept": loc.concept_id if loc else f"{self.accounting_basis}:{self.metric_id}",
            "start": self.period_start,
            "end": self.period_end,
            "duration_days": compute_duration_days(self.period_start, self.period_end),
            "content_sha256": loc.content_sha256 if loc else "",
            "checked_at": checked_at,
        }


@runtime_checkable
class MarketProvider(Protocol):
    """Shared contract implemented by SEC EDGAR and future market adapters (e.g. HOSE/HNX)."""

    market: str
    provider_id: str

    def resolve_issuer(self, query: str) -> NormalizedIssuer:
        """Resolve a ticker, exchange symbol, CIK, or company name to a normalized issuer."""
        ...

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
        """List filings and corporate events publicly available on or before `knowledge_as_of`."""
        ...

    def retrieve_financial_facts(
        self,
        issuer: str,
        *,
        metrics: Sequence[str],
        periods: Sequence[str] | None = None,
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        requested_currency: str | None = None,
    ) -> list[NormalizedFact]:
        """Retrieve normalized financial facts with provenance for the requested issuer and metrics."""
        ...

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
        """Open cited filing evidence blocks or exact table/page locators."""
        ...


class SecEdgarProvider:
    """SEC EDGAR adapter implementing the market-independent `MarketProvider` contract."""

    market = "US_SEC"
    provider_id = "sec_edgar"

    def __init__(self, service: Any) -> None:
        self.service = service

    def resolve_issuer(self, query: str) -> NormalizedIssuer:
        res = self.service.resolve_issuer(query)
        if res.match is None:
            raise ValueError(f"Could not resolve SEC issuer '{query}' ({res.status}).")
        m = res.match
        cik = str(m.cik).zfill(10)
        return NormalizedIssuer(
            issuer_id=f"US_SEC:{cik}",
            market=self.market,
            provider=self.provider_id,
            ticker=m.ticker,
            name=m.title,
            native_id=cik,
            default_currency="USD",
            accounting_regime="US-GAAP",
            extra={"cik": cik},
        )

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
        found = self.service.find_filings(
            resolved.native_id,
            forms=tuple(forms) if forms else None,
            knowledge_as_of=knowledge_as_of,
            start_date=start_date,
            limit=limit,
            force_revalidate=force_revalidate,
        )
        out: list[NormalizedFiling] = []
        for row in found.get("filings") or []:
            form = str(row.get("form") or "")
            is_amend = form.endswith("/A")
            event_role = (
                "current_report_8k"
                if form.removesuffix("/A") == "8-K"
                else ("periodic_amendment" if is_amend else "authoritative_periodic_filing")
            )
            out.append(
                NormalizedFiling(
                    filing_id=str(row["accession"]),
                    issuer_id=resolved.issuer_id,
                    market=self.market,
                    provider=self.provider_id,
                    form_type=form,
                    filing_date=str(row.get("filing_date") or ""),
                    report_date=row.get("report_date"),
                    published_at=row.get("acceptance_datetime") or row.get("filing_date"),
                    official_url=row.get("official_url"),
                    revision_kind="AMENDED" if is_amend else "ORIGINAL",
                    original_filing_id=row.get("original_accession") or str(row["accession"]),
                    event_role=event_role,
                    accounting_regime="US-GAAP",
                    reporting_scope="consolidated",
                )
            )
        return out

    def retrieve_financial_facts(
        self,
        issuer: str,
        *,
        metrics: Sequence[str],
        periods: Sequence[str] | None = None,
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        requested_currency: str | None = None,
    ) -> list[NormalizedFact]:
        """Acquire normalized SEC financial facts directly from submissions/Company Facts/filings.

        Deliberately executes below `build_peer_grid` (no callback into the grid builder) so the
        provider path and peer grid share one raw fact acquisition and formula evaluation core.
        """
        from datetime import timedelta

        from src.ingestion.company_facts import CompanyFactsResolver, RevisionPolicy
        from src.ingestion.sec_corpus import discover_filings, revision_links
        from src.runtime.formula_registry import evaluate_derived_metric
        from src.runtime.live_sec import PERIODIC_FORMS, parse_cutoff_date
        from src.runtime.live_sec_planner import DERIVED_METRICS, LiveSecPeriodSpec
        from src.runtime.peer_grid import _discover_quarter_slots, _infer_filing_for_slot
        from src.runtime.sec_fact_engine import (
            ResolvedCell,
            build_revision_info,
            compute_duration_days,
            detect_period_comparability_flags,
            extract_filing_html_table_fallback,
            format_kpi_value,
            leaf_node_from_operand,
            resolve_standalone_or_derived_period,
        )

        resolved = self.resolve_issuer(issuer)
        issuer_res = self.service.resolve_issuer(resolved.native_id, force_revalidate=False)
        if issuer_res.status != "resolved" or issuer_res.match is None:
            return []
        issuer_match = issuer_res.match

        cutoff = parse_cutoff_date(knowledge_as_of)
        low_pol = (revision_policy or "latest_known_by_cutoff").strip().casefold()
        rev_label = "as_originally_reported" if low_pol in {"as_originally_reported", "as_reported", "original"} else "latest_known_by_cutoff"
        rev_enum = RevisionPolicy.AS_REPORTED if rev_label == "as_originally_reported" else RevisionPolicy.LATEST
        history_quarters = 12
        history_start = cutoff - timedelta(days=int(history_quarters * 105) + 180)

        sub_payload, _sub_rec, hist_tables, _ = self.service._load_submissions(
            issuer_match.cik,
            force_revalidate=False,
            start_date=history_start,
            knowledge_as_of=cutoff,
        )
        facts_payload, facts_rec = self.service._load_company_facts(
            issuer_match.cik,
            force_revalidate=False,
        )
        checked_at = str(facts_rec.get("checked_at") or "")
        periodic_filings = discover_filings(
            sub_payload,
            cik=issuer_match.cik,
            ticker=issuer_match.ticker,
            cutoff=cutoff,
            forms=PERIODIC_FORMS,
            first_filed=history_start,
            historical_tables=hist_tables,
        )
        links = revision_links(periodic_filings)
        report_dates = {f.accession_number: f.report_date for f in periodic_filings if f.report_date}
        allowed_accessions = frozenset(f.accession_number for f in periodic_filings)
        resolver = CompanyFactsResolver(
            facts_payload,
            expected_cik=issuer_match.cik,
            report_dates=report_dates,
        )
        slots = _discover_quarter_slots(
            periodic_filings,
            resolver,
            cutoff=cutoff,
            history_quarters=history_quarters,
        )
        period_filter = set(periods) if periods else None
        display_slots = (
            [slot for slot in slots if f"{slot[0]} FY{slot[1]}" in period_filter]
            if period_filter is not None
            else slots[-8:]
        )
        slot_end_by_key = {(q, fy): end_iso for q, fy, end_iso in slots}
        acquired_filings: dict[str, dict[str, Any]] = {}
        base_cache: dict[tuple[str, str, int], ResolvedCell] = {}

        def _resolve_base(metric_id: str, quarter: str, fy: int, cid: str) -> ResolvedCell:
            ckey = (metric_id, quarter, fy)
            if ckey in base_cache:
                c = base_cache[ckey]
                return ResolvedCell(
                    cell_id=cid,
                    issuer_query=c.issuer_query,
                    cik=c.cik,
                    ticker=c.ticker,
                    company=c.company,
                    metric_id=c.metric_id,
                    fiscal_period=c.fiscal_period,
                    status=c.status,
                    reason=c.reason,
                    value=c.value,
                    display_value=c.display_value,
                    unit=c.unit,
                    period_start=c.period_start,
                    period_end=c.period_end,
                    duration_days=c.duration_days,
                    derived=c.derived,
                    derivation_method=c.derivation_method,
                    formula_version=c.formula_version,
                    formula_variant=c.formula_variant,
                    calc_tree=c.calc_tree,
                    operands=c.operands,
                    comparability_flags=c.comparability_flags,
                    revision_info=c.revision_info,
                )

            pspec = LiveSecPeriodSpec(
                mode="explicit",
                fiscal_period=f"{quarter} FY{fy}",
                quarter=quarter,
                year=fy,
                year_to_date=False,
            )
            cache_events: list[dict[str, Any]] = []
            val, unit, f_period, p_start, p_end, derived, d_method, formula_expr, ops, rev_info, err = (
                self.service._resolve_single_metric_operand(
                    resolver=resolver,
                    metric_id=metric_id,
                    period_spec=pspec,
                    cutoff=cutoff,
                    revision=rev_enum,
                    requested_currency=requested_currency,
                    periodic_filings=periodic_filings,
                    allowed_accessions=allowed_accessions,
                    amendment_links=links,
                    cache_events=cache_events,
                    acquired_filings=acquired_filings,
                    emit=lambda _s: None,
                )
            )
            if (err is not None or val is None) and err not in {"currency_mismatch", "accounting_basis_mismatch", "fiscal_start_mismatch"}:
                slot_end = slot_end_by_key.get((quarter, fy))
                filing_meta = _infer_filing_for_slot(periodic_filings, quarter=quarter, report_end=slot_end) if slot_end else None
                if filing_meta is not None and slot_end is not None:
                    acc = filing_meta.accession_number
                    if acc not in acquired_filings:
                        try:
                            html_bytes, doc_rec, official_url = self.service._acquire_filing_document(filing_meta)
                            acquired_filings[acc] = {
                                "meta": filing_meta,
                                "html_bytes": html_bytes,
                                "doc_rec": doc_rec,
                                "official_url": official_url,
                                "amendment_info": links.get(acc),
                            }
                        except Exception:
                            pass
                    if acc in acquired_filings:
                        acq = acquired_filings[acc]
                        fb_op, fb_gap = extract_filing_html_table_fallback(
                            acq["html_bytes"],
                            filing=filing_meta,
                            official_url=acq["official_url"],
                            content_sha256=acq["doc_rec"]["sha256"],
                            metric_id=metric_id,
                            period_start=None,
                            period_end=slot_end,
                            fiscal_period=f"{quarter} FY{fy}",
                            requested_currency=requested_currency,
                            default_currency="USD",
                        )
                        if fb_op is not None and fb_gap is None:
                            val = fb_op.normalized_value
                            unit = fb_op.unit
                            f_period = f"{quarter} FY{fy}"
                            p_start = fb_op.period_start
                            p_end = fb_op.period_end
                            derived = False
                            d_method = "filing_html_table_fallback"
                            formula_expr = None
                            ops = (fb_op,)
                            rev_info = build_revision_info(
                                filing_meta.accession_number,
                                revision_policy=rev_label,
                                links=links,
                                filings_by_accession={f.accession_number: f for f in periodic_filings},
                            )
                            err = None

            if err is None and val is not None:
                from src.runtime.calc_tree import CalcNode, SubtractNode, evaluate_calc_tree
                from src.ingestion.company_facts import normalize_cik as _norm_cik

                dur = compute_duration_days(p_start, p_end)
                flags = detect_period_comparability_flags(
                    period_start=p_start,
                    period_end=p_end,
                    fiscal_period=f_period or f"{quarter} FY{fy}",
                )
                norm_cik_str = _norm_cik(issuer_match.cik)
                node: CalcNode | None = None
                if derived and d_method == "ytd_difference" and len(ops) == 2:
                    node = SubtractNode(
                        left=leaf_node_from_operand(ops[0], cik=norm_cik_str),
                        right=leaf_node_from_operand(ops[1], cik=norm_cik_str),
                        unit=unit or "USD",
                    )
                    val = evaluate_calc_tree(node)
                elif len(ops) >= 1:
                    node = leaf_node_from_operand(ops[0], cik=norm_cik_str)
                    val = evaluate_calc_tree(node)
                cell = ResolvedCell(
                    cell_id=cid,
                    issuer_query=resolved.native_id,
                    cik=norm_cik_str,
                    ticker=issuer_match.ticker,
                    company=issuer_match.title,
                    metric_id=metric_id,
                    fiscal_period=f_period or f"{quarter} FY{fy}",
                    status="verified",
                    reason=None,
                    value=val,
                    display_value=format_kpi_value(metric_id, val, unit or "USD"),
                    unit=unit or "USD",
                    period_start=p_start,
                    period_end=p_end,
                    duration_days=dur,
                    derived=derived,
                    derivation_method=d_method,
                    formula_expression=formula_expr,
                    calc_tree=node,
                    operands=ops,
                    comparability_flags=flags,
                    revision_info=rev_info or {},
                )
            else:
                cell = ResolvedCell(
                    cell_id=cid,
                    issuer_query=resolved.native_id,
                    cik=issuer_match.cik,
                    ticker=issuer_match.ticker,
                    company=issuer_match.title,
                    metric_id=metric_id,
                    fiscal_period=f"{quarter} FY{fy}",
                    status="unavailable",
                    reason=err or "missing_fact",
                )
            base_cache[ckey] = cell
            return cell

        facts: list[NormalizedFact] = []
        cell_seq = 0
        for metric_id in dict.fromkeys(metrics):
            for quarter, fy, _end_iso in display_slots:
                cell_seq += 1
                cid = f"sec_fact_{cell_seq}"
                if metric_id not in DERIVED_METRICS:
                    cell = _resolve_base(metric_id, quarter, fy, cid)
                else:
                    cell = evaluate_derived_metric(
                        metric_id=metric_id,
                        requested_period=f"{quarter} FY{fy}",
                        cell_id=cid,
                        issuer_query=resolved.native_id,
                        cik=issuer_match.cik,
                        ticker=issuer_match.ticker,
                        company=issuer_match.title,
                        resolve_operand=lambda op_metric, is_prior: _resolve_base(
                            op_metric,
                            quarter,
                            fy - 1 if is_prior else fy,
                            f"{cid}_{op_metric}_{quarter}_{fy - 1 if is_prior else fy}",
                        ),
                    )
                if cell.status != "verified" or cell.value is None:
                    continue
                primary_op = cell.operands[0] if cell.operands else None
                primary_src = (
                    primary_op.to_source_dict(
                        source_id=f"{cid}_src_1",
                        citation=1,
                        issuer=issuer_match,
                        checked_at=checked_at,
                    )
                    if primary_op is not None
                    else None
                )
                filing_id = str((primary_src or {}).get("accession") or (primary_op.accession if primary_op else ""))
                loc = (
                    SourceLocator(
                        locator_type=str(primary_src.get("locator_type") or "xbrl_fact"),
                        filing_id=filing_id,
                        official_url=primary_src.get("url"),
                        content_sha256=str(primary_src.get("content_sha256") or ""),
                        section=primary_src.get("section"),
                        table_index=primary_src.get("table_index"),
                        table_row=primary_src.get("table_row"),
                        table_column=primary_src.get("table_column"),
                        row_label=primary_src.get("row_label"),
                        column_header=primary_src.get("column_header"),
                        cell_text=primary_src.get("cell_text"),
                        page=primary_src.get("page"),
                        quoted_span=primary_src.get("quoted_span"),
                        concept_id=primary_src.get("xbrl_concept"),
                        binding_method=primary_src.get("binding_method"),
                    )
                    if primary_src
                    else None
                )
                rev_info = cell.revision_info or {}
                facts.append(
                    NormalizedFact(
                        fact_id=cell.cell_id,
                        issuer_id=resolved.issuer_id,
                        filing_id=filing_id,
                        market=self.market,
                        provider=self.provider_id,
                        metric_id=cell.metric_id,
                        fiscal_period=cell.fiscal_period,
                        period_start=cell.period_start,
                        period_end=str(cell.period_end or ""),
                        reporting_scope="consolidated",
                        accounting_basis="US-GAAP",
                        value=Decimal(str(cell.value)),
                        currency=str(cell.unit or "USD"),
                        scale=int((primary_src or {}).get("original_scale") or 1),
                        filing_date=str((primary_src or {}).get("filed") or ""),
                        form_type=str((primary_src or {}).get("form") or ""),
                        revision_kind=str(rev_info.get("revision_kind") or "ORIGINAL"),
                        revision_policy=str(rev_info.get("revision_policy") or rev_label),
                        original_filing_id=str(rev_info.get("original_accession") or filing_id),
                        locator=loc,
                        history=tuple(rev_info.get("history") or ()),
                    )
                )
        return facts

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
        result = self.service.read_evidence(
            resolved.native_id,
            filing_id,
            query=query or (locator.row_label if locator and locator.row_label else None),
            max_blocks=max_blocks,
            knowledge_as_of=knowledge_as_of,
        )
        result["market"] = self.market
        result["provider"] = self.provider_id
        result["issuer_id"] = resolved.issuer_id
        result["filing_id"] = filing_id
        return result


class StaticFixtureProvider:
    """In-memory market-independent provider for testing non-SEC portability (e.g. VND/TT200/TT99)."""

    def __init__(
        self,
        *,
        market: str,
        provider_id: str,
        issuers: Sequence[NormalizedIssuer],
        filings: Sequence[NormalizedFiling],
        facts: Sequence[NormalizedFact],
        evidence_blocks: Mapping[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self.market = normalize_market_code(market)
        self.provider_id = provider_id
        self._issuers = list(issuers)
        self._filings = list(filings)
        self._facts = list(facts)
        self._evidence_blocks = dict(evidence_blocks or {})

    def resolve_issuer(self, query: str) -> NormalizedIssuer:
        q = query.strip().casefold()
        for iss in self._issuers:
            if q in {
                iss.issuer_id.casefold(),
                iss.ticker.casefold(),
                iss.native_id.casefold(),
                iss.name.casefold(),
            }:
                return iss
        raise ValueError(f"Unknown issuer '{query}' in market '{self.market}'.")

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
        cutoff_str = (
            knowledge_as_of.isoformat()
            if isinstance(knowledge_as_of, date)
            else (str(knowledge_as_of) if knowledge_as_of else date.today().isoformat())
        )
        start_str = (
            start_date.isoformat()
            if isinstance(start_date, date)
            else (str(start_date) if start_date else None)
        )
        form_set = {f.casefold() for f in forms} if forms else None
        out = [
            f
            for f in self._filings
            if f.issuer_id == resolved.issuer_id
            and f.filing_date <= cutoff_str
            and (start_str is None or f.filing_date >= start_str)
            and (form_set is None or f.form_type.casefold() in form_set)
        ]
        out.sort(key=lambda f: (f.filing_date, f.filing_id), reverse=True)
        return out[:limit]

    def retrieve_financial_facts(
        self,
        issuer: str,
        *,
        metrics: Sequence[str],
        periods: Sequence[str] | None = None,
        knowledge_as_of: date | str | None = None,
        revision_policy: str = "latest_known_by_cutoff",
        requested_currency: str | None = None,
    ) -> list[NormalizedFact]:
        resolved = self.resolve_issuer(issuer)
        cutoff_str = (
            knowledge_as_of.isoformat()
            if isinstance(knowledge_as_of, date)
            else (str(knowledge_as_of) if knowledge_as_of else date.today().isoformat())
        )
        metric_set = set(metrics)
        period_set = set(periods) if periods else None
        policy_norm = (revision_policy or "latest_known_by_cutoff").strip().casefold()
        want_original = policy_norm in {"as_originally_reported", "as_reported", "original"}

        grouped: dict[tuple[str, str], list[NormalizedFact]] = {}
        for f in self._facts:
            if f.issuer_id != resolved.issuer_id:
                continue
            if f.filing_date > cutoff_str:
                continue
            if metric_set and f.metric_id not in metric_set:
                continue
            if period_set is not None and f.fiscal_period not in period_set:
                continue
            if requested_currency and f.currency.upper() != requested_currency.upper():
                continue
            grouped.setdefault((f.metric_id, f.fiscal_period), []).append(f)

        selected: list[NormalizedFact] = []
        for (_metric, _period), rows in sorted(grouped.items()):
            rows.sort(key=lambda r: (r.filing_date, r.filing_id))
            chosen = rows[0] if want_original else rows[-1]
            orig = rows[0]
            history = tuple(
                {
                    "filing_id": r.filing_id,
                    "accession": r.filing_id,
                    "filing_date": r.filing_date,
                    "form": r.form_type,
                    "value": str(r.value),
                    "revision_kind": r.revision_kind,
                }
                for r in rows
            )
            rev_kind = (
                "ORIGINAL"
                if chosen.filing_id == orig.filing_id
                else (chosen.revision_kind if chosen.revision_kind != "ORIGINAL" else "RESTATED")
            )
            selected.append(
                NormalizedFact(
                    fact_id=chosen.fact_id,
                    issuer_id=chosen.issuer_id,
                    filing_id=chosen.filing_id,
                    market=chosen.market,
                    provider=chosen.provider,
                    metric_id=chosen.metric_id,
                    fiscal_period=chosen.fiscal_period,
                    period_start=chosen.period_start,
                    period_end=chosen.period_end,
                    reporting_scope=chosen.reporting_scope,
                    accounting_basis=chosen.accounting_basis,
                    value=chosen.value,
                    currency=chosen.currency,
                    scale=chosen.scale,
                    filing_date=chosen.filing_date,
                    form_type=chosen.form_type,
                    revision_kind=rev_kind,
                    revision_policy="AS_REPORTED" if want_original else "LATEST",
                    original_filing_id=orig.filing_id,
                    locator=chosen.locator,
                    history=history,
                )
            )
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
        blocks = list(self._evidence_blocks.get(filing_id, []))
        if query:
            q = query.casefold()
            filtered = [b for b in blocks if q in str(b.get("text") or "").casefold()]
            if filtered:
                blocks = filtered
        return {
            "status": "OK",
            "market": self.market,
            "provider": self.provider_id,
            "issuer": resolved.to_dict(),
            "filing_id": filing_id,
            "locator": locator.to_dict() if locator else None,
            "blocks": blocks[:max_blocks],
        }


class MarketProviderRegistry:
    """Registry routing requests to the appropriate `MarketProvider` (defaulting to `US_SEC`)."""

    def __init__(
        self,
        providers: Mapping[str, MarketProvider] | None = None,
        *,
        default_market: str = DEFAULT_MARKET,
    ) -> None:
        self.default_market = normalize_market_code(default_market)
        self._providers: dict[str, MarketProvider] = {}
        for code, provider in (providers or {}).items():
            self.register(provider, market=code)

    def register(self, provider: MarketProvider, *, market: str | None = None) -> None:
        code = normalize_market_code(market or provider.market)
        self._providers[code] = provider

    @property
    def available_markets(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers.keys()))

    def get(self, market: str | None = None) -> MarketProvider:
        code = normalize_market_code(market) if market else self.default_market
        provider = self._providers.get(code)
        if provider is None:
            raise UnsupportedMarketError(code, available_markets=self.available_markets or (self.default_market,))
        return provider

    def require_supported_market(self, market: str | None = None) -> str:
        """Validate `market` and return its canonical code or raise `UnsupportedMarketError`."""
        return self.get(market).market


def _prior_year_period_label(fiscal_period: str) -> str | None:
    parts = fiscal_period.split()
    for idx, tok in enumerate(parts):
        if tok.upper().startswith("FY") and tok[2:].isdigit():
            prior_year = int(tok[2:]) - 1
            return " ".join([*parts[:idx], f"FY{prior_year}", *parts[idx + 1 :]])
    return None


def reporting_scope_key(scope: str) -> str:
    return {"group": "consolidated", "separate": "parent", "standalone": "parent"}.get(scope, scope)


def compatible_period_operands(first: NormalizedFact, *others: NormalizedFact) -> bool:
    """Check the basis of a single-period calculation. Values already include their scale."""
    return all(
        fact.issuer_id == first.issuer_id
        and fact.fiscal_period == first.fiscal_period
        and fact.period_end == first.period_end
        and (not fact.period_start or not first.period_start or fact.period_start == first.period_start)
        and fact.currency == first.currency
        and fact.accounting_basis == first.accounting_basis
        and reporting_scope_key(fact.reporting_scope) == reporting_scope_key(first.reporting_scope)
        for fact in others
    )


def build_peer_grid_from_provider(
    provider: MarketProvider,
    issuers: Sequence[str],
    *,
    kpis: Sequence[str] = PEER_GRID_KPIS,
    knowledge_as_of: date | str | None = None,
    revision_policy: str = "latest_known_by_cutoff",
    requested_currency: str | None = None,
    fiscal_periods: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build a verified market-independent Peer Grid from any `MarketProvider`.

    Produces the exact same schema consumed by `export_peer_grid_xlsx`, charts, and
    the Verifier — including typed `CalcNode` trees, original currency & scale,
    accounting regime, reporting scope, and restatement history.
    """
    started = time.perf_counter()
    cutoff_str = (
        knowledge_as_of.isoformat()
        if isinstance(knowledge_as_of, date)
        else (str(knowledge_as_of) if knowledge_as_of else date.today().isoformat())
    )
    checked_at = datetime.now(UTC).isoformat()
    rev_norm = (
        "as_originally_reported"
        if (revision_policy or "").strip().casefold() in {"as_originally_reported", "as_reported", "original"}
        else "latest_known_by_cutoff"
    )
    requested_kpis = tuple(dict.fromkeys(kpis)) or PEER_GRID_KPIS

    base_metrics = {
        "revenue",
        "cost_of_revenue",
        "operating_income",
        "operating_cash_flow",
        "capital_expenditures",
        "total_assets",
        "cash_and_equivalents",
        "short_term_investments",
        "accounts_receivable",
        "current_assets",
        "inventory",
        "current_liabilities",
    } | {k for k in requested_kpis if k not in {"gross_margin", "operating_margin", "yoy_revenue_growth", "free_cash_flow", "quick_ratio"}}

    resolved_issuers: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    source_id_map: dict[tuple[str, str, str], str] = {}
    all_cells: list[dict[str, Any]] = []

    def _register_fact(fact: NormalizedFact, iss: NormalizedIssuer) -> str:
        key = (fact.filing_id, fact.metric_id, f"{fact.period_start}..{fact.period_end}")
        if key not in source_id_map:
            sid = f"src_{len(sources) + 1}"
            source_id_map[key] = sid
            sources.append(fact.to_source_dict(source_id=sid, citation=len(sources) + 1, issuer=iss, checked_at=checked_at))
        return source_id_map[key]

    for raw_q in issuers:
        iss = provider.resolve_issuer(raw_q)
        resolved_issuers.append(iss.to_dict())
        facts = provider.retrieve_financial_facts(
            iss.issuer_id,
            metrics=sorted(base_metrics),
            periods=None,  # retrieve full history so YoY growth can look back 1 year
            knowledge_as_of=cutoff_str,
            revision_policy=rev_norm,
            requested_currency=requested_currency,
        )
        by_mp: dict[tuple[str, str], NormalizedFact] = {(f.metric_id, f.fiscal_period): f for f in facts}
        all_periods = sorted(
            {f.fiscal_period for f in facts},
            key=lambda p: next((f.period_end for f in facts if f.fiscal_period == p), ""),
        )
        target_periods = [p for p in all_periods if not fiscal_periods or p in fiscal_periods]

        for fp in target_periods:
            for metric_id in requested_kpis:
                cell_id = f"{iss.ticker}:{metric_id}:{fp}"
                if metric_id == "gross_margin":
                    rev_f = by_mp.get(("revenue", fp))
                    cogs_f = by_mp.get(("cost_of_revenue", fp))
                    if rev_f and cogs_f and compatible_period_operands(rev_f, cogs_f) and rev_f.value != 0:
                        tree: CalcNode = DivideNode(
                            numerator=SubtractNode(left=rev_f.to_leaf_node(), right=cogs_f.to_leaf_node(), unit=rev_f.currency),
                            denominator=rev_f.to_leaf_node(),
                            unit="percent",
                        )
                        val = evaluate_calc_tree(tree)
                        sids = [_register_fact(rev_f, iss), _register_fact(cogs_f, iss)]
                        cell = _build_generic_cell(
                            cell_id=cell_id,
                            iss=iss,
                            metric_id=metric_id,
                            fiscal_period=fp,
                            value=val,
                            unit="percent",
                            period_start=rev_f.period_start,
                            period_end=rev_f.period_end,
                            derived=True,
                            derivation_method="margin_ratio",
                            formula="(revenue - cost_of_revenue) / revenue",
                            operands=(rev_f, cogs_f),
                            source_ids=sids,
                            calc_tree=tree,
                            accounting_basis=rev_f.accounting_basis,
                            reporting_scope=rev_f.reporting_scope,
                        )
                    else:
                        cell = _missing_generic_cell(cell_id=cell_id, iss=iss, metric_id=metric_id, fiscal_period=fp, reason="missing_gross_margin_operands")
                elif metric_id == "operating_margin":
                    rev_f = by_mp.get(("revenue", fp))
                    oi_f = by_mp.get(("operating_income", fp))
                    if rev_f and oi_f and compatible_period_operands(rev_f, oi_f) and rev_f.value != 0:
                        tree = DivideNode(numerator=oi_f.to_leaf_node(), denominator=rev_f.to_leaf_node(), unit="percent")
                        val = evaluate_calc_tree(tree)
                        sids = [_register_fact(oi_f, iss), _register_fact(rev_f, iss)]
                        cell = _build_generic_cell(
                            cell_id=cell_id,
                            iss=iss,
                            metric_id=metric_id,
                            fiscal_period=fp,
                            value=val,
                            unit="percent",
                            period_start=rev_f.period_start,
                            period_end=rev_f.period_end,
                            derived=True,
                            derivation_method="margin_ratio",
                            formula="operating_income / revenue",
                            operands=(oi_f, rev_f),
                            source_ids=sids,
                            calc_tree=tree,
                            accounting_basis=rev_f.accounting_basis,
                            reporting_scope=rev_f.reporting_scope,
                        )
                    else:
                        cell = _missing_generic_cell(cell_id=cell_id, iss=iss, metric_id=metric_id, fiscal_period=fp, reason="missing_operating_margin_operands")
                elif metric_id == "yoy_revenue_growth":
                    prior_fp = _prior_year_period_label(fp)
                    cur_f = by_mp.get(("revenue", fp))
                    pri_f = by_mp.get(("revenue", prior_fp)) if prior_fp else None
                    if cur_f and pri_f and cur_f.currency == pri_f.currency and pri_f.value != 0:
                        tree = GrowthNode(current=cur_f.to_leaf_node(), prior=pri_f.to_leaf_node(), unit="percent")
                        val = evaluate_calc_tree(tree)
                        sids = [_register_fact(cur_f, iss), _register_fact(pri_f, iss)]
                        cell = _build_generic_cell(
                            cell_id=cell_id,
                            iss=iss,
                            metric_id=metric_id,
                            fiscal_period=fp,
                            value=val,
                            unit="percent",
                            period_start=cur_f.period_start,
                            period_end=cur_f.period_end,
                            derived=True,
                            derivation_method="yoy_growth",
                            formula="(revenue_current - revenue_prior_year) / revenue_prior_year",
                            operands=(cur_f, pri_f),
                            source_ids=sids,
                            calc_tree=tree,
                            accounting_basis=cur_f.accounting_basis,
                            reporting_scope=cur_f.reporting_scope,
                        )
                    else:
                        cell = _missing_generic_cell(cell_id=cell_id, iss=iss, metric_id=metric_id, fiscal_period=fp, reason="missing_prior_year_revenue")
                elif metric_id == "free_cash_flow":
                    ocf_f = by_mp.get(("operating_cash_flow", fp))
                    capex_f = by_mp.get(("capital_expenditures", fp))
                    if ocf_f and capex_f and compatible_period_operands(ocf_f, capex_f):
                        tree = SubtractNode(left=ocf_f.to_leaf_node(), right=capex_f.to_leaf_node(), unit=ocf_f.currency)
                        val = evaluate_calc_tree(tree)
                        sids = [_register_fact(ocf_f, iss), _register_fact(capex_f, iss)]
                        cell = _build_generic_cell(
                            cell_id=cell_id,
                            iss=iss,
                            metric_id=metric_id,
                            fiscal_period=fp,
                            value=val,
                            unit=ocf_f.currency,
                            period_start=ocf_f.period_start,
                            period_end=ocf_f.period_end,
                            derived=True,
                            derivation_method="free_cash_flow",
                            formula="operating_cash_flow - capital_expenditures",
                            operands=(ocf_f, capex_f),
                            source_ids=sids,
                            calc_tree=tree,
                            accounting_basis=ocf_f.accounting_basis,
                            reporting_scope=ocf_f.reporting_scope,
                        )
                    else:
                        cell = _missing_generic_cell(cell_id=cell_id, iss=iss, metric_id=metric_id, fiscal_period=fp, reason="missing_fcf_operands")
                elif metric_id == "quick_ratio":
                    ca_f = by_mp.get(("current_assets", fp))
                    inv_f = by_mp.get(("inventory", fp))
                    cl_f = by_mp.get(("current_liabilities", fp))
                    if ca_f and inv_f and cl_f and compatible_period_operands(ca_f, inv_f, cl_f) and cl_f.value != 0:
                        tree = DivideNode(
                            numerator=SubtractNode(left=ca_f.to_leaf_node(), right=inv_f.to_leaf_node(), unit=ca_f.currency),
                            denominator=cl_f.to_leaf_node(),
                            unit="ratio",
                        )
                        val = evaluate_calc_tree(tree)
                        sids = [_register_fact(ca_f, iss), _register_fact(inv_f, iss), _register_fact(cl_f, iss)]
                        cell = _build_generic_cell(
                            cell_id=cell_id,
                            iss=iss,
                            metric_id=metric_id,
                            fiscal_period=fp,
                            value=val,
                            unit="ratio",
                            period_start=ca_f.period_start,
                            period_end=ca_f.period_end,
                            derived=True,
                            derivation_method="quick_ratio",
                            formula="(current_assets - inventory) / current_liabilities",
                            operands=(ca_f, inv_f, cl_f),
                            source_ids=sids,
                            calc_tree=tree,
                            accounting_basis=ca_f.accounting_basis,
                            reporting_scope=ca_f.reporting_scope,
                        )
                    else:
                        cell = _missing_generic_cell(cell_id=cell_id, iss=iss, metric_id=metric_id, fiscal_period=fp, reason="missing_quick_ratio_operands")
                else:
                    fact = by_mp.get((metric_id, fp))
                    if fact is not None:
                        sid = _register_fact(fact, iss)
                        tree = fact.to_leaf_node()
                        cell = _build_generic_cell(
                            cell_id=cell_id,
                            iss=iss,
                            metric_id=metric_id,
                            fiscal_period=fp,
                            value=fact.value,
                            unit=fact.currency,
                            period_start=fact.period_start,
                            period_end=fact.period_end,
                            derived=False,
                            derivation_method=None,
                            formula=None,
                            operands=(fact,),
                            source_ids=[sid],
                            calc_tree=tree,
                            accounting_basis=fact.accounting_basis,
                            reporting_scope=fact.reporting_scope,
                        )
                    else:
                        cell = _missing_generic_cell(cell_id=cell_id, iss=iss, metric_id=metric_id, fiscal_period=fp, reason="missing_fact")
                all_cells.append(cell)

        # Attach YoY margin change (pp) + CalcNode for margin cells
        cell_lookup = {(c["issuer_id"], c["metric_id"], c["fiscal_period"]): c for c in all_cells if c["status"] == "verified"}
        for cell in all_cells:
            if cell["issuer_id"] != iss.issuer_id or cell["status"] != "verified":
                continue
            if cell["metric_id"] not in {"gross_margin", "operating_margin"}:
                continue
            prior_fp = _prior_year_period_label(str(cell["fiscal_period"]))
            prior_cell = cell_lookup.get((iss.issuer_id, cell["metric_id"], prior_fp)) if prior_fp else None
            if prior_cell and cell.get("calc_tree") and prior_cell.get("calc_tree"):
                from src.runtime.calc_tree import calc_tree_from_dict

                cur_node = calc_tree_from_dict(cell["calc_tree"])
                pri_node = calc_tree_from_dict(prior_cell["calc_tree"])
                delta_tree = MarginChangePpNode(current_margin=cur_node, prior_margin=pri_node, unit="pp")
                delta_pp = evaluate_calc_tree(delta_tree).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                cell["yoy_margin_change_pp"] = str(delta_pp)
                cell["yoy_margin_change_calc_tree"] = delta_tree.to_dict()

    col_comp = cross_entity_comparability_by_column(all_cells)
    cross_flags, ranking_suppressed = cross_entity_comparability_flags(all_cells)

    fp_hash = compute_evidence_fingerprint(
        status="VERIFIED" if any(c["status"] == "verified" for c in all_cells) else "ABSTAIN",
        plan={
            "schema": "filingscope-peer-grid-v2",
            "market": provider.market,
            "provider": provider.provider_id,
            "issuers": [i["issuer_id"] for i in resolved_issuers],
            "kpis": list(requested_kpis),
            "revision_policy": rev_norm,
            "requested_currency": requested_currency,
            "knowledge_as_of": cutoff_str,
        },
        answer="",
        cells=all_cells,
        sources=sources,
        knowledge_as_of=cutoff_str,
        policy=f"market_provider:{provider.provider_id}",
        revision_policy=rev_norm,
    )
    return {
        "schema": "filingscope-peer-grid-v2",
        "market": provider.market,
        "provider": provider.provider_id,
        "knowledge_as_of": cutoff_str,
        "revision_policy": rev_norm,
        "requested_currency": requested_currency,
        "kpis": list(requested_kpis),
        "issuers": resolved_issuers,
        "cells": all_cells,
        "sources": sources,
        "comparability_flags": list(cross_flags),
        "comparability_by_column": col_comp,
        "ranking_suppressed": ranking_suppressed,
        "evidence_fingerprint": fp_hash,
        "telemetry": {
            "wall_time_ms": round((time.perf_counter() - started) * 1000, 3),
            "checked_at": checked_at,
            "market": provider.market,
            "provider": provider.provider_id,
        },
    }


def _build_generic_cell(
    *,
    cell_id: str,
    iss: NormalizedIssuer,
    metric_id: str,
    fiscal_period: str,
    value: Decimal,
    unit: str,
    period_start: str | None,
    period_end: str,
    derived: bool,
    derivation_method: str | None,
    formula: str | None,
    operands: tuple[NormalizedFact, ...],
    source_ids: list[str],
    calc_tree: CalcNode,
    accounting_basis: str,
    reporting_scope: str,
) -> dict[str, Any]:
    primary = operands[0]
    filing_ids = list(dict.fromkeys(op.filing_id for op in operands))
    flags = detect_period_comparability_flags(
        period_start=period_start,
        period_end=period_end,
        fiscal_period=fiscal_period,
    )
    orig_val = primary.history[0]["value"] if primary.history else str(primary.value)
    rev_info = {
        "revision_policy": primary.revision_policy,
        "revision_kind": primary.revision_kind,
        "original_filing_id": primary.original_filing_id or primary.filing_id,
        "selected_filing_id": primary.filing_id,
        "original_accession": primary.original_filing_id or primary.filing_id,
        "selected_accession": primary.filing_id,
        "original_value": orig_val,
        "selected_value": str(primary.value),
        "value_changed": orig_val != str(primary.value),
        "history": list(primary.history),
    }
    return {
        "cell_id": cell_id,
        "issuer_query": iss.ticker,
        "issuer_id": iss.issuer_id,
        "cik": iss.native_id if iss.market == "US_SEC" else None,
        "ticker": iss.ticker,
        "company": iss.name,
        "market": iss.market,
        "provider": iss.provider,
        "accounting_basis": accounting_basis,
        "reporting_scope": reporting_scope,
        "metric_id": metric_id,
        "fiscal_period": fiscal_period,
        "status": "verified",
        "reason": None,
        "value": str(value),
        "display_value": format_kpi_value(metric_id, value, unit),
        "unit": unit,
        "period_start": period_start,
        "period_end": period_end,
        "duration_days": compute_duration_days(period_start, period_end),
        "derived": derived,
        "derivation_method": derivation_method,
        "formula_expression": formula,
        "operand_accessions": filing_ids,
        "operand_filing_ids": filing_ids,
        "source_ids": source_ids,
        "comparability_flags": list(flags),
        "revision_info": rev_info,
        "calc_tree": calc_tree.to_dict(),
    }


def _missing_generic_cell(
    *,
    cell_id: str,
    iss: NormalizedIssuer,
    metric_id: str,
    fiscal_period: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "cell_id": cell_id,
        "issuer_query": iss.ticker,
        "issuer_id": iss.issuer_id,
        "cik": iss.native_id if iss.market == "US_SEC" else None,
        "ticker": iss.ticker,
        "company": iss.name,
        "market": iss.market,
        "provider": iss.provider,
        "accounting_basis": iss.accounting_regime,
        "reporting_scope": "consolidated",
        "metric_id": metric_id,
        "fiscal_period": fiscal_period,
        "status": "missing",
        "reason": reason,
        "value": None,
        "display_value": None,
        "unit": None,
        "period_start": None,
        "period_end": None,
        "duration_days": None,
        "derived": False,
        "derivation_method": None,
        "formula_expression": None,
        "operand_accessions": [],
        "operand_filing_ids": [],
        "source_ids": [],
        "comparability_flags": [],
        "revision_info": None,
        "calc_tree": None,
    }
