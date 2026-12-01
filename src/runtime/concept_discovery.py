"""Milestone P2: Composable financial calculations (4Q rolling sums, mean-of-ratios) & dynamic XBRL concept discovery.

Enforces strict accounting invariants:
- Four-quarter rolling sums (`RollingSumNode`) require 4 consecutive standalone flow quarters
  (rejecting instant balance-sheet metrics, mixed currencies, incompatible scopes, and quarter gaps).
- Mean aggregations (`MeanNode`) explicitly distinguish 'mean_of_ratios' from 'ratio_of_totals'.
- Dynamic concept discovery searches the issuer's actual reported `companyfacts` taxonomy & labels,
  classifying instant vs duration and flagging ambiguous concept matches for clarification.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from typing import Any

from src.ingestion.company_facts import INSTANT_METRICS
from src.runtime.calc_tree import MeanNode, RollingSumNode, evaluate_calc_tree
from src.runtime.sec_fact_engine import ResolvedCell, format_kpi_value

_WORD_RE = re.compile(r"[a-z0-9]+", re.I)
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_FQ_RE = re.compile(r"^\s*Q([1-4])\s+FY(\d{4})\s*$", re.I)


def trailing_quarters(quarter: str, year: int) -> list[tuple[str, int]]:
    end = year * 4 + int(quarter[1]) - 1
    return [(f"Q{slot % 4 + 1}", slot // 4) for slot in range(end - 3, end + 1)]


def _next_fq(label: str | None) -> str | None:
    if not label:
        return None
    m = _FQ_RE.match(label)
    if not m:
        return None
    q, fy = int(m.group(1)), int(m.group(2))
    return f"Q{q + 1} FY{fy}" if q < 4 else f"Q1 FY{fy + 1}"


def _parse_iso(val: str | None) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


def build_four_quarter_rolling_sum_cell(
    quarter_cells_oldest_to_newest: Sequence[ResolvedCell],
    *,
    metric_id: str,
    cell_id: str,
    formula_version: str = "rolling_4q_sum_v1",
) -> ResolvedCell:
    """Build a verified 4-quarter TTM sum cell ONLY from 4 consecutive standalone flow quarters."""
    if not quarter_cells_oldest_to_newest:
        return ResolvedCell(
            cell_id=cell_id, issuer_query="", cik=None, ticker=None, company=None,
            metric_id=metric_id, fiscal_period=None, status="missing",
            reason="four_consecutive_quarters_required",
        )
    last = quarter_cells_oldest_to_newest[-1]
    base_meta = dict(
        cell_id=cell_id,
        issuer_query=last.issuer_query,
        cik=last.cik,
        ticker=last.ticker,
        company=last.company,
        metric_id=metric_id,
        fiscal_period=f"TTM {last.fiscal_period}" if last.fiscal_period else None,
    )

    if len({(c.cik, c.metric_id, c.accounting_basis, c.formula_variant) for c in quarter_cells_oldest_to_newest}) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="incompatible_quarter_operands")
    if len(quarter_cells_oldest_to_newest) != 4:
        return ResolvedCell(**base_meta, status="missing", reason="four_consecutive_quarters_required")

    for c in quarter_cells_oldest_to_newest:
        if c.metric_id in INSTANT_METRICS:
            return ResolvedCell(**base_meta, status="incomparable", reason="cannot_sum_instant_balance_sheet_metric")
        if c.status != "verified" or c.value is None or c.calc_tree is None:
            return ResolvedCell(**base_meta, status="missing", reason=c.reason or "missing_quarter_operand")
        if c.duration_days is None or not (70 <= c.duration_days <= 110):
            return ResolvedCell(**base_meta, status="incomparable", reason="non_standalone_quarter_operand")

    units = {c.unit for c in quarter_cells_oldest_to_newest}
    if len(units) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="currency_mismatch")
    scopes = {c.reporting_scope for c in quarter_cells_oldest_to_newest}
    if len(scopes) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="reporting_scope_mismatch")

    # Enforce strict consecutive fiscal quarters (no gaps!)
    for idx in range(1, 4):
        prev_c = quarter_cells_oldest_to_newest[idx - 1]
        cur_c = quarter_cells_oldest_to_newest[idx]
        expected_next = _next_fq(prev_c.fiscal_period)
        if expected_next is None or cur_c.fiscal_period != expected_next:
            return ResolvedCell(**base_meta, status="incomparable", reason="non_consecutive_quarters")
        d_prev = _parse_iso(prev_c.period_end)
        d_cur = _parse_iso(cur_c.period_end)
        start = _parse_iso(cur_c.period_start)
        if not d_prev or not d_cur or (start and (start - d_prev).days != 1) or not (70 <= (d_cur - d_prev).days <= 110) or (not start and (d_cur - d_prev).days != cur_c.duration_days):
            return ResolvedCell(**base_meta, status="incomparable", reason="non_consecutive_quarter_dates")

    unit = last.unit or "USD"
    tree = RollingSumNode(
        terms=tuple(c.calc_tree for c in quarter_cells_oldest_to_newest if c.calc_tree is not None),
        unit=unit,
        window_size=4,
    )
    total_val = evaluate_calc_tree(tree)
    all_ops = tuple(op for c in quarter_cells_oldest_to_newest for op in c.operands)
    first_c = quarter_cells_oldest_to_newest[0]
    return ResolvedCell(
        **base_meta,
        status="verified",
        reason=None,
        value=total_val,
        display_value=format_kpi_value(metric_id, total_val, unit),
        unit=unit,
        period_start=first_c.period_start,
        period_end=last.period_end,
        duration_days=sum(int(c.duration_days or 91) for c in quarter_cells_oldest_to_newest),
        derived=True,
        derivation_method="rolling_4q_sum",
        formula_expression=" + ".join(str(c.value) for c in quarter_cells_oldest_to_newest),
        formula_version=formula_version,
        formula_variant="four_consecutive_standalone_quarters_sum",
        operands=all_ops,
        calc_tree=tree,
        accounting_basis=last.accounting_basis,
        reporting_scope=last.reporting_scope,
    )


def build_mean_ratio_cell(
    period_cells: Sequence[ResolvedCell],
    *,
    metric_id: str,
    cell_id: str,
    aggregation_kind: str = "mean_of_ratios",
    formula_version: str = "mean_ratio_v1",
) -> ResolvedCell:
    """Compute an audited arithmetic mean over verified ratio cells, explicitly recording mean_of_ratios."""
    if not period_cells:
        return ResolvedCell(
            cell_id=cell_id, issuer_query="", cik=None, ticker=None, company=None,
            metric_id=metric_id, fiscal_period=None, status="missing",
            reason="no_periods_for_mean",
        )
    last = period_cells[-1]
    first = period_cells[0]
    label = f"Mean ({first.fiscal_period}..{last.fiscal_period})" if len(period_cells) > 1 else last.fiscal_period
    base_meta = dict(
        cell_id=cell_id,
        issuer_query=last.issuer_query,
        cik=last.cik,
        ticker=last.ticker,
        company=last.company,
        metric_id=metric_id,
        fiscal_period=label,
    )
    for c in period_cells:
        if c.status != "verified" or c.value is None or c.calc_tree is None:
            return ResolvedCell(**base_meta, status="missing", reason=c.reason or "missing_period_for_mean")
    units = {c.unit for c in period_cells}
    if len(units) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="unit_mismatch")
    scopes = {c.reporting_scope for c in period_cells}
    if len(scopes) != 1:
        return ResolvedCell(**base_meta, status="incomparable", reason="reporting_scope_mismatch")

    unit = last.unit or "percent"
    tree = MeanNode(
        terms=tuple(c.calc_tree for c in period_cells if c.calc_tree is not None),
        unit=unit,
        aggregation_kind=aggregation_kind,
    )
    val = evaluate_calc_tree(tree)
    all_ops = tuple(op for c in period_cells for op in c.operands)
    return ResolvedCell(
        **base_meta,
        status="verified",
        reason=None,
        value=val,
        display_value=format_kpi_value(metric_id, val, unit),
        unit=unit,
        period_start=first.period_start,
        period_end=last.period_end,
        duration_days=None,
        derived=True,
        derivation_method=aggregation_kind,
        formula_expression=f"({' + '.join(str(c.value) for c in period_cells)}) / {len(period_cells)}",
        formula_version=formula_version,
        formula_variant=aggregation_kind,
        operands=all_ops,
        calc_tree=tree,
        accounting_basis=last.accounting_basis,
        reporting_scope=last.reporting_scope,
    )


def discover_issuer_concepts(
    facts_payload: dict[str, Any],
    query: str,
    *,
    top_k: int = 5,
    cutoff: date | None = None,
) -> dict[str, Any]:
    """Search the issuer's actual reported Company Facts concepts, labels, and descriptions.

    Returns ranked candidate concepts with instant/duration classification and flags ambiguity
    when the top two candidates have close match scores and differing latest values.
    """
    q_tokens = [w.casefold() for w in _WORD_RE.findall(query) if len(w) >= 2]
    if not q_tokens:
        return {"query": query, "candidates": [], "ambiguity_detected": False}

    facts_root = facts_payload.get("facts") or {}
    scored: list[tuple[float, dict[str, Any]]] = []

    for taxonomy in ("us-gaap", "ifrs-full"):
        tax_map = facts_root.get(taxonomy)
        if not isinstance(tax_map, dict):
            continue
        for tag, body in tax_map.items():
            if not isinstance(body, dict):
                continue
            label = str(body.get("label") or "")
            desc = str(body.get("description") or "")
            split_tag = _CAMEL_RE.sub(" ", tag).casefold()
            label_low = label.casefold()
            desc_low = desc.casefold()

            score = 0.0
            for tok in q_tokens:
                if tok in split_tag.split():
                    score += 3.0
                elif tok in split_tag:
                    score += 1.5
                if tok in label_low.split():
                    score += 2.5
                elif tok in label_low:
                    score += 1.2
                if tok in desc_low:
                    score += 0.4
            if score <= 0.0:
                continue

            units_map = body.get("units") or {}
            if not isinstance(units_map, dict) or not units_map:
                continue
            latest_obs: dict[str, Any] | None = None
            has_start = 0
            total_obs = 0
            for unit_name, obs_list in units_map.items():
                if not isinstance(obs_list, list):
                    continue
                for o in obs_list:
                    if cutoff and (not o.get("filed") or o["filed"] > cutoff.isoformat()):
                        continue
                    total_obs += 1
                    if o.get("start"):
                        has_start += 1
                    end_s = str(o.get("end") or "")
                    if latest_obs is None or end_s > str(latest_obs.get("end") or ""):
                        latest_obs = {**o, "_unit": unit_name}
            if latest_obs is None:
                continue

            period_kind = "duration" if has_start > (total_obs / 2) else "instant"
            scored.append(
                (
                    score,
                    {
                        "concept": f"{taxonomy}:{tag}",
                        "label": label or tag,
                        "description": desc[:300],
                        "period_kind": period_kind,
                        "units": sorted(units_map.keys()),
                        "latest_end": latest_obs.get("end"),
                        "latest_value": str(latest_obs.get("val")),
                        "latest_unit": latest_obs.get("_unit"),
                        "latest_accession": latest_obs.get("accn"),
                        "score": round(score, 3),
                    },
                )
            )

    scored.sort(key=lambda item: (item[0], str(item[1].get("latest_end") or "")), reverse=True)
    candidates = [item[1] for item in scored[:top_k]]

    ambiguity = False
    if len(candidates) >= 2:
        s0, s1 = candidates[0]["score"], candidates[1]["score"]
        if s0 > 0 and (s1 / s0) >= 0.85 and candidates[0]["latest_value"] != candidates[1]["latest_value"]:
            ambiguity = True

    return {
        "query": query,
        "candidates": candidates,
        "ambiguity_detected": ambiguity,
        "recommended_concept": None if ambiguity else (candidates[0]["concept"] if candidates else None),
    }
