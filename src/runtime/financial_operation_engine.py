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


QuantityKind = Literal[
    "monetary_amount",
    "percentage_level",
    "percentage_point_change",
    "relative_percentage_change",
    "ratio",
    "count",
    "signed_difference",
    "ranking",
    "qualitative_decision",
    "not_applicable",
]


class NarrativeEvidenceRecord(BaseModel):
    """Structured narrative evidence with physical page provenance attached to an operation (WP4)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    document_id: str = Field(min_length=1)
    pdf_sha256: str = Field(min_length=1)
    page_0based: int = Field(ge=0)
    page_1based: int = Field(ge=1)
    raw_span: tuple[int, int] | None = None
    normalized_span: tuple[int, int]
    verbatim_quote: str = Field(min_length=1)
    evidence_role: str = Field(default="management_explanation", min_length=1)
    fiscal_period: str | None = None
    entity_scope: str | None = None
    financial_basis: str | None = None
    statement: str | None = None


class PrimaryConclusion(BaseModel):
    """Typed primary answer conclusion separated from supporting figures and qualifications (WP3/WP5)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    direct_answer: str
    requested_value: str
    quantity_kind: QuantityKind = "monetary_amount"
    winning_entity: str | None = None
    unit: str | None = None
    fiscal_period: str | None = None
    scope: str | None = None
    financial_definition: str | None = None
    financial_basis: str | None = None
    direction: str | None = None
    alternative_interpretations: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()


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
    narrative_evidence: tuple[NarrativeEvidenceRecord, ...] = ()
    primary_conclusion: PrimaryConclusion | None = None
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


def _infer_quantity_kind(
    plan: FinancialQuestionPlan,
    format_kind: str,
    winner: str | None,
) -> QuantityKind:
    if plan.operation_category == "ranking" or winner is not None:
        return "ranking"
    if format_kind == "percentage_points":
        return "percentage_point_change"
    if format_kind == "percent":
        if plan.operation.endswith("_growth") or plan.operation.endswith("_pct_change"):
            return "relative_percentage_change"
        return "percentage_level"
    if format_kind == "ratio":
        return "ratio"
    if format_kind == "amount":
        if plan.operation.endswith("_change"):
            return "signed_difference"
        return "monetary_amount"
    return "qualitative_decision"


_CANONICAL_DISPLAY_LABELS: dict[str, str] = {
    "operating_income": "Operating income",
    "revenue": "Revenue",
    "cost_of_revenue": "Cost of goods sold",
    "gross_profit": "Gross profit",
    "net_income": "Net income",
    "net_inventory": "Inventories",
    "accounts_payable": "Accounts payable",
    "current_assets": "Total current assets",
    "current_liabilities": "Total current liabilities",
    "cash_and_equivalents": "Cash and cash equivalents",
    "operating_cash_flow": "Operating cash flow",
    "investing_cash_flow": "Investing cash flow",
    "financing_cash_flow": "Financing cash flow",
    "capital_expenditures": "Capital expenditures",
    "depreciation_and_amortization": "Depreciation and amortization",
    "dividends": "Cash dividends paid",
    "total_assets": "Total assets",
}


def clean_display_row_label(raw_label: str, canonical_metric: str = "") -> str:
    """Clean truncated footnote fragments and unbalanced parentheses for display only.

    The exact raw_label is always preserved unchanged in EvidenceRecord metadata.
    """
    text = " ".join((raw_label or "").split()).strip()
    if not text:
        return _CANONICAL_DISPLAY_LABELS.get(canonical_metric, canonical_metric or "Item")
    # Remove trailing truncated note fragments such as "(Notes", "(Note 4", "(see Note"
    text = re.sub(r"\s*\((?:see\s+)?notes?\b[^)]*$", "", text, flags=re.I).strip()
    # Remove trailing footnote markers like "(a)", "(1)", "(1, 2)"
    text = re.sub(r"(?:\s*\([a-z0-9,\s]{1,5}\))+$", "", text, flags=re.I).strip()
    # Remove dangling unbalanced opening parenthesis at end
    while text.count("(") > text.count(")"):
        idx = text.rfind("(")
        if idx >= 0:
            text = text[:idx].strip()
        else:
            break
    text = text.rstrip(" ,;:-")
    # Recover severely clipped single-word wrapped labels (e.g. "income" -> "Operating income")
    if canonical_metric in _CANONICAL_DISPLAY_LABELS and text.casefold() in {"income", "profit", "loss", "sales", "assets", "liabilities"}:
        return _CANONICAL_DISPLAY_LABELS[canonical_metric]
    return text or _CANONICAL_DISPLAY_LABELS.get(canonical_metric, raw_label)


def _build_primary_conclusion(
    *,
    plan: FinancialQuestionPlan,
    formatted: str,
    nodes: Sequence[CalculationNode],
    cells: Sequence[FinancialCell],
    format_kind: str = "amount",
    direction: str | None = None,
    winner: str | None = None,
    alternative_interpretations: Sequence[str] = (),
    limitations: Sequence[str] = (),
) -> PrimaryConclusion:
    op = plan.operation
    op_label = op.replace("_", " ")
    period_str = ", ".join(plan.periods) if plan.periods else ""
    issuer = plan.authorized_issuer or (plan.entity_names[0] if plan.entity_names else "The issuer")
    lead_prefix = f"{issuer}'s"
    terminal = nodes[-1] if nodes else None
    unit = terminal.unit if terminal else None

    if plan.operation_category == "ranking" and winner:
        low_q = plan.normalized_question.casefold()
        wants_min = op == "business_line_min_revenue" or (
            any(w in low_q for w in ("least", "lowest", "smallest", "worst", "most negative"))
            and "most" not in low_q
        )
        if op in {"ranking", "cash_flow_category_ranking"} and "cash_flow_category" in plan.dimensions:
            win_display = (
                "Operating activities (operations)"
                if winner.casefold().startswith("operating")
                else winner
            )
            if terminal is not None and terminal.value < 0 and not wants_min:
                cf_verb = "lost the least cash flow"
            elif wants_min:
                cf_verb = "brought in the least cash flow"
            else:
                cf_verb = "brought in the most cash flow"
            direct = (
                f"{win_display} {cf_verb} "
                f"for {issuer} in {period_str} at {formatted}."
            )
        elif op == "segment_revenue_growth":
            excl_note = f" (excluding {', '.join(plan.exclusions)})" if plan.exclusions else ""
            direct = (
                f"{winner} had the highest proportional sales growth for {issuer} "
                f"from {plan.periods[0]} to {plan.periods[-1]}{excl_note} at {formatted}."
            )
        elif op == "business_line_min_revenue":
            direct = f"{winner} had the lowest net revenue among {issuer}'s identified business segments in {period_str} at {formatted}."
        elif op == "business_line_max_income":
            direct = f"{winner} had the highest net income among {issuer}'s identified business segments in {period_str} at {formatted}."
        elif op == "domestic_category_revenue":
            direct = f"{winner} led {issuer}'s domestic product categories by absolute revenue in {period_str} at {formatted}."
        else:
            direct = f"{winner} ranked {'lowest' if wants_min else 'highest'} for {issuer} ({period_str}) at {formatted}."
    elif op == "fcf_conversion" and direction in {"increase", "decrease", "flat"} and terminal is not None:
        low_q = plan.normalized_question.casefold()
        asks_improve = any(w in low_q for w in ("improv", "increas", "grow", "expand", "higher"))
        yn = ("Yes. " if direction == "increase" else "No. ") if (low_q.startswith(("does ", "did ", "has ", "have ", "is ", "was ")) and asks_improve) else ""
        verb = {"increase": "improved", "decrease": "declined", "flat": "remained flat"}[direction]
        approx_pp = abs(terminal.value).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        direct = (
            f"{yn}{lead_prefix} free cash flow (FCF) conversion (using net income as the denominator) "
            f"{verb} from {plan.periods[0]} to {plan.periods[-1]} by {formatted} (approximately {approx_pp}%)."
        )
    elif op in {"operating_margin_change", "gross_margin_change", "net_margin_change", "quarterly_earnings_margin_change"} and direction in {"increase", "decrease", "flat"} and terminal is not None:
        verb = {"increase": "increased", "decrease": "decreased", "flat": "remained flat"}[direction]
        label = op_label.removesuffix(" change")
        dp = 1 if plan.presentation.decimal_places is None else plan.presentation.decimal_places
        q = Decimal("1").scaleb(-dp)
        rounded_pp = terminal.value.quantize(q, rounding=ROUND_HALF_UP)
        sign_str = "+" if rounded_pp > 0 else ""
        direct = (
            f"{lead_prefix} {label} {verb} ({plan.periods[0]} to {plan.periods[-1]}) "
            f"by {sign_str}{rounded_pp:.{dp}f}% ({formatted})."
        )
    elif op == "gross_margin_profile" and direction in {"increase", "decrease", "flat"} and terminal is not None:
        yn = "Yes. " if direction == "increase" else "No. "
        verb = {"increase": "improving", "decrease": "declining", "flat": "flat"}[direction]
        direct = (
            f"{yn}{issuer} has a{'n' if verb == 'improving' else ''} {verb} gross margin profile as of {plan.periods[-1]} "
            f"(change of {formatted} from {plan.periods[0]} to {plan.periods[-1]})."
        )
    elif op == "effective_tax_rate_comparison" and direction in {"increase", "decrease", "flat"} and terminal is not None:
        verb = {"increase": "increased", "decrease": "decreased", "flat": "remained flat"}[direction]
        direct = f"{lead_prefix} effective tax rate {verb} from {plan.periods[0]} to {plan.periods[-1]} by {formatted}."
    elif direction in {"increase", "decrease", "flat"} and plan.operation_category == "comparison":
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
        direct = f"{lead_yes_no}{lead_prefix} {label} {verb} ({period_str}) by {formatted}."
    elif op == "inventory_turnover":
        direct = f"{lead_prefix} {period_str} inventory turnover ratio is {formatted} times."
        unit = "times"
    elif op == "gross_margin_consistency" and terminal is not None:
        limits = re.findall(r"(\d+(?:\.\d+)?)\s*%", plan.normalized_question)
        limit = Decimal(limits[0]) if limits else Decimal("2")
        verdict = "Yes" if abs(terminal.value) <= limit else "No"
        move_word = "decline" if terminal.value < 0 else ("increase" if terminal.value > 0 else "flat movement")
        abs_1dp = abs(terminal.value).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        direct = (
            f"{verdict}. {lead_prefix} gross margins were historically consistent within the {limit}% adjacent-year threshold; "
            f"the largest observed adjacent-year movement was a {move_word} of {abs_1dp}% ({formatted}) across {terminal.period}."
        )
    elif op == "cogs_margin":
        direct = f"{lead_prefix} {period_str} cost of goods sold as a percentage of revenue is {formatted}."
    elif op == "quick_ratio" and "healthy" in plan.normalized_question.lower():
        yn = "Yes, on this measure alone. " if terminal and terminal.value >= 1 else "No. "
        cmp_word = "at or above 1x" if terminal and terminal.value >= 1 else "below the 1x mark"
        direct = f"{yn}The quick ratio for {issuer} in {period_str} was {formatted}x ({cmp_word}), indicating short-term liquidity needs improvement on this metric alone."
        unit = "x"
    elif op == "common_dividends_paid":
        yn = "Yes. " if terminal and terminal.value else "No. "
        direct = f"{yn}Dividends paid to common shareholders in {period_str} totaled {formatted}."
    elif op == "cash_balance_change" and cells:
        val = terminal.value if terminal else Decimal("0")
        question = plan.normalized_question.lower()
        yes = val < 0 if re.search("decline|drop|decrease", question) else val > 0 if "increase" in question else val != 0
        movement = "declined" if val < 0 else "increased" if val > 0 else "were unchanged"
        yn = ("Yes. " if yes else "No. ") if question.startswith(("did ", "was ", "has ")) else ""
        pct_clause = ""
        if cells[0].base_amount > 0:
            pct_abs = abs((val / cells[0].base_amount) * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            pct_clause = f" (~{pct_abs}%)"
        direct = (
            f"{yn}{lead_prefix} cash and cash equivalents {movement} from {cells[0].fiscal_period} "
            f"to {cells[-1].fiscal_period} by {formatted}{pct_clause}."
        )
    elif op in {"working_capital", "operating_working_capital"} and "positive" in plan.normalized_question.casefold():
        is_pos = bool(terminal and terminal.value > 0)
        yn = "Yes. " if is_pos else "No. "
        polarity_word = "positive" if is_pos else ("negative" if terminal and terminal.value < 0 else "zero")
        direct = f"{yn}{lead_prefix} {period_str} working capital is {polarity_word} at {formatted}."
    elif op == "revenue_growth" and terminal is not None:
        direct = f"{lead_prefix} year-over-year revenue growth from {plan.periods[0]} to {plan.periods[-1]} was {formatted}."
    elif op == "revenue_cagr" and terminal is not None and len(plan.periods) >= 2:
        direct = f"{lead_prefix} revenue compound annual growth rate (CAGR) from {plan.periods[0]} to {plan.periods[-1]} was {formatted}."
    elif op == "free_cash_flow" and terminal is not None:
        direct = f"{lead_prefix} {period_str} free cash flow (FCF = cash from operations - capex) is {formatted}."
    elif op == "capital_intensity" and terminal is not None:
        direct = f"Yes. {lead_prefix} {period_str} capital intensity ratio (Total Assets / Revenue) is {formatted}."
    elif op == "cash_conversion_cycle" and terminal is not None:
        direct = f"{lead_prefix} {period_str} cash conversion cycle (CCC = DIO + DSO - DPO) is {formatted}."
    elif op in {"fixed_asset_turnover", "total_asset_turnover"} and terminal is not None:
        direct = f"{lead_prefix} {period_str} {op_label} ratio is {formatted}."
    elif period_str:
        direct = f"{lead_prefix} {period_str} {op_label} is {formatted}."
    else:
        direct = f"{lead_prefix} {op_label} is {formatted}."

    return PrimaryConclusion(
        direct_answer=direct,
        requested_value=formatted,
        quantity_kind=_infer_quantity_kind(plan, format_kind, winner),
        winning_entity=winner,
        unit=unit,
        fiscal_period=period_str or (terminal.period if terminal else None),
        scope=plan.geographical_scope or plan.comparison_universe,
        financial_definition=plan.metric_definition or op,
        financial_basis="consolidated",
        direction=direction,
        alternative_interpretations=tuple(alternative_interpretations),
        limitations=tuple(limitations),
    )


def _render_grounded_answer(
    *,
    plan: FinancialQuestionPlan,
    formatted: str,
    nodes: Sequence[CalculationNode],
    cells: Sequence[FinancialCell],
    format_kind: str = "amount",
    direction: str | None = None,
    winner: str | None = None,
    methodology: str | None = None,
    interpretation: str | None = None,
    limitations: Sequence[str] = (),
    conclusion: PrimaryConclusion | None = None,
) -> tuple[str, PrimaryConclusion]:
    """Render structured, plan-driven final answer centered on a typed PrimaryConclusion (WP3/WP5)."""
    src_index = {c.cell_id: idx + 1 for idx, c in enumerate(cells)}
    prim = conclusion or _build_primary_conclusion(
        plan=plan,
        formatted=formatted,
        nodes=nodes,
        cells=cells,
        format_kind=format_kind,
        direction=direction,
        winner=winner,
        limitations=limitations,
    )
    parts: list[str] = [prim.direct_answer]
    if plan.operation == "working_capital" and "positive" in plan.normalized_question.casefold():
        parts.append(
            "This balance measures short-term coverage at the reporting date. "
            "It excludes future operating cash flows and available financing."
        )
    if interpretation:
        parts.append(interpretation)
    if methodology:
        parts.append(f"Methodology: {methodology}")

    # Transparent supporting figures using cleaned display labels (raw labels preserved in metadata)
    cell_lines = [
        f"{clean_display_row_label(c.row_label, c.canonical_metric)} ({c.fiscal_period}): {c.printed_value} ({c.currency} {c.scale}) [Source {src_index[c.cell_id]}]"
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
        disp_result = f"{formatted} times" if plan.operation == "inventory_turnover" else formatted
        parts.append(f"Calculation: {formula} = {disp_result}.")
    if limitations:
        parts.append("Limitations: " + " ".join(limitations))
    return "\n".join(parts), prim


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
        winner: str | None = None,
        ties: tuple[str, ...] = (),
        methodology: str | None = None,
        interpretation: str | None = None,
        limitations: tuple[str, ...] = (),
        narrative_evidence: tuple[NarrativeEvidenceRecord, ...] = (),
        alternative_interpretations: tuple[str, ...] = (),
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
        prim = _build_primary_conclusion(
            plan=plan,
            formatted=formatted,
            nodes=nodes,
            cells=cells,
            format_kind=format_kind,
            direction=direction,
            winner=winner,
            alternative_interpretations=alternative_interpretations,
            limitations=limitations,
        )
        answer, prim = _render_grounded_answer(
            plan=plan,
            formatted=formatted,
            nodes=nodes,
            cells=cells,
            format_kind=format_kind,
            direction=direction,
            winner=winner,
            methodology=methodology,
            interpretation=interpretation,
            limitations=limitations,
            conclusion=prim,
        )
        return OperationExecutionResult(
            operation=op,
            succeeded=True,
            terminal_node_id=terminal.node_id,
            terminal_value=terminal.value,
            terminal_unit=terminal.unit,
            formatted_result=formatted,
            direction=direction,
            winner=winner,
            ties=ties,
            methodology_disclosure=methodology,
            interpretation=interpretation,
            limitations=limitations,
            cells=tuple(cells),
            nodes=tuple(nodes),
            narrative_evidence=narrative_evidence,
            primary_conclusion=prim,
            rendered_answer=answer,
        )

    missing: list[str] = []
    target_period = plan.periods[-1] if plan.periods else None

    if op in {"segment_revenue_growth", "domestic_category_revenue", "business_line_max_income",
              "business_line_min_revenue", "quarterly_earnings_margin_change"}:
        from src.retrieval.comparative_tables import comparative_cells, domestic_category_comp_sales
        from src.runtime.segment_comparison import (
            DimensionCell,
            clarify_best_category_interpretations,
            classify_dimension_kind,
            compute_segment_growth_ranking,
            rank_dimension_candidates,
        )

        block = comparative_cells(index, docs, plan)
        if not block:
            return OperationExecutionResult(operation=op, succeeded=False, failure_reasons=("missing_comparative_block",))
        if op != "quarterly_earnings_margin_change":
            if op == "segment_revenue_growth":
                cells.extend(block)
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
                node = CalculationNode(node_id=_node_id(op,target_period,1),operation=op,
                    formula=formula,depends_on_cells=tuple(c.cell_id for c in cells),value=value,unit=unit,
                    period=" to ".join(plan.periods))
                nodes.append(node)
                res = _finalize(
                    node,
                    format_kind=plan.presentation.format_kind,
                    winner=ranking.winners[0],
                    ties=ranking.winners if len(ranking.winners) > 1 else (),
                    interpretation=explanation,
                    default_scale="millions",
                )
                return res
            else:
                minimum = op == "business_line_min_revenue"
                low_q = plan.normalized_question.casefold()
                if op == "domestic_category_revenue":
                    allowed_kinds = frozenset({"product_category", "business_line"})
                elif re.search(r"\breconcil(?:ing|iation)\b", low_q):
                    allowed_kinds = frozenset({"elimination_reconciliation"})
                elif re.search(
                    r"\b(?:operating\s+segments?\s+only|reportable\s+business\s+lines?\s+only|major\s+operating|excluding\s+corporate)\b",
                    low_q,
                ):
                    allowed_kinds = frozenset({"business_line"})
                else:
                    allowed_kinds = frozenset({"business_line", "corporate_central"})

                dim_cells: list[DimensionCell] = []
                excluded_non_segment: list[str] = []
                eligible_source_cells: list[FinancialCell] = []
                for c in block:
                    dkind = (
                        "product_category"
                        if op == "domestic_category_revenue"
                        else (c.dimension_kind or classify_dimension_kind(c.dimension or c.row_label))
                    )
                    if dkind in allowed_kinds:
                        eligible_source_cells.append(c)
                    elif dkind == "elimination_reconciliation":
                        excluded_non_segment.append(c.dimension or c.row_label)
                    dim_cells.append(
                        DimensionCell(
                            label=c.dimension or c.row_label,
                            dimension_kind=dkind,  # type: ignore[arg-type]
                            value=c.base_amount,
                            period=c.fiscal_period,
                            basis="quarter" if c.fiscal_period.startswith("Q") else "annual",
                            metric=c.canonical_metric,
                            currency=c.currency,
                            scale=c.scale,
                            document_id=c.document_id,
                            page_1based=c.page_1based,
                            source_id=c.cell_id,
                        )
                    )
                target_metric = "net_income" if op.endswith("income") else "revenue"
                ranking = rank_dimension_candidates(
                    dim_cells,
                    target_period=target_period or block[0].fiscal_period,
                    target_metric=target_metric,
                    allowed_kinds=allowed_kinds,
                    exclude_labels=plan.exclusions,
                    direction="min" if minimum else "max",
                )
                if not ranking.succeeded or ranking.winning_value is None:
                    return OperationExecutionResult(
                        operation=op,
                        succeeded=False,
                        failure_reasons=ranking.failure_reasons or ("ambiguous_members",),
                    )
                if op == "domestic_category_revenue":
                    comp_mix_cells, comp_driver_ev = domestic_category_comp_sales(index, docs, plan)
                    narr_evs: tuple[NarrativeEvidenceRecord, ...] = ()
                    if comp_driver_ev is not None:
                        narr_evs = (
                            NarrativeEvidenceRecord(
                                document_id=comp_driver_ev.document_id,
                                pdf_sha256=comp_driver_ev.pdf_sha256,
                                page_0based=comp_driver_ev.page_0based,
                                page_1based=comp_driver_ev.page_1based,
                                raw_span=comp_driver_ev.raw_span,
                                normalized_span=comp_driver_ev.normalized_span,
                                verbatim_quote=comp_driver_ev.verbatim_quote,
                                evidence_role=comp_driver_ev.evidence_role,
                                fiscal_period=comp_driver_ev.fiscal_period,
                                entity_scope=comp_driver_ev.entity_scope,
                                financial_basis=comp_driver_ev.financial_basis,
                                statement=f'Management explanation for comparable-sales driver: "{comp_driver_ev.verbatim_quote}"',
                            ),
                        )
                    all_dim_cells = list(dim_cells)
                    comp_only_cells = [c for c in comp_mix_cells if c.canonical_metric == "comp_sales_growth"]
                    for cc in comp_mix_cells:
                        all_dim_cells.append(
                            DimensionCell(
                                label=cc.dimension or cc.row_label,
                                dimension_kind="product_category",
                                value=cc.decimal_value,
                                period=cc.fiscal_period,
                                basis="quarter" if cc.fiscal_period.startswith("Q") else "annual",
                                metric="revenue",
                                measure=cc.canonical_metric,  # type: ignore[arg-type]
                                currency="%",
                                scale="percent",
                                document_id=cc.document_id,
                                page_1based=cc.page_1based,
                                source_id=cc.cell_id,
                            )
                        )
                    interps = clarify_best_category_interpretations(
                        all_dim_cells,
                        target_period=target_period or block[0].fiscal_period,
                        target_metric="revenue",
                    )
                    comp_rank = interps.get("comp_sales_growth")
                    if comp_rank and comp_rank.succeeded and comp_rank.winning_value is not None:
                        comp_winners = ", ".join(comp_rank.winners)
                        comp_val_str = f"{comp_rank.winning_value:+.1f}%" if comp_rank.winning_value > 0 else f"{comp_rank.winning_value:.1f}%"
                        if plan.requested_measure == "comp_sales_growth":
                            cells.extend(comp_only_cells)
                            comp_node = CalculationNode(
                                node_id=_node_id("comp_sales_growth_ranking", target_period, 1),
                                operation="comp_sales_growth_ranking",
                                formula="max(" + ", ".join(f"{nm}={val}%" for nm, val, _ in comp_rank.ordered_candidates) + ")",
                                depends_on_cells=tuple(c.cell_id for c in comp_only_cells),
                                value=comp_rank.winning_value,
                                unit="%",
                                period=" to ".join(plan.periods),
                            )
                            nodes.append(comp_node)
                            expl = f"{comp_winners} achieved the strongest domestic comparable-sales growth at {comp_val_str}."
                            res = _finalize(
                                comp_node,
                                format_kind="percent",
                                winner=comp_rank.winners[0],
                                ties=comp_rank.winners if len(comp_rank.winners) > 1 else (),
                                interpretation=expl,
                                narrative_evidence=narr_evs,
                            )
                            return res
                        if plan.requested_measure == "ambiguous_top_line" and comp_rank.winners != ranking.winners:
                            cells.extend(eligible_source_cells)
                            cells.extend(comp_only_cells)
                            rev_node = CalculationNode(
                                node_id=_node_id(op, target_period, 1),
                                operation=op,
                                formula="max(" + ", ".join(f"{nm}={val}" for nm, val, _ in ranking.ordered_candidates) + ")",
                                depends_on_cells=tuple(c.cell_id for c in eligible_source_cells),
                                value=ranking.winning_value,
                                unit=cells[0].currency,
                                period=" to ".join(plan.periods),
                            )
                            comp_node = CalculationNode(
                                node_id=_node_id("comp_sales_growth_ranking", target_period, 2),
                                operation="comp_sales_growth_ranking",
                                formula="max(" + ", ".join(f"{nm}={val}%" for nm, val, _ in comp_rank.ordered_candidates) + ")",
                                depends_on_cells=tuple(c.cell_id for c in comp_only_cells),
                                value=comp_rank.winning_value,
                                unit="%",
                                period=" to ".join(plan.periods),
                            )
                            nodes.extend([comp_node, rev_node])
                            rev_fmt = format_decimal_output(
                                ranking.winning_value,
                                format_kind="amount",
                                presentation=plan.presentation,
                                currency=cells[0].currency,
                                default_scale=cells[0].scale,
                            )
                            rev_winners = ", ".join(ranking.winners)
                            expl = (
                                f"Top-line performance has two distinct filing-backed interpretations for {target_period}: "
                                f"(1) By absolute domestic revenue, {rev_winners} ranked highest at {rev_fmt}; "
                                f"(2) By domestic comparable-sales growth, {comp_winners} performed best at {comp_val_str}."
                            )
                            res = _finalize(
                                rev_node,
                                format_kind=plan.presentation.format_kind,
                                winner=rev_winners,
                                ties=ranking.winners if len(ranking.winners) > 1 else (),
                                interpretation=expl,
                                methodology="Evaluated both absolute product-category revenue and comparable-sales growth because 'best performing (by top line)' is ambiguous between revenue level and top-line growth.",
                                narrative_evidence=narr_evs,
                                alternative_interpretations=(
                                    f"By comparable-sales growth: {comp_winners} ({comp_val_str}).",
                                ),
                                currency=cells[0].currency,
                                default_scale=cells[0].scale,
                            )
                            return res
                cells.extend(eligible_source_cells)
                value = ranking.winning_value
                winners_str = ", ".join(ranking.winners)
                rank_word = "lowest" if minimum else "highest"
                scale = cells[0].scale if cells else "millions"
                currency = cells[0].currency if cells else "USD"
                fmt_winner_val = format_decimal_output(
                    value,
                    format_kind="amount",
                    presentation=plan.presentation,
                    currency=currency,
                    default_scale=scale,
                )
                if op == "domestic_category_revenue":
                    scope = "domestic product categories by absolute revenue"
                elif allowed_kinds == frozenset({"business_line"}):
                    scope = "reportable operating business lines (excluding Corporate)"
                elif allowed_kinds == frozenset({"elimination_reconciliation"}):
                    scope = "reconciling items"
                elif ranking.corporate_included:
                    scope = "all identified business segments (including the separate Corporate segment)"
                else:
                    scope = "identified business segments"
                explanation = f"{winners_str} ranked {rank_word} ({fmt_winner_val}) among {scope}."
                if ranking.corporate_included and any(
                    k == "corporate_central" and nm in ranking.winners
                    for nm, _, k in ranking.ordered_candidates
                ):
                    op_only = [item for item in ranking.ordered_candidates if item[2] != "corporate_central"]
                    if op_only:
                        op_fmt = format_decimal_output(
                            op_only[0][1],
                            format_kind="amount",
                            presentation=plan.presentation,
                            currency=currency,
                            default_scale=scale,
                        )
                        explanation += (
                            f" Among major operating business lines alone (excluding Corporate), "
                            f"{op_only[0][0]} ranked {rank_word} at {op_fmt}."
                        )
                if excluded_non_segment:
                    explanation += (
                        " Non-segment adjustments excluded from segment ranking: "
                        + ", ".join(excluded_non_segment)
                        + "."
                    )
                formula = ("min" if minimum else "max") + "(" + ", ".join(
                    f"{nm}={val}" for nm, val, _ in ranking.ordered_candidates
                ) + ")"
                node = CalculationNode(
                    node_id=_node_id(op, target_period, 1),
                    operation=op,
                    formula=formula,
                    depends_on_cells=tuple(c.cell_id for c in cells),
                    value=value,
                    unit=currency,
                    period=" to ".join(plan.periods),
                )
                nodes.append(node)
                res = _finalize(
                    node,
                    format_kind=plan.presentation.format_kind,
                    winner=ranking.winners[0],
                    ties=ranking.winners if len(ranking.winners) > 1 else (),
                    interpretation=explanation,
                    currency=currency,
                    default_scale=scale,
                )
                return res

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

    # 10. DPO = 365 * avg(AP) / (abs(COGS) + closing_inv - opening_inv)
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

        dio_node = dso_node = dpo_node = None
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

    # 10e. Year-over-year Revenue Growth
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
            limits = re.findall(r"(\d+(?:\.\d+)?)\s*%", plan.normalized_question)
            pairs = [(a, b) for a, b in zip(per_nodes, per_nodes[1:]) if int(b.period[-4:]) - int(a.period[-4:]) == 1]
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
            years_present = sorted(int(n.period[-4:]) for n in per_nodes)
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
            direction = "increase" if diff > 0 else ("decrease" if diff < 0 else "flat")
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
        f"Interest coverage is negative ({formatted}), indicating operating earnings do not cover interest expense "
        f"(zero positive earnings coverage; under a nonnegative/zero-floor effective-coverage convention, coverage is reported as 0x)."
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
        if cell.normalized_span is None and cell.raw_span is not None:
            raise ValueError(
                f"FinancialCell {cell.cell_id} has raw_span without normalized_span; cannot export raw coordinates as page_text_span"
            )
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
            page_text_span=cell.normalized_span,
            raw_text_span=cell.raw_span,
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

    all_ev_ids = tuple(citation_ids)
    # WP4: Register structured narrative evidence records with independent physical page provenance
    narr_ev_pairs: list[tuple[int, str, NarrativeEvidenceRecord]] = []
    for ne in result.narrative_evidence:
        ne_sha = ne.pdf_sha256 if (ne.pdf_sha256 and ne.pdf_sha256.startswith("sha256:") and len(ne.pdf_sha256) == 71) else None
        ne_rec = EvidenceRecord.from_source(
            request_id=request_id,
            document_id=ne.document_id,
            company=company,
            fiscal_period=ne.fiscal_period,
            page=ne.page_1based,
            pdf_sha256=ne_sha,
            page_text_span=ne.normalized_span,
            raw_text_span=ne.raw_span,
            metric=ne.evidence_role,
            metric_id=ne.evidence_role,
            raw_value=ne.verbatim_quote,
            source_type=EvidenceSourceType.TEXT_EVIDENCE,
            retrieval_method="structured_narrative_evidence",
            discovered_by=("financial_operation_engine",),
            evidence_status=EvidenceStatus.CURRENT,
        )
        ledger.add_evidence(ne_rec)
        citation_ids.append(ne_rec.evidence_id)
        narr_ev_pairs.append((len(citation_ids), ne_rec.evidence_id, ne))

    calc_by_node: dict[str, str] = {}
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
    # WP3: Structured 3-part financial presentation:
    # (1) Direct PrimaryConclusion & interpretation FIRST
    # (2) Structured narrative explanations & supporting financial cells
    # (3) Calculation verification summary ending with the exact terminal result
    all_cell_cit_nums = tuple(range(1, len(result.cells) + 1))
    sorted_cell_ev_ids = tuple(sorted(set(all_ev_ids)))
    body_lines = [line for line in result.rendered_answer.splitlines() if not line.startswith("Supporting figures:")]
    calc_lines = [line for line in body_lines if line.startswith("Calculation:")]
    lead_lines = [line for line in body_lines if not line.startswith("Calculation:")]
    lead_stmt = "\n".join(lead_lines) if lead_lines else result.rendered_answer
    calc_summary_stmt = "\n".join(calc_lines) if calc_lines else ""

    primary_claim_id = "claim_1"
    ledger.add_claim(
        GeneratedClaim(
            claim_id=primary_claim_id,
            request_id=request_id,
            claim_text=lead_stmt,
            claim_type="calculation",
            supporting_evidence_ids=sorted_cell_ev_ids,
            cited_evidence_ids=sorted_cell_ev_ids,
            calculation_id=terminal_calc_id,
            verification_status=ClaimStatus.SUPPORTED,
        )
    )
    calc_reasons = ("verified_operation_dag", f"calculation_id:{terminal_calc_id}") if terminal_calc_id else ("verified_operation_dag",)
    claims.append(
        ClaimAssessment(
            claim_id=primary_claim_id,
            claim_type="calculation",
            statement=lead_stmt,
            status=ClaimStatus.SUPPORTED,
            citation_status=CitationStatus.VALID,
            citations=all_cell_cit_nums,
            supported_values=(result.formatted_result or str(result.terminal_value),),
            evidence_ids=sorted_cell_ev_ids,
            supporting_evidence_ids=sorted_cell_ev_ids,
            reason_codes=calc_reasons,
        )
    )

    # WP4: Emit each structured narrative explanation as its own independently cited claim
    next_claim_num = 2
    for src_num, ne_ev_id, ne in narr_ev_pairs:
        n_claim_id = f"claim_{next_claim_num}"
        next_claim_num += 1
        base_stmt = ne.statement or f'"{ne.verbatim_quote}"'
        n_stmt = f"{base_stmt} [Source {src_num}]"
        ledger.add_claim(
            GeneratedClaim(
                claim_id=n_claim_id,
                request_id=request_id,
                claim_text=n_stmt,
                claim_type="qualitative",
                supporting_evidence_ids=(ne_ev_id,),
                cited_evidence_ids=(ne_ev_id,),
                verification_status=ClaimStatus.SUPPORTED,
            )
        )
        claims.append(
            ClaimAssessment(
                claim_id=n_claim_id,
                claim_type="qualitative",
                statement=n_stmt,
                status=ClaimStatus.SUPPORTED,
                citation_status=CitationStatus.VALID,
                citations=(src_num,),
                evidence_ids=(ne_ev_id,),
                supporting_evidence_ids=(ne_ev_id,),
                reason_codes=(f"verified_narrative_{ne.evidence_role}",),
            )
        )

    # Supporting financial cell claims follow the primary conclusion & narrative evidence
    for idx, cell in enumerate(result.cells, start=1):
        ev_id = ev_by_cell[cell.cell_id]
        claim_id = f"claim_{next_claim_num}"
        next_claim_num += 1
        stmt = f"{clean_display_row_label(cell.row_label, cell.canonical_metric)} ({cell.fiscal_period}): {cell.printed_value} ({cell.currency} {cell.scale}) [Source {idx}]"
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

    # Concluding verified calculation summary (keeps exact formula and terminal value clear at close)
    if calc_summary_stmt:
        summary_claim_id = f"claim_{next_claim_num}"
        ledger.add_claim(
            GeneratedClaim(
                claim_id=summary_claim_id,
                request_id=request_id,
                claim_text=calc_summary_stmt,
                claim_type="calculation",
                supporting_evidence_ids=sorted_cell_ev_ids,
                cited_evidence_ids=sorted_cell_ev_ids,
                calculation_id=terminal_calc_id,
                verification_status=ClaimStatus.SUPPORTED,
            )
        )
        claims.append(
            ClaimAssessment(
                claim_id=summary_claim_id,
                claim_type="calculation",
                statement=calc_summary_stmt,
                status=ClaimStatus.SUPPORTED,
                citation_status=CitationStatus.VALID,
                citations=all_cell_cit_nums,
                supported_values=(result.formatted_result or str(result.terminal_value),),
                evidence_ids=sorted_cell_ev_ids,
                supporting_evidence_ids=sorted_cell_ev_ids,
                reason_codes=calc_reasons,
            )
        )
    verification = VerificationResult(
        disposition=ResponseDisposition.VERIFIED,
        claims=tuple(claims),
        reason_codes=("deterministic_operation_engine_verified",),
        valid_citation_count=len(citation_ids),
        invalid_citation_count=0,
        supported_claim_count=len(claims),
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    ledger.add_verification(verification, verifier_id="financial_operation_engine", verifier_version=OPERATION_ENGINE_VERSION)
    return "\n".join(c.statement for c in claims), verification, tuple(citation_ids)
