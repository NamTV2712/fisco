"""Editable operating-margin scenarios, quarterly peer trend series, and deduplicated filing-event timelines."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from typing import Any

from src.retrieval.canonical_json import canonical_json_bytes
from src.runtime.sec_fact_engine import format_kpi_value


def evaluate_operating_margin_scenario(
    *,
    issuer: str,
    base_period: str,
    base_revenue: Decimal | str | int | float,
    base_operating_income: Decimal | str | int | float | None = None,
    base_operating_costs: Decimal | str | int | float | None = None,
    revenue_growth_assumption: Decimal | str | int | float,
    operating_cost_growth_assumption: Decimal | str | int | float,
    currency: str = "USD",
    market: str = "US_SEC",
    base_filing_id: str | None = None,
    base_sources: Sequence[dict[str, Any]] | None = None,
    scenario_name: str = "Analyst scenario",
) -> dict[str, Any]:
    """Deterministically evaluate an editable operating-margin scenario in exact Decimal arithmetic.

    Preserves cited starting values, explicit analyst assumptions, formulas, and a stable
    fingerprint for chart display and Excel workbook export.
    """
    rev = Decimal(str(base_revenue))
    if rev <= Decimal(0):
        raise ValueError("base_revenue must be strictly positive.")

    if base_operating_income is not None and base_operating_costs is not None:
        oi = Decimal(str(base_operating_income))
        costs = Decimal(str(base_operating_costs))
    elif base_operating_income is not None:
        oi = Decimal(str(base_operating_income))
        costs = rev - oi
    elif base_operating_costs is not None:
        costs = Decimal(str(base_operating_costs))
        oi = rev - costs
    else:
        raise ValueError("Provide either base_operating_income or base_operating_costs.")

    rev_g = Decimal(str(revenue_growth_assumption))
    cost_g = Decimal(str(operating_cost_growth_assumption))

    base_margin = oi / rev
    proj_rev = rev * (Decimal(1) + rev_g)
    if proj_rev <= Decimal(0):
        raise ValueError("Projected revenue must remain positive.")
    proj_costs = costs * (Decimal(1) + cost_g)
    proj_oi = proj_rev - proj_costs
    proj_margin = proj_oi / proj_rev
    delta_bp = ((proj_margin - base_margin) * Decimal("10000")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    payload: dict[str, Any] = {
        "schema": "filingscope-scenario-v1",
        "label_type": "analyst_scenario",
        "scenario_name": scenario_name,
        "issuer": issuer,
        "market": market,
        "currency": currency,
        "base_period": base_period,
        "base_filing_id": base_filing_id,
        "base_revenue": str(rev),
        "base_revenue_display": format_kpi_value("revenue", rev, currency),
        "base_operating_costs": str(costs),
        "base_operating_costs_display": format_kpi_value("operating_expenses", costs, currency),
        "base_operating_income": str(oi),
        "base_operating_income_display": format_kpi_value("operating_income", oi, currency),
        "base_operating_margin": str(base_margin.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)),
        "base_operating_margin_display": format_kpi_value("operating_margin", base_margin, "percent"),
        "revenue_growth_assumption": str(rev_g),
        "operating_cost_growth_assumption": str(cost_g),
        "projected_revenue": str(proj_rev.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "projected_revenue_display": format_kpi_value("revenue", proj_rev, currency),
        "projected_operating_costs": str(proj_costs.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "projected_operating_costs_display": format_kpi_value("operating_expenses", proj_costs, currency),
        "projected_operating_income": str(proj_oi.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "projected_operating_income_display": format_kpi_value("operating_income", proj_oi, currency),
        "projected_operating_margin": str(proj_margin.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)),
        "projected_operating_margin_display": format_kpi_value("operating_margin", proj_margin, "percent"),
        "margin_delta_bp": str(delta_bp),
        "formulas": {
            "projected_revenue": "base_revenue * (1 + revenue_growth_assumption)",
            "projected_operating_costs": "base_operating_costs * (1 + operating_cost_growth_assumption)",
            "projected_operating_income": "projected_revenue - projected_operating_costs",
            "projected_operating_margin": "projected_operating_income / projected_revenue",
            "margin_delta_bp": "(projected_operating_margin - base_operating_margin) * 10000",
        },
        "cited_starting_sources": list(base_sources or ()),
    }
    payload["scenario_fingerprint"] = (
        "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()
    )
    return payload


def build_peer_trend_series(
    grid: dict[str, Any],
    *,
    metrics: Sequence[str] = ("yoy_revenue_growth", "operating_margin"),
) -> dict[str, Any]:
    """Build quarterly trend series with comparable-peer medians, peer counts, explicit missing gaps, and evidence links."""
    cells = list(grid.get("cells") or [])
    sources_by_id = {str(s["id"]): s for s in (grid.get("sources") or []) if s.get("id")}
    issuers = list(grid.get("issuers") or [])

    # Order unique fiscal periods chronologically by observed period_end (fallback to label)
    period_end_map: dict[str, str] = {}
    for c in cells:
        fp = c.get("fiscal_period")
        if fp:
            end = str(c.get("period_end") or "")
            if fp not in period_end_map or (end and end > period_end_map[fp]):
                period_end_map[fp] = end
    ordered_periods = sorted(period_end_map.keys(), key=lambda fp: (period_end_map[fp], fp))

    issuer_keys: list[tuple[str, str]] = []
    seen_iss: set[str] = set()
    for iss in issuers:
        ticker = str(iss.get("ticker") or iss.get("issuer_id") or "")
        name = str(iss.get("company") or iss.get("name") or ticker)
        if ticker and ticker not in seen_iss:
            seen_iss.add(ticker)
            issuer_keys.append((ticker, name))
    for c in cells:
        ticker = str(c.get("ticker") or c.get("issuer_query") or "")
        name = str(c.get("company") or ticker)
        if ticker and ticker not in seen_iss:
            seen_iss.add(ticker)
            issuer_keys.append((ticker, name))

    cell_by_key = {
        (str(c.get("ticker") or c.get("issuer_query") or ""), str(c.get("metric_id") or ""), str(c.get("fiscal_period") or "")): c
        for c in cells
    }

    from src.runtime.chart_spec import _column_comparability_issues, _normalize_comparability_by_column

    comparability_by_column = _normalize_comparability_by_column(grid.get("comparability_by_column"))
    series_by_metric: dict[str, Any] = {}
    for metric_id in metrics:
        issuer_series: list[dict[str, Any]] = []
        verified_by_period: dict[str, list[dict[str, Any]]] = {fp: [] for fp in ordered_periods}
        for ticker, name in issuer_keys:
            points: list[dict[str, Any]] = []
            for fp in ordered_periods:
                cell = cell_by_key.get((ticker, metric_id, fp))
                if cell and cell.get("status") == "verified" and cell.get("value") is not None:
                    val_dec = Decimal(str(cell["value"]))
                    verified_by_period[fp].append(cell)
                    sids = list(cell.get("source_ids") or [])
                    primary_src = sources_by_id.get(sids[0]) if sids else None
                    points.append(
                        {
                            "cell_id": cell.get("cell_id"),
                            "fiscal_period": fp,
                            "period_start": cell.get("period_start"),
                            "period_end": cell.get("period_end"),
                            "value": float(val_dec),
                            "value_str": str(val_dec),
                            "display_value": cell.get("display_value"),
                            "unit": cell.get("unit"),
                            "gap": False,
                            "status": "verified",
                            "source_ids": sids,
                            "primary_source": {
                                "id": primary_src.get("id"),
                                "url": primary_src.get("url"),
                                "locator_type": primary_src.get("locator_type"),
                                "section": primary_src.get("section"),
                                "row_label": primary_src.get("row_label"),
                                "quoted_span": primary_src.get("quoted_span"),
                                "page": primary_src.get("page"),
                                "filing_id": primary_src.get("filing_id") or primary_src.get("accession"),
                            }
                            if primary_src
                            else None,
                        }
                    )
                else:
                    points.append(
                        {
                            "cell_id": cell.get("cell_id") if cell else None,
                            "fiscal_period": fp,
                            "period_start": cell.get("period_start") if cell else None,
                            "period_end": period_end_map.get(fp) or None,
                            "value": None,
                            "value_str": None,
                            "display_value": None,
                            "unit": None,
                            "gap": True,
                            "status": cell.get("status") if cell else "missing",
                            "reason": cell.get("reason") if cell else "missing_quarter",
                            "source_ids": [],
                            "primary_source": None,
                        }
                    )
            issuer_series.append({"ticker": ticker, "company": name, "points": points})

        peer_medians: list[dict[str, Any]] = []
        for fp in ordered_periods:
            ver_cells = verified_by_period[fp]
            suppressed, reasons = _column_comparability_issues(
                metric_id, fp, ver_cells, comparability_by_column
            )
            if len(ver_cells) < 2 or suppressed:
                eff_reasons = list(reasons)
                if len(ver_cells) == 1 and "fewer_than_two_comparable_peers" not in eff_reasons:
                    eff_reasons.append("fewer_than_two_comparable_peers")
                peer_medians.append(
                    {
                        "fiscal_period": fp,
                        "median": None,
                        "median_str": None,
                        "display_median": None,
                        "peer_count": len(ver_cells),
                        "comparable_peer_count": 0 if suppressed else len(ver_cells),
                        "gap": True,
                        "suppressed": bool(ver_cells),
                        "suppressed_reason": eff_reasons,
                    }
                )
            else:
                vals = [Decimal(str(c["value"])) for c in ver_cells]
                med = Decimal(str(median(vals)))
                unit_fmt = str(ver_cells[0].get("unit") or "percent")
                peer_medians.append(
                    {
                        "fiscal_period": fp,
                        "median": float(med),
                        "median_str": str(med),
                        "display_median": format_kpi_value(metric_id, med, unit_fmt),
                        "peer_count": len(ver_cells),
                        "comparable_peer_count": len(ver_cells),
                        "gap": False,
                        "suppressed": False,
                        "suppressed_reason": [],
                    }
                )
        series_by_metric[metric_id] = {
            "metric_id": metric_id,
            "issuers": issuer_series,
            "comparable_peer_median": peer_medians,
        }

    return {
        "schema": "filingscope-peer-trends-v1",
        "market": grid.get("market") or "US_SEC",
        "knowledge_as_of": grid.get("knowledge_as_of"),
        "periods": ordered_periods,
        "metrics": series_by_metric,
        "evidence_fingerprint": grid.get("evidence_fingerprint"),
    }


def _classify_timeline_event(row: dict[str, Any]) -> str:
    form = str(row.get("form") or row.get("form_type") or "").upper()
    role = str(row.get("event_role") or "").casefold()
    text = f"{role} {row.get('summary') or ''} {row.get('reason') or ''}".casefold()
    if "guidance" in text or "outlook" in text:
        return "guidance_revision"
    if "acquisit" in text or "merger" in text or "2.01" in text:
        return "acquisition"
    if "restructur" in text or "2.05" in text or "impairment" in text:
        return "restructuring"
    if role == "earnings_release_8k" or "2.02" in text or "earnings" in text:
        return "earnings_release"
    if form.removesuffix("/A") in {"10-Q", "10-K"}:
        return "earnings_release"
    return "corporate_event"


def build_filing_event_timeline(
    events: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build a deduplicated filing-event timeline merging preliminary 8-K and subsequent 10-Q/10-K per period.

    Ensures one earnings event appears once while preserving both publication timestamps,
    official source links, and any changed figures or assumptions between filings.
    """
    grouped_earnings: dict[tuple[str, str], list[dict[str, Any]]] = {}
    standalone: list[dict[str, Any]] = []

    for raw in events:
        row = dict(raw)
        category = _classify_timeline_event(row)
        ticker = str(row.get("ticker") or row.get("issuer_id") or row.get("cik") or "")
        period = str(row.get("report_date") or row.get("fiscal_period") or row.get("period") or "")
        if category == "earnings_release" and ticker and period:
            grouped_earnings.setdefault((ticker, period), []).append(row)
        else:
            standalone.append(
                {
                    "event_id": str(row.get("filing_id") or row.get("accession") or f"{ticker}:{row.get('filing_date')}"),
                    "ticker": ticker,
                    "category": category,
                    "period": period or None,
                    "published_at": row.get("published_at") or row.get("acceptance_time") or row.get("filing_date"),
                    "filing_date": row.get("filing_date"),
                    "dual_source_period": False,
                    "sources": [
                        {
                            "filing_id": row.get("filing_id") or row.get("accession"),
                            "form": row.get("form") or row.get("form_type"),
                            "filing_date": row.get("filing_date"),
                            "published_at": row.get("published_at") or row.get("acceptance_time") or row.get("filing_date"),
                            "official_url": row.get("official_url") or row.get("url"),
                            "event_role": row.get("event_role"),
                        }
                    ],
                    "changed_items": list(row.get("changed_items") or ()),
                }
            )

    merged: list[dict[str, Any]] = []
    for (ticker, period), items in grouped_earnings.items():
        items.sort(key=lambda r: str(r.get("published_at") or r.get("acceptance_time") or r.get("filing_date") or ""))
        forms_seen = {str(r.get("form") or r.get("form_type") or "").removesuffix("/A") for r in items}
        changed_items: list[dict[str, Any]] = []
        for r in items:
            changed_items.extend(r.get("changed_items") or ())
        merged.append(
            {
                "event_id": f"earnings:{ticker}:{period}",
                "ticker": ticker,
                "category": "earnings_release",
                "period": period,
                "published_at": items[0].get("published_at") or items[0].get("acceptance_time") or items[0].get("filing_date"),
                "authoritative_filing_date": items[-1].get("filing_date"),
                "dual_source_period": ("8-K" in forms_seen and bool(forms_seen & {"10-Q", "10-K"})),
                "sources": [
                    {
                        "filing_id": r.get("filing_id") or r.get("accession"),
                        "form": r.get("form") or r.get("form_type"),
                        "filing_date": r.get("filing_date"),
                        "published_at": r.get("published_at") or r.get("acceptance_time") or r.get("filing_date"),
                        "official_url": r.get("official_url") or r.get("url"),
                        "event_role": r.get("event_role"),
                    }
                    for r in items
                ],
                "changed_items": changed_items,
            }
        )

    timeline = merged + standalone
    timeline.sort(key=lambda item: str(item.get("published_at") or item.get("filing_date") or ""), reverse=True)
    return timeline
