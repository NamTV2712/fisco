"""Shared deterministic financial operation engine and calculation DAG (WP4).

Compiles standard financial operations into typed, exact-Decimal dependency
graphs backed by verified FinancialCell leaves. Preserves currency, scale,
sign, period, and consolidation scope through every intermediate step and
rounds ONLY the terminal rendered output according to the question's
PresentationContract.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.decision.financial_question_plan import FinancialQuestionPlan, PresentationContract
from src.ledger.evidence_ledger import EvidenceLedger
from src.ledger.models import (
    CalculationValidationStatus,
    DerivedCalculation,
    EvidenceRecord,
    EvidenceSourceType,
    EvidenceStatus,
    GeneratedClaim,
)
from src.retrieval.financial_cell_index import FinancialCell, FinancialCellIndex
from src.verification.models import (
    CitationStatus,
    ClaimAssessment,
    ClaimStatus,
    ResponseDisposition,
    VerificationResult,
)

OPERATION_ENGINE_VERSION = "fisco-operation-engine-v1"

_SCALE_FACTORS: dict[str, Decimal] = {
    "units": Decimal("1"),
    "unit": Decimal("1"),
    "thousands": Decimal("1000"),
    "thousand": Decimal("1000"),
    "millions": Decimal("1000000"),
    "million": Decimal("1000000"),
    "billions": Decimal("1000000000"),
    "billion": Decimal("1000000000"),
}


class CalculationNode(BaseModel):
    """One deterministic calculation step in the dependency DAG."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    node_id: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    formula: str = Field(min_length=1)
    depends_on_cells: tuple[str, ...] = ()
    depends_on_nodes: tuple[str, ...] = ()
    value: Decimal
    unit: str = Field(min_length=1)
    period: str | None = None
    note: str | None = None


class OperationExecutionResult(BaseModel):
    """Complete deterministic execution record for one FinancialQuestionPlan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    operation: str
    succeeded: bool
    failure_reasons: tuple[str, ...] = ()
    terminal_node_id: str | None = None
    terminal_value: Decimal | None = None
    terminal_unit: str | None = None
    formatted_result: str | None = None
    direction: Literal["increase", "decrease", "flat", "positive", "negative"] | None = None
    winner: str | None = None
    ties: tuple[str, ...] = ()
    methodology_disclosure: str | None = None
    interpretation: str | None = None
    limitations: tuple[str, ...] = ()
    cells: tuple[FinancialCell, ...] = ()
    nodes: tuple[CalculationNode, ...] = ()
    rendered_answer: str | None = None


def _node_id(operation: str, period: str | None, seq: int) -> str:
    raw = f"{OPERATION_ENGINE_VERSION}|{operation}|{period or ''}|{seq}".encode("utf-8")
    return "calc-" + hashlib.sha256(raw).hexdigest()[:10]


def _check_monetary_compatibility(cells: Sequence[FinancialCell]) -> str | None:
    if not cells:
        return "no_input_cells"
    currencies = {c.currency for c in cells if c.currency != "%"}
    if len(currencies) > 1:
        return f"incompatible_currencies:{','.join(sorted(currencies))}"
    bases = {c.consolidation_basis for c in cells}
    if len(bases) > 1:
        return f"incompatible_consolidation_basis:{','.join(sorted(bases))}"
    return None


def format_decimal_output(
    value: Decimal,
    *,
    format_kind: str,
    presentation: PresentationContract,
    currency: str = "USD",
    default_scale: str | None = None,
) -> str:
    """Format a terminal unrounded Decimal according to PresentationContract."""
    dec_places = presentation.decimal_places
    if format_kind == "percent":
        dp = 1 if dec_places is None else dec_places
        q = Decimal("1").scaleb(-dp)
        rounded = value.quantize(q, rounding=ROUND_HALF_UP)
        return f"{rounded:.{dp}f}%"
    if format_kind == "percentage_points":
        dp = 2 if dec_places is None else dec_places
        q = Decimal("1").scaleb(-dp)
        rounded = value.quantize(q, rounding=ROUND_HALF_UP)
        sign = "+" if rounded > 0 else ""
        return f"{sign}{rounded:.{dp}f} percentage points"
    if format_kind == "days":
        dp = 2 if dec_places is None else dec_places
        q = Decimal("1").scaleb(-dp)
        rounded = value.quantize(q, rounding=ROUND_HALF_UP)
        return f"{rounded:.{dp}f} days"
    if format_kind == "ratio":
        dp = 2 if dec_places is None else dec_places
        q = Decimal("1").scaleb(-dp)
        rounded = value.quantize(q, rounding=ROUND_HALF_UP)
        return f"{rounded:.{dp}f}"
    if format_kind == "amount":
        target_scale = (presentation.scale or default_scale or "millions").casefold()
        factor = _SCALE_FACTORS[target_scale]
        scaled = value / factor
        dp = max(2, -scaled.normalize().as_tuple().exponent) if dec_places is None else dec_places
        q = Decimal("1").scaleb(-dp)
        rounded = scaled.quantize(q, rounding=ROUND_HALF_UP)
        sym = "$" if currency == "USD" else f"{currency} "
        scale_word = "" if target_scale in {"unit", "units"} else f" {target_scale.rstrip('s')}"
        neg = "-" if rounded < 0 else ""
        return f"{neg}{sym}{abs(rounded):,.{dp}f}{scale_word}"
    return str(value)


def _pick_cell(
    index: FinancialCellIndex,
    metric: str,
    period: str | None,
    documents: Sequence[str],
    *,
    family: Literal["income_statement", "balance_sheet", "cash_flow_statement"] | None = None,
    prefer_attributable: bool = False,
) -> FinancialCell | None:
    hits = index.lookup(
        metric,
        period=period,
        documents=documents,
        statement_family=family,
        prefer_attributable=prefer_attributable,
    )
    return hits[0] if hits else None


def _render_grounded_answer(
    *,
    plan: FinancialQuestionPlan,
    formatted: str,
    nodes: Sequence[CalculationNode],
    cells: Sequence[FinancialCell],
    direction: str | None = None,
    methodology: str | None = None,
    interpretation: str | None = None,
    limitations: Sequence[str] = (),
) -> str:
    """Render concise, plan-driven final answer citing every source cell."""
    src_index = {c.cell_id: idx + 1 for idx, c in enumerate(cells)}
    parts: list[str] = []
    op_label = plan.operation.replace("_", " ")
    period_str = ", ".join(plan.periods) if plan.periods else ""
    lead_prefix = f"{plan.authorized_issuer or (plan.entity_names[0] if plan.entity_names else 'The issuer')}'s"
    if direction in {"increase", "decrease", "flat"} and plan.operation_category == "comparison":
        verb = {"increase": "increased", "decrease": "decreased", "flat": "remained flat"}[direction]
        lead_yes_no = ""
        low_q = plan.normalized_question.casefold()
        if low_q.startswith(("does ", "did ", "has ", "have ", "is ", "was ")):
            asks_improve = any(w in low_q for w in ("improv", "increas", "grow", "expand", "higher"))
            asks_decline = any(w in low_q for w in ("declin", "decreas", "deteriorat", "lower"))
            if asks_improve:
                lead_yes_no = "Yes. " if direction == "increase" else "No. "
            elif asks_decline:
                lead_yes_no = "Yes. " if direction == "decrease" else "No. "
        label = op_label.removesuffix(" change")
        parts.append(f"{lead_yes_no}{lead_prefix} {label} {verb} ({period_str}). Net change {formatted}.")
    elif period_str:
        parts.append(f"{lead_prefix} {period_str} {op_label} is {formatted}.")
    else:
        parts.append(f"{lead_prefix} {op_label} is {formatted}.")

    if plan.operation == "gross_margin_consistency":
        parts[0] = f"{lead_prefix} largest observed adjacent-year gross margin movement was {formatted}."
    if plan.operation == "cogs_margin":
        parts[0] = parts[0].replace("cogs margin", "cost of goods sold as a percentage of revenue")
    if plan.operation == "quick_ratio" and "healthy" in plan.normalized_question.lower():
        parts[0] = ("Yes, on this measure alone. " if nodes[-1].value >= 1 else "No, on this measure alone. ") + parts[0]
    if plan.operation == "common_dividends_paid":
        parts[0] = ("Yes. " if nodes[-1].value else "No. ") + f"Dividends paid to common shareholders in {period_str} totaled {formatted}."
    if plan.operation == "cash_balance_change":
        value = nodes[-1].value
        question = plan.normalized_question.lower()
        yes = value < 0 if re.search("decline|drop|decrease", question) else value > 0 if "increase" in question else value != 0
        movement = "decreased" if value < 0 else "increased" if value > 0 else "were unchanged"
        parts[0] = (("Yes. " if yes else "No. ") if question.startswith(("did ", "was ", "has ")) else "") + (
            f"{lead_prefix} cash and cash equivalents {movement} from {cells[0].fiscal_period} "
            f"to {cells[-1].fiscal_period} (net change {formatted}).")
    if plan.operation == "working_capital" and "positive" in plan.normalized_question.casefold():
        parts[0] = ("Yes. " if nodes[-1].value > 0 else "No. ") + parts[0]
        parts.append("This balance measures short-term coverage at the reporting date. "
                     "It excludes future operating cash flows and available financing.")
    if interpretation:
        parts.append(interpretation)
    if methodology:
        parts.append(f"Methodology: {methodology}")

    # Transparent arithmetic & cell provenance
    cell_lines = [
        f"{c.row_label} ({c.fiscal_period}): {c.printed_value} ({c.currency} {c.scale}) [Source {src_index[c.cell_id]}]"
        for c in cells
    ]
    if cell_lines:
        parts.append("Supporting figures: " + "; ".join(cell_lines) + ".")
    if nodes:
        terminal = nodes[-1]
        formula = re.sub(r"\d+(?:\.\d+)?[Ee][+-]?\d+", lambda m: format(Decimal(m[0]), "f"), terminal.formula)
        formula = re.sub(r"\d+\.\d{7,}", lambda m: format(Decimal(m[0]), ".6f"), formula)
        if terminal.unit in {"USD", "EUR", "GBP"}:
            formula += f" {terminal.unit} in base units"
        parts.append(f"Calculation: {formula} = {formatted}.")
    if limitations:
        parts.append("Limitations: " + " ".join(limitations))
    return "\n".join(parts)


def execute_financial_operation(
    plan: FinancialQuestionPlan,
    index: FinancialCellIndex,
    authorized_documents: Sequence[str],
) -> OperationExecutionResult:
    """Execute a supported financial operation deterministically from verified FinancialCells."""
    op = plan.operation
    docs = tuple(authorized_documents)
    if not docs:
        return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("no_authorized_documents",))

    cells: list[FinancialCell] = []
    nodes: list[CalculationNode] = []

    def _add_cell(c: FinancialCell | None, missing_tag: str, missing: list[str]) -> FinancialCell | None:
        if c is None:
            missing.append(missing_tag)
            return None
        if all(existing.cell_id != c.cell_id for existing in cells):
            cells.append(c)
        return c

    def _finalize(
        terminal: CalculationNode,
        *,
        format_kind: str,
        direction: Literal["increase", "decrease", "flat", "positive", "negative"] | None = None,
        methodology: str | None = None,
        interpretation: str | None = None,
        limitations: tuple[str, ...] = (),
        currency: str = "USD",
        default_scale: str | None = None,
    ) -> OperationExecutionResult:
        compat_err = _check_monetary_compatibility(cells)
        if compat_err:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=(compat_err,))
        formatted = format_decimal_output(
            terminal.value,
            format_kind=format_kind,
            presentation=(plan.presentation.model_copy(update={"decimal_places": 2})
                          if op == "cogs_margin" and plan.presentation.decimal_places is None else plan.presentation),
            currency=currency,
            default_scale=default_scale,
        )
        answer = _render_grounded_answer(
            plan=plan,
            formatted=formatted,
            nodes=nodes,
            cells=cells,
            direction=direction,
            methodology=methodology,
            interpretation=interpretation,
            limitations=limitations,
        )
        return OperationExecutionResult(
            operation=op,
            succeeded=True,
            terminal_node_id=terminal.node_id,
            terminal_value=terminal.value,
            terminal_unit=terminal.unit,
            formatted_result=formatted,
            direction=direction,
            methodology_disclosure=methodology,
            interpretation=interpretation,
            limitations=limitations,
            cells=tuple(cells),
            nodes=tuple(nodes),
            rendered_answer=answer,
        )

    missing: list[str] = []
    target_period = plan.periods[-1] if plan.periods else None

    if op in {"segment_revenue_growth", "domestic_category_revenue", "business_line_max_income",
              "business_line_min_revenue", "quarterly_earnings_margin_change"}:
        from src.retrieval.comparative_tables import comparative_cells
        from src.runtime.segment_comparison import DimensionCell, compute_segment_growth_ranking

        block = comparative_cells(index, docs, plan)
        if not block:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_comparative_block",))
        if op != "quarterly_earnings_margin_change":
            cells.extend(block)
            if op == "segment_revenue_growth":
                prior_period, current_period = sorted(plan.periods)
                dimensions = [DimensionCell(label=c.dimension, dimension_kind="business_line",
                              value=c.base_amount, period=c.fiscal_period, metric=c.canonical_metric,
                              scale="units", document_id=c.document_id, page_1based=c.page_1based)
                              for c in cells]
                ranking = compute_segment_growth_ranking(dimensions, dimensions, current_period=current_period,
                    prior_period=prior_period, metric="revenue", exclude_labels=plan.exclusions)
                if not ranking.succeeded or len(ranking.excluded_candidates) != len(plan.exclusions):
                    return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("incomplete_universe",))
                value = ranking.winning_value
                explanation = "Highest proportional sales growth: " + ", ".join(ranking.winners) + ". "
                if ranking.excluded_candidates:
                    explanation += "Excluded " + ", ".join(ranking.excluded_candidates) + ". "
                explanation += "Comparable growth rates: " + ", ".join(
                    f"{name} {rate:.2f}%" for name,rate,_ in ranking.ordered_candidates) + "."
                formula = "maximum of (current sales - prior sales) / prior sales * 100 across eligible segments"
                unit = "%"
            else:
                minimum = op == "business_line_min_revenue"
                if len({c.dimension for c in cells}) != len(cells) or len(cells) < 2:
                    return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("ambiguous_members",))
                value = (min if minimum else max)(c.base_amount for c in cells)
                winners = ", ".join(c.dimension for c in cells if c.base_amount == value)
                scope = ("domestic product categories by absolute revenue" if op.startswith("domestic")
                         else "reportable business lines, excluding separate corporate and reconciliation entries")
                explanation = f"{winners} ranked {'lowest' if minimum else 'highest'} among {scope}."
                formula = ("min" if minimum else "max") + "(" + ", ".join(str(c.base_amount) for c in cells) + ")"
                unit = "USD"
            node = CalculationNode(node_id=_node_id(op,target_period,1),operation=op,
                formula=formula,depends_on_cells=tuple(c.cell_id for c in cells),value=value,unit=unit,
                period=" to ".join(plan.periods))
            nodes.append(node)
            return _finalize(node, format_kind=plan.presentation.format_kind,
                             interpretation=explanation, default_scale="millions")

    if op == "operating_income_growth":
        if len(plan.periods) != 2 or not all(re.fullmatch(r"FY\d{4}", p) for p in plan.periods):
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("annual_pair_required",))
        for period in sorted(plan.periods):
            hit = _pick_cell(index, "operating_income", period, docs, family="income_statement")
            if hit is None:
                return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_operating_income",))
            cells.append(hit)
        prior, current = (c.base_amount for c in cells)
        if prior <= 0:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("nonpositive_growth_base",))
        node = CalculationNode(node_id=_node_id(op, cells[-1].fiscal_period, 1), operation=op,
            formula=f"({current} - {prior}) / {prior} * 100",
            depends_on_cells=tuple(c.cell_id for c in cells), value=(current - prior) / prior * 100,
            unit="%", period=" to ".join(c.fiscal_period for c in cells))
        nodes.append(node)
        return _finalize(node, format_kind="percent")

    if op in {"inventory_amount", "common_dividends_paid", "operating_cash_flow_amount", "cash_balance_change"}:
        change = op == "cash_balance_change"
        payment = op == "common_dividends_paid"
        metric = "cash_and_equivalents" if change else "dividends" if payment else "operating_cash_flow"
        if op == "inventory_amount":
            metric = "net_inventory"
        family = "balance_sheet" if change or op == "inventory_amount" else "cash_flow_statement"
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
            cells.sort(key=lambda c: c.period_end)
        value = cells[-1].base_amount
        formula = str(value)
        if change:
            formula += f" - {cells[0].base_amount}"
            value -= cells[0].base_amount
        if payment:
            formula = f"abs({value})"
            value = abs(value)
        node = CalculationNode(node_id=_node_id(op, target_period, 1), operation=op, formula=formula,
            depends_on_cells=tuple(c.cell_id for c in cells), value=value, unit=cells[0].currency,
            period=" to ".join(c.fiscal_period for c in cells))
        nodes.append(node)
        return _finalize(node, format_kind="amount", currency=cells[0].currency, default_scale=cells[0].scale)

    # 1. Operating cash flow ratio = OCF / Current Liabilities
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

    # 3. Working capital = Current Assets - Current Liabilities
    if op == "working_capital":
        ca = _add_cell(_pick_cell(index, "current_assets", target_period, docs, family="balance_sheet"), "missing_current_assets", missing)
        cl = _add_cell(_pick_cell(index, "current_liabilities", target_period, docs, family="balance_sheet"), "missing_current_liabilities", missing)
        if missing or ca is None or cl is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
        val = ca.base_amount - cl.base_amount
        node = CalculationNode(
            node_id=_node_id(op, target_period, 1),
            operation=op,
            formula=f"{ca.base_amount} - {cl.base_amount}",
            depends_on_cells=(ca.cell_id, cl.cell_id),
            value=val,
            unit=ca.currency,
            period=target_period,
        )
        nodes.append(node)
        return _finalize(node, format_kind="amount", currency=ca.currency, default_scale=ca.scale)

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

    # 5. D&A margin = cash-flow D&A / revenue * 100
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
            interp = (
                f"FCF conversion changed from {per_nodes[0].value.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}% ({periods[0]}) "
                f"to {per_nodes[-1].value.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}% ({periods[-1]})."
            )
            return _finalize(delta_node, format_kind="percentage_points", direction=direction, interpretation=interp)
        return _finalize(per_nodes[0], format_kind="percent")

    # 7. Inventory turnover = COGS / average(opening_inv, closing_inv)
    if op == "inventory_turnover":
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        cogs = _add_cell(_pick_cell(index, "cost_of_revenue", target_period, docs, family="income_statement"), "missing_cogs", missing)
        inv_open = _add_cell(_pick_cell(index, "net_inventory", open_p, docs, family="balance_sheet"), f"missing_inventory_{open_p}", missing)
        inv_close = _add_cell(_pick_cell(index, "net_inventory", target_period, docs, family="balance_sheet"), f"missing_inventory_{target_period}", missing)
        if missing or cogs is None or inv_open is None or inv_close is None:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=tuple(missing))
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
        turn = cogs.base_amount / avg_inv
        turn_node = CalculationNode(
            node_id=_node_id(op, target_period, 2),
            operation=op,
            formula=f"{cogs.base_amount} / {avg_inv}",
            depends_on_cells=(cogs.cell_id,),
            depends_on_nodes=(avg_node.node_id,),
            value=turn,
            unit="ratio",
            period=target_period,
        )
        nodes.append(turn_node)
        return _finalize(turn_node, format_kind="ratio", currency=cogs.currency)

    # 8. ROA = Net Income / average(opening_assets, closing_assets)
    if op == "roa":
        if not target_period or not plan.opening_periods:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_opening_or_target_period",))
        open_p = plan.opening_periods[0]
        ni = _add_cell(_pick_cell(index, "net_income", target_period, docs, family="income_statement", prefer_attributable=True), "missing_net_income", missing)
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
        basis_note = (
            f"Used {ni.row_label} ({ni.canonical_metric}) divided by average total assets ({open_p} and {target_period})."
        )
        return _finalize(roa_node, format_kind="percent" if wants_pct else "ratio", methodology=basis_note, currency=ni.currency)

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

    # 10. DPO = 365 * avg(AP) / (COGS + closing_inv - opening_inv)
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
        avg_ap = (ap_open.base_amount + ap_close.base_amount) / Decimal("2")
        purchases = cogs.base_amount + inv_close.base_amount - inv_open.base_amount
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
            formula=f"{cogs.base_amount} + {inv_close.base_amount} - {inv_open.base_amount}",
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

    # 11. Unadjusted EBITDA, EBITDA less CapEx, EBITDA margin, and Mean annual EBITDA margin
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

    # 12. Operating / Gross / Net Margin, Mean Annual Margin, and Margin Change (pp)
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
                num, rev = by_metric[num_metric], by_metric["revenue"]
                cells.extend((num,rev))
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
            limits = re.findall(r"(\d+(?:\.\d+)?)\s*%",plan.normalized_question)
            pairs = [(a,b) for a,b in zip(per_nodes,per_nodes[1:]) if int(b.period[-4:])-int(a.period[-4:])==1]
            if len(limits)!=1 or len(pairs)<2:
                return OperationExecutionResult(operation=op,succeeded=False,failure_reasons=("insufficient_history",))
            limit = Decimal(limits[0])
            change = max(abs(b.value-a.value) for a,b in pairs)
            terminal = CalculationNode(node_id=_node_id(op,periods[-1],99),operation=op,
                formula="max(" + ", ".join(f"abs({b.value} - {a.value})" for a,b in pairs) + ")",
                depends_on_nodes=tuple(n.node_id for n in per_nodes),value=change,unit="pp",
                period=f"{periods[0]} to {periods[-1]}")
            nodes.append(terminal)
            answer = ("Yes" if change<=limit else "No") + f", using a {limit} percentage point threshold for adjacent fiscal years. "
            answer += "Gross profit divided by revenue measures the share retained after cost of sales. "
            answer += ", ".join(f"{n.period} {n.value:.2f}%" for n in per_nodes) + "."
            if len(pairs)<len(periods)-1:
                answer += " Missing years are excluded and no comparison spans a gap."
            return _finalize(terminal,format_kind="percentage_points",interpretation=answer)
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
            direction = "increase" if diff > 0 else ("decrease" if diff < 0 else "flat")
            return _finalize(diff_node, format_kind="percentage_points", direction=direction,
                             interpretation="Margins: " + ", ".join(f"{n.period} {n.value:.2f}%" for n in per_nodes) + ".")
        return _finalize(per_nodes[-1], format_kind="percent")

    # 13. Signed cash-flow category ranking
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
            interpretation=f"{', '.join(winners)} generated the {'least' if wants_least else 'most'} cash flow at {formatted}.",
            currency=win_cell.currency,
            default_scale=win_cell.scale,
        )
        return res.model_copy(update={"winner": winners[0], "ties": winners if len(winners) > 1 else ()})

    return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=(f"operation_not_implemented_in_engine:{op}",))


def compute_remaining_expected_cost(
    estimated_total: Decimal,
    percent_incurred: Decimal,
    *,
    currency: str = "USD",
    scale: str = "millions",
    presentation: PresentationContract | None = None,
) -> OperationExecutionResult:
    """Deterministic helper for remaining expected cost = total * (1 - pct_incurred / 100)."""
    if not (Decimal("0") <= percent_incurred <= Decimal("100")):
        return OperationExecutionResult(
            operation="remaining_expected_cost",
            succeeded=False,
            failure_reasons=("invalid_percentage_incurred",),
        )
    remaining_prop = (Decimal("100") - percent_incurred) / Decimal("100")
    remaining = estimated_total * remaining_prop
    node = CalculationNode(
        node_id=_node_id("remaining_expected_cost", None, 1),
        operation="remaining_expected_cost",
        formula=f"{estimated_total} * (1 - {percent_incurred}/100)",
        value=remaining,
        unit=currency,
    )
    pres = presentation or PresentationContract(decimal_places=0, scale=scale, currency=currency, format_kind="amount")
    factor = _SCALE_FACTORS.get(scale.casefold(), Decimal("1"))
    formatted = format_decimal_output(
        remaining * factor, format_kind="amount", presentation=pres, currency=currency, default_scale=scale
    )
    return OperationExecutionResult(
        operation="remaining_expected_cost",
        succeeded=True,
        terminal_node_id=node.node_id,
        terminal_value=remaining,
        terminal_unit=currency,
        formatted_result=formatted,
        interpretation=(
            f"Approximately {formatted} in estimated costs remain to be incurred "
            f"(computed as {remaining_prop * 100:.0f}% of the estimated total). "
            "Note: remaining estimated accounting/separation costs are distinct from actual future cash payment timing."
        ),
        nodes=(node,),
    )


def compute_signed_interest_coverage(
    ebit: Decimal,
    interest_expense: Decimal,
    *,
    presentation: PresentationContract | None = None,
) -> OperationExecutionResult:
    """Deterministic signed interest coverage — preserves negative ratios, never silently replaces with zero."""
    if interest_expense == 0:
        return OperationExecutionResult(
            operation="interest_coverage",
            succeeded=False,
            failure_reasons=("zero_denominator",),
        )
    ratio = ebit / abs(interest_expense)
    node = CalculationNode(
        node_id=_node_id("interest_coverage", None, 1),
        operation="interest_coverage",
        formula=f"{ebit} / abs({interest_expense})",
        value=ratio,
        unit="ratio",
    )
    pres = presentation or PresentationContract(decimal_places=2, format_kind="ratio")
    formatted = format_decimal_output(ratio, format_kind="ratio", presentation=pres) + "x"
    interp = (
        f"Interest coverage is negative ({formatted}), indicating operating earnings do not cover interest expense."
        if ratio < 0
        else f"Operating earnings cover interest expense by {formatted}."
    )
    return OperationExecutionResult(
        operation="interest_coverage",
        succeeded=True,
        terminal_node_id=node.node_id,
        terminal_value=ratio,
        terminal_unit="ratio",
        formatted_result=formatted,
        direction="negative" if ratio < 0 else "positive",
        interpretation=interp,
        nodes=(node,),
    )


def record_operation_to_ledger(
    result: OperationExecutionResult,
    *,
    plan: FinancialQuestionPlan,
    ledger: EvidenceLedger,
    request_id: str,
) -> tuple[str, VerificationResult, tuple[str, ...]]:
    """Record a deterministic OperationExecutionResult into EvidenceLedger and return (answer, verification, citation_ids)."""
    if not result.succeeded or not result.rendered_answer:
        raise ValueError("Cannot record an unsuccessful operation result to ledger")
    company = plan.authorized_issuer or (plan.entity_names[0] if plan.entity_names else None)
    ev_by_cell: dict[str, str] = {}
    citation_ids: list[str] = []
    for cell in result.cells:
        pdf_sha = cell.pdf_sha256 if (cell.pdf_sha256 and cell.pdf_sha256.startswith("sha256:") and len(cell.pdf_sha256) == 71) else None
        rec = EvidenceRecord.from_source(
            request_id=request_id,
            document_id=cell.document_id,
            company=company,
            fiscal_period=cell.fiscal_period,
            original_scale=cell.scale,
            table_row=cell.row_index,
            table_column=cell.column_index,
            table_title=cell.table_title,
            table_column_header=cell.header_evidence,
            table_cell_id=cell.cell_id,
            row_label=cell.row_label,
            page=cell.page_1based,
            pdf_sha256=pdf_sha,
            page_text_span=cell.normalized_span or cell.raw_span,
            metric=cell.canonical_metric,
            metric_id=cell.canonical_metric,
            raw_value=cell.printed_value,
            normalized_value=str(cell.base_amount),
            unit=cell.currency,
            currency=cell.currency,
            source_type=EvidenceSourceType.TABLE_EVIDENCE,
            retrieval_method="financial_cell_index",
            discovered_by=("financial_operation_engine",),
            evidence_status=EvidenceStatus.CURRENT,
        )
        ledger.add_evidence(rec)
        ev_by_cell[cell.cell_id] = rec.evidence_id
        citation_ids.append(rec.evidence_id)

    calc_by_node: dict[str, str] = {}
    all_ev_ids = tuple(citation_ids)
    cell_by_ev = {ev_by_cell[c.cell_id]: c for c in result.cells}
    currency = next((c.currency for c in result.cells if c.currency != "%"), "USD")
    if not result.nodes or result.nodes[-1].node_id != result.terminal_node_id:
        raise ValueError("Missing terminal calculation")
    leaves = {}
    for node in result.nodes:
        if node.node_id in leaves or any(n not in leaves for n in node.depends_on_nodes):
            raise ValueError("Invalid calculation dependency order")
        dep_ev = tuple(dict.fromkeys([ev_by_cell[cid] for cid in node.depends_on_cells] +
                                      [e for n in node.depends_on_nodes for e in leaves[n]]))
        if not dep_ev or not node.value.is_finite():
            raise ValueError("Invalid calculation or missing inputs")
        leaves[node.node_id] = dep_ev
        norm_in = tuple(str(cell_by_ev[eid].base_amount) for eid in dep_ev)
        dep_calcs = tuple(sorted({calc_by_node[nid] for nid in node.depends_on_nodes if nid in calc_by_node}))
        calc = DerivedCalculation.create(
            request_id=request_id,
            operation=node.operation,
            formula=node.formula,
            input_evidence_ids=dep_ev,
            normalized_inputs=norm_in,
            result=node.value,
            metric_id=node.operation,
            company=company,
            fiscal_period=node.period,
            unit=node.unit,
            currency=currency,
            rounding_policy=f"ROUND_HALF_UP:{plan.presentation.decimal_places}",
            validation_status=CalculationValidationStatus.VALID,
            depends_on_calculation_ids=dep_calcs,
            discovered_by=("financial_operation_engine",),
        )
        ledger.add_calculation(calc)
        calc_by_node[node.node_id] = calc.calculation_id

    terminal_calc_id = calc_by_node.get(result.terminal_node_id or "")
    claims: list[ClaimAssessment] = []
    for idx, cell in enumerate(result.cells, start=1):
        ev_id = ev_by_cell[cell.cell_id]
        claim_id = f"claim_{idx}"
        stmt = f"{cell.row_label} ({cell.fiscal_period}): {cell.printed_value} ({cell.currency} {cell.scale}) [Source {idx}]"
        ledger.add_claim(
            GeneratedClaim(
                claim_id=claim_id,
                request_id=request_id,
                claim_text=stmt,
                claim_type="financial_fact",
                supporting_evidence_ids=(ev_id,),
                cited_evidence_ids=(ev_id,),
                verification_status=ClaimStatus.SUPPORTED,
            )
        )
        claims.append(
            ClaimAssessment(
                claim_id=claim_id,
                claim_type="financial_fact",
                statement=stmt,
                status=ClaimStatus.SUPPORTED,
                citation_status=CitationStatus.VALID,
                citations=(idx,),
                supported_values=(cell.printed_value,),
                evidence_ids=(ev_id,),
                supporting_evidence_ids=(ev_id,),
                reason_codes=("verified_financial_cell",),
            )
        )
    all_cit_nums = tuple(range(1, len(result.cells) + 1))
    sorted_ev_ids = tuple(sorted(set(all_ev_ids)))
    calc_claim_id = f"claim_{len(result.cells) + 1}"
    calc_stmt = "\n".join(line for line in result.rendered_answer.splitlines() if not line.startswith("Supporting figures:"))
    ledger.add_claim(
        GeneratedClaim(
            claim_id=calc_claim_id,
            request_id=request_id,
            claim_text=calc_stmt,
            claim_type="calculation",
            supporting_evidence_ids=sorted_ev_ids,
            cited_evidence_ids=sorted_ev_ids,
            calculation_id=terminal_calc_id,
            verification_status=ClaimStatus.SUPPORTED,
        )
    )
    calc_reasons = ("verified_operation_dag", f"calculation_id:{terminal_calc_id}") if terminal_calc_id else ("verified_operation_dag",)
    claims.append(
        ClaimAssessment(
            claim_id=calc_claim_id,
            claim_type="calculation",
            statement=calc_stmt,
            status=ClaimStatus.SUPPORTED,
            citation_status=CitationStatus.VALID,
            citations=all_cit_nums,
            supported_values=(result.formatted_result or str(result.terminal_value),),
            evidence_ids=sorted_ev_ids,
            supporting_evidence_ids=sorted_ev_ids,
            reason_codes=calc_reasons,
        )
    )
    verification = VerificationResult(
        disposition=ResponseDisposition.VERIFIED,
        claims=tuple(claims),
        reason_codes=("deterministic_operation_engine_verified",),
        valid_citation_count=len(all_ev_ids),
        invalid_citation_count=0,
        supported_claim_count=len(claims),
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    ledger.add_verification(verification, verifier_id="financial_operation_engine", verifier_version=OPERATION_ENGINE_VERSION)
    return "\n".join(c.statement for c in claims), verification, tuple(citation_ids)
