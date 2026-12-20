"""Shared period-aware SEC fact engine for M6 verification and M7 eight-quarter peer grids.

Provides:
- Native explicit-period resolution + standalone-quarter YTD derivation (Q2, Q3, Q4)
  for additive flow KPIs with strict matching on issuer, scope, currency, fiscal start,
  and taxonomy, preserving both operand citations and accessions.
- Period-matched Decimal ratios (gross_margin, operating_margin) and YoY revenue growth
  with zero-denominator withholding and percentage-point (pp) margin changes.
- Fiscal comparability metadata (actual start/end/duration_days, 52/53-week flags,
  unequal quarter length, currency/scope mismatch, ranking suppression).
- Filing-level HTML table fallback with concept mapping version when standard Company Facts
  tags are unavailable, returning a named gap on ambiguity.
- Strict fact-to-HTML-cell evidence binding with explicit XBRL-only fallback (never loose HTML).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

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
from src.ingestion.sec_client import FilingMetadata, IssuerMatch
from src.ingestion.sec_html_live import (
    FactHtmlCellLocator,
    _clean_text,
    _detect_table_scale,
    _find_preceding_heading,
    _header_matches_period,
    _parse_cell_decimal,
    _row_label_matches_metric,
    bind_fact_to_html_cell,
)
from src.runtime.calc_tree import (
    CalcNode,
    LeafNode,
    operand_key_for,
)
from src.runtime.live_sec_planner import METRIC_LABELS


CONCEPT_MAPPING_VERSION = "filingscope-sec-concept-map-v2"

ADDITIVE_FLOW_METRICS = frozenset({
    "revenue",
    "cost_of_revenue",
    "operating_income",
    "operating_cash_flow",
    "net_income",
    "gross_profit",
    "capital_expenditures",
    "dividends_paid",
    "operating_expenses",
    "research_and_development_expense",
    "selling_general_administrative_expense",
})

PEER_GRID_KPIS: tuple[str, ...] = (
    "revenue",
    "cost_of_revenue",
    "operating_income",
    "operating_cash_flow",
    "total_assets",
    "gross_margin",
    "operating_margin",
    "yoy_revenue_growth",
)


@dataclass(frozen=True)
class BoundOperand:
    """One verified XBRL/HTML operand feeding a direct or derived cell."""

    metric_id: str
    fiscal_period: str
    value: Decimal
    raw_value: str
    unit: str
    period_start: str | None
    period_end: str
    duration_days: int | None
    accession: str
    original_accession: str
    form: str
    filing_date: str
    official_url: str
    content_sha256: str
    taxonomy: str
    tag: str
    label: str
    revision_kind: str
    revision_policy: str
    facts_url: str | None
    history: tuple[dict[str, Any], ...]
    html_locator: FactHtmlCellLocator | None
    concept_mapping_version: str = CONCEPT_MAPPING_VERSION
    fallback_source: str | None = None  # None | "filing_html_table"
    market: str = "US_SEC"
    provider: str = "sec_edgar"
    accounting_basis: str = "US-GAAP"
    reporting_scope: str = "consolidated"
    scale: int = 1

    def to_source_dict(self, *, source_id: str, citation: int, issuer: IssuerMatch, checked_at: str) -> dict[str, Any]:
        loc = self.html_locator
        context_period = f"{self.period_start}..{self.period_end}" if self.period_start else self.period_end
        if loc is not None:
            return {
                "id": source_id,
                "citation": citation,
                "company": issuer.title,
                "cik": normalize_cik(issuer.cik),
                "ticker": issuer.ticker,
                "document": f"{issuer.ticker}_{self.form}_{self.filing_date}",
                "type": "xbrl_fact" if self.fallback_source is None else "html_table_fallback",
                "locator_type": loc.locator_type,
                "binding_method": loc.binding_method,
                "form": self.form,
                "page": None,
                "period": self.fiscal_period,
                "context_period": context_period,
                "filed": self.filing_date,
                "section": loc.section_heading,
                "section_path": None,
                "quoted_span": loc.quoted_span,
                "metric": METRIC_LABELS.get(self.metric_id, (self.metric_id, self.metric_id))[0],
                "metric_id": self.metric_id,
                "value": format_kpi_value(self.metric_id, self.value, self.unit),
                "raw_value": self.raw_value,
                "normalized_value": str(self.value),
                "unit": self.unit,
                "original_scale": loc.scale_multiplier,
                "table_index": loc.table_index,
                "table_title": loc.section_heading,
                "row_label": loc.row_label,
                "column_header": loc.column_header,
                "cell_text": loc.cell_text,
                "row_group": None,
                "table_row": loc.table_row,
                "table_column": loc.table_column,
                "unit_source_page": None,
                "url": self.official_url,
                "accession": self.accession,
                "original_accession": self.original_accession,
                "revision": self.revision_kind,
                "revision_policy": self.revision_policy,
                "taxonomy": self.taxonomy,
                "tag": self.tag,
                "xbrl_concept": f"{self.taxonomy}:{self.tag}",
                "concept_mapping_version": self.concept_mapping_version,
                "start": self.period_start,
                "end": self.period_end,
                "duration_days": self.duration_days,
                "facts_url": self.facts_url,
                "content_sha256": self.content_sha256,
                "checked_at": checked_at,
            }
        # Explicit XBRL-only locator: never fabricate a loose HTML block or table coordinate!
        return {
            "id": source_id,
            "citation": citation,
            "company": issuer.title,
            "cik": normalize_cik(issuer.cik),
            "ticker": issuer.ticker,
            "document": f"{issuer.ticker}_{self.form}_{self.filing_date}",
            "type": "xbrl_fact",
            "locator_type": "xbrl_fact",
            "binding_method": "xbrl_company_facts_only",
            "form": self.form,
            "page": None,
            "period": self.fiscal_period,
            "context_period": context_period,
            "filed": self.filing_date,
            "section": f"XBRL Company Facts ({self.taxonomy}:{self.tag})",
            "section_path": None,
            "quoted_span": None,
            "metric": METRIC_LABELS.get(self.metric_id, (self.metric_id, self.metric_id))[0],
            "metric_id": self.metric_id,
            "value": format_kpi_value(self.metric_id, self.value, self.unit),
            "raw_value": self.raw_value,
            "normalized_value": str(self.value),
            "unit": self.unit,
            "original_scale": None,
            "table_index": None,
            "table_title": None,
            "row_label": None,
            "column_header": None,
            "cell_text": None,
            "row_group": None,
            "table_row": None,
            "table_column": None,
            "unit_source_page": None,
            "url": self.official_url,
            "accession": self.accession,
            "original_accession": self.original_accession,
            "revision": self.revision_kind,
            "revision_policy": self.revision_policy,
            "taxonomy": self.taxonomy,
            "tag": self.tag,
            "xbrl_concept": f"{self.taxonomy}:{self.tag}",
            "concept_mapping_version": self.concept_mapping_version,
            "start": self.period_start,
            "end": self.period_end,
            "duration_days": self.duration_days,
            "facts_url": self.facts_url,
            "content_sha256": self.content_sha256,
            "checked_at": checked_at,
        }


@dataclass(frozen=True)
class ResolvedCell:
    """Cell-level verified, missing, or incomparable result."""

    cell_id: str
    issuer_query: str
    cik: str | None
    ticker: str | None
    company: str | None
    metric_id: str
    fiscal_period: str | None
    status: str  # "verified" | "missing" | "incomparable"
    reason: str | None = None
    value: Decimal | None = None
    display_value: str | None = None
    unit: str | None = None
    period_start: str | None = None
    period_end: str | None = None
    duration_days: int | None = None
    derived: bool = False
    derivation_method: str | None = None  # None | "ytd_difference" | "margin_ratio" | "yoy_growth" | "filing_html_table"
    formula_expression: str | None = None
    formula_version: str | None = None
    formula_variant: str | None = None
    snapshot_revision: str | None = None
    operands: tuple[BoundOperand, ...] = ()
    comparability_flags: tuple[str, ...] = ()
    revision_info: dict[str, Any] | None = None
    calc_tree: CalcNode | None = None
    market: str = "US_SEC"
    provider: str = "sec_edgar"
    issuer_id: str | None = None
    accounting_basis: str = "US-GAAP"
    reporting_scope: str = "consolidated"

    def to_dict(self, *, source_id_map: dict[tuple[str, str, str], str] | None = None) -> dict[str, Any]:
        s_ids: list[str] = []
        accessions: list[str] = []
        for op in self.operands:
            if op.accession not in accessions:
                accessions.append(op.accession)
            if source_id_map is not None:
                key = (op.accession, op.metric_id, f"{op.period_start}..{op.period_end}")
                sid = source_id_map.get(key)
                if sid and sid not in s_ids:
                    s_ids.append(sid)
        resolved_issuer_id = self.issuer_id or self.cik
        return {
            "cell_id": self.cell_id,
            "issuer_query": self.issuer_query,
            "issuer_id": resolved_issuer_id,
            "cik": self.cik,
            "ticker": self.ticker,
            "company": self.company,
            "market": self.market,
            "provider": self.provider,
            "accounting_basis": self.accounting_basis,
            "reporting_scope": self.reporting_scope,
            "metric_id": self.metric_id,
            "fiscal_period": self.fiscal_period,
            "status": self.status,
            "reason": self.reason,
            "value": str(self.value) if self.value is not None else None,
            "display_value": self.display_value,
            "unit": self.unit,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "duration_days": self.duration_days,
            "derived": self.derived,
            "derivation_method": self.derivation_method,
            "formula_expression": self.formula_expression,
            "formula_version": self.formula_version,
            "formula_variant": self.formula_variant,
            "snapshot_revision": self.snapshot_revision,
            "operand_accessions": accessions,
            "operand_filing_ids": accessions,
            "source_ids": s_ids,
            "comparability_flags": list(self.comparability_flags),
            "revision_info": self.revision_info,
            "calc_tree": self.calc_tree.to_dict() if self.calc_tree is not None else None,
        }


def leaf_node_from_operand(
    op: BoundOperand,
    *,
    cik: str | None = None,
    issuer_id: str | None = None,
) -> LeafNode:
    """Create a typed CalcNode leaf carrying full market-independent provenance for one verified operand."""
    resolved_issuer = issuer_id or (normalize_cik(cik) if cik and cik.isdigit() else (cik or ""))
    return LeafNode(
        operand_key=operand_key_for(
            filing_id=op.accession,
            metric_id=op.metric_id,
            period_start=op.period_start,
            period_end=op.period_end,
        ),
        issuer_id=resolved_issuer,
        filing_id=op.accession,
        cik=resolved_issuer,
        accession=op.accession,
        market=op.market,
        provider=op.provider,
        accounting_basis=op.accounting_basis,
        reporting_scope=op.reporting_scope,
        scale=op.scale,
        metric_id=op.metric_id,
        fiscal_period=op.fiscal_period,
        period_start=op.period_start,
        period_end=op.period_end,
        reporting_basis=op.revision_policy,
        unit=op.unit,
        value=op.value,
        locator_type=op.html_locator.locator_type if op.html_locator is not None else "xbrl_fact",
    )


def compute_duration_days(start_iso: str | None, end_iso: str | None) -> int | None:
    if not start_iso or not end_iso:
        return None
    try:
        return (date.fromisoformat(end_iso) - date.fromisoformat(start_iso)).days + 1
    except ValueError:
        return None


def format_monetary_human(amount: Decimal, currency: str = "USD") -> str:
    abs_val = abs(amount)
    sign = "-" if amount < 0 else ""
    cur = currency.upper()
    if abs_val >= Decimal("1000000") and abs_val % Decimal("1000000") == 0:
        millions = int(abs_val // Decimal("1000000"))
        return f"{cur} {sign}{millions:,} million"
    if abs_val >= Decimal("1000000"):
        millions_dec = (abs_val / Decimal("1000000")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        txt = f"{millions_dec:,.2f}".rstrip("0").rstrip(".")
        return f"{cur} {sign}{txt} million"
    return f"{cur} {sign}{abs_val:,.2f}".rstrip("0").rstrip(".")


def format_usd_human(amount: Decimal) -> str:
    return format_monetary_human(amount, "USD")


def format_kpi_value(metric_id: str, value: Decimal, unit: str) -> str:
    if unit == "pp":
        pts = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        sign = "+" if pts > 0 else ""
        return f"{sign}{pts} pp"
    if unit == "ratio" or metric_id in {"quick_ratio"}:
        ratio = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{ratio}x"
    if unit == "percent" or metric_id in {"gross_margin", "operating_margin", "yoy_revenue_growth"}:
        pct = (value * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"{pct}%"
    if unit in {"USD", "VND", "EUR", "GBP", "JPY", "CAD", "CHF", "AUD", "CNY"}:
        return format_monetary_human(value, unit)
    return f"{unit} {value:,}"


def detect_period_comparability_flags(
    *,
    period_start: str | None,
    period_end: str | None,
    fiscal_period: str | None,
) -> tuple[str, ...]:
    days = compute_duration_days(period_start, period_end)
    if days is None or not fiscal_period:
        return ()
    flags: list[str] = []
    if fiscal_period.startswith("FY"):
        if days in range(368, 378):
            flags.append("53_week_fiscal_year")
        elif days in range(360, 365):
            flags.append("52_week_fiscal_year")
    elif fiscal_period.startswith(("Q1 ", "Q2 ", "Q3 ", "Q4 ")) and "YTD" not in fiscal_period:
        if days <= 86:
            flags.append("12_week_quarter")
        elif days >= 106:
            flags.append("16_week_quarter")
        elif days in range(95, 105):
            flags.append("14_week_quarter")
    return tuple(flags)


def _cell_field(cell: Any, key: str, default: Any = None) -> Any:
    if isinstance(cell, dict):
        return cell.get(key, default)
    return getattr(cell, key, default)


def cross_entity_comparability_by_column(
    cells: list[Any],
) -> tuple[dict[str, dict[str, Any]], tuple[str, ...], bool]:
    """M11.3: Compute peer comparability flags strictly per (metric_id, fiscal_period) column across distinct issuers.

    A single issuer observed across multiple quarters NEVER triggers cross-company calendar flags against itself.
    """
    by_col: dict[tuple[str, str], list[Any]] = {}
    for c in cells:
        status = _cell_field(c, "status")
        fp = _cell_field(c, "fiscal_period")
        mid = _cell_field(c, "metric_id")
        if status == "verified" and fp and mid:
            by_col.setdefault((str(mid), str(fp)), []).append(c)

    per_column: dict[str, dict[str, Any]] = {}
    all_flags: list[str] = []
    any_suppressed = False

    for (metric_id, fiscal_period), bucket in sorted(by_col.items()):
        distinct_entities = {
            _cell_field(c, "issuer_id") or _cell_field(c, "cik") or _cell_field(c, "ticker") or _cell_field(c, "issuer_query")
            for c in bucket
        }
        if len(distinct_entities) < 2:
            continue
        col_flags: list[str] = []
        currencies = {
            _cell_field(c, "unit")
            for c in bucket
            if _cell_field(c, "unit") and _cell_field(c, "unit") not in {"percent", "pp", "ratio"}
        }
        if len(currencies) > 1:
            col_flags.append("currency_mismatch")
        durations = [_cell_field(c, "duration_days") for c in bucket if _cell_field(c, "duration_days") is not None]
        if len(durations) >= 2 and (max(durations) - min(durations)) >= 5:
            col_flags.append("unequal_quarter_length")
        for c in bucket:
            if "53_week_fiscal_year" in (_cell_field(c, "comparability_flags") or ()) and "52_53_week_year" not in col_flags:
                col_flags.append("52_53_week_year")
        end_dates = [date.fromisoformat(str(_cell_field(c, "period_end"))) for c in bucket if _cell_field(c, "period_end")]
        if len(end_dates) >= 2 and abs((max(end_dates) - min(end_dates)).days) > 45:
            col_flags.append("non_coterminous_fiscal_calendar")
        variants = {str(_cell_field(c, "formula_variant")) for c in bucket if _cell_field(c, "formula_variant")}
        if len(variants) > 1:
            col_flags.append("incompatible_formula_variants")
        bases = {str(_cell_field(c, "accounting_basis")) for c in bucket if _cell_field(c, "accounting_basis")}
        if len(bases) > 1:
            col_flags.append("accounting_basis_mismatch")
        scopes = {str(_cell_field(c, "reporting_scope")) for c in bucket if _cell_field(c, "reporting_scope")}
        if len(scopes) > 1:
            col_flags.append("reporting_scope_mismatch")
        col_flags_sorted = sorted(dict.fromkeys(col_flags))
        col_suppressed = bool(
            {
                "currency_mismatch",
                "unequal_quarter_length",
                "52_53_week_year",
                "scope_change",
                "incompatible_formula_variants",
                "accounting_basis_mismatch",
                "reporting_scope_mismatch",
            }
            & set(col_flags_sorted)
        )
        col_key = f"{metric_id}:{fiscal_period}"
        per_column[col_key] = {
            "metric_id": metric_id,
            "fiscal_period": fiscal_period,
            "peer_count": len(distinct_entities),
            "comparability_flags": col_flags_sorted,
            "ranking_suppressed": col_suppressed,
        }
        for fl in col_flags_sorted:
            if fl not in all_flags:
                all_flags.append(fl)
        if col_suppressed:
            any_suppressed = True

    return per_column, tuple(sorted(all_flags)), any_suppressed


def cross_entity_comparability_flags(cells: list[ResolvedCell]) -> tuple[tuple[str, ...], bool]:
    """Compare verified cells across distinct peers per (metric, fiscal_period) column; return (flags, ranking_suppressed)."""
    _, flags, suppressed = cross_entity_comparability_by_column(cells)
    return flags, suppressed


def build_revision_info(fact: ResolvedCompanyFact) -> dict[str, Any]:
    prov = fact.provenance
    orig_row = prov.history[0] if prov.history else None
    changed = bool(orig_row is not None and orig_row.raw_value != fact.raw_value)
    return {
        "revision_policy": str(prov.revision_policy),
        "revision_kind": str(prov.revision_kind),
        "original_accession": prov.original_accession,
        "selected_accession": prov.accession,
        "original_value": orig_row.raw_value if orig_row else fact.raw_value,
        "selected_value": fact.raw_value,
        "value_changed": changed,
        "reason": (
            f"Amended in {fact.form} ({prov.accession}) on {fact.filing_date}"
            if prov.revision_kind == RevisionKind.AMENDMENT
            else (
                f"Revised in comparative filing {fact.form} ({prov.accession}) on {fact.filing_date}"
                if prov.revision_kind == RevisionKind.COMPARATIVE_REVISION
                else "As originally reported"
            )
        ),
        "history": [
            {
                "accession": h.accession,
                "filing_date": h.filing_date,
                "form": h.form,
                "raw_value": h.raw_value,
            }
            for h in prov.history
        ],
    }


_TABLE_CURRENCY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bVND\b|₫|\b(?:triệu|tỷ|nghìn)\s+đồng\b|\bvietnam(?:ese)?\s+dong\b", re.I), "VND"),
    (re.compile(r"\bEUR\b|€|\beuros?\b", re.I), "EUR"),
    (re.compile(r"\bGBP\b|£|\bpounds?\s+sterling\b", re.I), "GBP"),
    (re.compile(r"\bJPY\b|¥|\bjapanese\s+yen\b", re.I), "JPY"),
    (re.compile(r"\bCAD\b|\bcanadian\s+dollars?\b", re.I), "CAD"),
    (re.compile(r"\bAUD\b|\baustralian\s+dollars?\b", re.I), "AUD"),
    (re.compile(r"\bCHF\b|\bswiss\s+francs?\b", re.I), "CHF"),
    (re.compile(r"\bCNY\b|\bRMB\b|\brenminbi\b", re.I), "CNY"),
    (re.compile(r"\bUSD\b|\bU\.S\.\s*dollars?\b|\bUS\$|\$", re.I), "USD"),
)


def detect_table_currency(text: str) -> str | None:
    """Detect an explicit currency declaration in table headings, headers, or cells."""
    for pat, code in _TABLE_CURRENCY_PATTERNS:
        if pat.search(text):
            return code
    return None


def extract_filing_html_table_fallback(
    html_bytes: bytes,
    *,
    filing: FilingMetadata,
    official_url: str,
    content_sha256: str,
    metric_id: str,
    period_start: str | None,
    period_end: str,
    fiscal_period: str,
    requested_currency: str | None = None,
    default_currency: str | None = None,
    market: str = "US_SEC",
    provider: str = "sec_edgar",
    accounting_basis: str = "US-GAAP",
    reporting_scope: str = "consolidated",
) -> tuple[BoundOperand | None, str | None]:
    """Filing-level HTML table fallback when standard structured tags are missing.

    Never silently assumes USD: resolves currency from explicit table declarations,
    `requested_currency`, or adapter-supplied `default_currency`, failing closed with
    `missing_table_currency_declaration` when undeclared.
    """
    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
    import warnings

    metric_label = METRIC_LABELS.get(metric_id, (metric_id, metric_id))[0]
    html_text = html_bytes.decode("utf-8", errors="replace")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html_text, "lxml")
    for junk in soup.find_all(["script", "style", "noscript"]):
        junk.decompose()

    candidates: list[tuple[Decimal, FactHtmlCellLocator]] = []
    saw_undeclared_currency = False
    tables = soup.find_all("table")
    for t_idx, tbl in enumerate(tables):
        trs = tbl.find_all("tr")
        if len(trs) < 2:
            continue
        sec_heading = _find_preceding_heading(tbl, default=f"Form {filing.form_type}")
        col_headers: dict[int, str] = {}
        header_texts: list[str] = []
        data_start = 0
        for r_idx, tr in enumerate(trs[:4]):
            cells = tr.find_all(["th", "td"])
            texts = [_clean_text(c.get_text(" ", strip=True)) for c in cells]
            row_joined = " ".join(t for t in texts if t)
            if (any(c.name == "th" for c in cells) or "in millions" in row_joined.casefold() or "in thousands" in row_joined.casefold()) and not _row_label_matches_metric(texts[0] if texts else "", metric_id, metric_label):
                header_texts.append(row_joined)
                for c_idx, txt in enumerate(texts):
                    if txt:
                        col_headers[c_idx] = f"{col_headers.get(c_idx, '')} {txt}".strip()
                data_start = r_idx + 1
            else:
                break
        header_blob = f"{sec_heading} {' '.join(header_texts)}"
        scale = _detect_table_scale(header_blob)
        table_currency = detect_table_currency(header_blob)
        for r_idx in range(data_start, len(trs)):
            cells = trs[r_idx].find_all(["th", "td"])
            if len(cells) < 2:
                continue
            row_label = _clean_text(cells[0].get_text(" ", strip=True))
            if not _row_label_matches_metric(row_label, metric_id, metric_label):
                continue
            for c_idx in range(1, len(cells)):
                hdr = col_headers.get(c_idx, "")
                if not _header_matches_period(hdr, period_start, period_end):
                    continue
                cell_text = _clean_text(cells[c_idx].get_text(" ", strip=True))
                cell_dec = _parse_cell_decimal(cell_text)
                if cell_dec is None:
                    continue
                detected_cur = table_currency or detect_table_currency(cell_text) or default_currency
                if requested_currency and detected_cur and detected_cur != requested_currency:
                    continue
                unit = requested_currency or detected_cur
                if not unit:
                    saw_undeclared_currency = True
                    continue
                norm_val = cell_dec * Decimal(scale)
                loc = FactHtmlCellLocator(
                    locator_type="html_table_cell",
                    accession=filing.accession_number,
                    form=filing.form_type,
                    filing_date=filing.filing_date,
                    report_date=filing.report_date,
                    official_url=official_url,
                    content_sha256=content_sha256,
                    section_heading=sec_heading,
                    table_index=t_idx,
                    table_row=r_idx,
                    table_column=c_idx,
                    row_label=row_label[:140],
                    column_header=hdr[:140],
                    cell_text=cell_text,
                    quoted_span=f"{row_label} | {hdr}: {cell_text}"[:480],
                    xbrl_concept=f"filing-table:{metric_id}",
                    context_period=f"{period_start}..{period_end}" if period_start else period_end,
                    unit=unit,
                    normalized_value=str(norm_val),
                    scale_multiplier=scale,
                    binding_method="filing_html_table_fallback",
                )
                candidates.append((norm_val, loc))

    if not candidates:
        if saw_undeclared_currency:
            return None, "missing_table_currency_declaration"
        return None, "missing_standard_tag_and_table_fallback"
    distinct_vals = {val for val, _ in candidates}
    if len(distinct_vals) > 1:
        return None, "ambiguous_issuer_concept_mapping"
    val, loc = candidates[0]
    return (
        BoundOperand(
            metric_id=metric_id,
            fiscal_period=fiscal_period,
            value=val,
            raw_value=str(val),
            unit=loc.unit,
            period_start=period_start,
            period_end=period_end,
            duration_days=compute_duration_days(period_start, period_end),
            accession=filing.accession_number,
            original_accession=filing.accession_number,
            form=filing.form_type,
            filing_date=filing.filing_date,
            official_url=official_url,
            content_sha256=content_sha256,
            taxonomy="filing-table",
            tag=metric_id,
            label=loc.row_label,
            revision_kind=str(RevisionKind.ORIGINAL),
            revision_policy=str(RevisionPolicy.AS_REPORTED),
            facts_url=None,
            history=(),
            html_locator=loc,
            concept_mapping_version=CONCEPT_MAPPING_VERSION,
            fallback_source="filing_html_table",
            market=market,
            provider=provider,
            accounting_basis=accounting_basis,
            reporting_scope=reporting_scope,
            scale=loc.scale_multiplier,
        ),
        None,
    )


def resolve_standalone_or_derived_period(
    resolver: CompanyFactsResolver,
    metric_id: str,
    *,
    quarter: str | None,
    year: int,
    year_to_date: bool,
    cutoff: date,
    revision: RevisionPolicy,
    allowed_accessions: frozenset[str],
    requested_currency: str | None = None,
) -> tuple[
    ResolvedCompanyFact | None,
    tuple[ResolvedCompanyFact, ...] | None,
    str | None,
    str | None,
]:
    """Resolve an explicit fiscal period, deriving Q2/Q3/Q4 standalone additive flows from YTD when native is absent.

    Returns:
      (direct_fact, derived_pair_minuend_subtrahend, derived_period_start, error_reason)
    """
    period_label = f"{quarter} {'YTD ' if year_to_date else ''}FY{year}" if quarter else f"FY{year}"
    form_types = ("10-K", "10-Q", "10-K/A", "10-Q/A")

    # 1. Try native observation first.
    direct = resolver.resolve(
        metric_id,
        period_label,
        currency=requested_currency,
        revision=revision,
        form_types=form_types,
        knowledge_as_of=cutoff,
        allowed_accessions=allowed_accessions,
    )
    if direct.fact is not None:
        return direct.fact, None, None, None

    # Check whether requested currency caused the miss (wrong-unit / currency_mismatch check).
    if requested_currency is not None:
        any_ccy = resolver.resolve(
            metric_id,
            period_label,
            currency=None,
            revision=revision,
            form_types=form_types,
            knowledge_as_of=cutoff,
            allowed_accessions=allowed_accessions,
        )
        if any_ccy.fact is not None and any_ccy.fact.currency != normalize_currency(requested_currency):
            return None, None, None, "currency_mismatch"

    # 2. Standalone quarter YTD derivation for additive flow metrics ONLY (Q2, Q3, Q4).
    if year_to_date or quarter not in {"Q2", "Q3", "Q4"} or metric_id not in ADDITIVE_FLOW_METRICS:
        return None, None, None, direct.reason

    if quarter == "Q2":
        minuend_period, subtrahend_period = f"Q2 YTD FY{year}", f"Q1 FY{year}"
    elif quarter == "Q3":
        minuend_period, subtrahend_period = f"Q3 YTD FY{year}", f"Q2 YTD FY{year}"
    else:  # Q4 = Annual FY - Q3 YTD
        minuend_period, subtrahend_period = f"FY{year}", f"Q3 YTD FY{year}"

    minuend_res = resolver.resolve(
        metric_id,
        minuend_period,
        currency=requested_currency,
        revision=revision,
        form_types=form_types,
        knowledge_as_of=cutoff,
        allowed_accessions=allowed_accessions,
    )
    subtrahend_res = resolver.resolve(
        metric_id,
        subtrahend_period,
        currency=requested_currency,
        revision=revision,
        form_types=form_types,
        knowledge_as_of=cutoff,
        allowed_accessions=allowed_accessions,
    )
    if minuend_res.fact is None or subtrahend_res.fact is None:
        if requested_currency is not None:
            m_any = resolver.resolve(
                metric_id, minuend_period, currency=None, revision=revision,
                form_types=form_types, knowledge_as_of=cutoff, allowed_accessions=allowed_accessions,
            )
            if m_any.fact is not None and m_any.fact.currency != normalize_currency(requested_currency):
                return None, None, None, "currency_mismatch"
        return None, None, None, "standalone_quarter_operands_unavailable"

    m_fact = minuend_res.fact
    s_fact = subtrahend_res.fact

    # Strict compatibility checks: currency, fiscal start date, accounting taxonomy, chronological ordering.
    if m_fact.currency != s_fact.currency:
        return None, None, None, "currency_mismatch"
    if m_fact.provenance.taxonomy != s_fact.provenance.taxonomy:
        return None, None, None, "accounting_basis_mismatch"
    if not m_fact.provenance.period_start or not s_fact.provenance.period_start:
        return None, None, None, "missing_period_start"
    if m_fact.provenance.period_start != s_fact.provenance.period_start:
        return None, None, None, "fiscal_start_mismatch"

    s_end = date.fromisoformat(s_fact.provenance.period_end)
    m_end = date.fromisoformat(m_fact.provenance.period_end)
    if m_end <= s_end:
        return None, None, None, "invalid_ytd_interval_order"

    derived_start = (s_end + timedelta(days=1)).isoformat()
    derived_days = (m_end - (s_end + timedelta(days=1))).days + 1
    if not 65 <= derived_days <= 125:
        return None, None, None, "invalid_derived_quarter_duration"

    return None, (m_fact, s_fact), derived_start, None
