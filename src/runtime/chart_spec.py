"""Backend declarative chart specification and 'Why this number?' trust payloads.

Centralizes period selection, peer comparability, comparable-peer medians,
same-interval scatter pairing, 100%-revenue cost composition reconciliation,
small-multiples facet layout (6-10 companies), and cell-level provenance so
every FiSco UI renders the exact same verified financial comparison.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Any

from src.runtime.formula_registry import FORMULA_REGISTRY, describe_formula
from src.runtime.sec_fact_engine import format_kpi_value

CHART_SPEC_SCHEMA = "filingscope-chart-spec-v1"
DEFAULT_TREND_METRICS: tuple[str, ...] = (
    "operating_margin",
    "gross_margin",
    "yoy_revenue_growth",
    "free_cash_flow",
    "quick_ratio",
    "revenue",
)


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _normalize_comparability_by_column(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, list):
        out: dict[str, Any] = {}
        for row in raw:
            if isinstance(row, dict) and row.get("metric_id") and row.get("fiscal_period"):
                out[f"{row['metric_id']}:{row['fiscal_period']}"] = row
        return out
    return {}


def _column_comparability_issues(
    metric_id: str,
    fiscal_period: str,
    verified_cells: Sequence[dict[str, Any]],
    comparability_by_column: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Return (suppressed, reasons) for comparing peers in one (metric_id, fiscal_period) column."""
    reasons: list[str] = []

    col_key = f"{metric_id}:{fiscal_period}"
    col_meta = comparability_by_column.get(col_key)
    if isinstance(col_meta, dict):
        if col_meta.get("ranking_suppressed"):
            reasons.extend(str(f) for f in (col_meta.get("flags") or []))
            if not reasons:
                reasons.append("column_ranking_suppressed")

    if len(verified_cells) >= 2:
        units = {str(c.get("unit") or "") for c in verified_cells if c.get("unit")}
        if len(units) > 1:
            reasons.append("currency_or_unit_mismatch")

        variants = {
            str(c.get("formula_variant") or "")
            for c in verified_cells
            if c.get("formula_variant")
        }
        if len(variants) > 1:
            reasons.append("incompatible_formula_variants")

        ends = [_parse_iso_date(c.get("period_end")) for c in verified_cells]
        valid_ends = [d for d in ends if d is not None]
        if len(valid_ends) >= 2 and (max(valid_ends) - min(valid_ends)).days > 45:
            reasons.append("non_aligned_fiscal_calendars")

        durations = [
            int(c["duration_days"])
            for c in verified_cells
            if c.get("duration_days") is not None
        ]
        if len(durations) >= 2 and (max(durations) - min(durations)) > 7:
            reasons.append("non_aligned_fiscal_durations")

        for c in verified_cells:
            for fl in (c.get("comparability_flags") or []):
                s = str(fl)
                if s in {
                    "53_week_year",
                    "14_week_quarter",
                    "non_standard_quarter_length",
                    "non_standard_annual_length",
                    "accounting_basis_mismatch",
                    "reporting_scope_mismatch",
                    "incompatible_formula_variants",
                    "currency_mismatch",
                }:
                    reasons.append(s)

    deduped = list(dict.fromkeys(reasons))
    return (len(deduped) > 0, deduped)


def _build_why_this_number(
    cell: dict[str, Any],
    sources_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Construct the 'Why this number?' / 'Vì sao ra số này?' payload for one cell."""
    metric_id = str(cell.get("metric_id") or "")
    sids = [str(s) for s in (cell.get("source_ids") or []) if s]
    operands: list[dict[str, Any]] = []
    filing_dates: list[str] = []
    for sid in sids:
        src = sources_by_id.get(sid)
        if not src:
            continue
        filed = str(src.get("filed") or "")
        if filed:
            filing_dates.append(filed)
        operands.append(
            {
                "source_id": sid,
                "metric_id": src.get("metric_id") or src.get("metric"),
                "value": src.get("normalized_value") or src.get("raw_value"),
                "unit": src.get("unit"),
                "period": src.get("period"),
                "period_start": src.get("start"),
                "period_end": src.get("end"),
                "accession": src.get("accession") or src.get("filing_id"),
                "original_accession": src.get("original_accession"),
                "form": src.get("form"),
                "filing_date": filed or None,
                "locator_type": src.get("locator_type"),
                "section": src.get("section"),
                "row_label": src.get("row_label"),
                "column_header": src.get("column_header"),
                "cell_text": src.get("cell_text"),
                "quoted_span": src.get("quoted_span"),
                "xbrl_concept": src.get("xbrl_concept"),
                "reporting_scope": src.get("reporting_scope") or "consolidated",
                "dimensions": src.get("dimensions") or [],
                "url": src.get("url"),
            }
        )

    variant_used = cell.get("formula_variant")
    defs = FORMULA_REGISTRY.get(metric_id) or ()
    matched_def = next(
        (d for d in defs if variant_used and d.formula_variant == variant_used),
        None if variant_used else (defs[0] if defs else None),
    )
    def_en = describe_formula(metric_id, formula_variant=variant_used, language="en")
    def_vi = describe_formula(metric_id, formula_variant=variant_used, language="vi")
    if cell.get("definition_basis") == "issuer_defined":
        def_en = "Issuer-defined free cash flow: operating cash flow plus lease adjustment minus capital investment"
        def_vi = "Dòng tiền tự do theo doanh nghiệp: dòng tiền hoạt động cộng điều chỉnh thuê và trừ đầu tư vốn"
    elif cell.get("derivation_method") == "mean_of_ratios":
        def_en, def_vi = "Arithmetic mean of the period ratios", "Trung bình cộng tỷ suất từng kỳ"
    elif cell.get("derivation_method") == "rolling_4q_sum":
        def_en, def_vi = "Sum of four consecutive fiscal quarters", "Tổng bốn quý tài chính liên tiếp"
    elif cell.get("derivation_method") == "dynamic_concept_discovery":
        cname = cell.get("xbrl_concept") or cell.get("formula_variant") or metric_id
        clabel = cell.get("discovered_concept_label") or cname
        def_en = f"Dynamically discovered SEC XBRL concept: {clabel} ({cname})"
        def_vi = f"Chỉ tiêu SEC XBRL nhận diện tự động: {clabel} ({cname})"
    rec = cell.get("reconciliation") if isinstance(cell.get("reconciliation"), dict) else None
    rec_summary_en: str | None = None
    rec_summary_vi: str | None = None
    if rec:
        adj_parts = [f"{a.get('item')} ({a.get('amount')})" for a in (rec.get("reconciliation_adjustments") or [])]
        adj_str = ", ".join(adj_parts) if adj_parts else "none"
        rec_summary_en = (
            f"Reconciled from GAAP {rec.get('comparable_gaap_metric_id')}={rec.get('comparable_gaap_value')} "
            f"with adjustments [{adj_str}] -> {rec.get('nongaap_value')} (residual={rec.get('residual')})."
        )
        rec_summary_vi = (
            f"Đối soát từ GAAP {rec.get('comparable_gaap_metric_id')}={rec.get('comparable_gaap_value')} "
            f"với các khoản điều chỉnh [{adj_str}] -> {rec.get('nongaap_value')} (chênh lệch={rec.get('residual')})."
        )
    rev_info = cell.get("revision_info") or {}
    rev_kind = str(rev_info.get("revision_kind") or "ORIGINAL")
    is_revised = rev_kind.upper() not in {"ORIGINAL", ""}

    return {
        "title_en": "Why this number?",
        "title_vi": "Vì sao ra số này?",
        "cell_id": cell.get("cell_id"),
        "company": cell.get("company") or cell.get("issuer_query"),
        "ticker": cell.get("ticker"),
        "cik": cell.get("cik"),
        "metric_id": metric_id,
        "fiscal_period": cell.get("fiscal_period"),
        "period_start": cell.get("period_start"),
        "period_end": cell.get("period_end"),
        "duration_days": cell.get("duration_days"),
        "status": cell.get("status"),
        "reason": cell.get("reason"),
        "value": cell.get("value"),
        "display_value": cell.get("display_value"),
        "unit": cell.get("unit"),
        "derived": bool(cell.get("derived", False)),
        "derivation_method": cell.get("derivation_method"),
        "formula_version": cell.get("formula_version") or (matched_def.formula_version if matched_def else None),
        "formula_variant": variant_used or (matched_def.formula_variant if matched_def else None),
        "formula_expression": cell.get("formula_expression") or (matched_def.description_en if matched_def else None),
        "definition_basis": cell.get("definition_basis") or ("fisco_standardized" if defs else None),
        "definition_en": def_en,
        "definition_vi": def_vi,
        "reconciliation": rec,
        "reconciliation_summary_en": rec_summary_en,
        "reconciliation_summary_vi": rec_summary_vi,
        "calc_tree": cell.get("calc_tree"),
        "operands": operands,
        "filing_date": max(filing_dates) if filing_dates else None,
        "revision_kind": rev_kind,
        "revision_policy": rev_info.get("revision_policy"),
        "original_accession": rev_info.get("original_accession"),
        "is_revised": is_revised,
        "original_vs_revised_en": "Revised / amended filing" if is_revised else "As originally reported",
        "original_vs_revised_vi": "Báo cáo đã điều chỉnh / sửa đổi" if is_revised else "Số liệu công bố ban đầu",
        "accounting_basis": cell.get("accounting_basis") or "US-GAAP",
        "reporting_scope": cell.get("reporting_scope") or "consolidated",
        "dimensions": cell.get("dimensions") or [],
        "source_ids": sids,
        "comparability_flags": list(cell.get("comparability_flags") or []),
    }


def _collect_issuers(grid: dict[str, Any], cells: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for iss in grid.get("issuers") or []:
        key = str(iss.get("ticker") or iss.get("cik") or iss.get("issuer_id") or "")
        if key and key not in seen:
            seen.add(key)
            out.append(
                {
                    "key": key,
                    "ticker": str(iss.get("ticker") or key),
                    "cik": str(iss.get("cik") or ""),
                    "company": str(iss.get("company") or iss.get("name") or key),
                }
            )
    for c in cells:
        key = str(c.get("ticker") or c.get("cik") or c.get("issuer_query") or "")
        if key and key not in seen:
            seen.add(key)
            out.append(
                {
                    "key": key,
                    "ticker": str(c.get("ticker") or key),
                    "cik": str(c.get("cik") or ""),
                    "company": str(c.get("company") or key),
                }
            )
    return out


def _build_trend_spec(
    *,
    metric_id: str,
    ordered_periods: list[str],
    period_end_map: dict[str, str],
    issuers: list[dict[str, str]],
    cell_by_key: dict[tuple[str, str, str], dict[str, Any]],
    comparability_by_column: dict[str, Any],
    layout: str,
) -> dict[str, Any]:
    issuer_series: list[dict[str, Any]] = []
    verified_by_period: dict[str, list[dict[str, Any]]] = {fp: [] for fp in ordered_periods}
    all_numeric_values: list[float] = []
    unit_seen: str | None = None

    for iss in issuers:
        key = iss["key"]
        points: list[dict[str, Any]] = []
        for fp in ordered_periods:
            cell = cell_by_key.get((key, metric_id, fp))
            if cell and cell.get("status") == "verified" and cell.get("value") is not None:
                val_dec = Decimal(str(cell["value"]))
                val_f = float(val_dec)
                all_numeric_values.append(val_f)
                verified_by_period[fp].append(cell)
                if unit_seen is None and cell.get("unit"):
                    unit_seen = str(cell["unit"])
                points.append(
                    {
                        "cell_id": cell.get("cell_id"),
                        "fiscal_period": fp,
                        "period_start": cell.get("period_start"),
                        "period_end": cell.get("period_end"),
                        "value": val_f,
                        "value_str": str(val_dec),
                        "display_value": cell.get("display_value"),
                        "unit": cell.get("unit"),
                        "gap": False,
                        "status": "verified",
                        "formula_version": cell.get("formula_version"),
                        "formula_variant": cell.get("formula_variant"),
                        "source_ids": list(cell.get("source_ids") or []),
                    }
                )
            else:
                points.append(
                    {
                        "cell_id": cell.get("cell_id") if cell else None,
                        "fiscal_period": fp,
                        "period_start": cell.get("period_start") if cell else None,
                        "period_end": (cell.get("period_end") if cell else None) or period_end_map.get(fp),
                        "value": None,
                        "value_str": None,
                        "display_value": None,
                        "unit": None,
                        "gap": True,
                        "status": cell.get("status") if cell else "missing",
                        "reason": cell.get("reason") if cell else "missing_quarter",
                        "formula_version": cell.get("formula_version") if cell else None,
                        "formula_variant": cell.get("formula_variant") if cell else None,
                        "source_ids": [],
                    }
                )
        issuer_series.append(
            {
                "key": key,
                "ticker": iss["ticker"],
                "cik": iss["cik"],
                "company": iss["company"],
                "points": points,
            }
        )

    peer_medians: list[dict[str, Any]] = []
    any_suppressed = False
    suppressed_reasons_all: list[str] = []

    for fp in ordered_periods:
        ver_cells = verified_by_period[fp]
        suppressed, reasons = _column_comparability_issues(
            metric_id, fp, ver_cells, comparability_by_column
        )
        if len(ver_cells) < 2:
            peer_medians.append(
                {
                    "fiscal_period": fp,
                    "period_end": period_end_map.get(fp),
                    "median": None,
                    "median_str": None,
                    "display_median": None,
                    "peer_count": len(ver_cells),
                    "comparable_peer_count": len(ver_cells),
                    "gap": True,
                    "suppressed": len(ver_cells) == 1,
                    "suppressed_reason": ["fewer_than_two_comparable_peers"] if len(ver_cells) == 1 else [],
                }
            )
            continue

        if suppressed:
            any_suppressed = True
            suppressed_reasons_all.extend(reasons)
            peer_medians.append(
                {
                    "fiscal_period": fp,
                    "period_end": period_end_map.get(fp),
                    "median": None,
                    "median_str": None,
                    "display_median": None,
                    "peer_count": len(ver_cells),
                    "comparable_peer_count": 0,
                    "gap": True,
                    "suppressed": True,
                    "suppressed_reason": reasons,
                }
            )
            continue

        vals = [Decimal(str(c["value"])) for c in ver_cells]
        med = Decimal(str(median(vals)))
        unit_for_fmt = str(ver_cells[0].get("unit") or unit_seen or "percent")
        peer_medians.append(
            {
                "fiscal_period": fp,
                "period_end": period_end_map.get(fp),
                "median": float(med),
                "median_str": str(med),
                "display_median": format_kpi_value(metric_id, med, unit_for_fmt),
                "peer_count": len(ver_cells),
                "comparable_peer_count": len(ver_cells),
                "gap": False,
                "suppressed": False,
                "suppressed_reason": [],
            }
        )

    shared_y_domain = (
        [min(all_numeric_values), max(all_numeric_values)]
        if all_numeric_values
        else None
    )
    return {
        "metric_id": metric_id,
        "unit": unit_seen,
        "layout": layout,
        "shared_y_domain": shared_y_domain,
        "periods": [
            {"fiscal_period": fp, "period_end": period_end_map.get(fp)}
            for fp in ordered_periods
        ],
        "issuers": issuer_series,
        "comparable_peer_median": peer_medians,
        "median_suppressed_in_some_periods": any_suppressed,
        "suppression_reasons": list(dict.fromkeys(suppressed_reasons_all)),
    }


def _build_bar_spec(
    *,
    metric_id: str,
    ordered_periods: list[str],
    issuers: list[dict[str, str]],
    cell_by_key: dict[tuple[str, str, str], dict[str, Any]],
    comparability_by_column: dict[str, Any],
    requested_period: str | None = None,
) -> dict[str, Any]:
    """Select the requested period or latest common comparable period for horizontal bar comparison."""
    selected_period: str | None = None
    ranking_suppressed = False
    suppression_reasons: list[str] = []

    if requested_period:
        selected_period = requested_period
        ver_cells = [
            cell_by_key[(iss["key"], metric_id, requested_period)]
            for iss in issuers
            if (iss["key"], metric_id, requested_period) in cell_by_key
            and cell_by_key[(iss["key"], metric_id, requested_period)].get("status") == "verified"
            and cell_by_key[(iss["key"], metric_id, requested_period)].get("value") is not None
        ]
        suppressed, reasons = _column_comparability_issues(
            metric_id, requested_period, ver_cells, comparability_by_column
        )
        ranking_suppressed = suppressed or len(ver_cells) < 2
        suppression_reasons = reasons or (
            ["fewer_than_two_comparable_peers"] if len(ver_cells) < 2 else []
        )
    else:
        # Walk newest -> oldest to find the latest common comparable period (>= 2 peers, not suppressed).
        for fp in reversed(ordered_periods):
            ver_cells = [
                cell_by_key[(iss["key"], metric_id, fp)]
                for iss in issuers
                if (iss["key"], metric_id, fp) in cell_by_key
                and cell_by_key[(iss["key"], metric_id, fp)].get("status") == "verified"
                and cell_by_key[(iss["key"], metric_id, fp)].get("value") is not None
            ]
            if len(ver_cells) >= 2:
                suppressed, _ = _column_comparability_issues(
                    metric_id, fp, ver_cells, comparability_by_column
                )
                if not suppressed:
                    selected_period = fp
                    break

        if selected_period is None:
            # No common comparable period exists: suppress ranking, but still expose each issuer's
            # latest individually dated figure so analysts can see the exact dates without false ranking.
            ranking_suppressed = True
            for fp in reversed(ordered_periods):
                ver_cells = [
                    cell_by_key[(iss["key"], metric_id, fp)]
                    for iss in issuers
                    if (iss["key"], metric_id, fp) in cell_by_key
                    and cell_by_key[(iss["key"], metric_id, fp)].get("status") == "verified"
                    and cell_by_key[(iss["key"], metric_id, fp)].get("value") is not None
                ]
                if len(ver_cells) >= 2:
                    _, reasons = _column_comparability_issues(
                        metric_id, fp, ver_cells, comparability_by_column
                    )
                    suppression_reasons.extend(reasons)
                    break
            if not suppression_reasons:
                suppression_reasons.append("no_common_comparable_period")

    items: list[dict[str, Any]] = []
    for iss in issuers:
        cell: dict[str, Any] | None = None
        if selected_period is not None:
            cell = cell_by_key.get((iss["key"], metric_id, selected_period))
        else:
            # Latest verified cell for this issuer individually (unranked, dated).
            for fp in reversed(ordered_periods):
                cand = cell_by_key.get((iss["key"], metric_id, fp))
                if cand and cand.get("status") == "verified" and cand.get("value") is not None:
                    cell = cand
                    break

        if cell and cell.get("status") == "verified" and cell.get("value") is not None:
            items.append(
                {
                    "cell_id": cell.get("cell_id"),
                    "key": iss["key"],
                    "ticker": iss["ticker"],
                    "cik": iss["cik"],
                    "company": iss["company"],
                    "fiscal_period": cell.get("fiscal_period"),
                    "period_start": cell.get("period_start"),
                    "period_end": cell.get("period_end"),
                    "value": float(Decimal(str(cell["value"]))),
                    "value_str": str(cell["value"]),
                    "display_value": cell.get("display_value"),
                    "unit": cell.get("unit"),
                    "formula_version": cell.get("formula_version"),
                    "formula_variant": cell.get("formula_variant"),
                    "source_ids": list(cell.get("source_ids") or []),
                    "comparable": not ranking_suppressed,
                    "rank": None,
                }
            )

    if not ranking_suppressed:
        items.sort(key=lambda r: r["value"], reverse=True)
        for idx, item in enumerate(items, start=1):
            item["rank"] = idx

    return {
        "metric_id": metric_id,
        "selected_period": selected_period,
        "ranking_suppressed": ranking_suppressed,
        "suppression_reasons": list(dict.fromkeys(suppression_reasons)),
        "items": items,
    }


def _build_scatter_spec(
    *,
    ordered_periods: list[str],
    issuers: list[dict[str, str]],
    cell_by_key: dict[tuple[str, str, str], dict[str, Any]],
    comparability_by_column: dict[str, Any],
    x_metric: str = "yoy_revenue_growth",
    y_metric: str = "operating_margin",
    requested_period: str | None = None,
) -> dict[str, Any]:
    """Pair X and Y strictly from the SAME issuer AND SAME fiscal interval (period_start, period_end)."""
    points: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    periods_to_try = [requested_period] if requested_period else list(reversed(ordered_periods))

    for iss in issuers:
        key = iss["key"]
        matched_pair: tuple[dict[str, Any], dict[str, Any]] | None = None
        latest_x: dict[str, Any] | None = None
        latest_y: dict[str, Any] | None = None

        for fp in periods_to_try:
            if not fp:
                continue
            xc = cell_by_key.get((key, x_metric, fp))
            yc = cell_by_key.get((key, y_metric, fp))
            x_ok = bool(xc and xc.get("status") == "verified" and xc.get("value") is not None)
            y_ok = bool(yc and yc.get("status") == "verified" and yc.get("value") is not None)
            if x_ok and latest_x is None:
                latest_x = xc
            if y_ok and latest_y is None:
                latest_y = yc
            if x_ok and y_ok and xc is not None and yc is not None:
                # Strict SAME fiscal interval check!
                if (
                    xc.get("fiscal_period") == yc.get("fiscal_period")
                    and xc.get("period_end") == yc.get("period_end")
                    and (
                        not xc.get("period_start")
                        or not yc.get("period_start")
                        or xc.get("period_start") == yc.get("period_start")
                    )
                ):
                    matched_pair = (xc, yc)
                    break

        if matched_pair is not None:
            xc, yc = matched_pair
            points.append(
                {
                    "key": key,
                    "ticker": iss["ticker"],
                    "cik": iss["cik"],
                    "company": iss["company"],
                    "fiscal_period": xc.get("fiscal_period"),
                    "period_start": xc.get("period_start") or yc.get("period_start"),
                    "period_end": xc.get("period_end"),
                    "x_metric": x_metric,
                    "y_metric": y_metric,
                    "x_cell_id": xc.get("cell_id"),
                    "y_cell_id": yc.get("cell_id"),
                    "x_value": float(Decimal(str(xc["value"]))),
                    "y_value": float(Decimal(str(yc["value"]))),
                    "x_display": xc.get("display_value"),
                    "y_display": yc.get("display_value"),
                    "x_source_ids": list(xc.get("source_ids") or []),
                    "y_source_ids": list(yc.get("source_ids") or []),
                }
            )
        elif latest_x is not None or latest_y is not None:
            excluded.append(
                {
                    "key": key,
                    "ticker": iss["ticker"],
                    "company": iss["company"],
                    "reason": "no_shared_fiscal_interval_for_x_and_y",
                    "latest_x_period": latest_x.get("fiscal_period") if latest_x else None,
                    "latest_y_period": latest_y.get("fiscal_period") if latest_y else None,
                }
            )

    # Check if plotted points come from aligned dates across issuers
    ends = [_parse_iso_date(p.get("period_end")) for p in points]
    valid_ends = [d for d in ends if d is not None]
    cross_peer_aligned = True
    alignment_warning: str | None = None
    if len(valid_ends) >= 2 and (max(valid_ends) - min(valid_ends)).days > 45:
        cross_peer_aligned = False
        alignment_warning = "non_aligned_fiscal_calendars"

    return {
        "x_metric": x_metric,
        "y_metric": y_metric,
        "strict_same_interval_enforced": True,
        "cross_peer_aligned": cross_peer_aligned,
        "alignment_warning": alignment_warning,
        "points": points,
        "excluded_mismatches": excluded,
    }


def _build_cost_composition_spec(
    *,
    ordered_periods: list[str],
    issuers: list[dict[str, str]],
    cell_by_key: dict[tuple[str, str, str], dict[str, Any]],
    requested_period: str | None = None,
) -> dict[str, Any]:
    """Build 100%-revenue cost composition ONLY when components reconcile cleanly to revenue."""
    items: list[dict[str, Any]] = []
    unreconciled: list[dict[str, Any]] = []
    periods_to_try = [requested_period] if requested_period else list(reversed(ordered_periods))

    for iss in issuers:
        key = iss["key"]
        found = False
        for fp in periods_to_try:
            if not fp:
                continue
            rev = cell_by_key.get((key, "revenue", fp))
            gp = cell_by_key.get((key, "gross_profit", fp))
            oi = cell_by_key.get((key, "operating_income", fp))
            if not (
                rev and rev.get("status") == "verified" and rev.get("value") is not None
                and oi and oi.get("status") == "verified" and oi.get("value") is not None
            ):
                continue
            rev_val = Decimal(str(rev["value"]))
            oi_val = Decimal(str(oi["value"]))
            if rev_val <= 0:
                unreconciled.append(
                    {
                        "key": key,
                        "ticker": iss["ticker"],
                        "company": iss["company"],
                        "fiscal_period": fp,
                        "reason": "non_positive_revenue",
                    }
                )
                found = True
                break
            if oi_val < 0:
                unreconciled.append(
                    {
                        "key": key,
                        "ticker": iss["ticker"],
                        "company": iss["company"],
                        "fiscal_period": fp,
                        "reason": "operating_loss_cannot_100pct_stack",
                    }
                )
                found = True
                break

            gp_ok = bool(gp and gp.get("status") == "verified" and gp.get("value") is not None)
            if gp_ok and gp is not None:
                gp_val = Decimal(str(gp["value"]))
                cogs_val = rev_val - gp_val
                opex_val = gp_val - oi_val
                if cogs_val < 0 or opex_val < 0:
                    unreconciled.append(
                        {
                            "key": key,
                            "ticker": iss["ticker"],
                            "company": iss["company"],
                            "fiscal_period": fp,
                            "reason": "negative_cost_component_cannot_100pct_stack",
                        }
                    )
                    found = True
                    break
                cogs_pct = float((cogs_val / rev_val) * Decimal("100"))
                opex_pct = float((opex_val / rev_val) * Decimal("100"))
                oi_pct = float((oi_val / rev_val) * Decimal("100"))
                if abs((cogs_pct + opex_pct + oi_pct) - 100.0) > 0.5:
                    unreconciled.append(
                        {
                            "key": key,
                            "ticker": iss["ticker"],
                            "company": iss["company"],
                            "fiscal_period": fp,
                            "reason": "components_do_not_reconcile_to_revenue",
                        }
                    )
                    found = True
                    break
                items.append(
                    {
                        "key": key,
                        "ticker": iss["ticker"],
                        "cik": iss["cik"],
                        "company": iss["company"],
                        "fiscal_period": fp,
                        "period_start": rev.get("period_start"),
                        "period_end": rev.get("period_end"),
                        "revenue_cell_id": rev.get("cell_id"),
                        "gross_profit_cell_id": gp.get("cell_id"),
                        "operating_income_cell_id": oi.get("cell_id"),
                        "cogs_pct": round(cogs_pct, 2),
                        "opex_pct": round(opex_pct, 2),
                        "operating_income_pct": round(oi_pct, 2),
                        "reconciled_total_pct": round(cogs_pct + opex_pct + oi_pct, 2),
                        "has_cogs_split": True,
                    }
                )
                found = True
                break
            else:
                total_cost_val = rev_val - oi_val
                if total_cost_val < 0:
                    unreconciled.append(
                        {
                            "key": key,
                            "ticker": iss["ticker"],
                            "company": iss["company"],
                            "fiscal_period": fp,
                            "reason": "components_do_not_reconcile_to_revenue",
                        }
                    )
                    found = True
                    break
                total_cost_pct = float((total_cost_val / rev_val) * Decimal("100"))
                oi_pct = float((oi_val / rev_val) * Decimal("100"))
                items.append(
                    {
                        "key": key,
                        "ticker": iss["ticker"],
                        "cik": iss["cik"],
                        "company": iss["company"],
                        "fiscal_period": fp,
                        "period_start": rev.get("period_start"),
                        "period_end": rev.get("period_end"),
                        "revenue_cell_id": rev.get("cell_id"),
                        "gross_profit_cell_id": None,
                        "operating_income_cell_id": oi.get("cell_id"),
                        "cogs_pct": None,
                        "opex_pct": round(total_cost_pct, 2),
                        "operating_income_pct": round(oi_pct, 2),
                        "reconciled_total_pct": round(total_cost_pct + oi_pct, 2),
                        "has_cogs_split": False,
                    }
                )
                found = True
                break
        if not found:
            unreconciled.append(
                {
                    "key": key,
                    "ticker": iss["ticker"],
                    "company": iss["company"],
                    "fiscal_period": requested_period,
                    "reason": "missing_revenue_or_operating_income",
                }
            )

    return {
        "reconciliation_enforced": True,
        "items": items,
        "unreconciled_issuers": unreconciled,
    }


def build_declarative_chart_spec(
    grid: dict[str, Any],
    *,
    metrics: Sequence[str] | None = None,
    requested_period: str | None = None,
    language: str = "en",
) -> dict[str, Any]:
    """Build the canonical backend declarative chart specification from a Peer Grid payload."""
    cells = list(grid.get("cells") or [])
    sources_by_id = {str(s["id"]): s for s in (grid.get("sources") or []) if s.get("id")}
    comparability_by_column = _normalize_comparability_by_column(grid.get("comparability_by_column"))
    issuers = _collect_issuers(grid, cells)

    period_end_map: dict[str, str] = {}
    for c in cells:
        fp = c.get("fiscal_period")
        if fp:
            end = str(c.get("period_end") or "")
            if fp not in period_end_map or (end and end > period_end_map[fp]):
                period_end_map[fp] = end
    ordered_periods = sorted(period_end_map.keys(), key=lambda fp: (period_end_map[fp], fp))

    cell_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    metrics_present: list[str] = []
    for c in cells:
        iss_key = str(c.get("ticker") or c.get("cik") or c.get("issuer_query") or "")
        mid = str(c.get("metric_id") or "")
        fp = str(c.get("fiscal_period") or "")
        if iss_key and mid and fp:
            cell_by_key[(iss_key, mid, fp)] = c
        if mid and mid not in metrics_present:
            metrics_present.append(mid)

    target_metrics = tuple(metrics) if metrics else tuple(
        m for m in DEFAULT_TREND_METRICS if m in metrics_present
    ) or tuple(metrics_present)

    issuer_count = len(issuers)
    trend_layout = "small_multiples" if issuer_count >= 6 else "multi_line"

    trends = {
        mid: _build_trend_spec(
            metric_id=mid,
            ordered_periods=ordered_periods,
            period_end_map=period_end_map,
            issuers=issuers,
            cell_by_key=cell_by_key,
            comparability_by_column=comparability_by_column,
            layout=trend_layout,
        )
        for mid in target_metrics
    }
    bars = {
        mid: _build_bar_spec(
            metric_id=mid,
            ordered_periods=ordered_periods,
            issuers=issuers,
            cell_by_key=cell_by_key,
            comparability_by_column=comparability_by_column,
            requested_period=requested_period,
        )
        for mid in target_metrics
    }
    scatter = _build_scatter_spec(
        ordered_periods=ordered_periods,
        issuers=issuers,
        cell_by_key=cell_by_key,
        comparability_by_column=comparability_by_column,
        requested_period=requested_period,
    )
    cost_composition = _build_cost_composition_spec(
        ordered_periods=ordered_periods,
        issuers=issuers,
        cell_by_key=cell_by_key,
        requested_period=requested_period,
    )

    why_this_number = {
        str(c["cell_id"]): _build_why_this_number(c, sources_by_id)
        for c in cells
        if c.get("cell_id")
    }

    return {
        "schema": CHART_SPEC_SCHEMA,
        "language": "vi" if str(language).lower().startswith("vi") else "en",
        "knowledge_as_of": grid.get("knowledge_as_of"),
        "revision_policy": grid.get("revision_policy"),
        "formula_registry_version": grid.get("formula_registry_version"),
        "snapshot_revision": grid.get("snapshot_revision"),
        "evidence_fingerprint": grid.get("evidence_fingerprint"),
        "issuer_count": issuer_count,
        "issuers": issuers,
        "trend_layout": trend_layout,
        "ranking_suppressed": bool(grid.get("ranking_suppressed", False)),
        "comparability_flags": list(grid.get("comparability_flags") or []),
        "trends": trends,
        "bars": bars,
        "scatter": scatter,
        "cost_composition": cost_composition,
        "why_this_number": why_this_number,
    }
