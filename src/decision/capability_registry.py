"""Versioned capability registry and shared routing decision for SEC frozen and live entry points (M2)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any

from src.decision.models import QuestionRequirements


class TraceStopCategory(str, Enum):
    """Orthogonal stop categories so every withheld answer points to one actionable layer."""

    OPERATION_UNSUPPORTED = "operation_unsupported"
    ELIGIBLE_FILING_MISSING = "eligible_filing_missing"
    OPERAND_MISSING = "operand_missing"
    EVIDENCE_CONFLICTING = "evidence_conflicting"


@dataclass(frozen=True)
class OperationCapability:
    """Typed registry specification for one supported financial operation."""

    operation_id: str
    family: str  # lookup | period_comparison | percentage_point_change | ratio | average | ranking | disclosure
    formula_variant: str
    required_metrics: tuple[str, ...]
    required_statement_families: tuple[str, ...]
    requires_complete_set: bool = False
    allows_zero_when_absent_on_complete_statement: bool = False
    description: str = ""


CAPABILITY_REGISTRY: dict[str, OperationCapability] = {
    "lookup": OperationCapability(
        operation_id="lookup",
        family="lookup",
        formula_variant="as_reported",
        required_metrics=(),
        required_statement_families=("income_statement", "balance_sheet", "cash_flow"),
        description="Single reported financial statement fact lookup.",
    ),
    "growth": OperationCapability(
        operation_id="growth",
        family="period_comparison",
        formula_variant="(current - prior) / prior * 100",
        required_metrics=(),
        required_statement_families=("income_statement", "balance_sheet", "cash_flow"),
        description="Period-over-period percentage growth.",
    ),
    "difference": OperationCapability(
        operation_id="difference",
        family="period_comparison",
        formula_variant="current - prior",
        required_metrics=(),
        required_statement_families=("income_statement", "balance_sheet", "cash_flow"),
        description="Period-over-period signed difference.",
    ),
    "percentage": OperationCapability(
        operation_id="percentage",
        family="ratio",
        formula_variant="numerator / denominator * 100",
        required_metrics=(),
        required_statement_families=("income_statement", "balance_sheet", "cash_flow"),
        description="Single-period percentage share or margin.",
    ),
    "working_capital": OperationCapability(
        operation_id="working_capital",
        family="period_comparison",
        formula_variant="current_assets - current_liabilities",
        required_metrics=("current_assets", "current_liabilities"),
        required_statement_families=("balance_sheet",),
        description="Working capital at one balance sheet date.",
    ),
    "inventory_turnover": OperationCapability(
        operation_id="inventory_turnover",
        family="ratio",
        formula_variant="cost_of_revenue / mean(opening_inventory, closing_inventory)",
        required_metrics=("cost_of_revenue", "net_inventory"),
        required_statement_families=("income_statement", "balance_sheet"),
        description="Inventory turnover using annual COGS and two-point average inventory.",
    ),
    "mean_annual_ratio": OperationCapability(
        operation_id="mean_annual_ratio",
        family="average",
        formula_variant="mean_y(numerator_y / denominator_y * 100)",
        required_metrics=(),
        required_statement_families=("income_statement", "cash_flow"),
        description="Arithmetic mean of annual ratios over consecutive fiscal years.",
    ),
    "unadjusted_ebitda": OperationCapability(
        operation_id="unadjusted_ebitda",
        family="period_comparison",
        formula_variant="operating_income + depreciation_and_amortization",
        required_metrics=("operating_income", "depreciation_and_amortization"),
        required_statement_families=("income_statement", "cash_flow"),
        description="User-defined unadjusted EBITDA.",
    ),
    "ebitda_margin": OperationCapability(
        operation_id="ebitda_margin",
        family="ratio",
        formula_variant="(operating_income + depreciation_and_amortization) / revenue * 100",
        required_metrics=("operating_income", "depreciation_and_amortization", "revenue"),
        required_statement_families=("income_statement", "cash_flow"),
        description="User-defined unadjusted EBITDA margin.",
    ),
    "ebitda_less_capex": OperationCapability(
        operation_id="ebitda_less_capex",
        family="period_comparison",
        formula_variant="operating_income + depreciation_and_amortization - abs(capital_expenditures)",
        required_metrics=("operating_income", "depreciation_and_amortization", "capital_expenditures"),
        required_statement_families=("income_statement", "cash_flow"),
        description="User-defined unadjusted EBITDA less capital expenditures.",
    ),
    "margin_variance": OperationCapability(
        operation_id="margin_variance",
        family="percentage_point_change",
        formula_variant="(current_margin - prior_margin) * 100 pp",
        required_metrics=("gross_margin", "operating_margin"),
        required_statement_families=("income_statement", "mda"),
        description="Gross or operating margin change in percentage points and basis points.",
    ),
    "debt_movement": OperationCapability(
        operation_id="debt_movement",
        family="period_comparison",
        formula_variant="sum(debt_lines_current) - sum(debt_lines_prior)",
        required_metrics=("short_term_debt", "current_portion_of_long_term_debt", "long_term_debt"),
        required_statement_families=("balance_sheet",),
        requires_complete_set=True,
        allows_zero_when_absent_on_complete_statement=True,
        description="Change in total balance-sheet debt between two fiscal periods.",
    ),
    "quick_ratio": OperationCapability(
        operation_id="quick_ratio",
        family="ratio",
        formula_variant="(current_assets - net_inventory) / current_liabilities",
        required_metrics=("current_assets", "net_inventory", "current_liabilities"),
        required_statement_families=("balance_sheet",),
        requires_complete_set=True,
        allows_zero_when_absent_on_complete_statement=False,
        description="Single-period quick ratio using (current assets - inventories) / current liabilities.",
    ),
    "quick_ratio_change": OperationCapability(
        operation_id="quick_ratio_change",
        family="period_comparison",
        formula_variant="quick_ratio(current) vs quick_ratio(prior) where quick_ratio = (current_assets - net_inventory) / current_liabilities",
        required_metrics=("current_assets", "net_inventory", "current_liabilities"),
        required_statement_families=("balance_sheet",),
        requires_complete_set=True,
        allows_zero_when_absent_on_complete_statement=False,
        description="Two-period quick ratio comparison with percentage and ratio-point change.",
    ),
    "effective_tax_rate_change": OperationCapability(
        operation_id="effective_tax_rate_change",
        family="percentage_point_change",
        formula_variant="effective_tax_rate_current - effective_tax_rate_prior (percentage points)",
        required_metrics=("effective_tax_rate",),
        required_statement_families=("income_statement", "financial_summary"),
        requires_complete_set=True,
        allows_zero_when_absent_on_complete_statement=False,
        description="Effective tax rate change between two fiscal periods in percentage points and basis points.",
    ),
    "cash_flow_category_ranking": OperationCapability(
        operation_id="cash_flow_category_ranking",
        family="ranking",
        formula_variant="argmax/argmin({operating_cash_flow, investing_cash_flow, financing_cash_flow})",
        required_metrics=("operating_cash_flow", "investing_cash_flow", "financing_cash_flow"),
        required_statement_families=("cash_flow",),
        requires_complete_set=True,
        allows_zero_when_absent_on_complete_statement=False,
        description="Complete 3-way ranking across operating, investing, and financing cash flows.",
    ),
    "balance_sheet_category_ranking": OperationCapability(
        operation_id="balance_sheet_category_ranking",
        family="ranking",
        formula_variant="argmax/argmin(section_line_items) subject to sum(items) == section_total",
        required_metrics=("balance_sheet_section_items",),
        required_statement_families=("balance_sheet",),
        requires_complete_set=True,
        allows_zero_when_absent_on_complete_statement=False,
        description="Ranking across all line items of a balance-sheet section with total reconciliation.",
    ),
}


@dataclass(frozen=True)
class CapabilityMatch:
    """Detected M2 capability operation and parsed request parameters."""

    operation_id: str
    periods: tuple[str, ...]
    quarter: int | None = None
    fiscal_year: int | None = None
    direction_query: str | None = None  # "increase" | "decrease" | "improve" | "most" | "least" | "largest" | "smallest"
    section: str | None = None  # "liabilities" | "assets"
    formula_variant: str = ""


@dataclass(frozen=True)
class CapabilityDecision:
    """Unified capability decision shared by frozen SEC graph and live SEC planner."""

    supported: bool
    operation_id: str | None
    family: str | None
    capability: OperationCapability | None
    match: CapabilityMatch | None
    stop_category: TraceStopCategory | None
    stop_reason: str | None

    def to_trace_dict(self) -> dict[str, Any]:
        return {
            "supported": self.supported,
            "operation_id": self.operation_id,
            "family": self.family,
            "formula_variant": self.capability.formula_variant if self.capability else None,
            "stop_category": self.stop_category.value if self.stop_category else None,
            "stop_reason": self.stop_reason,
        }


_FY_RE = re.compile(r"\b(?:fy\s*'?\s*((?:19|20)\d{2}|\d{2})|((?:19|20)\d{2}))\b", re.I)
_Q_FY_RE = re.compile(r"\bq([1-4])\s*(?:of\s+)?(?:fy\s*'?\s*)?((?:19|20)\d{2})\b", re.I)
_EXCLUSION_GUARD_RE = re.compile(
    r"\b(?:exclude|excluding|adjusted\s+(?:non[- ]?gaap|ebit|ebitda)|constant\s+currency|organic(?:ally)?)\b",
    re.I,
)
_DEBT_SECURITIES_GUARD_RE = re.compile(r"\bdebt\s+securities\b|\bregistered\s+to\s+trade\b", re.I)
_DEBT_MOVEMENT_RE = re.compile(
    r"\b(?:increase[ds]?|decrease[ds]?|grow|grew|reduce[ds]?|change[ds]?|movement|higher|lower|more|less)\b"
    r".{0,60}\b(?:total\s+)?debt\b"
    r"|\b(?:total\s+)?debt\b.{0,60}\b(?:increase[ds]?|decrease[ds]?|grow|grew|reduce[ds]?|change[ds]?|movement|higher|lower)\b",
    re.I,
)
_QUICK_RATIO_RE = re.compile(r"\bquick\s+ratio\b|\bacid[- ]test\s+ratio\b", re.I)
_ETR_RE = re.compile(r"\beffective\s+(?:income\s+)?tax\s+rate\b", re.I)
_CF_RANK_RE = re.compile(
    r"\b(?:operating|operations)\b.{0,50}\binvesting\b.{0,50}\bfinancing\b.{0,80}\bcash\s+flow\b"
    r"|\bcash\s+flow\b.{0,80}\b(?:operating|operations)\b.{0,50}\binvesting\b.{0,50}\bfinancing\b",
    re.I,
)
_BS_LIABILITY_RANK_RE = re.compile(
    r"\b(?:largest|biggest|highest|greatest|smallest|lowest)\s+liabilit(?:y|ies)\b.{0,60}\bbalance\s+sheet\b"
    r"|\bbalance\s+sheet\b.{0,60}\b(?:largest|biggest|highest|greatest|smallest|lowest)\s+liabilit(?:y|ies)\b",
    re.I,
)
_BS_ASSET_RANK_RE = re.compile(
    r"\b(?:largest|biggest|highest|greatest|smallest|lowest)\s+assets?\b.{0,60}\bbalance\s+sheet\b"
    r"|\bbalance\s+sheet\b.{0,60}\b(?:largest|biggest|highest|greatest|smallest|lowest)\s+assets?\b",
    re.I,
)


def _extract_sorted_fy_periods(question: str) -> tuple[str, ...]:
    years: list[int] = []
    for m in _FY_RE.finditer(question):
        raw = m.group(1) or m.group(2)
        if not raw:
            continue
        yr = int(raw) if len(raw) == 4 else (2000 + int(raw))
        if 1990 <= yr <= 2040 and yr not in years:
            years.append(yr)
    return tuple(f"FY{y}" for y in sorted(years))


def detect_capability_operation(question: str) -> CapabilityMatch | None:
    """Detect reusable M2 financial operations from a natural-language question."""
    text = " ".join((question or "").split())
    if not text or _EXCLUSION_GUARD_RE.search(text):
        return None
    periods = _extract_sorted_fy_periods(text)
    q_match = _Q_FY_RE.search(text)
    quarter = int(q_match.group(1)) if q_match else None
    q_year = int(q_match.group(2)) if q_match else None

    # 1. Balance-sheet debt movement (requires 2 fiscal years)
    if _DEBT_MOVEMENT_RE.search(text) and not _DEBT_SECURITIES_GUARD_RE.search(text) and len(periods) == 2 and quarter is None:
        direction = "decrease" if re.search(r"\b(?:decrease[ds]?|reduce[ds]?|lower|less)\b", text, re.I) else "increase"
        return CapabilityMatch(
            operation_id="debt_movement",
            periods=periods,
            fiscal_year=int(periods[-1][2:]),
            direction_query=direction,
            formula_variant=CAPABILITY_REGISTRY["debt_movement"].formula_variant,
        )

    # 2. Quick ratio (single period or 2-period comparison)
    if _QUICK_RATIO_RE.search(text):
        if quarter is not None and q_year is not None:
            return CapabilityMatch(
                operation_id="quick_ratio",
                periods=(f"Q{quarter} FY{q_year}",),
                quarter=quarter,
                fiscal_year=q_year,
                formula_variant=CAPABILITY_REGISTRY["quick_ratio"].formula_variant,
            )
        if len(periods) == 2:
            return CapabilityMatch(
                operation_id="quick_ratio_change",
                periods=periods,
                fiscal_year=int(periods[-1][2:]),
                direction_query="improve",
                formula_variant=CAPABILITY_REGISTRY["quick_ratio_change"].formula_variant,
            )
        if len(periods) == 1:
            return CapabilityMatch(
                operation_id="quick_ratio",
                periods=periods,
                fiscal_year=int(periods[0][2:]),
                formula_variant=CAPABILITY_REGISTRY["quick_ratio"].formula_variant,
            )

    # 3. Effective tax rate change (requires 2 fiscal years)
    if _ETR_RE.search(text) and len(periods) == 2 and quarter is None:
        return CapabilityMatch(
            operation_id="effective_tax_rate_change",
            periods=periods,
            fiscal_year=int(periods[-1][2:]),
            formula_variant=CAPABILITY_REGISTRY["effective_tax_rate_change"].formula_variant,
        )

    # 4. Cash flow category ranking (operating vs investing vs financing)
    if _CF_RANK_RE.search(text) and len(periods) == 1 and quarter is None:
        direction = "least" if re.search(r"\b(?:least|lowest|smallest|worst)\b", text, re.I) and not re.search(r"\b(?:most|highest|largest|lost\s+the\s+least)\b", text, re.I) else "most"
        return CapabilityMatch(
            operation_id="cash_flow_category_ranking",
            periods=periods,
            fiscal_year=int(periods[0][2:]),
            direction_query=direction,
            formula_variant=CAPABILITY_REGISTRY["cash_flow_category_ranking"].formula_variant,
        )

    # 5. Balance sheet section ranking (largest/smallest liability or asset)
    if (_BS_LIABILITY_RANK_RE.search(text) or _BS_ASSET_RANK_RE.search(text)) and len(periods) == 1 and quarter is None:
        section = "liabilities" if _BS_LIABILITY_RANK_RE.search(text) else "assets"
        direction = "smallest" if re.search(r"\b(?:smallest|lowest)\b", text, re.I) else "largest"
        return CapabilityMatch(
            operation_id="balance_sheet_category_ranking",
            periods=periods,
            fiscal_year=int(periods[0][2:]),
            direction_query=direction,
            section=section,
            formula_variant=CAPABILITY_REGISTRY["balance_sheet_category_ranking"].formula_variant,
        )

    return None


def classify_stop_category(reason_codes: tuple[str, ...] | list[str]) -> TraceStopCategory:
    """Map low-level runtime reason codes into one of the four actionable stop categories."""
    joined = " ".join(str(r).casefold() for r in reason_codes)
    if any(tok in joined for tok in ("conflict", "contradict", "mismatch", "ambiguous", "incompatible")):
        return TraceStopCategory.EVIDENCE_CONFLICTING
    if any(tok in joined for tok in ("missing_document", "no_eligible_filing", "filing_missing", "not_found_in_corpus", "pinned_issuer")):
        return TraceStopCategory.ELIGIBLE_FILING_MISSING
    if any(tok in joined for tok in ("missing_operand", "incomplete_evidence", "incomplete_comparison", "zero_denominator", "missing_requirement")):
        return TraceStopCategory.OPERAND_MISSING
    return TraceStopCategory.OPERATION_UNSUPPORTED


def resolve_capability(
    question: str,
    requirements: QuestionRequirements | None = None,
) -> CapabilityDecision:
    """Shared capability decision used by both frozen SEC graph and live SEC planner."""
    cap_match = detect_capability_operation(question)
    if cap_match is not None:
        spec = CAPABILITY_REGISTRY[cap_match.operation_id]
        return CapabilityDecision(
            supported=True,
            operation_id=spec.operation_id,
            family=spec.family,
            capability=spec,
            match=cap_match,
            stop_category=None,
            stop_reason=None,
        )

    if requirements is not None and requirements.supported:
        op_id = requirements.operations[0].operation if requirements.operations else "lookup"
        spec = CAPABILITY_REGISTRY.get(op_id)
        return CapabilityDecision(
            supported=True,
            operation_id=op_id,
            family=spec.family if spec else "lookup",
            capability=spec,
            match=None,
            stop_category=None,
            stop_reason=None,
        )

    reasons = requirements.unsupported_reasons if requirements is not None else ("operation_not_recognized",)
    return CapabilityDecision(
        supported=False,
        operation_id=None,
        family=None,
        capability=None,
        match=None,
        stop_category=classify_stop_category(reasons),
        stop_reason=",".join(reasons) if reasons else "operation_not_recognized",
    )
