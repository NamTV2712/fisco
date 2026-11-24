"""Deterministic compound financial formulas with full operand provenance."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, DecimalException, ROUND_HALF_UP, localcontext

from src.decision.models import CoverageStatus, EvidenceFact, EvidenceFinding, OperationRequirement
from src.ingestion.period_identity import PeriodKind


COMPOUND_FORMULA_OPERATIONS = frozenset({
    "unadjusted_ebitda",
    "ebitda_margin",
    "ebitda_less_capex",
})

_SCALE_EXPONENTS: dict[str, int] = {
    "unit": 0,
    "thousand": 3,
    "million": 6,
    "billion": 9,
}

_EBITDA_RE = re.compile(r"\bebitda\b", re.I)
_ADJUSTED_EBITDA_RE = re.compile(r"(?<!un)\badjusted\s+ebitda\b", re.I)
_EBITDA_MARGIN_RE = re.compile(
    r"\bebitda\s+(?:%\s*|percent(?:age)?\s+)?margin\b"
    r"|\bebitda\s+as\s+a\s+(?:%|percent(?:age)?)\s+of\s+(?:net\s+)?(?:revenue|revenues|sales)\b",
    re.I,
)
_EBITDA_LESS_CAPEX_RE = re.compile(
    r"\bebitda\s+(?:less|minus)\s+(?:capex|capital\s+expenditures?)\b",
    re.I,
)
_CASH_FLOW_DA_RE = re.compile(
    r"\b(?:cash\s+flow\s+statement|statement\s+of\s+cash\s+flows)\b",
    re.I,
)
_AVERAGE_RE = re.compile(r"\b(?:average|mean)\b", re.I)


@dataclass(frozen=True)
class CompoundFormulaSpec:
    operation: str
    operand_metric_ids: tuple[str, ...]
    formula: str
    value_kind: str
    requires_cash_flow_da: bool = False


@dataclass(frozen=True)
class FormulaComputation:
    operation: str
    formula: str
    result: Decimal
    value_kind: str
    currency: str | None
    unit: str
    ordered_cells: tuple[EvidenceFact, ...]
    rounding_policy: str


def detect_compound_formula(text: str) -> CompoundFormulaSpec | None:
    """Detect supported single-period unadjusted EBITDA formulas."""
    if not _EBITDA_RE.search(text) or _ADJUSTED_EBITDA_RE.search(text):
        return None
    if _AVERAGE_RE.search(text):
        return None
    requires_cf = bool(_CASH_FLOW_DA_RE.search(text))
    if _EBITDA_LESS_CAPEX_RE.search(text):
        return CompoundFormulaSpec(
            operation="ebitda_less_capex",
            operand_metric_ids=(
                "operating_income",
                "depreciation_and_amortization",
                "capital_expenditures",
            ),
            formula="(operating_income + depreciation_and_amortization) - abs(capital_expenditures)",
            value_kind="amount",
            requires_cash_flow_da=requires_cf,
        )
    if _EBITDA_MARGIN_RE.search(text):
        return CompoundFormulaSpec(
            operation="ebitda_margin",
            operand_metric_ids=(
                "operating_income",
                "depreciation_and_amortization",
                "revenue",
            ),
            formula="(operating_income + depreciation_and_amortization) / revenue * 100",
            value_kind="percent",
            requires_cash_flow_da=requires_cf,
        )
    return CompoundFormulaSpec(
        operation="unadjusted_ebitda",
        operand_metric_ids=(
            "operating_income",
            "depreciation_and_amortization",
        ),
        formula="operating_income + depreciation_and_amortization",
        value_kind="amount",
        requires_cash_flow_da=requires_cf,
    )


def _base_decimal(fact: EvidenceFact) -> Decimal | None:
    if fact.numeric_value is None or fact.scale not in _SCALE_EXPONENTS:
        return None
    try:
        value = Decimal(fact.numeric_value)
        if not value.is_finite():
            return None
        return value.scaleb(_SCALE_EXPONENTS[fact.scale])
    except DecimalException:
        return None


def _facts_compatible(cells: Sequence[EvidenceFact]) -> bool:
    if not cells:
        return False
    first = cells[0]
    if not first.currency or first.value_kind != "amount":
        return False
    for cell in cells:
        if (
            cell.entity_id != first.entity_id
            or cell.period != first.period
            or not cell.period
            or cell.currency != first.currency
            or cell.scale not in _SCALE_EXPONENTS
            or cell.value_kind != "amount"
            or _base_decimal(cell) is None
        ):
            return False
        if cell.period_identity is not None and cell.period_identity.kind != PeriodKind.DURATION:
            return False
        if (
            first.period_identity is not None
            and cell.period_identity is not None
            and first.period_identity.end is not None
            and cell.period_identity.end is not None
            and first.period_identity.end != cell.period_identity.end
        ):
            return False
    return True


def select_formula_cells(
    operation: OperationRequirement,
    findings: Sequence[EvidenceFinding],
) -> dict[str, EvidenceFact] | None:
    """Select one verified, mutually compatible cell per required formula operand."""
    if operation.operation not in COMPOUND_FORMULA_OPERATIONS or not operation.operand_metric_ids:
        return None
    by_metric = {
        finding.metric_id: finding
        for finding in findings
        if finding.status == CoverageStatus.FOUND
    }
    candidate_lists: list[tuple[str, tuple[EvidenceFact, ...]]] = []
    for metric_id in operation.operand_metric_ids:
        finding = by_metric.get(metric_id)
        if finding is None or not finding.facts:
            return None
        facts = finding.facts
        if metric_id == "depreciation_and_amortization" and operation.requires_cash_flow_da:
            cf_facts = tuple(
                fact for fact in facts
                if fact.table_title and "cash flow" in fact.table_title.casefold()
            )
            if not cf_facts:
                return None
            facts = cf_facts
        candidate_lists.append((metric_id, facts))

    selected: dict[str, EvidenceFact] = {}
    first_metric, first_facts = candidate_lists[0]
    for anchor in first_facts:
        combo: dict[str, EvidenceFact] = {first_metric: anchor}
        matched_all = True
        for metric_id, facts in candidate_lists[1:]:
            choice = next(
                (
                    fact for fact in facts
                    if _facts_compatible((*combo.values(), fact))
                ),
                None,
            )
            if choice is None:
                matched_all = False
                break
            combo[metric_id] = choice
        if matched_all and _facts_compatible(tuple(combo.values())):
            selected = combo
            break
    if not selected:
        return None
    if operation.operation == "ebitda_margin":
        revenue = _base_decimal(selected["revenue"])
        if revenue is None or revenue <= 0:
            return None
    return selected


def compute_formula(
    operation: OperationRequirement,
    cells: Mapping[str, EvidenceFact],
) -> FormulaComputation | None:
    """Compute a verified Decimal result from selected operand cells."""
    if operation.operation not in COMPOUND_FORMULA_OPERATIONS:
        return None
    ordered = tuple(cells[metric_id] for metric_id in operation.operand_metric_ids if metric_id in cells)
    if len(ordered) != len(operation.operand_metric_ids) or not _facts_compatible(ordered):
        return None
    currency = ordered[0].currency
    try:
        with localcontext() as ctx:
            ctx.prec = 28
            op_inc = _base_decimal(cells["operating_income"])
            da = _base_decimal(cells["depreciation_and_amortization"])
            if op_inc is None or da is None:
                return None
            ebitda = op_inc + da
            if operation.operation == "unadjusted_ebitda":
                result = ebitda.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                return FormulaComputation(
                    operation="unadjusted_ebitda",
                    formula="operating_income + depreciation_and_amortization",
                    result=result,
                    value_kind="amount",
                    currency=currency,
                    unit=currency or "units",
                    ordered_cells=ordered,
                    rounding_policy="Decimal ROUND_HALF_UP to 2 places after normalization",
                )
            if operation.operation == "ebitda_margin":
                revenue = _base_decimal(cells["revenue"])
                if revenue is None or revenue <= 0:
                    return None
                result = (ebitda / revenue * Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                return FormulaComputation(
                    operation="ebitda_margin",
                    formula="(operating_income + depreciation_and_amortization) / revenue * 100",
                    result=result,
                    value_kind="percent",
                    currency=None,
                    unit="%",
                    ordered_cells=ordered,
                    rounding_policy="Decimal ROUND_HALF_UP to 2 places after normalization",
                )
            if operation.operation == "ebitda_less_capex":
                capex = _base_decimal(cells["capital_expenditures"])
                if capex is None:
                    return None
                # Cash-flow statements report CapEx outflows as negative numbers;
                # SEC XBRL reports PaymentsToAcquirePropertyPlantAndEquipment as positive.
                # Subtracting abs(capex) handles both conventions deterministically.
                result = (ebitda - abs(capex)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                return FormulaComputation(
                    operation="ebitda_less_capex",
                    formula="(operating_income + depreciation_and_amortization) - abs(capital_expenditures)",
                    result=result,
                    value_kind="amount",
                    currency=currency,
                    unit=currency or "units",
                    ordered_cells=ordered,
                    rounding_policy="Decimal ROUND_HALF_UP to 2 places after normalization",
                )
    except DecimalException:
        return None
    return None


def _format_amount(value: Decimal, currency: str, requested_scale: str | None) -> str:
    if requested_scale and requested_scale in _SCALE_EXPONENTS:
        scaled = value.scaleb(-_SCALE_EXPONENTS[requested_scale])
        rendered = format(scaled, ",f")
        if "." in rendered:
            rendered = rendered.rstrip("0").rstrip(".")
        return f"{currency} {rendered} {requested_scale}"
    rendered = format(value, ",f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return f"{currency} {rendered}"


def formula_statement(
    *,
    operation: str,
    company: str,
    result: Decimal,
    period: str,
    currency: str | None = None,
    requested_scale: str | None = None,
) -> str:
    """Render one canonical, verifier-checkable calculation sentence."""
    clean_company = company.rstrip(".")
    if operation == "ebitda_margin":
        return f"{clean_company}'s unadjusted EBITDA margin was {result:.2f}% for {period}."
    amount = _format_amount(result, currency or "USD", requested_scale)
    if operation == "unadjusted_ebitda":
        return f"{clean_company}'s unadjusted EBITDA was {amount} for {period}."
    if operation == "ebitda_less_capex":
        return f"{clean_company}'s unadjusted EBITDA less capital expenditures was {amount} for {period}."
    raise ValueError(f"Unsupported compound formula operation: {operation}")
