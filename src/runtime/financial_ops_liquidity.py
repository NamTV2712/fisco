"""Direct balance-sheet, liquidity, working-capital, cash-flow, payout, turnover, and CCC operation handlers."""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import TYPE_CHECKING, Literal

from src.retrieval.financial_cell_index import FinancialCell

if TYPE_CHECKING:
    from src.runtime.financial_operation_engine import _OpExecContext, OperationExecutionResult

def _exec_direct_amounts(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        clean_display_row_label,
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

    if op in {"inventory_amount", "common_dividends_paid", "operating_cash_flow_amount", "cash_balance_change"}:
        change = op == "cash_balance_change"
        payment = op == "common_dividends_paid"
        metric = "cash_and_equivalents" if change else "dividends" if payment else "operating_cash_flow"
        if op == "inventory_amount":
            metric = "net_inventory"
        family: Literal["income_statement", "balance_sheet", "cash_flow_statement"] = (
            "balance_sheet" if change or op == "inventory_amount" else "cash_flow_statement"
        )
        for period in plan.periods:
            hit = _pick_cell(index, metric, period, docs, family=family)
            if hit is None or (payment and not re.search(r"common (?:share|stock)holders", hit.raw_row_text, re.I)):
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_exact_row",))
            cells.append(hit)
        if len(cells) != (2 if change else 1):
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("invalid_period_count",))
        if change:
            if not all(c.period_end for c in cells) or cells[0].period_end == cells[1].period_end:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("unknown_balance_dates",))
            cells.sort(key=lambda c: c.period_end or "")
        value = cells[-1].base_amount
        formula = str(value)
        interp: str | None = None
        cash_narr: tuple[NarrativeEvidenceRecord, ...] = ()
        if change:
            prior_val = cells[0].base_amount
            formula += f" - {prior_val}"
            value -= prior_val
            if prior_val > 0:
                pct_val = (value / prior_val) * Decimal("100")
                pct_node = CalculationNode(
                    node_id=_node_id("cash_balance_pct_change", target_period, 0),
                    operation="cash_balance_pct_change",
                    formula=f"({cells[-1].base_amount} - {prior_val}) / {prior_val} * 100",
                    depends_on_cells=tuple(c.cell_id for c in cells),
                    value=pct_val,
                    unit="%",
                    period=" to ".join(c.fiscal_period for c in cells),
                )
                nodes.append(pct_node)
                pct_disp = pct_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                interp = f"Relative change: {pct_disp:+.2f}% from {cells[0].fiscal_period} to {cells[-1].fiscal_period}."
            # WP4: Retrieve complementary MD&A Liquidity discussion from the same filing when matching both balances
            src_doc = cells[-1].document_id
            src_sha = cells[-1].pdf_sha256
            if src_sha and hasattr(index, "pages") and index.pages is not None:
                from src.verification.citation_resolver import canonical_fold, map_raw_span_to_normalized

                v0_tok = re.sub(r"[^0-9,]", "", cells[0].printed_value)
                v1_tok = re.sub(r"[^0-9,]", "", cells[-1].printed_value)
                bs_pages = {c.page_0based for c in cells if c.document_id == src_doc}
                for pg0 in index.pages.page_numbers(src_doc):
                    if pg0 in bs_pages:
                        continue
                    raw_pg = index.pages.get(src_doc, pg0)
                    if not raw_pg:
                        continue
                    norm_pg = canonical_fold(raw_pg)
                    if "cash and cash equivalents" not in norm_pg.casefold():
                        continue
                    if not (v0_tok and v1_tok and v0_tok in norm_pg and v1_tok in norm_pg):
                        continue
                    m_liq = re.search(
                        r"(The\s+(?:decrease|increase|change)\s+in\s+cash\s+and\s+cash\s+equivalents\b[^.]{10,450}?\.)",
                        norm_pg,
                        re.I,
                    )
                    if m_liq and norm_pg.count(m_liq.group(1).strip()) == 1:
                        q_str = m_liq.group(1).strip()
                        n_span = (m_liq.start(1), m_liq.end(1))
                        raw_pat = re.compile(r"\s+".join(re.escape(tok) for tok in q_str.split()), re.I)
                        m_raw = raw_pat.search(raw_pg)
                        r_span = (m_raw.start(), m_raw.end()) if m_raw else None
                        if r_span is not None:
                            mapped = map_raw_span_to_normalized(raw_pg, r_span)
                            if mapped is not None:
                                n_span = mapped
                        cash_narr = (
                            NarrativeEvidenceRecord(
                                document_id=src_doc,
                                pdf_sha256=src_sha,
                                page_0based=pg0,
                                page_1based=pg0 + 1,
                                raw_span=r_span,
                                normalized_span=n_span,
                                verbatim_quote=q_str,
                                evidence_role="management_explanation",
                                fiscal_period=f"{cells[0].fiscal_period} to {cells[-1].fiscal_period}",
                                entity_scope="consolidated",
                                financial_basis="liquidity_mda",
                                statement=f'MD&A liquidity discussion: "{q_str}"',
                            ),
                        )
                        break
        if payment:
            formula = f"abs({value})"
            value = abs(value)
        node = CalculationNode(node_id=_node_id(op, target_period, 1), operation=op, formula=formula,
            depends_on_cells=tuple(c.cell_id for c in cells), value=value, unit=cells[0].currency,
            period=" to ".join(c.fiscal_period for c in cells))
        nodes.append(node)
        return _finalize(
            node,
            format_kind="amount",
            interpretation=interp,
            narrative_evidence=cash_narr,
            currency=cells[0].currency,
            default_scale=cells[0].scale,
        )

    return None


def _exec_working_capital_and_liquidity(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        clean_display_row_label,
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

    if op == "operating_cash_flow_ratio":
        ocf = _add_cell(_pick_cell(index, "operating_cash_flow", target_period, docs, family="cash_flow_statement"), "missing_operating_cash_flow", missing)
        cl = _add_cell(_pick_cell(index, "current_liabilities", target_period, docs, family="balance_sheet"), "missing_current_liabilities", missing)
        if missing or ocf is None or cl is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if cl.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        val = ocf.base_amount / cl.base_amount
        node = CalculationNode(
            node_id=_node_id(op, target_period, 1),
            operation=op,
            formula=f"{ocf.base_amount} / {cl.base_amount}",
            depends_on_cells=(ocf.cell_id, cl.cell_id),
            value=val,
            unit="ratio",
            period=target_period,
        )
        nodes.append(node)
        return _finalize(node, format_kind="ratio", currency=ocf.currency)

    # 2. Working capital ratio / current ratio = Current Assets / Current Liabilities
    if op == "working_capital_ratio":
        ca = _add_cell(_pick_cell(index, "current_assets", target_period, docs, family="balance_sheet"), "missing_current_assets", missing)
        cl = _add_cell(_pick_cell(index, "current_liabilities", target_period, docs, family="balance_sheet"), "missing_current_liabilities", missing)
        if missing or ca is None or cl is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if cl.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        val = ca.base_amount / cl.base_amount
        node = CalculationNode(
            node_id=_node_id(op, target_period, 1),
            operation=op,
            formula=f"{ca.base_amount} / {cl.base_amount}",
            depends_on_cells=(ca.cell_id, cl.cell_id),
            value=val,
            unit="ratio",
            period=target_period,
        )
        nodes.append(node)
        return _finalize(node, format_kind="ratio", currency=ca.currency)

    # 3. Working capital = Conventional (Current Assets - Current Liabilities) + optional Operating Working Capital
    if op in {"working_capital", "operating_working_capital"}:
        ca = _add_cell(_pick_cell(index, "current_assets", target_period, docs, family="balance_sheet"), "missing_current_assets", missing)
        cl = _add_cell(_pick_cell(index, "current_liabilities", target_period, docs, family="balance_sheet"), "missing_current_liabilities", missing)
        if missing or ca is None or cl is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        conv_wc = ca.base_amount - cl.base_amount
        conv_node = CalculationNode(
            node_id=_node_id("conventional_working_capital", target_period, 1),
            operation="conventional_working_capital",
            formula=f"{ca.base_amount} - {cl.base_amount}",
            depends_on_cells=(ca.cell_id, cl.cell_id),
            value=conv_wc,
            unit=ca.currency,
            period=target_period,
        )
        nodes.append(conv_node)

        low_q = plan.normalized_question.casefold()
        explicit_conventional = bool(
            re.search(
                r"\b(?:total\s+)?current\s+assets\s+(?:less|minus|-)\s+(?:total\s+)?current\s+liabilities\b",
                low_q,
            )
        )
        explicit_operating = bool(
            op == "operating_working_capital"
            or re.search(r"\b(?:operating|non[- ]cash)\s+(?:net\s+)?working\s+capital\b", low_q)
        )
        if explicit_conventional and not explicit_operating:
            return _finalize(conv_node, format_kind="amount", currency=ca.currency, default_scale=ca.scale)

        # Operating Working Capital = (Current Assets - Cash - Short-Term Investments) - (Current Liabilities - Short-Term Debt - Current Portion of LT Debt - Notes Payable)
        cash = _pick_cell(index, "cash_and_equivalents", target_period, docs, family="balance_sheet")
        sti = _pick_cell(index, "short_term_investments", target_period, docs, family="balance_sheet")
        st_debt = _pick_cell(index, "short_term_debt", target_period, docs, family="balance_sheet")
        curr_ltd = _pick_cell(index, "current_portion_of_long_term_debt", target_period, docs, family="balance_sheet")
        notes_pay = _pick_cell(index, "notes_payable", target_period, docs, family="balance_sheet")
        cust_rec = _pick_cell(index, "customer_funds_receivable", target_period, docs, family="balance_sheet")
        cust_pay = _pick_cell(index, "customer_funds_payable", target_period, docs, family="balance_sheet")

        if cash is not None:
            non_op_ca_cells = [c for c in (cash, sti) if c is not None]
            seen_cl_ids: set[str] = set()
            non_op_cl_cells = []
            for c in (st_debt, curr_ltd, notes_pay):
                if c is not None and c.cell_id not in seen_cl_ids:
                    seen_cl_ids.add(c.cell_id)
                    non_op_cl_cells.append(c)
            for extra in (*non_op_ca_cells, *non_op_cl_cells):
                _add_cell(extra, "", missing)
            op_ca = ca.base_amount - sum((c.base_amount for c in non_op_ca_cells), Decimal("0"))
            op_cl = cl.base_amount - sum((c.base_amount for c in non_op_cl_cells), Decimal("0"))
            op_wc = op_ca - op_cl
            op_wc_node = CalculationNode(
                node_id=_node_id("operating_working_capital", target_period, 2),
                operation="operating_working_capital",
                formula=f"({ca.base_amount} - {' - '.join(str(c.base_amount) for c in non_op_ca_cells)}) - ({cl.base_amount}"
                + (f" - {' - '.join(str(c.base_amount) for c in non_op_cl_cells)}" if non_op_cl_cells else "")
                + ")",
                depends_on_cells=tuple(c.cell_id for c in (ca, cl, *non_op_ca_cells, *non_op_cl_cells)),
                value=op_wc,
                unit=ca.currency,
                period=target_period,
            )
            nodes.append(op_wc_node)
            conv_fmt = format_decimal_output(conv_wc, format_kind="amount", presentation=plan.presentation, currency=ca.currency, default_scale=ca.scale)
            op_fmt = format_decimal_output(op_wc, format_kind="amount", presentation=plan.presentation, currency=ca.currency, default_scale=ca.scale)
            op_bn_note = ""
            if abs(op_wc) >= Decimal("1000000000"):
                op_bn_1dp = (op_wc / Decimal("1000000000")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                op_bn_note = f" (approximately {'-' if op_bn_1dp < 0 else ''}${abs(op_bn_1dp)} billion)"
            cust_note = ""
            if cust_rec is not None and cust_pay is not None:
                cust_note = (
                    " Customer-funds balances (funds receivable and customer accounts vs. funds payable and amounts due to customers) "
                    "are retained within operating current assets and liabilities consistent with the company's payments operating model."
                )
            if conv_wc > 0 and op_wc > 0:
                sign_summary = "Both standard working-capital definitions are positive"
            elif conv_wc < 0 and op_wc < 0:
                sign_summary = "Both standard working-capital definitions are negative"
            else:
                sign_summary = "Working-capital definitions differ in sign"
            if explicit_operating:
                methodology = (
                    f"{sign_summary}: "
                    f"Operating Working Capital (non-cash current assets minus non-debt current liabilities) = {op_fmt}{op_bn_note}; "
                    f"Conventional Working Capital (Total Current Assets minus Total Current Liabilities) = {conv_fmt}.{cust_note}"
                )
                return _finalize(
                    op_wc_node,
                    format_kind="amount",
                    methodology=methodology,
                    currency=ca.currency,
                    default_scale=ca.scale,
                    alternative_interpretations=(f"Conventional working capital = {conv_fmt}",),
                )
            # Keep terminal conv_node LAST in nodes (required by DAG terminal-node invariant)
            nodes[:] = [op_wc_node, conv_node]
            methodology = (
                f"{sign_summary}: "
                f"Conventional Working Capital (Total Current Assets minus Total Current Liabilities) = {conv_fmt}; "
                f"Operating Working Capital (non-cash current assets minus non-debt current liabilities) = {op_fmt}{op_bn_note}.{cust_note}"
            )
            return _finalize(
                conv_node,
                format_kind="amount",
                methodology=methodology,
                currency=ca.currency,
                default_scale=ca.scale,
                alternative_interpretations=(f"Operating working capital = {op_fmt}",),
            )
        return _finalize(conv_node, format_kind="amount", currency=ca.currency, default_scale=ca.scale)

    # 4. Quick ratio (prefer explicit liquid assets, fallback to current_assets - inventories with disclosure)
    if op == "quick_ratio":
        cl = _add_cell(_pick_cell(index, "current_liabilities", target_period, docs, family="balance_sheet"), "missing_current_liabilities", missing)
        cash = _pick_cell(index, "cash_and_equivalents", target_period, docs, family="balance_sheet")
        sti = _pick_cell(index, "short_term_investments", target_period, docs, family="balance_sheet")
        ar = _pick_cell(index, "current_net_accounts_receivable", target_period, docs, family="balance_sheet")
        ca = _pick_cell(index, "current_assets", target_period, docs, family="balance_sheet")
        inv = _pick_cell(index, "net_inventory", target_period, docs, family="balance_sheet")
        if cl is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_current_liabilities",))
        if cl.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        if cash is not None and ar is not None:
            liquid_cells = [c for c in (cash, sti, ar) if c is not None]
            for lc in liquid_cells:
                _add_cell(lc, "", missing)
            num_val = sum((lc.base_amount for lc in liquid_cells), Decimal("0"))
            num_node = CalculationNode(
                node_id=_node_id("quick_assets", target_period, 1),
                operation="quick_assets",
                formula=" + ".join(str(lc.base_amount) for lc in liquid_cells),
                depends_on_cells=tuple(lc.cell_id for lc in liquid_cells),
                value=num_val,
                unit=cl.currency,
                period=target_period,
            )
            nodes.append(num_node)
            methodology = (
                "Explicit liquid assets convention: (Cash & cash equivalents"
                + (" + Marketable securities / short-term investments" if sti is not None else "")
                + " + Accounts receivable, net) / Total current liabilities."
            )
            if ca is not None and inv is not None:
                proxy_qr = (ca.base_amount - inv.base_amount) / cl.base_amount
                if abs(proxy_qr - (num_val / cl.base_amount)) >= Decimal("0.05"):
                    methodology += (
                        f" Under the broader proxy (Current assets - Inventories) / Current liabilities "
                        f"(which includes prepaid and other current assets), the ratio would be "
                        f"{proxy_qr.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}x."
                    )
        elif ca is not None and inv is not None:
            _add_cell(ca, "", missing)
            _add_cell(inv, "", missing)
            num_val = ca.base_amount - inv.base_amount
            num_node = CalculationNode(
                node_id=_node_id("quick_assets_proxy", target_period, 1),
                operation="quick_assets_proxy",
                formula=f"{ca.base_amount} - {inv.base_amount}",
                depends_on_cells=(ca.cell_id, inv.cell_id),
                value=num_val,
                unit=cl.currency,
                period=target_period,
            )
            nodes.append(num_node)
            methodology = (
                "Proxy convention: (Total current assets - Inventories) / Total current liabilities "
                "(note: includes prepaid expenses and other current assets)."
            )
        else:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_quick_asset_components",))
        qr_val = num_node.value / cl.base_amount
        qr_node = CalculationNode(
            node_id=_node_id(op, target_period, 2),
            operation=op,
            formula=f"{num_node.value} / {cl.base_amount}",
            depends_on_cells=(cl.cell_id,),
            depends_on_nodes=(num_node.node_id,),
            value=qr_val,
            unit="ratio",
            period=target_period,
        )
        nodes.append(qr_node)
        interp = (
            f"A quick ratio of {qr_val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} is "
            + ("above 1.0x, indicating liquid assets cover short-term liabilities." if qr_val >= Decimal("1")
               else "below 1.0x, indicating liquid assets alone are less than total current liabilities, though liquidity also depends on credit facilities and operating cash flow.")
        )
        return _finalize(qr_node, format_kind="ratio", methodology=methodology, interpretation=interp, currency=cl.currency)

    return None


def _exec_cash_flow_and_payout(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        clean_display_row_label,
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

    if op == "da_margin":
        da = _add_cell(_pick_cell(index, "depreciation_and_amortization", target_period, docs, family="cash_flow_statement"), "missing_cash_flow_da", missing)
        rev = _add_cell(_pick_cell(index, "revenue", target_period, docs, family="income_statement"), "missing_revenue", missing)
        if missing or da is None or rev is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if rev.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        val = (da.base_amount / rev.base_amount) * Decimal("100")
        node = CalculationNode(
            node_id=_node_id(op, target_period, 1),
            operation=op,
            formula=f"({da.base_amount} / {rev.base_amount}) * 100",
            depends_on_cells=(da.cell_id, rev.cell_id),
            value=val,
            unit="%",
            period=target_period,
        )
        nodes.append(node)
        return _finalize(node, format_kind="percent", currency=rev.currency)

    # 6. FCF conversion = (OCF - abs(CapEx)) / Net Income (supports 1 or 2 periods)
    if op == "free_cash_flow":
        if not target_period:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_period",))
        ocf = _add_cell(_pick_cell(index, "operating_cash_flow", target_period, docs, family="cash_flow_statement"), f"missing_ocf_{target_period}", missing)
        capex = _add_cell(_pick_cell(index, "capital_expenditures", target_period, docs, family="cash_flow_statement"), f"missing_capex_{target_period}", missing)
        if missing or ocf is None or capex is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        capex_mag = abs(capex.base_amount)
        fcf = ocf.base_amount - capex_mag
        fcf_node = CalculationNode(
            node_id=_node_id("free_cash_flow", target_period, 1),
            operation="free_cash_flow",
            formula=f"{ocf.base_amount} - abs({capex.base_amount})",
            depends_on_cells=(ocf.cell_id, capex.cell_id),
            value=fcf,
            unit=ocf.currency,
            period=target_period,
            note="Converted capital expenditure cash outflow to positive magnitude before subtracting from cash from operations.",
        )
        nodes.append(fcf_node)
        return _finalize(
            fcf_node,
            format_kind="amount",
            methodology="Free cash flow = Cash from operating activities - Capital expenditures (magnitude of cash outflow).",
            currency=ocf.currency,
            default_scale=ocf.scale,
        )

    if op == "revenue_cagr":
        fy_periods = [p for p in plan.periods if re.fullmatch(r"FY\d{4}", p)]
        if len(fy_periods) < 2:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("annual_pair_required",))
        start_p, end_p = sorted(fy_periods, key=lambda p: int(p[2:]))[0], sorted(fy_periods, key=lambda p: int(p[2:]))[-1]
        n_years = int(end_p[2:]) - int(start_p[2:])
        if n_years <= 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("invalid_cagr_horizon",))
        rev_start = _add_cell(_pick_cell(index, "revenue", start_p, docs, family="income_statement"), f"missing_revenue_{start_p}", missing)
        rev_end = _add_cell(_pick_cell(index, "revenue", end_p, docs, family="income_statement"), f"missing_revenue_{end_p}", missing)
        if missing or rev_start is None or rev_end is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if rev_start.base_amount <= 0 or rev_end.base_amount <= 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("nonpositive_cagr_input",))
        ratio = rev_end.base_amount / rev_start.base_amount
        cagr_pct = ((ratio.ln() / Decimal(n_years)).exp() - Decimal("1")) * Decimal("100")
        cagr_node = CalculationNode(
            node_id=_node_id("revenue_cagr", f"{start_p}..{end_p}", 1),
            operation="revenue_cagr",
            formula=f"(({rev_end.base_amount} / {rev_start.base_amount}) ** (1 / {n_years}) - 1) * 100",
            depends_on_cells=(rev_start.cell_id, rev_end.cell_id),
            value=cagr_pct,
            unit="%",
            period=f"{start_p} to {end_p}",
        )
        nodes.append(cagr_node)
        return _finalize(
            cagr_node,
            format_kind="percent",
            methodology=f"{n_years}-year revenue CAGR = (({end_p} Revenue / {start_p} Revenue)^(1/{n_years}) - 1) × 100%.",
            currency=rev_end.currency,
        )

    if op == "fcf_conversion":
        periods = plan.periods or ((target_period,) if target_period else ())
        if not periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_period",))
        per_nodes: list[CalculationNode] = []
        for idx_p, p in enumerate(periods):
            ocf = _add_cell(_pick_cell(index, "operating_cash_flow", p, docs, family="cash_flow_statement"), f"missing_ocf_{p}", missing)
            capex = _add_cell(_pick_cell(index, "capital_expenditures", p, docs, family="cash_flow_statement"), f"missing_capex_{p}", missing)
            ni = _add_cell(_pick_cell(index, "net_income", p, docs, family="income_statement", prefer_attributable=True), f"missing_ni_{p}", missing)
            if ocf is None or capex is None or ni is None:
                continue
            if ni.base_amount == 0:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=(f"zero_denominator_{p}",))
            fcf = ocf.base_amount - abs(capex.base_amount)
            fcf_node = CalculationNode(
                node_id=_node_id("fcf", p, idx_p * 2 + 1),
                operation="free_cash_flow",
                formula=f"{ocf.base_amount} - abs({capex.base_amount})",
                depends_on_cells=(ocf.cell_id, capex.cell_id),
                value=fcf,
                unit=ocf.currency,
                period=p,
                note="Converted capital expenditure cash outflow to positive magnitude.",
            )
            nodes.append(fcf_node)
            conv = (fcf / ni.base_amount) * Decimal("100")
            conv_node = CalculationNode(
                node_id=_node_id("fcf_conversion", p, idx_p * 2 + 2),
                operation="fcf_conversion",
                formula=f"({fcf} / {ni.base_amount}) * 100",
                depends_on_cells=(ni.cell_id,),
                depends_on_nodes=(fcf_node.node_id,),
                value=conv,
                unit="%",
                period=p,
            )
            nodes.append(conv_node)
            per_nodes.append(conv_node)
        if missing or len(per_nodes) != len(periods):
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if len(per_nodes) >= 2:
            delta = per_nodes[-1].value - per_nodes[0].value
            delta_node = CalculationNode(
                node_id=_node_id("fcf_conversion_change", f"{periods[0]}..{periods[-1]}", 99),
                operation="fcf_conversion_change",
                formula=f"{per_nodes[-1].value} - {per_nodes[0].value}",
                depends_on_nodes=(per_nodes[0].node_id, per_nodes[-1].node_id),
                value=delta,
                unit="pp",
                period=f"{periods[0]} to {periods[-1]}",
            )
            nodes.append(delta_node)
            direction: Literal["increase", "decrease", "flat"] = "increase" if delta > 0 else ("decrease" if delta < 0 else "flat")
            rel_clause = ""
            if per_nodes[0].value != 0:
                rel_pct = ((per_nodes[-1].value - per_nodes[0].value) / abs(per_nodes[0].value)) * Decimal("100")
                rel_clause = f" (distinct from relative percentage growth of {rel_pct.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):+.2f}%)"
            interp = (
                f"Supporting annual conversion rates (FCF / Net Income): {periods[0]} "
                f"{per_nodes[0].value.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}% and "
                f"{periods[-1]} {per_nodes[-1].value.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%{rel_clause}."
            )
            return _finalize(delta_node, format_kind="percentage_points", direction=direction, interpretation=interp)
        return _finalize(per_nodes[0], format_kind="percent")

    # 7. Inventory turnover = abs(COGS) / average(opening_inv, closing_inv) with closing-balance disclosure
    if op == "inventory_turnover":
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        cogs = _add_cell(_pick_cell(index, "cost_of_revenue", target_period, docs, family="income_statement"), "missing_cogs", missing)
        inv_open = _add_cell(_pick_cell(index, "net_inventory", open_p, docs, family="balance_sheet"), f"missing_inventory_{open_p}", missing)
        inv_close = _add_cell(_pick_cell(index, "net_inventory", target_period, docs, family="balance_sheet"), f"missing_inventory_{target_period}", missing)
        if missing or cogs is None or inv_open is None or inv_close is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        cogs_mag = abs(cogs.base_amount)
        avg_inv = (inv_open.base_amount + inv_close.base_amount) / Decimal("2")
        if avg_inv == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        avg_node = CalculationNode(
            node_id=_node_id("avg_inventory", f"{open_p}..{target_period}", 1),
            operation="average_inventory",
            formula=f"({inv_open.base_amount} + {inv_close.base_amount}) / 2",
            depends_on_cells=(inv_open.cell_id, inv_close.cell_id),
            value=avg_inv,
            unit=inv_close.currency,
            period=f"{open_p}..{target_period}",
        )
        nodes.append(avg_node)
        turn = cogs_mag / avg_inv
        turn_node = CalculationNode(
            node_id=_node_id(op, target_period, 2),
            operation=op,
            formula=f"{cogs_mag} / {avg_inv}",
            depends_on_cells=(cogs.cell_id,),
            depends_on_nodes=(avg_node.node_id,),
            value=turn,
            unit="ratio",
            period=target_period,
            note="Used positive economic cost of sales magnitude." if cogs.base_amount < 0 else None,
        )
        nodes.append(turn_node)
        methodology = f"Conventional average-inventory turnover = Cost of sales ({cogs_mag}) / Average inventory ({avg_inv}) = {turn.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} times."
        alt_interps: list[str] = []
        limitations: list[str] = []
        if inv_close.base_amount > 0:
            close_turn = cogs_mag / inv_close.base_amount
            rel_diff = abs(turn - close_turn) / max(abs(turn), Decimal("1"))
            if rel_diff >= Decimal("0.10"):
                close_1dp = close_turn.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                close_2dp = close_turn.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                methodology += (
                    f" Using closing inventory ({inv_close.base_amount}) alone rather than average inventory yields "
                    f"{close_2dp} times (approximately {close_1dp} times)."
                )
                alt_interps.append(f"Closing-inventory approximation: {close_1dp} times ({close_2dp}x)")
        # Note capital-intensive / non-merchandising inventory context if net PP&E >> inventory
        ppe_check = _pick_cell(index, "net_property_plant_equipment", target_period, docs, family="balance_sheet")
        if ppe_check is not None and inv_close.base_amount > 0 and ppe_check.base_amount > inv_close.base_amount * Decimal("10"):
            limitations.append(
                "Conventional retail inventory turnover has limited operational meaning for an asset-heavy power/industrial business "
                "where inventories consist primarily of fuel and spare parts rather than merchandise held for resale."
            )
        return _finalize(
            turn_node,
            format_kind="ratio",
            methodology=methodology,
            alternative_interpretations=tuple(alt_interps),
            limitations=tuple(limitations),
            currency=cogs.currency,
        )

    # 8. ROA = Net Income (preferring parent-attributable) / average(opening_assets, closing_assets)
    if op == "roa":
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        ni = _add_cell(_pick_cell(index, "net_income", target_period, docs, family="income_statement", prefer_attributable=True), "missing_net_income", missing)
        ni_consol = _pick_cell(index, "net_income", target_period, docs, family="income_statement", prefer_attributable=False)
        ta_open = _add_cell(_pick_cell(index, "total_assets", open_p, docs, family="balance_sheet"), f"missing_total_assets_{open_p}", missing)
        ta_close = _add_cell(_pick_cell(index, "total_assets", target_period, docs, family="balance_sheet"), f"missing_total_assets_{target_period}", missing)
        if missing or ni is None or ta_open is None or ta_close is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        avg_ta = (ta_open.base_amount + ta_close.base_amount) / Decimal("2")
        if avg_ta == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        avg_node = CalculationNode(
            node_id=_node_id("avg_total_assets", f"{open_p}..{target_period}", 1),
            operation="average_total_assets",
            formula=f"({ta_open.base_amount} + {ta_close.base_amount}) / 2",
            depends_on_cells=(ta_open.cell_id, ta_close.cell_id),
            value=avg_ta,
            unit=ta_close.currency,
            period=f"{open_p}..{target_period}",
        )
        nodes.append(avg_node)
        roa_val = ni.base_amount / avg_ta
        wants_pct = plan.presentation.unit == "%" or "%" in plan.original_question or "percent" in plan.normalized_question.casefold()
        final_val = roa_val * Decimal("100") if wants_pct else roa_val
        roa_node = CalculationNode(
            node_id=_node_id(op, target_period, 2),
            operation=op,
            formula=f"({ni.base_amount} / {avg_ta})" + (" * 100" if wants_pct else ""),
            depends_on_cells=(ni.cell_id,),
            depends_on_nodes=(avg_node.node_id,),
            value=final_val,
            unit="%" if wants_pct else "ratio",
            period=target_period,
        )
        nodes.append(roa_node)
        pct_equiv = (roa_val * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        basis_note = (
            f"Used {clean_display_row_label(ni.row_label, ni.canonical_metric)} ({ni.canonical_metric}) "
            f"divided by average total assets ({open_p} and {target_period}); "
            f"unrounded ROA equals {pct_equiv}%."
        )
        alt_interps = []
        if ni_consol is not None and ni_consol.cell_id != ni.cell_id and ni_consol.base_amount != ni.base_amount:
            alt_roa = ni_consol.base_amount / avg_ta
            alt_disp = (alt_roa * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if wants_pct else alt_roa.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            basis_note += f" Using consolidated net income ({ni_consol.base_amount}) instead yields {alt_disp}{'%' if wants_pct else ''}."
            alt_interps.append(f"Consolidated net income ROA = {alt_disp}{'%' if wants_pct else ''}")
        return _finalize(
            roa_node,
            format_kind="percent" if wants_pct else "ratio",
            methodology=basis_note,
            alternative_interpretations=tuple(alt_interps),
            currency=ni.currency,
        )

    # 9. Dividend payout ratio = abs(cash_dividends_paid) / net_income_attributable
    if op == "dividend_payout_ratio":
        div = _add_cell(_pick_cell(index, "dividends", target_period, docs, family="cash_flow_statement"), "missing_cash_dividends_paid", missing)
        ni = _add_cell(_pick_cell(index, "net_income", target_period, docs, family="income_statement", prefer_attributable=True), "missing_net_income_attributable", missing)
        if missing or div is None or ni is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if ni.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        val = abs(div.base_amount) / ni.base_amount
        node = CalculationNode(
            node_id=_node_id(op, target_period, 1),
            operation=op,
            formula=f"abs({div.base_amount}) / {ni.base_amount}",
            depends_on_cells=(div.cell_id, ni.cell_id),
            value=val,
            unit="ratio",
            period=target_period,
            note="Converted cash dividends paid outflow to positive magnitude.",
        )
        nodes.append(node)
        return _finalize(
            node,
            format_kind="ratio",
            methodology=f"Cash dividends paid magnitude ({div.row_label}) divided by {ni.row_label}.",
            currency=ni.currency,
        )

    # 9b. Retention ratio (plowback ratio) = (net_income_attributable - abs(cash_dividends_paid)) / net_income_attributable
    if op == "retention_ratio":
        div = _add_cell(_pick_cell(index, "dividends", target_period, docs, family="cash_flow_statement"), "missing_cash_dividends_paid", missing)
        ni = _add_cell(_pick_cell(index, "net_income", target_period, docs, family="income_statement", prefer_attributable=True), "missing_net_income_attributable", missing)
        if missing or div is None or ni is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        if ni.base_amount == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        retained = ni.base_amount - abs(div.base_amount)
        val = retained / ni.base_amount
        node = CalculationNode(
            node_id=_node_id(op, target_period, 1),
            operation=op,
            formula=f"({ni.base_amount} - abs({div.base_amount})) / {ni.base_amount}",
            depends_on_cells=(ni.cell_id, div.cell_id),
            value=val,
            unit="ratio",
            period=target_period,
            note="Converted cash dividends paid outflow to positive magnitude.",
        )
        nodes.append(node)
        return _finalize(
            node,
            format_kind="ratio",
            methodology=f"Retained earnings share: ({ni.row_label} minus cash dividends paid magnitude ({div.row_label})) divided by {ni.row_label}.",
            currency=ni.currency,
        )

    return None


def _exec_turnover_and_ccc(ctx: _OpExecContext) -> OperationExecutionResult | None:
    from src.runtime.financial_operation_engine import (
        CalculationNode,
        NarrativeEvidenceRecord,
        OperationExecutionResult,
        _node_id,
        _pick_cell,
        clean_display_row_label,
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

    if op == "dpo":
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        cogs = _add_cell(_pick_cell(index, "cost_of_revenue", target_period, docs, family="income_statement"), "missing_cogs", missing)
        inv_open = _add_cell(_pick_cell(index, "net_inventory", open_p, docs, family="balance_sheet"), f"missing_inventory_{open_p}", missing)
        inv_close = _add_cell(_pick_cell(index, "net_inventory", target_period, docs, family="balance_sheet"), f"missing_inventory_{target_period}", missing)
        ap_open = _add_cell(_pick_cell(index, "accounts_payable", open_p, docs, family="balance_sheet"), f"missing_ap_{open_p}", missing)
        ap_close = _add_cell(_pick_cell(index, "accounts_payable", target_period, docs, family="balance_sheet"), f"missing_ap_{target_period}", missing)
        if missing or any(x is None for x in (cogs, inv_open, inv_close, ap_open, ap_close)):
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        assert cogs and inv_open and inv_close and ap_open and ap_close
        cogs_mag = abs(cogs.base_amount)
        avg_ap = (ap_open.base_amount + ap_close.base_amount) / Decimal("2")
        purchases = cogs_mag + inv_close.base_amount - inv_open.base_amount
        if purchases == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        ap_node = CalculationNode(
            node_id=_node_id("avg_ap", f"{open_p}..{target_period}", 1),
            operation="average_accounts_payable",
            formula=f"({ap_open.base_amount} + {ap_close.base_amount}) / 2",
            depends_on_cells=(ap_open.cell_id, ap_close.cell_id),
            value=avg_ap,
            unit=ap_close.currency,
            period=f"{open_p}..{target_period}",
        )
        purch_node = CalculationNode(
            node_id=_node_id("estimated_purchases", target_period, 2),
            operation="estimated_purchases",
            formula=f"{cogs_mag} + {inv_close.base_amount} - {inv_open.base_amount}",
            depends_on_cells=(cogs.cell_id, inv_close.cell_id, inv_open.cell_id),
            value=purchases,
            unit=cogs.currency,
            period=target_period,
        )
        dpo_val = Decimal("365") * avg_ap / purchases
        dpo_node = CalculationNode(
            node_id=_node_id(op, target_period, 3),
            operation=op,
            formula=f"365 * {avg_ap} / {purchases}",
            depends_on_nodes=(ap_node.node_id, purch_node.node_id),
            value=dpo_val,
            unit="days",
            period=target_period,
        )
        nodes.extend([ap_node, purch_node, dpo_node])
        return _finalize(dpo_node, format_kind="days", currency=cogs.currency)

    # 10b. Fixed Asset Turnover = Revenue / average(opening Net PP&E, closing Net PP&E)
    if op == "fixed_asset_turnover":
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        rev = _add_cell(_pick_cell(index, "revenue", target_period, docs, family="income_statement"), "missing_revenue", missing)
        ppe_open = _add_cell(_pick_cell(index, "net_property_plant_equipment", open_p, docs, family="balance_sheet"), f"missing_ppe_{open_p}", missing)
        ppe_close = _add_cell(_pick_cell(index, "net_property_plant_equipment", target_period, docs, family="balance_sheet"), f"missing_ppe_{target_period}", missing)
        if missing or rev is None or ppe_open is None or ppe_close is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        avg_ppe = (ppe_open.base_amount + ppe_close.base_amount) / Decimal("2")
        if avg_ppe == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        avg_node = CalculationNode(
            node_id=_node_id("avg_net_ppe", f"{open_p}..{target_period}", 1),
            operation="average_net_ppe",
            formula=f"({ppe_open.base_amount} + {ppe_close.base_amount}) / 2",
            depends_on_cells=(ppe_open.cell_id, ppe_close.cell_id),
            value=avg_ppe,
            unit=ppe_close.currency,
            period=f"{open_p}..{target_period}",
        )
        fat_val = rev.base_amount / avg_ppe
        fat_node = CalculationNode(
            node_id=_node_id(op, target_period, 2),
            operation=op,
            formula=f"{rev.base_amount} / {avg_ppe}",
            depends_on_cells=(rev.cell_id,),
            depends_on_nodes=(avg_node.node_id,),
            value=fat_val,
            unit="ratio",
            period=target_period,
        )
        nodes.extend([avg_node, fat_node])
        return _finalize(
            fat_node,
            format_kind="ratio",
            methodology=f"Fixed asset turnover = {target_period} Revenue / average({open_p}, {target_period} Net PP&E).",
            currency=rev.currency,
        )

    # 10c. Total Asset Turnover = Revenue / average(opening Total Assets, closing Total Assets)
    if op == "total_asset_turnover":
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        rev = _add_cell(_pick_cell(index, "revenue", target_period, docs, family="income_statement"), "missing_revenue", missing)
        ta_open = _add_cell(_pick_cell(index, "total_assets", open_p, docs, family="balance_sheet"), f"missing_total_assets_{open_p}", missing)
        ta_close = _add_cell(_pick_cell(index, "total_assets", target_period, docs, family="balance_sheet"), f"missing_total_assets_{target_period}", missing)
        if missing or rev is None or ta_open is None or ta_close is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        avg_ta = (ta_open.base_amount + ta_close.base_amount) / Decimal("2")
        if avg_ta == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_denominator",))
        avg_node = CalculationNode(
            node_id=_node_id("avg_total_assets", f"{open_p}..{target_period}", 1),
            operation="average_total_assets",
            formula=f"({ta_open.base_amount} + {ta_close.base_amount}) / 2",
            depends_on_cells=(ta_open.cell_id, ta_close.cell_id),
            value=avg_ta,
            unit=ta_close.currency,
            period=f"{open_p}..{target_period}",
        )
        tat_val = rev.base_amount / avg_ta
        tat_node = CalculationNode(
            node_id=_node_id(op, target_period, 2),
            operation=op,
            formula=f"{rev.base_amount} / {avg_ta}",
            depends_on_cells=(rev.cell_id,),
            depends_on_nodes=(avg_node.node_id,),
            value=tat_val,
            unit="ratio",
            period=target_period,
        )
        nodes.extend([avg_node, tat_node])
        return _finalize(
            tat_node,
            format_kind="ratio",
            methodology=f"Total asset turnover = {target_period} Revenue / average({open_p}, {target_period} Total Assets).",
            currency=rev.currency,
        )

    # 10d. Cash Conversion Cycle (CCC = DIO + DSO - DPO) plus standalone DIO & DSO
    if op in {"cash_conversion_cycle", "dio", "dso"}:
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        rev = _add_cell(_pick_cell(index, "revenue", target_period, docs, family="income_statement"), "missing_revenue", missing) if op in {"cash_conversion_cycle", "dso"} else None
        cogs = _add_cell(_pick_cell(index, "cost_of_revenue", target_period, docs, family="income_statement"), "missing_cogs", missing) if op in {"cash_conversion_cycle", "dio"} else None
        inv_open = _add_cell(_pick_cell(index, "net_inventory", open_p, docs, family="balance_sheet"), f"missing_inventory_{open_p}", missing) if op in {"cash_conversion_cycle", "dio"} else None
        inv_close = _add_cell(_pick_cell(index, "net_inventory", target_period, docs, family="balance_sheet"), f"missing_inventory_{target_period}", missing) if op in {"cash_conversion_cycle", "dio"} else None
        ar_open = _add_cell(_pick_cell(index, "current_net_accounts_receivable", open_p, docs, family="balance_sheet"), f"missing_ar_{open_p}", missing) if op in {"cash_conversion_cycle", "dso"} else None
        ar_close = _add_cell(_pick_cell(index, "current_net_accounts_receivable", target_period, docs, family="balance_sheet"), f"missing_ar_{target_period}", missing) if op in {"cash_conversion_cycle", "dso"} else None
        ap_open = _add_cell(_pick_cell(index, "accounts_payable", open_p, docs, family="balance_sheet"), f"missing_ap_{open_p}", missing) if op == "cash_conversion_cycle" else None
        ap_close = _add_cell(_pick_cell(index, "accounts_payable", target_period, docs, family="balance_sheet"), f"missing_ap_{target_period}", missing) if op == "cash_conversion_cycle" else None
        if missing:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))

        dio_node: CalculationNode | None = None
        dso_node: CalculationNode | None = None
        if op in {"cash_conversion_cycle", "dio"}:
            assert cogs and inv_open and inv_close
            cogs_mag = abs(cogs.base_amount)
            if cogs_mag == 0:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_cogs_denominator",))
            avg_inv = (inv_open.base_amount + inv_close.base_amount) / Decimal("2")
            avg_inv_node = CalculationNode(
                node_id=_node_id("avg_inv", f"{open_p}..{target_period}", 1),
                operation="average_inventory",
                formula=f"({inv_open.base_amount} + {inv_close.base_amount}) / 2",
                depends_on_cells=(inv_open.cell_id, inv_close.cell_id),
                value=avg_inv,
                unit=inv_close.currency,
                period=f"{open_p}..{target_period}",
            )
            dio_val = Decimal("365") * avg_inv / cogs_mag
            dio_node = CalculationNode(
                node_id=_node_id("dio", target_period, 2),
                operation="dio",
                formula=f"365 * {avg_inv} / {cogs_mag}",
                depends_on_cells=(cogs.cell_id,),
                depends_on_nodes=(avg_inv_node.node_id,),
                value=dio_val,
                unit="days",
                period=target_period,
            )
            nodes.extend([avg_inv_node, dio_node])
            if op == "dio":
                return _finalize(dio_node, format_kind="days", currency=cogs.currency)

        if op in {"cash_conversion_cycle", "dso"}:
            assert rev and ar_open and ar_close
            if rev.base_amount == 0:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_revenue_denominator",))
            avg_ar = (ar_open.base_amount + ar_close.base_amount) / Decimal("2")
            avg_ar_node = CalculationNode(
                node_id=_node_id("avg_ar", f"{open_p}..{target_period}", 3),
                operation="average_accounts_receivable",
                formula=f"({ar_open.base_amount} + {ar_close.base_amount}) / 2",
                depends_on_cells=(ar_open.cell_id, ar_close.cell_id),
                value=avg_ar,
                unit=ar_close.currency,
                period=f"{open_p}..{target_period}",
            )
            dso_val = Decimal("365") * avg_ar / rev.base_amount
            dso_node = CalculationNode(
                node_id=_node_id("dso", target_period, 4),
                operation="dso",
                formula=f"365 * {avg_ar} / {rev.base_amount}",
                depends_on_cells=(rev.cell_id,),
                depends_on_nodes=(avg_ar_node.node_id,),
                value=dso_val,
                unit="days",
                period=target_period,
            )
            nodes.extend([avg_ar_node, dso_node])
            if op == "dso":
                return _finalize(dso_node, format_kind="days", currency=rev.currency)

        assert cogs and inv_open and inv_close and ap_open and ap_close and dio_node and dso_node
        cogs_mag = abs(cogs.base_amount)
        avg_ap = (ap_open.base_amount + ap_close.base_amount) / Decimal("2")
        purchases = cogs_mag + inv_close.base_amount - inv_open.base_amount
        if purchases == 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("zero_purchases_denominator",))
        avg_ap_node = CalculationNode(
            node_id=_node_id("avg_ap", f"{open_p}..{target_period}", 5),
            operation="average_accounts_payable",
            formula=f"({ap_open.base_amount} + {ap_close.base_amount}) / 2",
            depends_on_cells=(ap_open.cell_id, ap_close.cell_id),
            value=avg_ap,
            unit=ap_close.currency,
            period=f"{open_p}..{target_period}",
        )
        purch_node = CalculationNode(
            node_id=_node_id("estimated_purchases", target_period, 6),
            operation="estimated_purchases",
            formula=f"{cogs_mag} + {inv_close.base_amount} - {inv_open.base_amount}",
            depends_on_cells=(cogs.cell_id, inv_close.cell_id, inv_open.cell_id),
            value=purchases,
            unit=cogs.currency,
            period=target_period,
        )
        dpo_val = Decimal("365") * avg_ap / purchases
        dpo_node = CalculationNode(
            node_id=_node_id("dpo", target_period, 7),
            operation="dpo",
            formula=f"365 * {avg_ap} / {purchases}",
            depends_on_nodes=(avg_ap_node.node_id, purch_node.node_id),
            value=dpo_val,
            unit="days",
            period=target_period,
        )
        ccc_val = dio_node.value + dso_node.value - dpo_node.value
        ccc_node = CalculationNode(
            node_id=_node_id("cash_conversion_cycle", target_period, 8),
            operation="cash_conversion_cycle",
            formula=f"{dio_node.value} + {dso_node.value} - {dpo_node.value}",
            depends_on_nodes=(dio_node.node_id, dso_node.node_id, dpo_node.node_id),
            value=ccc_val,
            unit="days",
            period=target_period,
        )
        nodes.extend([avg_ap_node, purch_node, dpo_node, ccc_node])
        interp = (
            f"Component breakdown ({target_period}): "
            f"DIO = {dio_node.value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} days, "
            f"DSO = {dso_node.value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} days, "
            f"DPO = {dpo_node.value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} days; "
            f"CCC = DIO + DSO - DPO = {ccc_val.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)} days."
        )
        return _finalize(ccc_node, format_kind="days", interpretation=interp, currency=cogs.currency)

    return None


def execute_liquidity_and_cash_flow_op(ctx: _OpExecContext) -> OperationExecutionResult | None:
    for handler in (
        _exec_direct_amounts,
        _exec_working_capital_and_liquidity,
        _exec_cash_flow_and_payout,
        _exec_turnover_and_ccc,
    ):
        res = handler(ctx)
        if res is not None:
            return res
    return None
