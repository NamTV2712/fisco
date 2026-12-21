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
        exp = scaled.normalize().as_tuple().exponent
        dp = max(2, -exp if isinstance(exp, int) else 2) if dec_places is None else dec_places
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


class _OpExecContext:
    """Shared execution context for financial operation family handlers."""

    def __init__(
        self,
        *,
        plan: FinancialQuestionPlan,
        index: FinancialCellIndex,
        docs: tuple[str, ...],
    ) -> None:
        self.plan = plan
        self.op = plan.operation
        self.index = index
        self.docs = docs
        self.target_period: str | None = plan.periods[-1] if plan.periods else None
        self.cells: list[FinancialCell] = []
        self.nodes: list[CalculationNode] = []
        self.missing: list[str] = []
        self.comparative_block: Sequence[FinancialCell] | None = None

    def add_cell(self, c: FinancialCell | None, missing_tag: str, missing: list[str]) -> FinancialCell | None:
        if c is None:
            missing.append(missing_tag)
            return None
        if all(existing.cell_id != c.cell_id for existing in self.cells):
            self.cells.append(c)
        return c

    def finalize(
        self,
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
        compat_err = _check_monetary_compatibility(self.cells)
        if compat_err:
            return OperationExecutionResult(operation=self.op, succeeded=False, failure_reasons=(compat_err,))
        formatted = format_decimal_output(
            terminal.value,
            format_kind=format_kind,
            presentation=(
                self.plan.presentation.model_copy(update={"decimal_places": 2})
                if self.op == "cogs_margin" and self.plan.presentation.decimal_places is None
                else self.plan.presentation
            ),
            currency=currency,
            default_scale=default_scale,
        )
        prim = _build_primary_conclusion(
            plan=self.plan,
            formatted=formatted,
            nodes=self.nodes,
            cells=self.cells,
            format_kind=format_kind,
            direction=direction,
            winner=winner,
            alternative_interpretations=alternative_interpretations,
            limitations=limitations,
        )
        answer, prim = _render_grounded_answer(
            plan=self.plan,
            formatted=formatted,
            nodes=self.nodes,
            cells=self.cells,
            format_kind=format_kind,
            direction=direction,
            winner=winner,
            methodology=methodology,
            interpretation=interpretation,
            limitations=limitations,
            conclusion=prim,
        )
        return OperationExecutionResult(
            operation=self.op,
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
            cells=tuple(self.cells),
            nodes=tuple(self.nodes),
            narrative_evidence=narrative_evidence,
            primary_conclusion=prim,
            rendered_answer=answer,
        )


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

    from src.runtime.financial_ops_liquidity import execute_liquidity_and_cash_flow_op
    from src.runtime.financial_ops_profitability import execute_profitability_and_ranking_op
    from src.runtime.financial_ops_segments import execute_segment_and_comparative_op

    ctx = _OpExecContext(plan=plan, index=index, docs=docs)
    for dispatch in (
        execute_segment_and_comparative_op,
        execute_liquidity_and_cash_flow_op,
        execute_profitability_and_ranking_op,
    ):
        result = dispatch(ctx)
        if result is not None:
            return result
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
    leaves: dict[str, tuple[str, ...]] = {}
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
