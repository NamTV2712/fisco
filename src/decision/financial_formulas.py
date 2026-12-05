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
    "working_capital",
    "mean_annual_ratio",
    "inventory_turnover",
})

_SCALE_EXPONENTS: dict[str, int] = {
    "unit": 0,
    "thousand": 3,
    "million": 6,
    "billion": 9,
}

_EBITDA_RE = re.compile(r"\bebitda\b", re.I)
_ADJUSTED_EBITDA_RE = re.compile(r"(?<!un)\badjusted\s+(?:non[- ]?gaap\s+)?ebitda\b|\bnon[- ]?gaap\s+ebitda\b", re.I)
_USER_DEFINED_EBITDA_RE = re.compile(
    r"\bunadjusted\s+ebitda\b"
    r"|\boperating\s+(?:income|profit)\b.{0,80}\b(?:depreciation\s*(?:and|&)\s*amortization|d&a)\b"
    r"|\bdefine(?:d)?\s+(?:unadjusted\s+)?ebitda\s+as\b"
    r"|\bcalculate\s+(?:unadjusted\s+)?ebitda\s+using\b",
    re.I,
)
_EBITDA_MARGIN_RE = re.compile(
    r"\bebitda\s+(?:%\s*|percent(?:age)?\s+)?margin\b"
    r"|\bebitda\s+as\s+a\s+(?:%|percent(?:age)?)\s+of\s+(?:net\s+)?(?:revenue|revenues|sales)\b",
    re.I,
)
_EBITDA_LESS_CAPEX_RE = re.compile(
    r"\bebitda\s+(?:less|minus)\s+(?:capex|capital\s+expenditures?)\b",
    re.I,
)
_WORKING_CAPITAL_RE = re.compile(r"\bworking\s+capital\b", re.I)
_NONSTANDARD_WC_RE = re.compile(
    r"\b(?:net\s+working\s+capital\s+change|change\s+in\s+working\s+capital|working\s+capital\s+(?:ratio|turnover|days))\b",
    re.I,
)
_INVENTORY_TURNOVER_RE = re.compile(r"\binventory\s+turnover(?:\s+ratio)?\b", re.I)
_MEAN_ANNUAL_RATIO_RE = re.compile(
    r"\b(?:(?P<count>\d+|two|three|four|five)[- ]+year\s+)?(?:average|mean)\s+of\b"
    r".{0,120}\bas\s+a\s+(?:%|percent(?:age)?)\s+of\b",
    re.I,
)
_WORD_COUNTS = {"two": 2, "three": 3, "four": 4, "five": 5}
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
    numerator_metric_id: str | None = None
    denominator_metric_id: str | None = None
    expected_year_count: int | None = None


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
    fiscal_period_label: str = ""
    numerator_metric_id: str | None = None
    denominator_metric_id: str | None = None


def detect_working_capital(text: str) -> CompoundFormulaSpec | None:
    if not _WORKING_CAPITAL_RE.search(text) or _NONSTANDARD_WC_RE.search(text):
        return None
    if _AVERAGE_RE.search(text):
        return None
    return CompoundFormulaSpec(
        operation="working_capital",
        operand_metric_ids=("current_assets", "current_liabilities"),
        formula="current_assets - current_liabilities",
        value_kind="amount",
    )


def detect_mean_annual_ratio(
    text: str,
    numerator_metric_id: str | None,
    denominator_metric_id: str | None,
) -> CompoundFormulaSpec | None:
    match = _MEAN_ANNUAL_RATIO_RE.search(text)
    if match is None or not numerator_metric_id or not denominator_metric_id or numerator_metric_id == denominator_metric_id:
        return None
    raw_count = match.group("count")
    expected_years: int | None = None
    if raw_count:
        lowered = raw_count.casefold()
        expected_years = _WORD_COUNTS.get(lowered) or (int(lowered) if lowered.isdigit() else None)
    return CompoundFormulaSpec(
        operation="mean_annual_ratio",
        operand_metric_ids=(numerator_metric_id, denominator_metric_id),
        formula=f"mean_y({numerator_metric_id}_y / {denominator_metric_id}_y * 100)",
        value_kind="percent",
        numerator_metric_id=numerator_metric_id,
        denominator_metric_id=denominator_metric_id,
        expected_year_count=expected_years,
    )


def expand_annual_period_range(
    periods: tuple[str, ...],
    expected_year_count: int | None,
) -> tuple[str, ...] | None:
    """Expand an explicit inclusive FY range (e.g. FY2018..FY2020) when it matches the stated year count."""
    if not periods:
        return None
    years: list[int] = []
    for period in periods:
        match = re.fullmatch(r"FY((?:19|20)\d{2})", period)
        if match is None:
            return None
        years.append(int(match.group(1)))
    if len(years) == 2 and years[1] > years[0]:
        expanded = tuple(f"FY{yr}" for yr in range(years[0], years[1] + 1))
    elif len(years) >= 2 and years == sorted(years) and len(set(years)) == len(years):
        expanded = tuple(f"FY{yr}" for yr in years)
    else:
        return None
    if expected_year_count is not None and len(expanded) != expected_year_count:
        return None
    if len(expanded) < 2 or len(expanded) > 5:
        return None
    return expanded


def detect_inventory_turnover(text: str) -> CompoundFormulaSpec | None:
    if not _INVENTORY_TURNOVER_RE.search(text):
        return None
    return CompoundFormulaSpec(
        operation="inventory_turnover",
        operand_metric_ids=("cost_of_revenue", "net_inventory"),
        formula="cost_of_revenue / mean(opening_inventory, closing_inventory)",
        value_kind="ratio",
        numerator_metric_id="cost_of_revenue",
        denominator_metric_id="net_inventory",
    )


def resolve_inventory_turnover_periods(periods: tuple[str, ...]) -> tuple[str, str] | None:
    """Resolve (earlier_fy, later_fy) for inventory turnover from 1 FY or 2 consecutive FYs."""
    years: list[int] = []
    for period in periods:
        match = re.fullmatch(r"FY((?:19|20)\d{2})", period)
        if match is None:
            return None
        years.append(int(match.group(1)))
    unique = sorted(set(years))
    if len(unique) == 1:
        later = unique[0]
        return f"FY{later - 1}", f"FY{later}"
    if len(unique) == 2 and unique[1] - unique[0] == 1:
        return f"FY{unique[0]}", f"FY{unique[1]}"
    return None


def is_issuer_or_adjusted_ebitda_request(text: str) -> bool:
    """True when the question asks for issuer-reported or adjusted non-GAAP EBITDA without prescribing unadjusted EBITDA."""
    if not _EBITDA_RE.search(text):
        return False
    if _ADJUSTED_EBITDA_RE.search(text):
        return True
    return not _USER_DEFINED_EBITDA_RE.search(text)


def detect_compound_formula(text: str) -> CompoundFormulaSpec | None:
    """Detect supported compound formulas (working capital, inventory turnover, user-defined unadjusted EBITDA)."""
    if wc := detect_working_capital(text):
        return wc
    if inv := detect_inventory_turnover(text):
        return inv
    if not _EBITDA_RE.search(text) or is_issuer_or_adjusted_ebitda_request(text):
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


def _facts_compatible(cells: Sequence[EvidenceFact], *, expected_kind: PeriodKind = PeriodKind.DURATION) -> bool:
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
        if cell.period_identity is not None and cell.period_identity.kind != expected_kind:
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


def select_mean_annual_ratio_cells(
    operation: OperationRequirement,
    findings: Sequence[EvidenceFinding],
    periods: tuple[str, ...],
) -> tuple[tuple[str, EvidenceFact, EvidenceFact], ...] | None:
    """Select one compatible (numerator, denominator) pair for every requested fiscal year."""
    if (
        operation.operation != "mean_annual_ratio"
        or not operation.numerator_metric_id
        or not operation.denominator_metric_id
        or len(periods) < 2
    ):
        return None
    by_slot = {
        (finding.metric_id, finding.period): finding
        for finding in findings
        if finding.status == CoverageStatus.FOUND
    }
    pairs: list[tuple[str, EvidenceFact, EvidenceFact]] = []
    entity_id: str | None = None
    for period in periods:
        num_finding = by_slot.get((operation.numerator_metric_id, period))
        den_finding = by_slot.get((operation.denominator_metric_id, period))
        if num_finding is None or den_finding is None or not num_finding.facts or not den_finding.facts:
            return None
        matched_pair: tuple[EvidenceFact, EvidenceFact] | None = None
        for left in num_finding.facts:
            for right in den_finding.facts:
                if not _facts_compatible((left, right), expected_kind=PeriodKind.DURATION):
                    continue
                if entity_id is not None and left.entity_id != entity_id:
                    continue
                den_val = _base_decimal(right)
                if den_val is None or den_val <= 0:
                    continue
                matched_pair = (left, right)
                break
            if matched_pair is not None:
                break
        if matched_pair is None:
            return None
        entity_id = matched_pair[0].entity_id
        pairs.append((period, matched_pair[0], matched_pair[1]))
    return tuple(pairs)


def _quantize_once(value: Decimal, decimal_places: int | None) -> tuple[Decimal, int]:
    places = 2 if decimal_places is None else decimal_places
    quantum = Decimal(1).scaleb(-places)
    return value.quantize(quantum, rounding=ROUND_HALF_UP), places


def select_inventory_turnover_cells(
    operation: OperationRequirement,
    findings: Sequence[EvidenceFinding],
    periods: tuple[str, ...],
) -> tuple[EvidenceFact, EvidenceFact, EvidenceFact] | None:
    """Select verified (cogs_later, inventory_earlier, inventory_later) for inventory turnover."""
    resolved = resolve_inventory_turnover_periods(periods)
    if operation.operation != "inventory_turnover" or resolved is None:
        return None
    earlier, later = resolved
    by_slot = {
        (finding.metric_id, finding.period): finding
        for finding in findings
        if finding.status == CoverageStatus.FOUND
    }
    cogs_f = by_slot.get(("cost_of_revenue", later))
    open_f = by_slot.get(("net_inventory", earlier))
    close_f = by_slot.get(("net_inventory", later))
    if not cogs_f or not open_f or not close_f or not cogs_f.facts or not open_f.facts or not close_f.facts:
        return None
    for cogs in cogs_f.facts:
        if cogs.period_identity is not None and cogs.period_identity.kind != PeriodKind.DURATION:
            continue
        cogs_val = _base_decimal(cogs)
        if cogs_val is None or not cogs.currency:
            continue
        for inv_open in open_f.facts:
            if inv_open.entity_id != cogs.entity_id or inv_open.currency != cogs.currency:
                continue
            if inv_open.period_identity is not None and inv_open.period_identity.kind != PeriodKind.INSTANT:
                continue
            open_val = _base_decimal(inv_open)
            if open_val is None:
                continue
            for inv_close in close_f.facts:
                if inv_close.entity_id != cogs.entity_id or inv_close.currency != cogs.currency:
                    continue
                if inv_close.period_identity is not None and inv_close.period_identity.kind != PeriodKind.INSTANT:
                    continue
                close_val = _base_decimal(inv_close)
                if close_val is None:
                    continue
                if (open_val + close_val) / Decimal(2) <= 0:
                    continue
                return (cogs, inv_open, inv_close)
    return None


def compute_inventory_turnover(
    operation: OperationRequirement,
    cells: tuple[EvidenceFact, EvidenceFact, EvidenceFact],
    *,
    decimal_places: int | None = None,
) -> FormulaComputation | None:
    """Compute COGS / mean(opening_inventory, closing_inventory) with full Decimal precision and single final rounding."""
    if operation.operation != "inventory_turnover" or len(cells) != 3:
        return None
    cogs_cell, open_cell, close_cell = cells
    try:
        with localcontext() as ctx:
            ctx.prec = 28
            cogs = _base_decimal(cogs_cell)
            inv_open = _base_decimal(open_cell)
            inv_close = _base_decimal(close_cell)
            if cogs is None or inv_open is None or inv_close is None:
                return None
            avg_inv = (inv_open + inv_close) / Decimal(2)
            if avg_inv <= 0:
                return None
            raw_ratio = cogs / avg_inv
            rounded, places = _quantize_once(raw_ratio, decimal_places)
    except DecimalException:
        return None
    earlier = open_cell.period or ""
    later = cogs_cell.period or close_cell.period or ""
    return FormulaComputation(
        operation="inventory_turnover",
        formula="cost_of_revenue / mean(opening_inventory, closing_inventory)",
        result=rounded,
        value_kind="ratio",
        currency=None,
        unit="x",
        ordered_cells=cells,
        rounding_policy=f"Decimal full-precision computation, ROUND_HALF_UP to {places} places once at rendering",
        fiscal_period_label=f"{later} (average inventory {earlier} to {later})",
        numerator_metric_id="cost_of_revenue",
        denominator_metric_id="net_inventory",
    )


def compute_mean_annual_ratio(
    operation: OperationRequirement,
    pairs: Sequence[tuple[str, EvidenceFact, EvidenceFact]],
    *,
    decimal_places: int | None = None,
) -> FormulaComputation | None:
    """Compute arithmetic mean of annual ratios, rounding only once at the final step."""
    if operation.operation != "mean_annual_ratio" or len(pairs) < 2:
        return None
    use_abs_numerator = operation.numerator_metric_id in {"capital_expenditures", "dividends"}
    ordered_cells: list[EvidenceFact] = []
    ratios: list[Decimal] = []
    try:
        with localcontext() as ctx:
            ctx.prec = 28
            for _, left, right in pairs:
                num = _base_decimal(left)
                den = _base_decimal(right)
                if num is None or den is None or den <= 0:
                    return None
                effective_num = abs(num) if use_abs_numerator else num
                ratios.append(effective_num / den * Decimal(100))
                ordered_cells.extend((left, right))
            raw_mean = sum(ratios, start=Decimal(0)) / Decimal(len(ratios))
            mean_pct, places = _quantize_once(raw_mean, decimal_places)
    except DecimalException:
        return None
    period_label = f"{pairs[0][0]} to {pairs[-1][0]}"
    return FormulaComputation(
        operation="mean_annual_ratio",
        formula=f"mean_y({operation.numerator_metric_id}_y / {operation.denominator_metric_id}_y * 100)",
        result=mean_pct,
        value_kind="percent",
        currency=None,
        unit="%",
        ordered_cells=tuple(ordered_cells),
        rounding_policy=f"Decimal arithmetic mean of annual ratios, ROUND_HALF_UP to {places} places once at rendering",
        fiscal_period_label=period_label,
        numerator_metric_id=operation.numerator_metric_id,
        denominator_metric_id=operation.denominator_metric_id,
    )


def select_formula_cells(
    operation: OperationRequirement,
    findings: Sequence[EvidenceFinding],
) -> dict[str, EvidenceFact] | None:
    """Select one verified, mutually compatible cell per required formula operand."""
    if (
        operation.operation not in COMPOUND_FORMULA_OPERATIONS
        or operation.operation in {"mean_annual_ratio", "inventory_turnover"}
        or not operation.operand_metric_ids
    ):
        return None
    expected_kind = PeriodKind.INSTANT if operation.operation == "working_capital" else PeriodKind.DURATION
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
                    if _facts_compatible((*combo.values(), fact), expected_kind=expected_kind)
                ),
                None,
            )
            if choice is None:
                matched_all = False
                break
            combo[metric_id] = choice
        if matched_all and _facts_compatible(tuple(combo.values()), expected_kind=expected_kind):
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
    *,
    decimal_places: int | None = None,
) -> FormulaComputation | None:
    """Compute a verified Decimal result from selected operand cells."""
    if (
        operation.operation not in COMPOUND_FORMULA_OPERATIONS
        or operation.operation in {"mean_annual_ratio", "inventory_turnover"}
    ):
        return None
    expected_kind = PeriodKind.INSTANT if operation.operation == "working_capital" else PeriodKind.DURATION
    ordered = tuple(cells[metric_id] for metric_id in operation.operand_metric_ids if metric_id in cells)
    if len(ordered) != len(operation.operand_metric_ids) or not _facts_compatible(ordered, expected_kind=expected_kind):
        return None
    currency = ordered[0].currency
    try:
        with localcontext() as ctx:
            ctx.prec = 28
            if operation.operation == "working_capital":
                ca = _base_decimal(cells["current_assets"])
                cl = _base_decimal(cells["current_liabilities"])
                if ca is None or cl is None:
                    return None
                result = (ca - cl).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                return FormulaComputation(
                    operation="working_capital",
                    formula="current_assets - current_liabilities",
                    result=result,
                    value_kind="amount",
                    currency=currency,
                    unit=currency or "units",
                    ordered_cells=ordered,
                    rounding_policy="Decimal ROUND_HALF_UP to 2 places after normalization",
                    fiscal_period_label=ordered[0].period or "",
                )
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
                    fiscal_period_label=ordered[0].period or "",
                )
            if operation.operation == "ebitda_margin":
                revenue = _base_decimal(cells["revenue"])
                if revenue is None or revenue <= 0:
                    return None
                result, places = _quantize_once(ebitda / revenue * Decimal(100), decimal_places)
                return FormulaComputation(
                    operation="ebitda_margin",
                    formula="(operating_income + depreciation_and_amortization) / revenue * 100",
                    result=result,
                    value_kind="percent",
                    currency=None,
                    unit="%",
                    ordered_cells=ordered,
                    rounding_policy=f"Decimal ROUND_HALF_UP to {places} places once at rendering",
                    fiscal_period_label=ordered[0].period or "",
                )
            if operation.operation == "ebitda_less_capex":
                capex = _base_decimal(cells["capital_expenditures"])
                if capex is None:
                    return None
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
                    fiscal_period_label=ordered[0].period or "",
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
    decimal_places: int | None = None,
    numerator_name: str | None = None,
    denominator_name: str | None = None,
) -> str:
    """Render one canonical, verifier-checkable calculation sentence."""
    clean_company = company.rstrip(".")
    places = 2 if decimal_places is None else decimal_places
    if operation == "ebitda_margin":
        return f"{clean_company}'s unadjusted EBITDA margin was {result:.{places}f}% for {period}."
    if operation == "mean_annual_ratio":
        num = numerator_name or "numerator"
        den = denominator_name or "denominator"
        return f"{clean_company}'s average annual {num} as a percentage of {den} was {result:.{places}f}% from {period}."
    if operation == "inventory_turnover":
        return f"{clean_company}'s inventory turnover ratio was {result:.{places}f} for {period}."
    amount = _format_amount(result, currency or "USD", requested_scale)
    if operation == "unadjusted_ebitda":
        return f"{clean_company}'s unadjusted EBITDA was {amount} for {period}."
    if operation == "ebitda_less_capex":
        return f"{clean_company}'s unadjusted EBITDA less capital expenditures was {amount} for {period}."
    if operation == "working_capital":
        sign_label = "positive" if result > 0 else "negative" if result < 0 else "zero"
        return f"{clean_company}'s working capital was {amount} ({sign_label}) for {period}."
    raise ValueError(f"Unsupported compound formula operation: {operation}")


@dataclass(frozen=True)
class OperandSlot:
    """One typed operand requirement planned before retrieval."""

    entity_id: str
    metric_id: str
    period: str
    statement_family: str
    role: str


_BALANCE_SHEET_METRICS = frozenset({
    "current_assets",
    "current_liabilities",
    "net_inventory",
    "net_property_plant_equipment",
    "total_assets",
    "total_liabilities",
    "stockholders_equity",
    "accounts_payable",
    "current_net_accounts_receivable",
    "cash_and_equivalents",
    "short_term_investments",
    "noncurrent_assets",
})
_CASH_FLOW_METRICS = frozenset({
    "operating_cash_flow",
    "investing_cash_flow",
    "financing_cash_flow",
    "capital_expenditures",
    "depreciation_and_amortization",
    "dividends",
})


def _statement_family_for_metric(metric_id: str) -> str:
    if metric_id in _BALANCE_SHEET_METRICS:
        return "balance_sheet"
    if metric_id in _CASH_FLOW_METRICS:
        return "cash_flow"
    return "income_statement"


def build_operand_matrix(
    *,
    entity_id: str,
    operation: OperationRequirement,
    periods: Sequence[str],
) -> tuple[OperandSlot, ...]:
    """Build the complete pre-retrieval operand matrix for a supported financial calculation."""
    op = operation.operation
    ordered_periods = tuple(periods)
    if op == "working_capital":
        if not ordered_periods:
            return ()
        target = ordered_periods[-1]
        return (
            OperandSlot(entity_id, "current_assets", target, "balance_sheet", "minuend"),
            OperandSlot(entity_id, "current_liabilities", target, "balance_sheet", "subtrahend"),
        )
    if op == "inventory_turnover":
        pair = resolve_inventory_turnover_periods(ordered_periods)
        if pair is None:
            return ()
        earlier, later = pair
        return (
            OperandSlot(entity_id, "cost_of_revenue", later, "income_statement", "numerator"),
            OperandSlot(entity_id, "net_inventory", earlier, "balance_sheet", "opening_inventory"),
            OperandSlot(entity_id, "net_inventory", later, "balance_sheet", "closing_inventory"),
        )
    if op == "mean_annual_ratio":
        num = operation.numerator_metric_id
        den = operation.denominator_metric_id
        if not num or not den:
            return ()
        slots: list[OperandSlot] = []
        for period in ordered_periods:
            slots.append(OperandSlot(entity_id, num, period, _statement_family_for_metric(num), "numerator"))
            slots.append(OperandSlot(entity_id, den, period, _statement_family_for_metric(den), "denominator"))
        return tuple(slots)
    if op in {"growth", "difference"} and operation.metric_id and len(ordered_periods) >= 2:
        family = _statement_family_for_metric(operation.metric_id)
        return (
            OperandSlot(entity_id, operation.metric_id, ordered_periods[0], family, "prior"),
            OperandSlot(entity_id, operation.metric_id, ordered_periods[-1], family, "current"),
        )
    return tuple(
        OperandSlot(entity_id, mid, period, _statement_family_for_metric(mid), "operand")
        for period in ordered_periods
        for mid in (operation.operand_metric_ids or ((operation.metric_id,) if operation.metric_id else ()))
    )
