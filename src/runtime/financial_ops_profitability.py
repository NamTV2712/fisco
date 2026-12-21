"""Growth, margin profile, capital intensity, tax comparison, EBITDA, margin, and cash-flow ranking handlers."""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import TYPE_CHECKING, Literal, Literal

from src.decision.financial_question_plan import PresentationContract

from src.retrieval.financial_cell_index import FinancialCell

if TYPE_CHECKING:
    from src.runtime.financial_operation_engine import _OpExecContext, OperationExecutionResult

def _exec_growth_and_profile(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        format_decimal_output,
    )
    op = ctx.op
    plan = ctx.plan
    index = ctx.index
    docs = ctx.docs
    target_period = ctx.target_period
    cells = ctx.cells
    nodes = ctx.nodes
    missing = ctx.missing
    _add_cell = ctx.add_cell
    _finalize = ctx.finalize

    if op == "revenue_growth":
        if len(plan.periods) < 2:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_comparative_periods",))
        p_prior, p_curr = plan.periods[0], plan.periods[-1]
        r_prior = _add_cell(_pick_cell(index, "revenue", p_prior, docs, family="income_statement"), f"missing_revenue_{p_prior}", missing)
        r_curr = _add_cell(_pick_cell(index, "revenue", p_curr, docs, family="income_statement"), f"missing_revenue_{p_curr}", missing)
        if missing or r_prior is None or r_curr is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if r_prior.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        g_val = ((r_curr.base_amount - r_prior.base_amount) / r_prior.base_amount) * Decimal("100")
        g_node = CalculationNode(
            node_id=_node_id(op, f"{p_prior}..{p_curr}", 1),
            operation=op,
            formula=f"(({r_curr.base_amount} - {r_prior.base_amount}) / {r_prior.base_amount}) * 100",
            depends_on_cells=(r_prior.cell_id, r_curr.cell_id),
            value=g_val,
            unit="%",
            period=f"{p_prior} to {p_curr}",
        )
        nodes.append(g_node)
        direction: Literal["increase", "decrease", "flat"] = "increase" if g_val > 0 else ("decrease" if g_val < 0 else "flat")
        return _finalize(g_node, format_kind="percent", direction=direction, currency=r_curr.currency)

    # 10f. Gross Margin Profile / Improvement (2 comparative years, computing gross_profit if needed)
    if op == "gross_margin_profile":
        periods = plan.periods or ((target_period,) if target_period else ())
        if len(periods) < 2:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("insufficient_periods_for_gross_margin_profile",))
        gp_nodes: list[tuple[str, Decimal, CalculationNode]] = []
        for idx_p, p in enumerate(periods):
            rev = _add_cell(_pick_cell(index, "revenue", p, docs, family="income_statement"), f"missing_revenue_{p}", missing)
            gp = _pick_cell(index, "gross_profit", p, docs, family="income_statement")
            if gp is not None:
                _add_cell(gp, "", missing)
                gp_val = gp.base_amount
                gp_dep_cells = (gp.cell_id, rev.cell_id) if rev else (gp.cell_id,)
            else:
                cogs = _add_cell(_pick_cell(index, "cost_of_revenue", p, docs, family="income_statement"), f"missing_gross_profit_or_cost_{p}", missing)
                if rev is None or cogs is None:
                    continue
                gp_val = rev.base_amount - abs(cogs.base_amount)
                gp_dep_cells = (rev.cell_id, cogs.cell_id)
            if rev is None or rev.base_amount == 0:
                continue
            gm = (gp_val / rev.base_amount) * Decimal("100")
            gm_node = CalculationNode(
                node_id=_node_id("gross_margin", p, idx_p + 1),
                operation="gross_margin",
                formula=f"({gp_val} / {rev.base_amount}) * 100",
                depends_on_cells=gp_dep_cells,
                value=gm,
                unit="%",
                period=p,
            )
            nodes.append(gm_node)
            gp_nodes.append((p, gp_val, gm_node))
        if missing or len(gp_nodes) < 2:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing) or ("insufficient_gross_margin_data",))
        delta = gp_nodes[-1][2].value - gp_nodes[0][2].value
        delta_node = CalculationNode(
            node_id=_node_id(op, f"{periods[0]}..{periods[-1]}", 99),
            operation=op,
            formula=f"{gp_nodes[-1][2].value} - {gp_nodes[0][2].value}",
            depends_on_nodes=(gp_nodes[0][2].node_id, gp_nodes[-1][2].node_id),
            value=delta,
            unit="pp",
            period=f"{periods[0]} to {periods[-1]}",
        )
        nodes.append(delta_node)
        direction = "increase" if delta > 0 else ("decrease" if delta < 0 else "flat")
        scale_def = cells[0].scale if cells else "millions"
        cur_def = cells[0].currency if cells else "USD"
        parts_desc = []
        for p_lbl, gp_v, gm_n in gp_nodes:
            gp_str = format_decimal_output(gp_v, format_kind="amount", presentation=PresentationContract(decimal_places=0, scale=scale_def), currency=cur_def, default_scale=scale_def)
            parts_desc.append(f"{p_lbl} gross profit {gp_str} ({gm_n.value.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}% gross margin)")
        interp = "Gross profit and gross margin comparison: " + " vs. ".join(parts_desc) + "."
        return _finalize(delta_node, format_kind="percentage_points", direction=direction, interpretation=interp, currency=cur_def)

    # 10g. Capital Intensity (Total Assets / Revenue + asset composition & ROA productivity context)
    if op == "capital_intensity":
        if not target_period:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_period",))
        ta = _add_cell(_pick_cell(index, "total_assets", target_period, docs, family="balance_sheet"), "missing_total_assets", missing)
        rev = _add_cell(_pick_cell(index, "revenue", target_period, docs, family="income_statement"), "missing_revenue", missing)
        if missing or ta is None or rev is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if rev.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        ci_val = ta.base_amount / rev.base_amount
        ci_node = CalculationNode(
            node_id=_node_id("capital_intensity", target_period, 1),
            operation="capital_intensity",
            formula=f"{ta.base_amount} / {rev.base_amount}",
            depends_on_cells=(ta.cell_id, rev.cell_id),
            value=ci_val,
            unit="ratio",
            period=target_period,
        )
        nodes.append(ci_node)
        ppe = _pick_cell(index, "net_property_plant_equipment", target_period, docs, family="balance_sheet")
        gw = _pick_cell(index, "goodwill", target_period, docs, family="balance_sheet")
        intang = _pick_cell(index, "intangible_assets", target_period, docs, family="balance_sheet")
        ni = _pick_cell(index, "net_income", target_period, docs, family="income_statement", prefer_attributable=True)
        capex = _pick_cell(index, "capital_expenditures", target_period, docs, family="cash_flow_statement")
        ctx_bits = [
            f"Capital intensity ratio (Total Assets / Revenue) = {ci_val.quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)} "
            f"(~{ci_val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}x; asset turnover = {(rev.base_amount / ta.base_amount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}x)"
        ]
        if ppe is not None:
            _add_cell(ppe, "", missing)
            ppe_pct = (ppe.base_amount / ta.base_amount * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            ctx_bits.append(f"Net PP&E represents {ppe_pct}% of total assets")
        if gw is not None:
            _add_cell(gw, "", missing)
            gw_pct = (gw.base_amount / ta.base_amount * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            ctx_bits.append(f"Goodwill represents {gw_pct}% of total assets")
        if intang is not None:
            _add_cell(intang, "", missing)
            in_pct = (intang.base_amount / ta.base_amount * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            ctx_bits.append(f"Intangible assets represent {in_pct}% of total assets")
        if ni is not None:
            _add_cell(ni, "", missing)
            roa_pct = (ni.base_amount / ta.base_amount * Decimal("100")).quantize(Decimal("0.2") if False else Decimal("0.01"), rounding=ROUND_HALF_UP)
            ctx_bits.append(f"Return on ending assets (ROA) = {roa_pct}%")
        if capex is not None:
            _add_cell(capex, "", missing)
            cx_pct = (abs(capex.base_amount) / rev.base_amount * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            ctx_bits.append(f"Capital expenditures / Revenue = {cx_pct}%")
        interp = "; ".join(ctx_bits) + ". An extensive asset base relative to revenue and earnings reflects substantial capital requirements to operate."
        # Preserve high precision on capital intensity when > 1.0 (e.g. 2.774729)
        return _finalize(
            ci_node,
            format_kind="ratio",
            interpretation=interp,
            methodology="Evaluated capital intensity via Total Assets / Revenue alongside asset composition (Net PP&E, goodwill, intangibles) and return on assets.",
            currency=ta.currency,
        )

    # 10h. Effective Tax Rate Comparison (income statement + explicit sign convention & MD&A/note corroboration)
    if op == "effective_tax_rate_comparison":
        periods = plan.periods
        if len(periods) < 2:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("insufficient_periods_for_etr",))
        etr_nodes: list[tuple[str, Decimal, Decimal, CalculationNode]] = []
        tax_cells_seen: list[FinancialCell] = []
        for idx_p, p in enumerate(periods):
            tax = _add_cell(_pick_cell(index, "income_tax_expense", p, docs, family="income_statement"), f"missing_tax_{p}", missing)
            pretax = _add_cell(_pick_cell(index, "pretax_income", p, docs, family="income_statement"), f"missing_pretax_{p}", missing)
            if tax is None or pretax is None or pretax.base_amount == 0:
                continue
            tax_cells_seen.append(tax)
            lbl_low = (tax.row_label or "").casefold()
            income_signed_tax = bool(
                re.search(r"\(\s*expense\s*\)\s*/\s*benefit|benefit\s*/\s*\(\s*expense\s*\)", lbl_low)
                or (pretax.base_amount > 0 and tax.base_amount < 0)
            )
            tax_expense = -tax.base_amount if income_signed_tax else tax.base_amount
            rate = (tax_expense / pretax.base_amount) * Decimal("100")
            etr_node = CalculationNode(
                node_id=_node_id("etr", p, idx_p + 1),
                operation="effective_tax_rate",
                formula=f"({tax_expense} / {pretax.base_amount}) * 100",
                depends_on_cells=(tax.cell_id, pretax.cell_id),
                value=rate,
                unit="%",
                period=p,
            )
            nodes.append(etr_node)
            etr_nodes.append((p, tax_expense, pretax.base_amount, etr_node))
        if missing or len(etr_nodes) < 2:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing) or ("insufficient_etr_data",))
        etr_narr: list[NarrativeEvidenceRecord] = []
        if tax_cells_seen:
            tax_doc = tax_cells_seen[-1].document_id
            tax_rec = index.inventory.get(tax_doc)
            if tax_rec and tax_rec.pdf_sha256:
                for pg in index.pages.page_numbers(tax_doc):
                    raw_pg = index.pages.get(tax_doc, pg) or ""
                    flat_pg = " ".join(raw_pg.split())
                    m_etr = re.search(
                        r"Effective\s+(?:income\s+)?tax\s+rate\s+(?:\(\s*\d+(?:\.\d+)?\s*\)\s*%|\d+(?:\.\d+)?\s*%)(?:\s+(?:\(\s*\d+(?:\.\d+)?\s*\)\s*%|\d+(?:\.\d+)?\s*%))+",
                        flat_pg,
                        re.I,
                    )
                    if m_etr:
                        q_str = m_etr.group(0)
                        etr_narr.append(
                            NarrativeEvidenceRecord(
                                document_id=tax_doc,
                                page_0based=pg,
                                page_1based=pg + 1,
                                pdf_sha256=tax_rec.pdf_sha256,
                                normalized_span=(m_etr.start(), m_etr.end()),
                                verbatim_quote=q_str,
                                statement=f"Disclosed summary effective tax rate line: {q_str}",
                                evidence_role="summary_table",
                            )
                        )
                        break
        delta = etr_nodes[-1][3].value - etr_nodes[0][3].value
        delta_node = CalculationNode(
            node_id=_node_id(op, f"{periods[0]}..{periods[-1]}", 99),
            operation=op,
            formula=f"{etr_nodes[-1][3].value} - {etr_nodes[0][3].value}",
            depends_on_nodes=(etr_nodes[0][3].node_id, etr_nodes[-1][3].node_id),
            value=delta,
            unit="pp",
            period=f"{periods[0]} to {periods[-1]}",
        )
        nodes.append(delta_node)
        direction = "increase" if delta > 0 else ("decrease" if delta < 0 else "flat")
        rate_strs = [
            f"{p_lbl}: {n.value.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}% (rounded whole percent: {n.value.quantize(Decimal('1'), rounding=ROUND_HALF_UP)}%)"
            for p_lbl, _, _, n in etr_nodes
        ]
        sign_note = ""
        if any(pt < 0 for _, _, pt, _ in etr_nodes):
            sign_note = (
                " Note: with a pretax loss, an income tax benefit produces a positive effective tax rate "
                "while an income tax expense produces a negative effective tax rate."
            )
        interp = (
            f"Effective tax rate moved from {rate_strs[0]} to {rate_strs[-1]} "
            f"(change of {delta.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP):+.1f} percentage points).{sign_note}"
        )
        return _finalize(delta_node, format_kind="percentage_points", direction=direction, interpretation=interp, narrative_evidence=tuple(etr_narr))

    return None


def _exec_ebitda_family(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        format_decimal_output,
    )
    op = ctx.op
    plan = ctx.plan
    index = ctx.index
    docs = ctx.docs
    target_period = ctx.target_period
    cells = ctx.cells
    nodes = ctx.nodes
    missing = ctx.missing
    _add_cell = ctx.add_cell
    _finalize = ctx.finalize

    if op in {"unadjusted_ebitda", "ebitda_less_capex", "ebitda_margin", "mean_annual_ebitda_margin"}:
        periods = plan.periods or ((target_period,) if target_period else ())
        if not periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_period",))
        per_nodes = []
        for idx_p, p in enumerate(periods):
            oi = _add_cell(_pick_cell(index, "operating_income", p, docs, family="income_statement"), f"missing_operating_income_{p}", missing)
            da = _add_cell(_pick_cell(index, "depreciation_and_amortization", p, docs, family="cash_flow_statement"), f"missing_cash_flow_da_{p}", missing)
            capex = (
                _add_cell(_pick_cell(index, "capital_expenditures", p, docs, family="cash_flow_statement"), f"missing_capex_{p}", missing)
                if op == "ebitda_less_capex"
                else None
            )
            rev = (
                _add_cell(_pick_cell(index, "revenue", p, docs, family="income_statement"), f"missing_revenue_{p}", missing)
                if op in {"ebitda_margin", "mean_annual_ebitda_margin"}
                else None
            )
            if oi is None or da is None or (op == "ebitda_less_capex" and capex is None) or (
                op in {"ebitda_margin", "mean_annual_ebitda_margin"} and rev is None
            ):
                continue
            ebitda = oi.base_amount + da.base_amount
            eb_node = CalculationNode(
                node_id=_node_id("unadjusted_ebitda", p, idx_p * 3 + 1),
                operation="unadjusted_ebitda",
                formula=f"{oi.base_amount} + {da.base_amount}",
                depends_on_cells=(oi.cell_id, da.cell_id),
                value=ebitda,
                unit=oi.currency,
                period=p,
            )
            nodes.append(eb_node)
            if op == "unadjusted_ebitda":
                per_nodes.append(eb_node)
            elif op == "ebitda_less_capex":
                assert capex is not None
                net_val = ebitda - abs(capex.base_amount)
                lc_node = CalculationNode(
                    node_id=_node_id("ebitda_less_capex", p, idx_p * 3 + 2),
                    operation="ebitda_less_capex",
                    formula=f"({oi.base_amount} + {da.base_amount}) - abs({capex.base_amount})",
                    depends_on_cells=(capex.cell_id,),
                    depends_on_nodes=(eb_node.node_id,),
                    value=net_val,
                    unit=oi.currency,
                    period=p,
                    note="Converted capital expenditure cash outflow to positive magnitude.",
                )
                nodes.append(lc_node)
                per_nodes.append(lc_node)
            else:
                assert rev is not None
                if rev.base_amount == 0:
                    return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=(f"zero_denominator_{p}",))
                m_val = (ebitda / rev.base_amount) * Decimal("100")
                m_node = CalculationNode(
                    node_id=_node_id("ebitda_margin", p, idx_p * 3 + 2),
                    operation="ebitda_margin",
                    formula=f"({ebitda} / {rev.base_amount}) * 100",
                    depends_on_cells=(rev.cell_id,),
                    depends_on_nodes=(eb_node.node_id,),
                    value=m_val,
                    unit="%",
                    period=p,
                )
                nodes.append(m_node)
                per_nodes.append(m_node)
        if missing or len(per_nodes) != len(periods):
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if op == "mean_annual_ebitda_margin":
            mean_val = sum((n.value for n in per_nodes), Decimal("0")) / Decimal(len(per_nodes))
            mean_node = CalculationNode(
                node_id=_node_id(op, f"{periods[0]}..{periods[-1]}", 99),
                operation=op,
                formula="(" + " + ".join(str(n.value) for n in per_nodes) + f") / {len(per_nodes)}",
                depends_on_nodes=tuple(n.node_id for n in per_nodes),
                value=mean_val,
                unit="%",
                period=f"{periods[0]}..{periods[-1]}",
            )
            nodes.append(mean_node)
            return _finalize(mean_node, format_kind="percent")
        return _finalize(
            per_nodes[-1],
            format_kind="amount" if op in {"unadjusted_ebitda", "ebitda_less_capex"} else "percent",
            default_scale=cells[0].scale if cells else "millions",
        )

    return None


def _exec_margin_family(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        format_decimal_output,
    )
    op = ctx.op
    plan = ctx.plan
    index = ctx.index
    docs = ctx.docs
    target_period = ctx.target_period
    cells = ctx.cells
    nodes = ctx.nodes
    missing = ctx.missing
    _add_cell = ctx.add_cell
    _finalize = ctx.finalize

    block = ctx.comparative_block or ()
    margin_specs = {
        "quarterly_earnings_margin_change": ("net_income", False, "change"),
        "cogs_margin": ("cost_of_revenue", False, "single"),
        "operating_margin": ("operating_income", False, "single"),
        "gross_margin": ("gross_profit", False, "single"),
        "net_profit_margin": ("net_income", True, "single"),
        "net_margin": ("net_income", True, "single"),
        "mean_annual_operating_margin": ("operating_income", False, "mean"),
        "mean_annual_gross_margin": ("gross_profit", False, "mean"),
        "mean_annual_net_margin": ("net_income", True, "mean"),
        "operating_margin_change": ("operating_income", False, "change"),
        "gross_margin_change": ("gross_profit", False, "change"),
        "net_margin_change": ("net_income", True, "change"),
    }
    if op == "gross_margin_consistency":
        margin_specs[op] = ("gross_profit", False, "consistency")
    if op in margin_specs:
        num_metric, prefer_attr, mode = margin_specs[op]
        periods = plan.periods or ((target_period,) if target_period else ())
        if mode == "consistency":
            periods = tuple(sorted({cell.fiscal_period for doc in docs for cell in index.cells_for_document(doc)
                                    if cell.canonical_metric=="gross_profit" and cell.statement_family=="income_statement"
                                    and re.fullmatch(r"FY\d{4}",cell.fiscal_period)}))
        if not periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_period",))
        per_nodes = []
        for idx_p, p in enumerate(periods):
            if op == "quarterly_earnings_margin_change":
                by_metric = {c.canonical_metric: c for c in block if c.fiscal_period == p}
                num = _add_cell(by_metric.get(num_metric), f"missing_{num_metric}_{p}", missing)
                rev = _add_cell(by_metric.get("revenue"), f"missing_revenue_{p}", missing)
            else:
                num = _add_cell(_pick_cell(index, num_metric, p, docs, family="income_statement", prefer_attributable=prefer_attr), f"missing_{num_metric}_{p}", missing)
                rev = _add_cell(_pick_cell(index, "revenue", p, docs, family="income_statement"), f"missing_revenue_{p}", missing)
            if num is None or rev is None:
                continue
            if rev.base_amount == 0:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=(f"zero_denominator_{p}",))
            m_val = (num.base_amount / rev.base_amount) * Decimal("100")
            m_node = CalculationNode(
                node_id=_node_id(f"{num_metric}_margin", p, idx_p + 1),
                operation=f"{num_metric}_margin",
                formula=f"({num.base_amount} / {rev.base_amount}) * 100",
                depends_on_cells=(num.cell_id, rev.cell_id),
                value=m_val,
                unit="%",
                period=p,
            )
            nodes.append(m_node)
            per_nodes.append(m_node)
        if missing or len(per_nodes) != len(periods):
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if mode == "consistency":
            limits = re.findall(r"(\d+(?:\.\d+)?)\s*%", plan.normalized_question)
            pairs = [
                (a, b) for a, b in zip(per_nodes, per_nodes[1:])
                if a.period is not None and b.period is not None and int(b.period[-4:]) - int(a.period[-4:]) == 1
            ]
            if len(limits) != 1 or len(pairs) < 2:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("insufficient_history",))
            limit = Decimal(limits[0])
            worst_a, worst_b = max(pairs, key=lambda pair: abs(pair[1].value - pair[0].value))
            signed_worst = worst_b.value - worst_a.value
            change = abs(signed_worst)
            terminal = CalculationNode(
                node_id=_node_id(op, periods[-1], 99),
                operation=op,
                formula="max(" + ", ".join(f"abs({b.value} - {a.value})" for a, b in pairs) + ")",
                depends_on_nodes=tuple(n.node_id for n in per_nodes),
                value=signed_worst,
                unit="pp",
                period=f"{worst_a.period} to {worst_b.period}",
            )
            nodes.append(terminal)
            move_word = "decline" if signed_worst < 0 else ("increase" if signed_worst > 0 else "flat movement")
            verdict = "Yes" if change <= limit else "No"
            abs_disp = change.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            answer = (
                f"{verdict}, using a {limit} percentage point threshold for adjacent fiscal years. "
                f"The largest observed adjacent-year movement was a {move_word} of {abs_disp} percentage points "
                f"({signed_worst.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):+.2f} pp) from {worst_a.period} to {worst_b.period}. "
                "Supporting annual gross margins: "
                + ", ".join(f"{n.period} {n.value:.2f}%" for n in per_nodes)
                + "."
            )
            years_present = sorted(int(n.period[-4:]) for n in per_nodes if n.period is not None)
            missing_years = [f"FY{y}" for y in range(years_present[0], years_present[-1] + 1) if y not in years_present]
            lims = (
                (
                    f"Missing intervening fiscal year(s) ({', '.join(missing_years)}) are unavailable in the authorized filings "
                    "and excluded; no adjacent-year comparison spans a multi-year gap.",
                )
                if missing_years
                else ()
            )
            return _finalize(terminal, format_kind="percentage_points", interpretation=answer, limitations=lims)
        if mode == "mean":
            mean_val = sum((n.value for n in per_nodes), Decimal("0")) / Decimal(len(per_nodes))
            mean_node = CalculationNode(
                node_id=_node_id(op, f"{periods[0]}..{periods[-1]}", 99),
                operation=op,
                formula="(" + " + ".join(str(n.value) for n in per_nodes) + f") / {len(per_nodes)}",
                depends_on_nodes=tuple(n.node_id for n in per_nodes),
                value=mean_val,
                unit="%",
                period=f"{periods[0]}..{periods[-1]}",
            )
            nodes.append(mean_node)
            return _finalize(mean_node, format_kind="percent")
        if mode == "change":
            if len(per_nodes) < 2:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("insufficient_periods_for_margin_change",))
            diff = per_nodes[-1].value - per_nodes[0].value
            diff_node = CalculationNode(
                node_id=_node_id(op, f"{periods[0]}..{periods[-1]}", 99),
                operation=op,
                formula=f"{per_nodes[-1].value} - {per_nodes[0].value}",
                depends_on_nodes=(per_nodes[0].node_id, per_nodes[-1].node_id),
                value=diff,
                unit="pp",
                period=f"{periods[0]} to {periods[-1]}",
            )
            nodes.append(diff_node)
            direction: Literal["increase", "decrease", "flat", "positive", "negative"] = (
                "increase" if diff > 0 else ("decrease" if diff < 0 else "flat")
            )
            dp_disp = 2 if plan.presentation.decimal_places is None else plan.presentation.decimal_places
            q_disp = Decimal("1").scaleb(-dp_disp)
            return _finalize(
                diff_node,
                format_kind="percentage_points",
                direction=direction,
                interpretation="Supporting period margins: "
                + ", ".join(
                    f"{n.period} {n.value.quantize(q_disp, rounding=ROUND_HALF_UP):.{dp_disp}f}%"
                    for n in per_nodes
                )
                + ".",
            )
        return _finalize(per_nodes[-1], format_kind="percent")

    return None


def _exec_cash_flow_ranking(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        format_decimal_output,
    )
    op = ctx.op
    plan = ctx.plan
    index = ctx.index
    docs = ctx.docs
    target_period = ctx.target_period
    cells = ctx.cells
    nodes = ctx.nodes
    missing = ctx.missing
    _add_cell = ctx.add_cell
    _finalize = ctx.finalize

    if op in {"ranking", "cash_flow_category_ranking"} and "cash_flow_category" in plan.dimensions:
        cats: list[tuple[str, FinancialCell]] = []
        for cname, metric in (
            ("Operating activities", "operating_cash_flow"),
            ("Investing activities", "investing_cash_flow"),
            ("Financing activities", "financing_cash_flow"),
        ):
            c = _add_cell(_pick_cell(index, metric, target_period, docs, family="cash_flow_statement"), f"missing_{metric}", missing)
            if c is not None:
                cats.append((cname, c))
        if missing or len(cats) != 3:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        wants_least = bool(
            any(w in plan.normalized_question.casefold() for w in ("least", "lowest", "smallest", "worst", "most negative"))
            and "most" not in plan.normalized_question.casefold()
        )
        best_val = min(c.base_amount for _, c in cats) if wants_least else max(c.base_amount for _, c in cats)
        winners = tuple(name for name, c in cats if c.base_amount == best_val)
        win_cell = next(c for name, c in cats if name == winners[0])
        rank_node = CalculationNode(
            node_id=_node_id("cash_flow_ranking", target_period, 1),
            operation="cash_flow_category_ranking",
            formula=("min(" if wants_least else "max(") + ", ".join(f"{n}={c.base_amount}" for n, c in cats) + ")",
            depends_on_cells=tuple(c.cell_id for _, c in cats),
            value=best_val,
            unit=win_cell.currency,
            period=target_period,
        )
        nodes.append(rank_node)
        formatted = format_decimal_output(
            best_val, format_kind="amount", presentation=plan.presentation, currency=win_cell.currency, default_scale=win_cell.scale
        )
        res = _finalize(
            rank_node,
            format_kind="amount",
            winner=winners[0],
            ties=winners if len(winners) > 1 else (),
            interpretation="Compared signed cash flows across all three categories: "
            + ", ".join(
                f"{n} {format_decimal_output(c.base_amount, format_kind='amount', presentation=plan.presentation, currency=c.currency, default_scale=c.scale)}"
                for n, c in cats
            )
            + ".",
            currency=win_cell.currency,
            default_scale=win_cell.scale,
        )
        return res
    return None


def execute_profitability_and_ranking_op(ctx: _OpExecContext) -> OperationExecutionResult | None:
    for handler in (
        _exec_growth_and_profile,
        _exec_ebitda_family,
        _exec_margin_family,
        _exec_cash_flow_ranking,
    ):
        res = handler(ctx)
        if res is not None:
            return res
    return None
