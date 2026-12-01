"""Shared versioned formula registry and CalcNode evaluator for Chat, Peer Grid, Charts, and Excel.

Single source of truth guaranteeing formula parity across all FiSco surfaces:
- Eliminates silent fallback of unhandled derived metrics (e.g. free_cash_flow, quick_ratio) into yoy_revenue_growth.
- Evaluates every derived metric strictly through typed `CalcNode` trees with Decimal arithmetic.
- Records explicit `formula_version` and `formula_variant` (especially for Quick Ratio variants) so
  incompatible variants are never silently compared or ranked together.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from src.runtime.calc_tree import (
    AddNode,
    CalcNode,
    DivideNode,
    GrowthNode,
    SubtractNode,
    evaluate_calc_tree,
)
from src.runtime.sec_fact_engine import (
    ResolvedCell,
    compute_duration_days,
    detect_period_comparability_flags,
    format_kpi_value,
)

FORMULA_REGISTRY_VERSION = "fisco-formula-registry-v1"


@dataclass(frozen=True)
class FormulaDefinition:
    metric_id: str
    formula_version: str
    formula_variant: str
    output_unit: str  # "percent" | "ratio" | "base_currency"
    description_en: str
    description_vi: str


FORMULA_REGISTRY: dict[str, tuple[FormulaDefinition, ...]] = {
    "operating_margin": (
        FormulaDefinition(
            metric_id="operating_margin",
            formula_version="operating_margin_v1",
            formula_variant="operating_income_over_revenue",
            output_unit="percent",
            description_en="Operating Income / Revenue",
            description_vi="Lợi nhuận hoạt động / Doanh thu",
        ),
    ),
    "gross_margin": (
        FormulaDefinition(
            metric_id="gross_margin",
            formula_version="gross_margin_v1",
            formula_variant="gross_profit_over_revenue",
            output_unit="percent",
            description_en="Gross Profit / Revenue",
            description_vi="Lợi nhuận gộp / Doanh thu",
        ),
        FormulaDefinition(
            metric_id="gross_margin",
            formula_version="gross_margin_v1",
            formula_variant="revenue_minus_cogs_over_revenue",
            output_unit="percent",
            description_en="(Revenue - Cost of Revenue) / Revenue",
            description_vi="(Doanh thu - Giá vốn hàng bán) / Doanh thu",
        ),
    ),
    "free_cash_flow": (
        FormulaDefinition(
            metric_id="free_cash_flow",
            formula_version="fcf_ocf_minus_capex_v1",
            formula_variant="ocf_minus_capex",
            output_unit="base_currency",
            description_en="Standardized free cash flow = operating cash flow minus capital expenditures",
            description_vi="Dòng tiền tự do chuẩn hóa = dòng tiền hoạt động trừ chi tiêu vốn (CapEx)",
        ),
    ),
    "quick_ratio": (
        FormulaDefinition(
            metric_id="quick_ratio",
            formula_version="quick_ratio_v1",
            formula_variant="current_assets_minus_inventory_over_current_liabilities",
            output_unit="ratio",
            description_en="(Current Assets - Inventory) / Current Liabilities",
            description_vi="(Tài sản ngắn hạn - Hàng tồn kho) / Nợ ngắn hạn",
        ),
        FormulaDefinition(
            metric_id="quick_ratio",
            formula_version="quick_ratio_v1",
            formula_variant="cash_sti_ar_over_current_liabilities",
            output_unit="ratio",
            description_en="(Cash & Equivalents + Short-Term Investments + Accounts Receivable) / Current Liabilities",
            description_vi="(Tiền & TĐT + Đầu tư ngắn hạn + Phải thu ngắn hạn) / Nợ ngắn hạn",
        ),
    ),
    "yoy_revenue_growth": (
        FormulaDefinition(
            metric_id="yoy_revenue_growth",
            formula_version="yoy_revenue_growth_v1",
            formula_variant="current_over_prior_minus_one",
            output_unit="percent",
            description_en="(Current Revenue - Prior-Year Revenue) / |Prior-Year Revenue|",
            description_vi="(Doanh thu kỳ này - Doanh thu cùng kỳ năm trước) / |Doanh thu cùng kỳ năm trước|",
        ),
    ),
    "rd_to_revenue": (
        FormulaDefinition(
            metric_id="rd_to_revenue",
            formula_version="rd_to_revenue_v1",
            formula_variant="rd_expense_over_revenue",
            output_unit="percent",
            description_en="Research & Development Expense / Revenue",
            description_vi="Chi phí nghiên cứu & phát triển (R&D) / Doanh thu",
        ),
    ),
    "current_ratio": (
        FormulaDefinition(
            metric_id="current_ratio",
            formula_version="current_ratio_v1",
            formula_variant="current_assets_over_current_liabilities",
            output_unit="ratio",
            description_en="Current Assets / Current Liabilities",
            description_vi="Tài sản ngắn hạn / Nợ ngắn hạn",
        ),
    ),
}

REGISTERED_DERIVED_METRICS: frozenset[str] = frozenset(FORMULA_REGISTRY.keys())


def describe_formula(metric_id: str, formula_variant: str | None = None, *, language: str = "en") -> str:
    """Return human-readable EN or VI formula explanation for 'Why this number?' panels."""
    defs = FORMULA_REGISTRY.get(metric_id)
    if not defs:
        return metric_id.replace("_", " ").title()
    chosen = next((d for d in defs if formula_variant and d.formula_variant == formula_variant), defs[0])
    return chosen.description_vi if language == "vi" else chosen.description_en


OperandResolverFn = Callable[[str, bool], ResolvedCell]
"""Callback signature: `(operand_metric_id, is_prior_year) -> ResolvedCell` (with `calc_tree` set when verified)."""


def _missing_cell(
    *,
    cell_id: str,
    issuer_query: str,
    cik: str | None,
    ticker: str | None,
    company: str | None,
    metric_id: str,
    fiscal_period: str | None,
    status: str,
    reason: str,
    market: str = "US_SEC",
    provider: str = "sec_edgar",
    issuer_id: str | None = None,
) -> ResolvedCell:
    return ResolvedCell(
        cell_id=cell_id,
        issuer_query=issuer_query,
        cik=cik,
        ticker=ticker,
        company=company,
        metric_id=metric_id,
        fiscal_period=fiscal_period,
        status=status,
        reason=reason,
        market=market,
        provider=provider,
        issuer_id=issuer_id or cik,
    )


def evaluate_derived_metric(
    *,
    metric_id: str,
    cell_id: str,
    issuer_query: str,
    cik: str | None,
    ticker: str | None,
    company: str | None,
    requested_period: str | None,
    resolve_operand: OperandResolverFn,
    market: str = "US_SEC",
    provider: str = "sec_edgar",
    issuer_id: str | None = None,
    snapshot_revision: str | None = None,
) -> ResolvedCell:
    """Evaluate a registered derived metric strictly via CalcNode + Decimal arithmetic.

    Any unrecognized derived metric returns `status="unsupported"` (`reason="formula_not_implemented"`)
    and NEVER silently falls back to another metric's formula.
    """
    common: dict[str, Any] = {
        "cell_id": cell_id,
        "issuer_query": issuer_query,
        "cik": cik,
        "ticker": ticker,
        "company": company,
        "metric_id": metric_id,
        "market": market,
        "provider": provider,
        "issuer_id": issuer_id or cik,
    }

    if metric_id not in REGISTERED_DERIVED_METRICS:
        return _missing_cell(**common, fiscal_period=requested_period, status="unsupported", reason="formula_not_implemented")

    # 1. Operating Margin & Gross Margin
    if metric_id in {"operating_margin", "gross_margin"}:
        rev_c = resolve_operand("revenue", False)
        if rev_c.status != "verified" or rev_c.value is None or rev_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=rev_c.fiscal_period or requested_period, status=rev_c.status, reason=rev_c.reason or "missing_revenue_operand")
        if rev_c.value == Decimal(0):
            return _missing_cell(**common, fiscal_period=rev_c.fiscal_period, status="incomparable", reason="zero_denominator")

        if metric_id == "operating_margin":
            op_c = resolve_operand("operating_income", False)
            if op_c.status != "verified" or op_c.value is None or op_c.calc_tree is None:
                return _missing_cell(**common, fiscal_period=rev_c.fiscal_period, status=op_c.status, reason=op_c.reason or "missing_operating_income_operand")
            if op_c.unit != rev_c.unit or (op_c.period_start, op_c.period_end) != (rev_c.period_start, rev_c.period_end):
                return _missing_cell(**common, fiscal_period=rev_c.fiscal_period, status="incomparable", reason="operand_period_or_currency_mismatch")
            tree: CalcNode = DivideNode(numerator=op_c.calc_tree, denominator=rev_c.calc_tree, unit="percent")
            ratio = evaluate_calc_tree(tree)
            ops = (*op_c.operands, *rev_c.operands)
            expr = f"{op_c.value} / {rev_c.value}"
            f_ver, f_var = "operating_margin_v1", "operating_income_over_revenue"
        else:
            gp_c = resolve_operand("gross_profit", False)
            if (
                gp_c.status == "verified"
                and gp_c.value is not None
                and gp_c.calc_tree is not None
                and gp_c.unit == rev_c.unit
                and (gp_c.period_start, gp_c.period_end) == (rev_c.period_start, rev_c.period_end)
            ):
                tree = DivideNode(numerator=gp_c.calc_tree, denominator=rev_c.calc_tree, unit="percent")
                ratio = evaluate_calc_tree(tree)
                ops = (*gp_c.operands, *rev_c.operands)
                expr = f"{gp_c.value} / {rev_c.value}"
                f_ver, f_var = "gross_margin_v1", "gross_profit_over_revenue"
            else:
                cogs_c = resolve_operand("cost_of_revenue", False)
                if cogs_c.status != "verified" or cogs_c.value is None or cogs_c.calc_tree is None:
                    return _missing_cell(**common, fiscal_period=rev_c.fiscal_period, status=cogs_c.status, reason=cogs_c.reason or "missing_gross_margin_operands")
                if cogs_c.unit != rev_c.unit or (cogs_c.period_start, cogs_c.period_end) != (rev_c.period_start, rev_c.period_end):
                    return _missing_cell(**common, fiscal_period=rev_c.fiscal_period, status="incomparable", reason="operand_period_or_currency_mismatch")
                gp_tree = SubtractNode(left=rev_c.calc_tree, right=cogs_c.calc_tree, unit=rev_c.unit or "USD")
                tree = DivideNode(numerator=gp_tree, denominator=rev_c.calc_tree, unit="percent")
                ratio = evaluate_calc_tree(tree)
                ops = (*rev_c.operands, *cogs_c.operands)
                expr = f"({rev_c.value} - {cogs_c.value}) / {rev_c.value}"
                f_ver, f_var = "gross_margin_v1", "revenue_minus_cogs_over_revenue"

        flags = rev_c.comparability_flags or detect_period_comparability_flags(
            period_start=rev_c.period_start, period_end=rev_c.period_end, fiscal_period=rev_c.fiscal_period
        )
        return ResolvedCell(
            **common,
            fiscal_period=rev_c.fiscal_period,
            status="verified",
            value=ratio,
            display_value=format_kpi_value(metric_id, ratio, "percent"),
            unit="percent",
            period_start=rev_c.period_start,
            period_end=rev_c.period_end,
            duration_days=rev_c.duration_days or compute_duration_days(rev_c.period_start, rev_c.period_end),
            derived=True,
            derivation_method="margin_ratio",
            formula_expression=expr,
            formula_version=f_ver,
            formula_variant=f_var,
            snapshot_revision=snapshot_revision,
            operands=ops,
            comparability_flags=flags,
            revision_info=rev_c.revision_info,
            calc_tree=tree,
            accounting_basis=rev_c.accounting_basis,
            reporting_scope=rev_c.reporting_scope,
        )

    # 2. Free Cash Flow = Operating Cash Flow - Capital Expenditures
    if metric_id == "free_cash_flow":
        ocf_c = resolve_operand("operating_cash_flow", False)
        if ocf_c.status != "verified" or ocf_c.value is None or ocf_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=ocf_c.fiscal_period or requested_period, status=ocf_c.status, reason=ocf_c.reason or "missing_operating_cash_flow")
        capex_c = resolve_operand("capital_expenditures", False)
        if capex_c.status != "verified" or capex_c.value is None or capex_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=ocf_c.fiscal_period, status=capex_c.status, reason=capex_c.reason or "missing_capital_expenditures")
        if ocf_c.unit != capex_c.unit or (ocf_c.period_start, ocf_c.period_end) != (capex_c.period_start, capex_c.period_end):
            return _missing_cell(**common, fiscal_period=ocf_c.fiscal_period, status="incomparable", reason="operand_period_or_currency_mismatch")
        unit = ocf_c.unit or "USD"
        fcf_tree = SubtractNode(left=ocf_c.calc_tree, right=capex_c.calc_tree, unit=unit)
        fcf_val = evaluate_calc_tree(fcf_tree)
        flags = ocf_c.comparability_flags or detect_period_comparability_flags(
            period_start=ocf_c.period_start, period_end=ocf_c.period_end, fiscal_period=ocf_c.fiscal_period
        )
        return ResolvedCell(
            **common,
            fiscal_period=ocf_c.fiscal_period,
            status="verified",
            value=fcf_val,
            display_value=format_kpi_value(metric_id, fcf_val, unit),
            unit=unit,
            period_start=ocf_c.period_start,
            period_end=ocf_c.period_end,
            duration_days=ocf_c.duration_days or compute_duration_days(ocf_c.period_start, ocf_c.period_end),
            derived=True,
            derivation_method="free_cash_flow",
            formula_expression=f"{ocf_c.value} - {capex_c.value} (operating_cash_flow - capital_expenditures)",
            formula_version="fcf_ocf_minus_capex_v1",
            formula_variant="ocf_minus_capex",
            snapshot_revision=snapshot_revision,
            operands=(*ocf_c.operands, *capex_c.operands),
            comparability_flags=flags,
            revision_info=ocf_c.revision_info,
            calc_tree=fcf_tree,
            accounting_basis=ocf_c.accounting_basis,
            reporting_scope=ocf_c.reporting_scope,
        )

    # 3. Quick Ratio (explicitly records variant so incompatible variants are never silently compared)
    if metric_id == "quick_ratio":
        cl_c = resolve_operand("current_liabilities", False)
        if cl_c.status != "verified" or cl_c.value is None or cl_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=cl_c.fiscal_period or requested_period, status=cl_c.status, reason=cl_c.reason or "missing_current_liabilities")
        if cl_c.value == Decimal(0):
            return _missing_cell(**common, fiscal_period=cl_c.fiscal_period, status="incomparable", reason="zero_denominator")

        ca_c = resolve_operand("current_assets", False)
        inv_c = resolve_operand("net_inventory", False)
        if (
            ca_c.status == "verified" and ca_c.value is not None and ca_c.calc_tree is not None
            and inv_c.status == "verified" and inv_c.value is not None and inv_c.calc_tree is not None
            and ca_c.unit == inv_c.unit == cl_c.unit
            and ca_c.period_end == inv_c.period_end == cl_c.period_end
        ):
            num_tree: CalcNode = SubtractNode(left=ca_c.calc_tree, right=inv_c.calc_tree, unit=cl_c.unit or "USD")
            qr_tree = DivideNode(numerator=num_tree, denominator=cl_c.calc_tree, unit="ratio")
            qr_val = evaluate_calc_tree(qr_tree)
            return ResolvedCell(
                **common,
                fiscal_period=cl_c.fiscal_period,
                status="verified",
                value=qr_val,
                display_value=format_kpi_value(metric_id, qr_val, "ratio"),
                unit="ratio",
                period_start=cl_c.period_start,
                period_end=cl_c.period_end,
                duration_days=cl_c.duration_days,
                derived=True,
                derivation_method="quick_ratio",
                formula_expression=f"({ca_c.value} - {inv_c.value}) / {cl_c.value}",
                formula_version="quick_ratio_v1",
                formula_variant="current_assets_minus_inventory_over_current_liabilities",
                snapshot_revision=snapshot_revision,
                operands=(*ca_c.operands, *inv_c.operands, *cl_c.operands),
                comparability_flags=cl_c.comparability_flags,
                revision_info=cl_c.revision_info,
                calc_tree=qr_tree,
                accounting_basis=cl_c.accounting_basis,
                reporting_scope=cl_c.reporting_scope,
            )

        cash_c = resolve_operand("cash_and_equivalents", False)
        ar_c = resolve_operand("current_net_accounts_receivable", False)
        sti_c = resolve_operand("short_term_investments", False)
        if (
            cash_c.status == "verified" and cash_c.value is not None and cash_c.calc_tree is not None
            and ar_c.status == "verified" and ar_c.value is not None and ar_c.calc_tree is not None
            and cash_c.unit == ar_c.unit == cl_c.unit
            and cash_c.period_end == ar_c.period_end == cl_c.period_end
        ):
            liquid_tree: CalcNode = AddNode(left=cash_c.calc_tree, right=ar_c.calc_tree, unit=cl_c.unit or "USD")
            ops_qr = [*cash_c.operands, *ar_c.operands]
            expr_qr = f"({cash_c.value} + {ar_c.value})"
            if (
                sti_c.status == "verified" and sti_c.value is not None and sti_c.calc_tree is not None
                and sti_c.unit == cl_c.unit and sti_c.period_end == cl_c.period_end
            ):
                liquid_tree = AddNode(left=liquid_tree, right=sti_c.calc_tree, unit=cl_c.unit or "USD")
                ops_qr.extend(sti_c.operands)
                expr_qr = f"({cash_c.value} + {ar_c.value} + {sti_c.value})"
            qr_tree = DivideNode(numerator=liquid_tree, denominator=cl_c.calc_tree, unit="ratio")
            qr_val = evaluate_calc_tree(qr_tree)
            return ResolvedCell(
                **common,
                fiscal_period=cl_c.fiscal_period,
                status="verified",
                value=qr_val,
                display_value=format_kpi_value(metric_id, qr_val, "ratio"),
                unit="ratio",
                period_start=cl_c.period_start,
                period_end=cl_c.period_end,
                duration_days=cl_c.duration_days,
                derived=True,
                derivation_method="quick_ratio",
                formula_expression=f"{expr_qr} / {cl_c.value}",
                formula_version="quick_ratio_v1",
                formula_variant="cash_sti_ar_over_current_liabilities",
                snapshot_revision=snapshot_revision,
                operands=(*ops_qr, *cl_c.operands),
                comparability_flags=cl_c.comparability_flags,
                revision_info=cl_c.revision_info,
                calc_tree=qr_tree,
                accounting_basis=cl_c.accounting_basis,
                reporting_scope=cl_c.reporting_scope,
            )

        return _missing_cell(**common, fiscal_period=cl_c.fiscal_period, status="missing", reason="missing_quick_ratio_operands")

    # 4. R&D as a percentage of Revenue (Research & Development / Revenue)
    if metric_id == "rd_to_revenue":
        rd_c = resolve_operand("research_and_development_expense", False)
        rev_c = resolve_operand("revenue", False)
        if rd_c.status != "verified" or rd_c.value is None or rd_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=rd_c.fiscal_period or requested_period, status=rd_c.status, reason=rd_c.reason or "missing_rd_expense")
        if rev_c.status != "verified" or rev_c.value is None or rev_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=rd_c.fiscal_period, status=rev_c.status, reason=rev_c.reason or "missing_revenue")
        if rd_c.unit != rev_c.unit:
            return _missing_cell(**common, fiscal_period=rd_c.fiscal_period, status="incomparable", reason="currency_mismatch")
        if rd_c.period_end != rev_c.period_end or (rd_c.period_start and rev_c.period_start and rd_c.period_start != rev_c.period_start):
            return _missing_cell(**common, fiscal_period=rd_c.fiscal_period, status="incomparable", reason="operand_period_mismatch")
        if rev_c.value == Decimal(0):
            return _missing_cell(**common, fiscal_period=rd_c.fiscal_period, status="incomparable", reason="zero_denominator")
        tree = DivideNode(numerator=rd_c.calc_tree, denominator=rev_c.calc_tree, unit="percent")
        val = evaluate_calc_tree(tree)
        return ResolvedCell(
            **common,
            fiscal_period=rev_c.fiscal_period,
            status="verified",
            value=val,
            display_value=format_kpi_value(metric_id, val, "percent"),
            unit="percent",
            period_start=rev_c.period_start,
            period_end=rev_c.period_end,
            duration_days=rev_c.duration_days,
            derived=True,
            derivation_method="rd_to_revenue",
            formula_expression=f"{rd_c.value} / {rev_c.value}",
            formula_version="rd_to_revenue_v1",
            formula_variant="rd_expense_over_revenue",
            snapshot_revision=snapshot_revision,
            operands=(*rd_c.operands, *rev_c.operands),
            comparability_flags=rev_c.comparability_flags,
            revision_info=rev_c.revision_info,
            calc_tree=tree,
            accounting_basis=rev_c.accounting_basis,
            reporting_scope=rev_c.reporting_scope,
        )

    # 5. Current Ratio (Current Assets / Current Liabilities)
    if metric_id == "current_ratio":
        ca_c = resolve_operand("current_assets", False)
        cl_c = resolve_operand("current_liabilities", False)
        if ca_c.status != "verified" or ca_c.value is None or ca_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=ca_c.fiscal_period or requested_period, status=ca_c.status, reason=ca_c.reason or "missing_current_assets")
        if cl_c.status != "verified" or cl_c.value is None or cl_c.calc_tree is None:
            return _missing_cell(**common, fiscal_period=ca_c.fiscal_period, status=cl_c.status, reason=cl_c.reason or "missing_current_liabilities")
        if ca_c.unit != cl_c.unit:
            return _missing_cell(**common, fiscal_period=ca_c.fiscal_period, status="incomparable", reason="currency_mismatch")
        if ca_c.period_end != cl_c.period_end:
            return _missing_cell(**common, fiscal_period=ca_c.fiscal_period, status="incomparable", reason="operand_period_mismatch")
        if cl_c.value == Decimal(0):
            return _missing_cell(**common, fiscal_period=ca_c.fiscal_period, status="incomparable", reason="zero_denominator")
        tree = DivideNode(numerator=ca_c.calc_tree, denominator=cl_c.calc_tree, unit="ratio")
        val = evaluate_calc_tree(tree)
        return ResolvedCell(
            **common,
            fiscal_period=cl_c.fiscal_period,
            status="verified",
            value=val,
            display_value=format_kpi_value(metric_id, val, "ratio"),
            unit="ratio",
            period_start=cl_c.period_start,
            period_end=cl_c.period_end,
            duration_days=cl_c.duration_days,
            derived=True,
            derivation_method="current_ratio",
            formula_expression=f"{ca_c.value} / {cl_c.value}",
            formula_version="current_ratio_v1",
            formula_variant="current_assets_over_current_liabilities",
            snapshot_revision=snapshot_revision,
            operands=(*ca_c.operands, *cl_c.operands),
            comparability_flags=cl_c.comparability_flags,
            revision_info=cl_c.revision_info,
            calc_tree=tree,
            accounting_basis=cl_c.accounting_basis,
            reporting_scope=cl_c.reporting_scope,
        )

    # 6. YoY Revenue Growth (explicit branch — never a catch-all!)
    cur_r = resolve_operand("revenue", False)
    if cur_r.status != "verified" or cur_r.value is None or cur_r.calc_tree is None:
        return _missing_cell(**common, fiscal_period=cur_r.fiscal_period or requested_period, status=cur_r.status, reason=cur_r.reason or "yoy_operands_unavailable")
    prev_r = resolve_operand("revenue", True)
    if prev_r.status != "verified" or prev_r.value is None or prev_r.calc_tree is None:
        return _missing_cell(**common, fiscal_period=cur_r.fiscal_period, status=prev_r.status, reason=prev_r.reason or "prior_year_revenue_missing")
    if cur_r.unit != prev_r.unit:
        return _missing_cell(**common, fiscal_period=cur_r.fiscal_period, status="incomparable", reason="currency_mismatch")
    if prev_r.value == Decimal(0):
        return _missing_cell(**common, fiscal_period=cur_r.fiscal_period, status="incomparable", reason="zero_denominator")

    g_tree = GrowthNode(current=cur_r.calc_tree, prior=prev_r.calc_tree, unit="percent")
    growth = evaluate_calc_tree(g_tree)
    flags_list = list(
        cur_r.comparability_flags
        or detect_period_comparability_flags(period_start=cur_r.period_start, period_end=cur_r.period_end, fiscal_period=cur_r.fiscal_period)
    )
    cur_days = cur_r.duration_days or compute_duration_days(cur_r.period_start, cur_r.period_end)
    prev_days = prev_r.duration_days or compute_duration_days(prev_r.period_start, prev_r.period_end)
    if cur_days is not None and prev_days is not None and abs(cur_days - prev_days) >= 5 and "unequal_quarter_length" not in flags_list:
        flags_list.append("unequal_quarter_length")
    return ResolvedCell(
        **common,
        fiscal_period=cur_r.fiscal_period,
        status="verified",
        value=growth,
        display_value=format_kpi_value(metric_id, growth, "percent"),
        unit="percent",
        period_start=cur_r.period_start,
        period_end=cur_r.period_end,
        duration_days=cur_days,
        derived=True,
        derivation_method="yoy_growth",
        formula_expression=f"({cur_r.value} - {prev_r.value}) / abs({prev_r.value})",
        formula_version="yoy_revenue_growth_v1",
        formula_variant="current_over_prior_minus_one",
        snapshot_revision=snapshot_revision,
        operands=(*cur_r.operands, *prev_r.operands),
        comparability_flags=tuple(flags_list),
        revision_info=cur_r.revision_info,
        calc_tree=g_tree,
        accounting_basis=cur_r.accounting_basis,
        reporting_scope=cur_r.reporting_scope,
    )
