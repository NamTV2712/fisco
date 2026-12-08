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


DIMENSIONAL_NOTE_OPERATIONS = frozenset({"segment_sales_comparison", "segment_ebitdar_share", "adjusted_performance_measure"})
M14_CAPABILITY_OPERATIONS = frozenset({
    "user_defined_ratio",
    "disclosed_amount_with_exclusions",
    "explicit_disclosure_or_absence",
})
FINANCIAL_NOTE_OPERATIONS = (
    DIMENSIONAL_NOTE_OPERATIONS
    | M14_CAPABILITY_OPERATIONS
    | {"note_member_ranking", "note_member_share"}
)


CAPABILITY_REGISTRY: dict[str, OperationCapability] = {
    "segment_sales_comparison": OperationCapability(
        "segment_sales_comparison", "ranking", "rank the comparable year-over-year sales changes",
        (), ("segment_note",), requires_complete_set=True,
    ),
    "segment_ebitdar_share": OperationCapability(
        "segment_ebitdar_share", "ratio", "property EBITDAR / consolidated adjusted EBITDAR × 100",
        (), ("segment_note",), requires_complete_set=True,
    ),
    "adjusted_performance_measure": OperationCapability(
        "adjusted_performance_measure", "lookup", "issuer-reported adjusted measure with GAAP reconciliation",
        (), ("non_gaap_reconciliation",), requires_complete_set=True,
    ),
    "note_member_ranking": OperationCapability(
        operation_id="note_member_ranking", family="ranking",
        formula_variant="rank members after reconciliation; largest member / reported total × 100",
        required_metrics=(), required_statement_families=("financial_note",), requires_complete_set=True,
        description="Rank the disclosed components of a financial note with a complete reported subtotal.",
    ),
    "note_member_share": OperationCapability(
        operation_id="note_member_share", family="ratio",
        formula_variant="member / reported total × 100",
        required_metrics=(), required_statement_families=("financial_note",), requires_complete_set=True,
        description="Compute a component's percentage of the reported total in the same note.",
    ),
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
    "registered_debt_securities": OperationCapability(
        operation_id="registered_debt_securities",
        family="disclosure",
        formula_variant="sec_cover_section_12b_debt_rows",
        required_metrics=("registered_debt_securities",),
        required_statement_families=("cover_page",),
        requires_complete_set=True,
        description="Complete Section 12(b) registered debt securities table from Form 10-K/10-Q cover.",
    ),
    "geographic_regions_disclosure": OperationCapability(
        operation_id="geographic_regions_disclosure",
        family="disclosure",
        formula_variant="geographic_operations_table_or_item1_regions",
        required_metrics=("geographic_regions",),
        required_statement_families=("business_section", "segment_note"),
        requires_complete_set=True,
        description="Complete list of primary operating geographic regions disclosed in 10-K.",
    ),
    "management_guidance_disclosure": OperationCapability(
        operation_id="management_guidance_disclosure",
        family="disclosure",
        formula_variant="management_disclosed_guidance_revision_or_driver",
        required_metrics=("management_guidance",),
        required_statement_families=("earnings_release", "mda"),
        description="Management-disclosed guidance revision (pp change or stated driver); rejects FiSco forecasts.",
    ),
    "dated_8k_agenda": OperationCapability(
        operation_id="dated_8k_agenda",
        family="disclosure",
        formula_variant="exact_date_8k_item_event_summary",
        required_metrics=("8k_event",),
        required_statement_families=("current_report_8k",),
        description="Key agenda and operative event from a date-matched Form 8-K.",
    ),
    "legal_proceedings_disclosure": OperationCapability(
        operation_id="legal_proceedings_disclosure",
        family="disclosure",
        formula_variant="item3_legal_proceedings_materiality",
        required_metrics=("legal_proceedings",),
        required_statement_families=("item3_legal",),
        description="Item 3 Legal Proceedings disclosure materiality check.",
    ),
    "dividend_policy_disclosure": OperationCapability(
        operation_id="dividend_policy_disclosure",
        family="disclosure",
        formula_variant="item5_dividend_policy_per_share",
        required_metrics=("dividends",),
        required_statement_families=("item5_equity",),
        description="Item 5 dividend policy / annual per-share dividend payment disclosure.",
    ),
    "acquisitions_disclosure": OperationCapability(
        operation_id="acquisitions_disclosure",
        family="disclosure",
        formula_variant="acquisitions_note_completed_transactions",
        required_metrics=("acquisitions",),
        required_statement_families=("acquisitions_note",),
        description="Completed acquisitions disclosed in the Acquisitions / Business Combinations note.",
    ),
    "business_industry_disclosure": OperationCapability(
        operation_id="business_industry_disclosure",
        family="disclosure",
        formula_variant="item1_business_company_industry_description",
        required_metrics=("industry",),
        required_statement_families=("business_section",),
        description="Primary industry and business description from Item 1 Business.",
    ),
    "user_defined_ratio": OperationCapability(
        operation_id="user_defined_ratio",
        family="ratio",
        formula_variant="numerator / denominator (strict basis and period alignment)",
        required_metrics=(),
        required_statement_families=("income_statement", "balance_sheet", "cash_flow", "non_gaap_reconciliation"),
        description="User-defined financial ratio binding adjusted vs GAAP basis, annual vs quarterly period, and issuer definition.",
    ),
    "disclosed_amount_with_exclusions": OperationCapability(
        operation_id="disclosed_amount_with_exclusions",
        family="period_comparison",
        formula_variant="reported_change - sum(disclosed_exclusions)",
        required_metrics=(),
        required_statement_families=("sales_growth_bridge", "non_gaap_reconciliation"),
        requires_complete_set=True,
        description="Disclosed amount or growth bridge preserving FX, pass-through, and one-off exclusions as separate typed operands.",
    ),
    "explicit_disclosure_or_absence": OperationCapability(
        operation_id="explicit_disclosure_or_absence",
        family="disclosure",
        formula_variant="explicit_management_expectation_or_statement_line_inspection",
        required_metrics=(),
        required_statement_families=("income_statement", "financial_note", "mda_disclosure"),
        allows_zero_when_absent_on_complete_statement=True,
        description="Distinguish management-expected future payments from forecasts, and named statement line absence from economic zero.",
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
_REG_DEBT_SEC_RE = re.compile(
    r"\bdebt\s+securities\b.{0,60}\b(?:registered|national\s+securities\s+exchange)\b",
    re.I,
)
_GEO_REGIONS_RE = re.compile(
    r"\bwhat\s+(?:are\s+the\s+)?(?:geographies|geographic\s+(?:regions|markets|areas))\b.{0,60}\boperates?\s+in\b",
    re.I,
)
_GUIDANCE_DISCLOSED_RE = re.compile(
    r"\b(?:why\s+did|by\s+how\s+many\s+percentage\s+points?\s+did|did)\b.{0,80}\b(?:raise|raised|lower|lowered|update|updated|revise|revised)\b.{0,50}\bguidance\b",
    re.I,
)
_FORECAST_REQUEST_RE = re.compile(
    r"\b(?:what\s+will|predict|forecast\s+(?:next|future)|project\s+(?:next|future))\b",
    re.I,
)
_DATED_8K_RE = re.compile(
    r"\b8[- ]?k\b.{0,50}\bdated\s+(?:(?P<d1>\d{1,2})(?:st|nd|rd|th)?\s+(?P<m1>[A-Za-z]+)\s+(?P<y1>(?:19|20)\d{2})|(?P<m2>[A-Za-z]+)\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y2>(?:19|20)\d{2})|(?P<iso>(?:19|20)\d{2}-\d{2}-\d{2}))",
    re.I,
)
_LEGAL_BATTLES_RE = re.compile(
    r"\b(?:ongoing\s+legal\s+battles?|material(?:ly)?\s+(?:important\s+)?(?:ongoing\s+)?legal\s+(?:battles?|proceedings?))\b",
    re.I,
)
_DIVIDEND_PAID_RE = re.compile(
    r"\b(?:has|did)\b.{0,40}\bpaid\s+dividends?\s+to\s+(?:common\s+)?shareholders\b"
    r"|\b(?:stable|consistent|consecutive)\s+(?:trend|history|track\s+record)\s+of\s+dividend"
    r"|\bmaintain\s+a\s+stable\s+trend\s+of\s+dividend\b",
    re.I,
)
_ACQUISITIONS_RE = re.compile(
    r"\b(?:major\s+acquisitions?|companies\s+acquired\s+by)\b",
    re.I,
)
_INDUSTRY_OPERATE_RE = re.compile(
    r"\bwhat\s+industry\s+does\b.{0,60}\boperate\s+in\b",
    re.I,
)
_USER_RATIO_INTEREST_RE = re.compile(
    r"\binterest\s+cover(?:age)?(?:\s+ratio)?\b"
    r"|\b(?:adjusted\s+ebit|operating\s+(?:income|profit))\s+(?:divided\s+by|/|over)\s+(?:annual\s+)?interest\s+expense\b",
    re.I,
)
_CAPITAL_INTENSIVE_RE = re.compile(
    r"\bcapital[- ]intensive\b|\bcapex\s*/\s*revenue\b|\bfixed\s+assets\s*/\s*total\s+assets\b",
    re.I,
)
_EXCLUSION_BRIDGE_RE = re.compile(
    r"\b(?:exclude|excluding)\b.{0,120}\b(?:fx|foreign\s+(?:currency|exchange)|pass[- ]?through|one[- ]?off|comparability|acquisitions?|divestitures?)\b"
    r"|\borganic\s+(?:revenue|sales)\s+growth\b.{0,80}\b(?:exclude|excluding)\b",
    re.I,
)
_UNSUPPORTED_CUSTOM_EXCLUSION_RE = re.compile(
    r"\b(?:exclude|excluding)\b.{0,120}\b(?:undocumented|custom\s+adjustment|marketing\s+spend|customer\s+rebates?|rebates?)\b",
    re.I,
)
_MGMT_EXPECTED_PAYMENT_RE = re.compile(
    r"\bexpect(?:s|ed)?\s+to\s+(?:pay|incur)\b.{0,100}\b(?:spin[- ]?off|separat(?:e|ing|ion)|restructuring|future)\b"
    r"|\b(?:additional|remaining)\s+future\s+cost\b.{0,80}\bexpect\b",
    re.I,
)
_STATEMENT_LINE_ABSENCE_RE = re.compile(
    r"\brestructuring\s+(?:costs?|charges?)\b.{0,80}\b(?:income\s+statements?|statement\s+of\s+income|standalone\s+line)\b"
    r"|\bdirectly\s+outlined\s+in\b.{0,60}\bincome\s+statements?\b",
    re.I,
)
_MONTH_MAP = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}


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
    """Detect reusable M2/M4 financial and disclosure operations from a natural-language question."""
    text = " ".join((question or "").split())
    if not text:
        return None
    periods = _extract_sorted_fy_periods(text)
    q_match = _Q_FY_RE.search(text)
    quarter = int(q_match.group(1)) if q_match else None
    q_year = int(q_match.group(2)) if q_match else None

    compact_quarter = re.search(r"\bQ([1-4])\s*(?:['’]\s*)?((?:19|20)\d{2})\b", text, re.I)
    note_quarter = quarter or (int(compact_quarter[1]) if compact_quarter else None)
    year = q_year or (int(compact_quarter[2]) if compact_quarter else None) or (int(periods[-1][2:]) if periods else None)
    if year is not None and not _FORECAST_REQUEST_RE.search(text):
        note_period = f"Q{note_quarter} FY{year}" if note_quarter else f"FY{year}"
        op, section = None, None
        if re.search(r"\b(?:highest|largest|biggest|most)\b.*\bEBITDAR\b", text, re.I) and re.search(
            r"\b(?:region|segment|property|contribution)\b", text, re.I,
        ):
            op, section = "segment_ebitdar_share", "segment_ebitdar"
        elif re.search(r"\badjusted\s+(?:non[- ]?gaap\s+)?(?:EBITDA|EBIT)\b", text, re.I) and not re.search(
            r"\b(?:coverage|cover|margin|ratio|excluding|segment|change|growth|divided\s+by|interest\s+expense)\b", text, re.I,
        ):
            op, section = "adjusted_performance_measure", "adjusted_measures"
        elif re.search(r"\b(?:segment|region|geographic)\b", text, re.I) and re.search(
            r"\b(?:drag(?:ged)? down|worst|(?:largest|biggest|steepest) (?:drop|decline))\b", text, re.I,
        ) and re.search(r"\b(?:sales|revenues?|top.?line|growth)\b", text, re.I):
            op = "segment_sales_comparison"
            if re.search(r"\b(?:organic|M&A|acquisitions and divestitures)\b", text, re.I):
                section = "organic_sales"
            else:
                section = "geographic_revenue" if note_quarter else "segment_revenue"
        if op is not None:
            measure = "EBITDA" if re.search(r"\bEBITDA\b", text, re.I) else "EBIT"
            return CapabilityMatch(op, (note_period,), quarter=note_quarter, fiscal_year=year,
                                   section=section, direction_query=measure if section == "adjusted_measures" else None,
                                   formula_variant=CAPABILITY_REGISTRY[op].formula_variant)

    # M14 Operation 1: user-defined financial ratio (interest coverage / adjusted EBIT ratio / capital intensity)
    if not _FORECAST_REQUEST_RE.search(text):
        # Do not intercept custom non-EBIT coverage numerators (EBITDAX / EBITDA / DACF); keep Adjusted EBITDAR intact.
        if (
            _USER_RATIO_INTEREST_RE.search(text)
            and not re.search(r"\b(?:ebitdax|ebitda(?!r)|dacf)\b", text, re.I)
            and (periods or year is not None)
        ):
            target_periods = periods or (f"FY{year}",)
            return CapabilityMatch(
                operation_id="user_defined_ratio",
                periods=target_periods,
                quarter=note_quarter,
                fiscal_year=int(target_periods[-1][2:]) if target_periods[-1].startswith("FY") else year,
                section="interest_coverage",
                direction_query="compare" if len(target_periods) >= 2 else "single",
                formula_variant=CAPABILITY_REGISTRY["user_defined_ratio"].formula_variant,
            )
        if _CAPITAL_INTENSIVE_RE.search(text) and periods:
            return CapabilityMatch(
                operation_id="user_defined_ratio",
                periods=(periods[-1],),
                fiscal_year=int(periods[-1][2:]),
                section="capital_intensity",
                direction_query="assess",
                formula_variant=CAPABILITY_REGISTRY["user_defined_ratio"].formula_variant,
            )

    # M14 Operation 2: disclosed amount or growth change with explicit exclusions
    if (
        not _FORECAST_REQUEST_RE.search(text)
        and _EXCLUSION_BRIDGE_RE.search(text)
        and not _UNSUPPORTED_CUSTOM_EXCLUSION_RE.search(text)
        and periods
    ):
        return CapabilityMatch(
            operation_id="disclosed_amount_with_exclusions",
            periods=periods,
            fiscal_year=int(periods[-1][2:]),
            section="sales_growth_bridge",
            formula_variant=CAPABILITY_REGISTRY["disclosed_amount_with_exclusions"].formula_variant,
        )

    # M14 Operation 3: explicit management-expected future payment or named statement line absence check
    if not _FORECAST_REQUEST_RE.search(text):
        if _MGMT_EXPECTED_PAYMENT_RE.search(text):
            return CapabilityMatch(
                operation_id="explicit_disclosure_or_absence",
                periods=periods or ("FY2023",),
                fiscal_year=int(periods[-1][2:]) if periods else None,
                section="management_expected_payment",
                formula_variant=CAPABILITY_REGISTRY["explicit_disclosure_or_absence"].formula_variant,
            )
        if _STATEMENT_LINE_ABSENCE_RE.search(text) and periods:
            return CapabilityMatch(
                operation_id="explicit_disclosure_or_absence",
                periods=(periods[-1],),
                fiscal_year=int(periods[-1][2:]),
                section="statement_line_absence",
                formula_variant=CAPABILITY_REGISTRY["explicit_disclosure_or_absence"].formula_variant,
            )

    # Management-disclosed guidance (may reference constant-currency or organic guidance metrics).
    if _GUIDANCE_DISCLOSED_RE.search(text) and not _FORECAST_REQUEST_RE.search(text):
        is_pp = bool(re.search(r"\bpercentage\s+points?\b|\bhow\s+many\b", text, re.I))
        q_inline = re.search(r"\bfy((?:19|20)\d{2})\s*q([1-4])\b", text, re.I)
        g_q = quarter or (int(q_inline.group(2)) if q_inline else None)
        g_yr = q_year or (int(q_inline.group(1)) if q_inline else (int(periods[-1][2:]) if periods else None))
        return CapabilityMatch(
            operation_id="management_guidance_disclosure",
            periods=(f"Q{g_q} FY{g_yr}",) if g_q and g_yr else periods,
            quarter=g_q,
            fiscal_year=g_yr,
            direction_query="pp_change" if is_pp else "driver",
            formula_variant=CAPABILITY_REGISTRY["management_guidance_disclosure"].formula_variant,
        )

    if _EXCLUSION_GUARD_RE.search(text):
        return None

    if periods and len(periods) == 1 and not re.search(r"\b8-?K\b", text, re.I):
        half = re.search(r"\bH([12])\s*(?:of\s+)?(?:FY\s*)?(?:19|20)\d{2}\b", text, re.I)
        note_quarter = quarter or (int(half[1]) * 2 if half else None)
        year = int(periods[0][2:])
        note_period = f"Q{note_quarter} FY{year}" if note_quarter else periods[0]
        if re.search(r"\bshort[- ]term investments\b", text, re.I) and re.search(
            r"\b(?:largest|biggest|highest|most)\b", text, re.I,
        ):
            op = "note_member_ranking"
            return CapabilityMatch(op, (note_period,), quarter=note_quarter, fiscal_year=year,
                                   section="short_term_investments", formula_variant=CAPABILITY_REGISTRY[op].formula_variant)
        if re.search(r"\brestructuring liabilit(?:y|ies)\b", text, re.I) and re.search(
            r"\b(?:nature|purpose|composition|most|largest|employee|share|percentage|proportion)\b", text, re.I,
        ):
            op = "note_member_share"
            member = re.search(r"\b(employee|fixed asset|other) (?:related )?(?:costs|liabilities)\b", text, re.I)
            return CapabilityMatch(op, (note_period,), quarter=note_quarter, fiscal_year=year,
                                   direction_query=member[1].casefold() if member else None,
                                   section="restructuring_liability", formula_variant=CAPABILITY_REGISTRY[op].formula_variant)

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
        assessment = "liquidity_assessment" if re.search(r"\b(?:healthy|adequate|sufficient|liquidity profile)\b", text, re.I) else None
        if quarter is not None and q_year is not None:
            return CapabilityMatch(
                operation_id="quick_ratio",
                periods=(f"Q{quarter} FY{q_year}",),
                quarter=quarter,
                fiscal_year=q_year,
                direction_query=assessment,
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
                direction_query=assessment,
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

    # 6. SEC Filing Disclosures (M4)
    if _REG_DEBT_SEC_RE.search(text):
        return CapabilityMatch(
            operation_id="registered_debt_securities",
            periods=(f"Q{quarter} FY{q_year}",) if quarter and q_year else periods,
            quarter=quarter,
            fiscal_year=q_year or (int(periods[-1][2:]) if periods else None),
            formula_variant=CAPABILITY_REGISTRY["registered_debt_securities"].formula_variant,
        )

    if _GEO_REGIONS_RE.search(text):
        return CapabilityMatch(
            operation_id="geographic_regions_disclosure",
            periods=periods,
            fiscal_year=int(periods[-1][2:]) if periods else None,
            formula_variant=CAPABILITY_REGISTRY["geographic_regions_disclosure"].formula_variant,
        )

    if _GUIDANCE_DISCLOSED_RE.search(text) and not _FORECAST_REQUEST_RE.search(text):
        # Allow management-disclosed guidance questions even when mentioning "core constant currency"
        is_pp = bool(re.search(r"\bpercentage\s+points?\b|\bhow\s+many\b", text, re.I))
        q_inline = re.search(r"\bfy((?:19|20)\d{2})\s*q([1-4])\b", text, re.I)
        g_q = quarter or (int(q_inline.group(2)) if q_inline else None)
        g_yr = q_year or (int(q_inline.group(1)) if q_inline else (int(periods[-1][2:]) if periods else None))
        return CapabilityMatch(
            operation_id="management_guidance_disclosure",
            periods=(f"Q{g_q} FY{g_yr}",) if g_q and g_yr else periods,
            quarter=g_q,
            fiscal_year=g_yr,
            direction_query="pp_change" if is_pp else "driver",
            formula_variant=CAPABILITY_REGISTRY["management_guidance_disclosure"].formula_variant,
        )

    if (m8 := _DATED_8K_RE.search(text)) is not None:
        iso_date = m8.group("iso")
        if not iso_date:
            m_name = (m8.group("m1") or m8.group("m2") or "").casefold()
            day = int(m8.group("d1") or m8.group("d2"))
            yr = int(m8.group("y1") or m8.group("y2"))
            if m_name in _MONTH_MAP:
                iso_date = f"{yr:04d}-{_MONTH_MAP[m_name]:02d}-{day:02d}"
        if iso_date:
            return CapabilityMatch(
                operation_id="dated_8k_agenda",
                periods=(iso_date,),
                fiscal_year=int(iso_date[:4]),
                section=iso_date,
                formula_variant=CAPABILITY_REGISTRY["dated_8k_agenda"].formula_variant,
            )

    if _LEGAL_BATTLES_RE.search(text):
        return CapabilityMatch(
            operation_id="legal_proceedings_disclosure",
            periods=periods,
            fiscal_year=int(periods[-1][2:]) if periods else None,
            formula_variant=CAPABILITY_REGISTRY["legal_proceedings_disclosure"].formula_variant,
        )

    if _DIVIDEND_PAID_RE.search(text) and len(periods) <= 1:
        is_trend = bool(re.search(r"\b(?:trend|consecutive|consistent|stable)\b", text, re.I))
        return CapabilityMatch(
            operation_id="dividend_policy_disclosure",
            periods=periods,
            fiscal_year=int(periods[0][2:]) if periods else None,
            direction_query="trend" if is_trend else None,
            formula_variant=CAPABILITY_REGISTRY["dividend_policy_disclosure"].formula_variant,
        )

    if _ACQUISITIONS_RE.search(text):
        return CapabilityMatch(
            operation_id="acquisitions_disclosure",
            periods=periods,
            fiscal_year=int(periods[-1][2:]) if periods else None,
            formula_variant=CAPABILITY_REGISTRY["acquisitions_disclosure"].formula_variant,
        )

    if _INDUSTRY_OPERATE_RE.search(text):
        return CapabilityMatch(
            operation_id="business_industry_disclosure",
            periods=periods,
            fiscal_year=int(periods[-1][2:]) if periods else None,
            formula_variant=CAPABILITY_REGISTRY["business_industry_disclosure"].formula_variant,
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
        req_spec = CAPABILITY_REGISTRY.get(op_id)
        return CapabilityDecision(
            supported=True,
            operation_id=op_id,
            family=req_spec.family if req_spec else "lookup",
            capability=req_spec,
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
