"""Unified FinancialQuestionPlan compiler (WP1).

Compiles an incoming natural-language financial question plus optional
authorized workspace issuer context into one immutable, inspectable plan
shared across routing, retrieval, deterministic calculation, generation,
and verification.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.decision.capability_registry import CapabilityDecision, resolve_capability
from src.decision.company_catalog import CompanyCatalog, normalize_entity
from src.decision.financial_formula_compiler import CompiledFormula, compile_explicit_formula
from src.decision.financial_task_contract import FinancialTaskContract, build_task_contract
from src.decision.requirement_extractor import (
    EvidenceEntity,
    EvidenceRequirementExtractor,
    QuestionRequirements,
)

OperationCategory = Literal[
    "lookup",
    "calculation",
    "comparison",
    "ranking",
    "explanation",
    "list",
    "assessment",
    "non_applicability",
]

IssuerResolutionSource = Literal[
    "explicit_question",
    "workspace_context",
    "confirmed_both",
    "unresolved",
    "conflict",
]

FormatKind = Literal[
    "amount",
    "percent",
    "percentage_points",
    "ratio",
    "days",
    "text",
]


class IssuerContext(BaseModel):
    """Typed authorized issuer context supplied by the calling workspace."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    issuer: str = Field(min_length=1)
    entity_id: str | None = None
    aliases: tuple[str, ...] = ()


class PresentationContract(BaseModel):
    """Requested numerical precision, scale, unit, currency, and format."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decimal_places: int | None = None
    scale: str | None = None
    currency: str | None = None
    unit: str | None = None
    format_kind: FormatKind = "text"


class PlanInputSlot(BaseModel):
    """One financial fact required to execute the plan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    metric_id: str = Field(min_length=1)
    period: str | None = None
    statement_family: Literal[
        "income_statement",
        "balance_sheet",
        "cash_flow_statement",
        "note_table",
        "segment_table",
        "disclosure",
        "any",
    ] = "any"
    basis: Literal["consolidated", "segment", "geographic", "product", "any"] = "consolidated"
    dimension: str | None = None
    required: bool = True


class PlanOutputObligation(BaseModel):
    """Explicit material answer obligation derived from the question."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    output_id: str = Field(min_length=1)
    kind: Literal[
        "direct_answer",
        "numeric_result",
        "direction",
        "ranking_winner",
        "entity_list",
        "causal_explanation",
        "assessment",
        "non_applicability_explanation",
        "methodology_disclosure",
    ]
    description: str = Field(min_length=1)
    required: bool = True
    conditional_on: str | None = None


class ConditionalRequirement(BaseModel):
    """An obligation triggered only when a specified runtime condition holds."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    trigger: Literal["metric_non_applicable", "ambiguous_definition", "negative_denominator"]
    obligation: str = Field(min_length=1)
    source_clause: str = Field(min_length=1)


class FinancialQuestionPlan(BaseModel):
    """Immutable shared financial question plan consumed by all pipeline stages."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    original_question: str = Field(min_length=1)
    normalized_question: str = Field(min_length=1)
    normalization_notes: tuple[str, ...] = ()
    entity_scope: tuple[str, ...] = ()
    entity_names: tuple[str, ...] = ()
    authorized_issuer: str | None = None
    issuer_resolution_source: IssuerResolutionSource = "unresolved"
    operation: str = "lookup"
    operation_category: OperationCategory = "lookup"
    metric_definition: str | None = None
    definition_variant: str | None = None
    explicit_user_definition: str | None = None
    periods: tuple[str, ...] = ()
    opening_periods: tuple[str, ...] = ()
    dimensions: tuple[str, ...] = ()
    required_inputs: tuple[PlanInputSlot, ...] = ()
    required_outputs: tuple[PlanOutputObligation, ...] = ()
    source_constraints: tuple[str, ...] = ()
    filing_form_constraints: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    presentation: PresentationContract = Field(default_factory=PresentationContract)
    conditional_requirements: tuple[ConditionalRequirement, ...] = ()
    ambiguity: tuple[str, ...] = ()
    requested_measure: str | None = None
    comparison_basis: str | None = None
    comparison_universe: str | None = None
    geographical_scope: str | None = None
    period_basis: str | None = None
    currency_basis: str | None = None
    adjustment_basis: str | None = None
    alternative_interpretations: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    supported: bool = True
    unsupported_reasons: tuple[str, ...] = ()
    requirements: QuestionRequirements | None = None
    capability: CapabilityDecision | None = None
    task_contract: FinancialTaskContract | None = None
    compiled_formula: CompiledFormula | None = None
    target_payment_years: tuple[int, ...] = ()


# ---- Normalization rules (preserve original financial meaning) ----

_NORMALIZATION_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("fy_short", re.compile(r"\bFY\s*['’]?\s*(\d{2})\b(?!\d)", re.I), r"FY20\1"),
    ("fy_spaced", re.compile(r"\bFY\s+((?:19|20)\d{2})\b", re.I), r"FY\1"),
    ("q_compact", re.compile(r"\bQ([1-4])\s*'?\s*((?:19|20)\d{2})\b", re.I), r"Q\1 FY\2"),
    ("q_of_fy", re.compile(r"\bQ([1-4])\s+of\s+FY\s*((?:19|20)\d{2})\b", re.I), r"Q\1 FY\2"),
    ("year_q", re.compile(r"\b((?:19|20)\d{2})\s+Q([1-4])\b", re.I), r"Q\2 FY\1"),
    ("fy_q", re.compile(r"\bFY\s*((?:19|20)\d{2})\s+Q([1-4])\b", re.I), r"Q\2 FY\1"),
    ("q_short_yr", re.compile(r"\bQ([1-4])\s*['’]\s*(\d{2})\b", re.I), r"Q\1 FY20\2"),
    ("ppne", re.compile(r"\bPPNE\b", re.I), "PP&E"),
    ("cashflow", re.compile(r"\bcash[\s-]*flow\b", re.I), "cash flow"),
    ("da_abbrev", re.compile(r"(?<![A-Za-z0-9])D&A(?![A-Za-z0-9])", re.I), "depreciation and amortization"),
    ("pnl_abbrev", re.compile(r"(?<![A-Za-z0-9])P&L(?![A-Za-z0-9])", re.I), "income statement"),
    ("cogs_abbrev", re.compile(r"\bCOGS\b", re.I), "cost of goods sold"),
)


def normalize_financial_question(question: str) -> tuple[str, tuple[str, ...]]:
    """Normalize common financial shorthand while preserving original meaning."""
    text = " ".join((question or "").replace("\u2019", "'").replace("\u2013", "-").replace("\u2014", "-").split())
    notes: list[str] = []
    for name, pattern, repl in _NORMALIZATION_RULES:
        updated, count = pattern.subn(repl, text)
        if count:
            text = updated
            notes.append(f"{name}:{count}")
    return text, tuple(notes)


# ---- Clause separation: source constraints, formatting, conditionals, explicit definitions ----

_SOURCE_CONSTRAINT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("balance_sheet", re.compile(r"\b(?:balance\s+sheets?|statements?\s+of\s+financial\s+position)\b", re.I)),
    ("cash_flow_statement", re.compile(r"\b(?:cash\s+flow\s+statements?|statements?\s+of\s+cash\s+flows?)\b", re.I)),
    ("income_statement", re.compile(
        r"\b(?:income\s+statements?|statements?\s+of\s+(?:operations|earnings|income))\b", re.I
    )),
    ("footnotes", re.compile(r"\b(?:footnotes?|notes?\s+to\s+(?:the\s+)?consolidated\s+financial\s+statements?)\b", re.I)),
    ("mda", re.compile(r"\b(?:md&a|management'?s\s+discussion)\b", re.I)),
)

_FORM_CONSTRAINT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("10-K", re.compile(r"\b10\s*-?\s*K\b", re.I)),
    ("10-Q", re.compile(r"\b10\s*-?\s*Q\b", re.I)),
    ("8-K", re.compile(r"\b8\s*-?\s*K\b", re.I)),
    ("EARNINGS", re.compile(r"\bearnings\s+releases?\b", re.I)),
)

_CONDITIONAL_NON_APP_RE = re.compile(
    r"(?:if\s+(?:this\s+metric\s+is\s+)?(?:not\s+(?:meaningful|useful|applicable|relevant)|n/?a)\b[^.?!]*[.?!]?)",
    re.I,
)

_EXPLICIT_DEF_RE = re.compile(
    r"(?:defined\s+(?:as|by)|calculated\s+as|computed\s+as|using\s+the\s+formula)\s+([^.?;\n]{6,180})",
    re.I,
)

_ROUNDING_RE = re.compile(
    r"\bround(?:ed|ing)?\s+(?:to\s+)?(?:the\s+nearest\s+)?(zero|one|two|three|four|[0-4])\s+decimal\s+places?\b"
    r"|\b(zero|one|two|three|four|[0-4])\s+decimal\s+places?\b",
    re.I,
)
_WORD_TO_INT = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4}

_SCALE_RE = re.compile(
    r"\b(?:in|expressed\s+in|report(?:ed)?\s+in|give\s+(?:your\s+)?answer\s+in)\s+(?:usd\s+|us\$\s+|\$\s*)?"
    r"(thousands?|millions?|billions?)\b"
    r"|\$\s*(thousands?|millions?|billions?)\b",
    re.I,
)

_EXCLUSION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bexcluding\s+([A-Za-z0-9 &/'-]{2,60}?)(?=[,.;?)]|\b(?:and|from|in|for|of|which|what|who|how)\b|$)", re.I),
    re.compile(r"\bother\s+than\s+([A-Za-z0-9 &/'-]{2,60}?)(?=[,.;?)]|\b(?:and|from|in|for|of|which|what|who|how)\b|$)", re.I),
    re.compile(r"\bexcept(?:\s+for)?\s+([A-Za-z0-9 &/'-]{2,60}?)(?=[,.;?)]|\b(?:and|from|in|for|of|which|what|who|how)\b|$)", re.I),
)


def _extract_source_constraints(text: str) -> tuple[str, ...]:
    # Only treat statement mentions as source constraints when framed as reference/source instruction
    # OR when clearly naming a statement family.
    found: list[str] = []
    for name, pattern in _SOURCE_CONSTRAINT_PATTERNS:
        if pattern.search(text):
            found.append(name)
    return tuple(dict.fromkeys(found))


def _extract_form_constraints(text: str) -> tuple[str, ...]:
    return tuple(name for name, pat in _FORM_CONSTRAINT_PATTERNS if pat.search(text))


def _extract_conditionals(text: str) -> tuple[ConditionalRequirement, ...]:
    items: list[ConditionalRequirement] = []
    for match in _CONDITIONAL_NON_APP_RE.finditer(text):
        items.append(
            ConditionalRequirement(
                trigger="metric_non_applicable",
                obligation="Explain why the requested metric is not meaningful or applicable for this issuer's reporting structure.",
                source_clause=match.group(0).strip(),
            )
        )
    return tuple(items)


def _extract_exclusions(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for pat in _EXCLUSION_PATTERNS:
        for match in pat.finditer(text):
            raw = " ".join(match.group(1).strip(" ,.;:").split())
            if raw and len(raw) >= 2:
                found.append(raw)
    return tuple(dict.fromkeys(found))


def _extract_decimals(text: str, fallback: int | None) -> int | None:
    if fallback is not None:
        return fallback
    match = _ROUNDING_RE.search(text)
    if not match:
        return None
    raw = (match.group(1) or match.group(2) or "").casefold()
    if raw in _WORD_TO_INT:
        return _WORD_TO_INT[raw]
    return int(raw) if raw.isdigit() else None


def _extract_scale(text: str, fallback: str | None) -> str | None:
    if fallback is not None:
        return fallback
    match = _SCALE_RE.search(text)
    if not match:
        return None
    val = (match.group(1) or match.group(2) or "").casefold().rstrip("s")
    return val or None


# ---- Operation & operand compilation ----

@dataclass(frozen=True)
class _CompiledOp:
    operation: str
    category: OperationCategory
    metric_definition: str | None
    format_kind: FormatKind
    inputs: tuple[PlanInputSlot, ...]
    outputs: tuple[PlanOutputObligation, ...]
    periods: tuple[str, ...]
    opening_periods: tuple[str, ...] = ()
    dimensions: tuple[str, ...] = ()
    ambiguity: tuple[str, ...] = ()


def _fy_years(periods: tuple[str, ...]) -> list[int]:
    years: list[int] = []
    for p in periods:
        m = re.fullmatch(r"FY((?:19|20)\d{2})", p)
        if m:
            yr = int(m.group(1))
            if yr not in years:
                years.append(yr)
    return sorted(years)


def _expand_year_range(text: str, periods: tuple[str, ...]) -> tuple[str, ...]:
    years = _fy_years(periods)
    if len(years) == 2 and years[1] > years[0] and (years[1] - years[0]) <= 5:
        if re.search(
            r"\b(?:[2-6][\s-]*year\s+average|average\s+over|from\s+FY\d{4}\s+to\s+FY\d{4}|between\s+FY\d{4}\s+and\s+FY\d{4}|FY\d{4}\s*-\s*FY\d{4})\b",
            text,
            re.I,
        ):
            return tuple(f"FY{y}" for y in range(years[0], years[1] + 1))
    return periods


def _compile_operation(
    normalized: str,
    requirements: QuestionRequirements,
    capability: CapabilityDecision | None,
    exclusions: tuple[str, ...],
    conditionals: tuple[ConditionalRequirement, ...],
) -> _CompiledOp:
    low = normalized.casefold()
    base_periods = requirements.periods
    if not base_periods:
        # Extract any normalized FY/Q mentions directly
        q_hits = [f"Q{m.group(1)} FY{m.group(2)}" for m in re.finditer(r"\bQ([1-4])\s+FY((?:19|20)\d{2})\b", normalized)]
        fy_hits = [f"FY{m.group(1)}" for m in re.finditer(r"(?<!Q[1-4] )\bFY((?:19|20)\d{2})\b", normalized)]
        base_periods = tuple(dict.fromkeys([*q_hits, *fy_hits]))
    periods = _expand_year_range(normalized, base_periods)
    fy_years = _fy_years(periods)
    latest_fy = f"FY{fy_years[-1]}" if fy_years else (periods[-1] if periods else None)
    prior_fy = f"FY{fy_years[-1] - 1}" if fy_years else None

    def _slot(metric_id: str, period: str | None, family: str = "any", basis: str = "consolidated") -> PlanInputSlot:
        return PlanInputSlot(
            metric_id=metric_id,
            period=period,
            statement_family=family,  # type: ignore[arg-type]
            basis=basis,  # type: ignore[arg-type]
        )

    def _cond_outputs() -> list[PlanOutputObligation]:
        return [
            PlanOutputObligation(
                output_id=f"conditional_{idx}",
                kind="non_applicability_explanation",
                description=c.obligation,
                required=False,
                conditional_on=c.trigger,
            )
            for idx, c in enumerate(conditionals)
        ]

    if len(periods) == 2 and re.search(r"\b(?:operating income|operating profit)\b", low) and re.search(
        r"\b(?:growth|year.over.year change)\b", low
    ) and "margin" not in low and "adjusted operating" not in low.replace("unadjusted", "") and "percent" in low:
        return _CompiledOp(
            operation="operating_income_growth", category="calculation", metric_definition="operating_income",
            periods=periods, inputs=tuple(_slot("operating_income", p, "income_statement") for p in periods),
            outputs=(PlanOutputObligation(output_id="growth", kind="numeric_result", description="Growth rate"),),
            format_kind="percent",
        )
    if len(periods) == 2 and re.search(r"\bcash\s+(?:and|&)\s+cash equivalents\b", low) and re.search(
        r"\b(?:drop|decline|decrease|increase|change)\b", low
    ) and not re.search(r"restricted|percent|%", low):
        return _CompiledOp(
            operation="cash_balance_change", category="comparison", metric_definition="cash_and_equivalents",
            periods=periods, inputs=tuple(_slot("cash_and_equivalents", p, "balance_sheet") for p in periods),
            outputs=(PlanOutputObligation(output_id="change", kind="numeric_result", description="Cash change"),
                     PlanOutputObligation(output_id="direction", kind="direction", description="Direction")),
            format_kind="amount",
        )
    if len(periods) == 1 and not re.search(r"ratio|margin|growth|percent|change|why|compare|%", low):
        if re.search(r"\b(?:amount of|total|ending) (?:inventories|inventory)\b", low) and not re.search(
            r"turnover|average|obsolete|days|write.down|raw material|finished goods|work in process", low
        ):
            return _CompiledOp(
                operation="inventory_amount", category="calculation", metric_definition="net_inventory",
                periods=periods, inputs=(_slot("net_inventory", periods[0], "balance_sheet"),),
                outputs=(PlanOutputObligation(output_id="amount", kind="numeric_result", description="Inventory"),),
                format_kind="amount",
            )
        payment = bool(re.search(r"\bpaid dividends to common shareholders\b", low))
        cash = bool(re.search(r"\bhow much\b.*\bcash flow from operating activities\b", low))
        if payment or cash:
            metric = "dividends" if payment else "operating_cash_flow"
            return _CompiledOp(
                operation="common_dividends_paid" if payment else "operating_cash_flow_amount",
                category="calculation", metric_definition=metric, periods=periods,
                inputs=(_slot(metric, periods[0], "cash_flow_statement"),),
                outputs=(PlanOutputObligation(output_id="amount", kind="numeric_result", description=metric),),
                format_kind="amount",
            )

    if (re.search(r"\bgross margins?\b",low) and "consistent" in low and re.search(r"\d+(?:\.\d+)?\s*%", low)
            and not periods):
        return _CompiledOp(operation="gross_margin_consistency",category="assessment",
            metric_definition="gross_margin",periods=(),format_kind="percentage_points",
            inputs=(_slot("gross_profit",None,"income_statement"),_slot("revenue",None,"income_statement")),
            outputs=(PlanOutputObligation(output_id="consistency",kind="assessment",description="Largest adjacent change"),
                     *_cond_outputs()))
    disclosure = None
    if re.search(r"retain (?:its )?card ?members",low) and len(periods)==1:
        disclosure = "member_retention"
    elif "restructuring liability" in low and "purpose" in low and len(periods)==1:
        disclosure = "restructuring_purpose"
    elif "liquidat" in low and "shareholder" in low and len(periods)==1:
        disclosure = "book_value_scenario"
    elif "gross margin" in low and "consistent" in low and "relevant" in low:
        disclosure = "bank_margin_applicability"
    elif "net income" in low and re.search(r"non.recurring|not in .{1,90}standard business|one.time",low) and len(periods)==1:
        disclosure = "material_income_event"
    elif "high growth" in low and len(periods)==1:
        disclosure = "growth_assessment"
    elif "adjusted eps" in low and "accelerat" in low and len(periods)==1:
        disclosure = "guidance_acceleration"
    elif "discontinued operation" in low and "which" in low and "segment" in low:
        disclosure = "discontinued_segment"
    elif re.search(r"\b(?:is|are)\b.{1,60}\b(?:spinning\s+off|divesting)\b", low) and len(periods) == 1:
        disclosure = "transaction_status"
    elif "separation" in low and ("cash proceeds" in low or "gain" in low):
        disclosure = "separation_cash" if "cash proceeds" in low else "separation_gain"
    elif re.search(r"\bvar\b",low) and "prior year" in low and "decrease" in low:
        disclosure = "quarterly_risk"
    elif len(periods)==1 and periods[0].startswith("FY"):
        if re.search(r"\b(?:major|main|principal|primary)\s+products and services\b",low):
            disclosure = "product_portfolio"
        elif re.search(r"(?:what drove|drivers? of|why did) (?:net )?(?:revenue|sales) (?:growth|change|decline)",low):
            disclosure = "revenue_drivers"
        elif "sales growth" in low and "international" in low and re.search(r"\b(?:us|u\.s\.?|domestic)\b",low):
            disclosure = "geographic_sales_growth"
    elif (len(periods)==2 and "stores" in low and "change" in low and "number" in low
          and not re.search(r"domestic|international|same.store|comparable|average|percent|%",low)):
        disclosure = "store_count_change"
    if disclosure:
        return _CompiledOp(operation=disclosure,category="explanation",metric_definition=disclosure,
            periods=periods,format_kind="text",inputs=(_slot(disclosure,latest_fy,"disclosure"),),
            outputs=(PlanOutputObligation(output_id="assessment",kind="assessment",description=disclosure),))
    ranking = None
    if "segment" in low and len(periods) == 2 and re.search(r"sales|revenue", low) and re.search(
        r"proportionally increase the most|highest (?:sales|revenue) growth", low
    ):
        ranking = "segment_revenue_growth"
    if len(periods) == 1 and periods[0].startswith("Q"):
        if "business segment" in low and "highest net income" in low:
            ranking = "business_line_max_income"
        elif "business segment" in low and "lowest net revenue" in low:
            ranking = "business_line_min_revenue"
        elif "product categor" in low and "domestic" in low and "best" in low and "top line" in low:
            ranking = "domestic_category_revenue"
    if ranking:
        metric = "net_income" if ranking.endswith("income") else "revenue"
        return _CompiledOp(operation=ranking, category="ranking", metric_definition=metric,
            periods=periods, format_kind="percent" if ranking.endswith("growth") else "amount",
            inputs=tuple(_slot(metric, p, "segment_table", "segment") for p in periods),
            outputs=(PlanOutputObligation(output_id="winner", kind="ranking_winner", description=ranking),),
            dimensions=("product_category","geography") if ranking.startswith("domestic") else ("segment",))
    if (len(periods) == 2 and all(p.startswith("Q") for p in periods)
            and re.search(r"net (?:earnings|income) as a percent(?:age)? of sales",low)
            and "adjusted" not in low):
        return _CompiledOp(operation="quarterly_earnings_margin_change", category="comparison",
            metric_definition="net_margin", periods=tuple(sorted(periods,key=lambda p:(p[-4:],p[:2]))),
            inputs=tuple(_slot(m,p,"income_statement") for p in periods for m in ("net_income","revenue")),
            outputs=(PlanOutputObligation(output_id="movement",kind="numeric_result",description="Margin change"),
                     PlanOutputObligation(output_id="direction",kind="direction",description="Direction")),
            format_kind="percentage_points")

    # 0. Future benefit payment schedule (separate filing period from scheduled future payment year!)
    if re.search(r"\b(?:future\s+benefit\s+payments?|estimated\s+.*benefit\s+payments?|expect\w*\s+to\s+pay\s+for\s+(?:its\s+)?retirees?)\b", low):
        m_asof = re.search(r"\bas\s+of\s+(?:fy\s*)?((?:19|20)\d{2})\b", low)
        m_in_yr = re.search(r"\b(?:in|for)\s+((?:19|20)\d{2})\b", low)
        filing_p = (f"FY{m_asof.group(1)}",) if m_asof else (periods[:1] if periods else ())
        pay_yrs = (int(m_in_yr.group(1)),) if m_in_yr else ()
        return _CompiledOp(
            operation="future_benefit_payment",
            category="lookup",
            metric_definition="future_benefit_payments",
            format_kind="amount",
            periods=filing_p,
            dimensions=tuple(str(y) for y in pay_yrs),
            inputs=(_slot("future_benefit_payments", filing_p[0] if filing_p else None, "note_table"),),
            outputs=(
                PlanOutputObligation(output_id="future_benefit_payments", kind="numeric_result", description="Scheduled future retiree benefit payments"),
                *_cond_outputs(),
            ),
        )

    # 0b. Derivative notional ranking (must precede generic compare/lookup)
    if re.search(r"\bderivative\b", low) and re.search(r"\bnotional\b", low) and re.search(r"\b(?:highest|largest|most|greatest|max)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="derivative_notional_ranking",
            category="ranking",
            metric_definition="derivative_notional",
            format_kind="amount",
            periods=(p,) if p else (),
            inputs=(_slot("derivative_notional", p, "note_table"),),
            outputs=(
                PlanOutputObligation(output_id="winner", kind="ranking_winner", description="Derivative instrument with highest notional value"),
                *_cond_outputs(),
            ),
        )

    # 0c. Quarterly share of annual expenditure / share repurchases
    if re.search(r"\b(?:what\s+(?:%|percent(?:age)?)|percent(?:age)?\s+of)\b", low) and re.search(
        r"\bq[1-4]\b", low
    ) and re.search(r"\b(?:repurchase|buyback|spend|expenditure|capex)\b", low):
        p = latest_fy
        q_match = re.search(r"\bQ([1-4])\s+FY((?:19|20)\d{2})\b", normalized)
        q_lbl = f"Q{q_match.group(1)} FY{q_match.group(2)}" if q_match else (periods[0] if periods else None)
        fy_lbl = f"FY{q_match.group(2)}" if q_match else p
        return _CompiledOp(
            operation="quarterly_expenditure_share",
            category="calculation",
            metric_definition="share_repurchases",
            format_kind="percent",
            periods=tuple(dict.fromkeys(x for x in (q_lbl, fy_lbl) if x)),
            inputs=(
                _slot("share_repurchases_quarterly", q_lbl, "disclosure"),
                _slot("share_repurchases_annual", fy_lbl, "disclosure"),
            ),
            outputs=(
                PlanOutputObligation(output_id="quarterly_share_percent", kind="numeric_result", description="Quarterly share of annual expenditure"),
                *_cond_outputs(),
            ),
        )

    # 0d. Explicit statement-line absence with user-defined zero rule
    if re.search(r"\b(?:if\s+[^.?]*\bnot\s+(?:explicitly\s+|separately\s+)?outlined|state\s+0\b|answer\s+0\b|report\s+0\b)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="statement_line_absence",
            category="lookup",
            metric_definition="statement_line_check",
            format_kind="amount",
            periods=(p,) if p else (),
            inputs=(_slot("statement_line_check", p, "income_statement"),),
            outputs=(
                PlanOutputObligation(output_id="zero_if_absent_result", kind="numeric_result", description="Disclosed amount or 0 if not separately outlined"),
                *_cond_outputs(),
            ),
        )

    # 0e. Expense component direction (e.g. wages/payroll as % of sales — distinct from aggregate SG&A)
    if re.search(r"\b(?:did|has|was)\b", low[:25]) and re.search(
        r"\b(?:wages?|payroll|labor|marketing|advertising)\s+(?:expense|costs?)?\b", low
    ) and re.search(r"\b(?:increase|decrease|grow|decline|higher|lower)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="expense_component_direction",
            category="comparison",
            metric_definition="expense_component_direction",
            format_kind="text",
            periods=(p,) if p else (),
            inputs=(_slot("expense_component_direction", p, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="component_direction", kind="direction", description="Direction of requested expense component"),
                *_cond_outputs(),
            ),
        )

    # 0f. Expense / inventory driver management explanation (must precede numeric percentage/growth!)
    if re.search(r"\b(?:what\s+drove|why\s+did|drivers?\s+of|explain\s+why)\b", low) and re.search(
        r"\b(?:sg&a|selling,?\s+general|merchandise\s+inventories?|inventories?|inventory\s+balance|operating\s+expenses?)\b", low
    ):
        p = latest_fy
        return _CompiledOp(
            operation="expense_driver_explanation",
            category="explanation",
            metric_definition="expense_drivers",
            format_kind="text",
            periods=(p,) if p else (),
            inputs=(_slot("expense_drivers", p, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="primary_drivers", kind="causal_explanation", description="Management-disclosed drivers and offsets"),
                *_cond_outputs(),
            ),
        )

    # 0g. Revenue concentration threshold (e.g. product/service categories > 20% of revenue)
    if re.search(r"\b(?:product|service|segment)\s+categor", low) and re.search(
        r"\b(?:more\s+than|over|exceed\w*|greater\s+than)\s+\d+(?:\.\d+)?\s*%\s+of\b", low
    ) and re.search(r"\b(?:revenue|sales)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="revenue_concentration",
            category="assessment",
            metric_definition="revenue_concentration",
            format_kind="text",
            periods=(p,) if p else (),
            inputs=(_slot("revenue", p, "income_statement"), _slot("segment_revenue", p, "segment_table", "segment")),
            outputs=(
                PlanOutputObligation(output_id="direct_threshold_conclusion", kind="assessment", description="Categories exceeding revenue threshold"),
                *_cond_outputs(),
            ),
        )

    # 0h. Disclosed management production rate / guidance forecast
    if re.search(r"\b(?:production\s+rate|production\s+guidance|production\s+outlook)\b", low) or (
        re.search(r"\bforecast\w*\b", low) and re.search(r"\bproduction\b", low)
    ):
        return _CompiledOp(
            operation="production_guidance",
            category="explanation",
            metric_definition="production_guidance",
            format_kind="text",
            periods=periods,
            inputs=(_slot("production_guidance", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="disclosed_production_rates", kind="direct_answer", description="Management-disclosed production forecast"),
                *_cond_outputs(),
            ),
        )

    # 0i. Business cyclicality, executive experience similarity, board nominee voting, legal proceedings
    if re.search(r"\bcyclical(?:ity)?\b", low):
        return _CompiledOp(
            operation="business_cyclicality",
            category="assessment",
            metric_definition="business_cyclicality",
            format_kind="text",
            periods=periods,
            inputs=(_slot("business_cyclicality", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_yes_no_conclusion", kind="assessment", description="Cyclicality assessment"), *_cond_outputs()),
        )
    if re.search(r"\bceo\b", low) and re.search(r"\b(?:previous|prior)\s+ceo\s+experience\b|\bsimilar\s+(?:company|business)\b", low):
        return _CompiledOp(
            operation="executive_experience_assessment",
            category="assessment",
            metric_definition="executive_experience",
            format_kind="text",
            periods=periods,
            inputs=(_slot("executive_experience", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_yes_no_conclusion", kind="assessment", description="Executive experience assessment"), *_cond_outputs()),
        )
    if re.search(r"\bnominees?\b", low) and re.search(r"\bvotes?\s+against\b", low):
        return _CompiledOp(
            operation="voting_results_comparison",
            category="ranking",
            metric_definition="shareholder_voting_results",
            format_kind="text",
            periods=periods,
            inputs=(_slot("shareholder_voting_results", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_yes_no_conclusion", kind="ranking_winner", description="Nominee votes-against comparison"), *_cond_outputs()),
        )
    if re.search(r"\b(?:ongoing\s+)?legal\s+(?:battles?|proceedings?|matters?|litigation)\b", low):
        return _CompiledOp(
            operation="legal_proceedings_disclosure",
            category="explanation",
            metric_definition="legal_proceedings",
            format_kind="text",
            periods=periods,
            inputs=(_slot("legal_proceedings", latest_fy, "disclosure"),),
            outputs=(PlanOutputObligation(output_id="direct_assessment", kind="direct_answer", description="Material legal proceedings disclosure"), *_cond_outputs()),
        )

    # 1. Operating cash flow ratio
    if re.search(r"\boperating\s+cash\s+flow\s+ratio\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="operating_cash_flow_ratio",
            category="calculation",
            metric_definition="operating_cash_flow_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("cash_from_operations", p, "cash_flow_statement"),
                _slot("current_liabilities", p, "balance_sheet"),
            ),
            outputs=(
                PlanOutputObligation(output_id="ratio", kind="numeric_result", description="Operating cash flow ratio"),
                *_cond_outputs(),
            ),
        )

    # 2. Working capital ratio / current ratio
    if re.search(r"\b(?:working\s+capital\s+ratio|current\s+ratio)\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="working_capital_ratio",
            category="calculation",
            metric_definition="working_capital_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("current_assets", p, "balance_sheet"),
                _slot("current_liabilities", p, "balance_sheet"),
            ),
            outputs=(
                PlanOutputObligation(output_id="ratio", kind="numeric_result", description="Working capital / current ratio"),
                *_cond_outputs(),
            ),
        )

    # 3. Quick ratio (with optional liquidity assessment)
    if re.search(r"\bquick\s+ratio\b", low):
        needs_assess = bool(re.search(r"\b(?:healthy|adequate|sufficient|liquidity\s+profile|assess|evaluate|strong)\b", low))
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        inputs: list[PlanInputSlot] = []
        for p in target_periods:
            inputs.extend([
                _slot("cash", p, "balance_sheet"),
                _slot("marketable_securities", p, "balance_sheet"),
                _slot("accounts_receivable", p, "balance_sheet"),
                _slot("current_assets", p, "balance_sheet"),
                _slot("net_inventory", p, "balance_sheet"),
                _slot("current_liabilities", p, "balance_sheet"),
            ])
        outs = [
            PlanOutputObligation(output_id="quick_ratio", kind="numeric_result", description="Quick ratio"),
            PlanOutputObligation(output_id="methodology", kind="methodology_disclosure", description="Disclose liquid asset convention"),
        ]
        if needs_assess:
            outs.append(PlanOutputObligation(output_id="liquidity_assessment", kind="assessment", description="Qualified liquidity assessment"))
        if len(target_periods) >= 2:
            outs.append(PlanOutputObligation(output_id="direction", kind="direction", description="Direction of quick ratio change"))
        return _CompiledOp(
            operation="quick_ratio_change" if len(target_periods) >= 2 else "quick_ratio",
            category="assessment" if needs_assess else ("comparison" if len(target_periods) >= 2 else "calculation"),
            metric_definition="quick_ratio",
            format_kind="ratio",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(*outs, *_cond_outputs()),
        )

    # 4. FCF conversion
    if re.search(r"\b(?:fcf|free\s+cash\s+flow)\s+conversion\b", low):
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        is_trend = bool(re.search(r"\b(?:improv\w*|deteriorat\w*|chang\w*|compar\w*|increas\w*|decreas\w*|trend)\b", low))
        if is_trend and len(target_periods) == 1 and prior_fy:
            target_periods = (prior_fy, target_periods[0])
        inputs = []
        for p in target_periods:
            inputs.extend([
                _slot("cash_from_operations", p, "cash_flow_statement"),
                _slot("capital_expenditures", p, "cash_flow_statement"),
                _slot("net_income", p, "income_statement"),
            ])
        outs = [PlanOutputObligation(output_id="fcf_conversion", kind="numeric_result", description="FCF conversion ratio/percentage")]
        if len(target_periods) >= 2 or is_trend:
            outs.append(PlanOutputObligation(output_id="direction", kind="direction", description="Direction and change in FCF conversion"))
        return _CompiledOp(
            operation="fcf_conversion",
            category="comparison" if len(target_periods) >= 2 else "calculation",
            metric_definition="fcf_conversion",
            format_kind="percent",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(*outs, *_cond_outputs()),
        )

    # 4b. Free Cash Flow (FCF = cash from operations - capex)
    if (
        re.search(r"\b(?:free\s+cash\s+flow|fcf)\b", low)
        and not re.search(r"\b(?:conversion|margin|yield|ratio|growth|change|per\s+share|average|avg|mean|compare|why|drove)\b", low)
        and len(periods) == 1
    ):
        p = periods[0]
        return _CompiledOp(
            operation="free_cash_flow",
            category="calculation",
            metric_definition="free_cash_flow",
            format_kind="amount",
            periods=(p,),
            inputs=(
                _slot("cash_from_operations", p, "cash_flow_statement"),
                _slot("capital_expenditures", p, "cash_flow_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="free_cash_flow_amount", kind="numeric_result", description="Free cash flow (cash from operations minus capital expenditures)"),
                *_cond_outputs(),
            ),
        )

    # 5. D&A margin (depreciation and amortization as % of revenue)
    if re.search(r"\bdepreciation\s+and\s+amortization\b.*\b(?:margin|%\s+of\s+(?:revenue|net\s+sales)|percent(?:age)?\s+of\s+(?:revenue|net\s+sales))\b", low) or re.search(
        r"\bdepreciation\s+and\s+amortization\s+(?:%\s+|percent(?:age)?\s+)?margin\b", low
    ):
        p = latest_fy
        return _CompiledOp(
            operation="da_margin",
            category="calculation",
            metric_definition="da_margin",
            format_kind="percent",
            periods=(p,) if p else (),
            inputs=(
                _slot("depreciation_and_amortization", p, "cash_flow_statement"),
                _slot("revenue", p, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="da_margin", kind="numeric_result", description="D&A percentage of revenue"),
                *_cond_outputs(),
            ),
        )

    # 5b. Cash Conversion Cycle (CCC) — MUST precede DPO/DIO/DSO so embedded formulas never hijack CCC!
    if re.search(r"\bcash\s+conversion\s+cycle\b|\bccc\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("revenue", p, "income_statement"),
            _slot("cost_of_revenue", p, "income_statement"),
            _slot("net_inventory", p, "balance_sheet"),
            _slot("current_net_accounts_receivable", p, "balance_sheet"),
            _slot("accounts_payable", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.extend([
                _slot("net_inventory", prior_fy, "balance_sheet"),
                _slot("current_net_accounts_receivable", prior_fy, "balance_sheet"),
                _slot("accounts_payable", prior_fy, "balance_sheet"),
            ])
        return _CompiledOp(
            operation="cash_conversion_cycle",
            category="calculation",
            metric_definition="cash_conversion_cycle",
            format_kind="days",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="cash_conversion_cycle_days", kind="numeric_result", description="Cash Conversion Cycle (DIO + DSO - DPO in days)"),
                *_cond_outputs(),
            ),
        )

    # 5c. Fixed Asset Turnover — MUST precede generic asset turnover!
    if re.search(r"\bfixed\s+asset\s+turnover\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("revenue", p, "income_statement"),
            _slot("net_property_plant_equipment", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("net_property_plant_equipment", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="fixed_asset_turnover",
            category="calculation",
            metric_definition="fixed_asset_turnover",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="fixed_asset_turnover_ratio", kind="numeric_result", description="Fixed asset turnover ratio"),
                *_cond_outputs(),
            ),
        )

    # 5d. Total Asset Turnover
    if re.search(r"\b(?:total\s+)?asset\s+turnover(?:\s+ratio)?\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("revenue", p, "income_statement"),
            _slot("total_assets", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("total_assets", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="total_asset_turnover",
            category="calculation",
            metric_definition="total_asset_turnover",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="total_asset_turnover_ratio", kind="numeric_result", description="Total asset turnover ratio"),
                *_cond_outputs(),
            ),
        )

    # 5e. Capital Intensity
    if re.search(r"\bcapital[- ]intens(?:ity|ive)\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("total_assets", p, "balance_sheet"),
            _slot("revenue", p, "income_statement"),
            _slot("net_property_plant_equipment", p, "balance_sheet"),
            _slot("net_income", p, "income_statement"),
        ]
        if prior_fy:
            inputs.append(_slot("total_assets", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="capital_intensity",
            category="assessment",
            metric_definition="capital_intensity",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="direct_assessment", kind="assessment", description="Capital intensity assessment"),
                PlanOutputObligation(output_id="asset_to_revenue_ratio", kind="numeric_result", description="Total Assets / Revenue ratio"),
                *_cond_outputs(),
            ),
        )

    # 5f. Gross Margin Profile / Improvement (1 or 2 FYs)
    if re.search(r"\bgross\s+margin\s+profile\b|\bimprov\w*\s+gross\s+margin\b", low):
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        if len(target_periods) == 1 and prior_fy:
            target_periods = (prior_fy, target_periods[0])
        inputs = []
        for p in target_periods:
            inputs.append(_slot("gross_profit", p, "income_statement"))
            inputs.append(_slot("revenue", p, "income_statement"))
        return _CompiledOp(
            operation="gross_margin_profile",
            category="comparison",
            metric_definition="gross_margin",
            format_kind="percentage_points",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="direct_direction_conclusion", kind="direction", description="Gross margin profile improvement conclusion"),
                PlanOutputObligation(output_id="gross_margin_comparison", kind="numeric_result", description="Comparative gross margins"),
                *_cond_outputs(),
            ),
        )

    # 5g-0. Multi-year Revenue CAGR (2 explicit FY endpoints)
    if (
        len(fy_years) >= 2
        and re.search(r"\b(?:cagr|compound\s+annual\s+growth\s+rate)\b", low)
        and re.search(r"\b(?:revenue|net\s+sales|total\s+sales)\b", low)
        and not re.search(r"\b(?:segment|international|domestic|why|drove|margin|adjusted|organic|constant[- ]currency)\b", low)
    ):
        start_fy, end_fy = f"FY{fy_years[0]}", f"FY{fy_years[-1]}"
        return _CompiledOp(
            operation="revenue_cagr",
            category="calculation",
            metric_definition="revenue_cagr",
            format_kind="percent",
            periods=(start_fy, end_fy),
            inputs=(
                _slot("revenue", start_fy, "income_statement"),
                _slot("revenue", end_fy, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="revenue_cagr_percent", kind="numeric_result", description="Compound annual revenue growth rate"),
                *_cond_outputs(),
            ),
        )

    # 5g. Year-over-year Revenue Growth (consolidated, 2 FYs)
    if len(periods) == 2 and re.search(r"\b(?:year.over.year\s+(?:change|growth)\s+in\s+(?:total\s+)?(?:revenue|net\s+sales)|(?:total\s+)?(?:revenue|net\s+sales)\s+(?:growth|year.over.year\s+change))\b", low) and not re.search(
        r"\b(?:segment|international|domestic|why|drove|margin)\b", low
    ):
        ordered_p = tuple(sorted(periods, key=lambda x: int(x[-4:]) if x[-4:].isdigit() else 0))
        return _CompiledOp(
            operation="revenue_growth",
            category="comparison",
            metric_definition="revenue",
            format_kind="percent",
            periods=ordered_p,
            inputs=tuple(_slot("revenue", p, "income_statement") for p in ordered_p),
            outputs=(
                PlanOutputObligation(output_id="revenue_growth_percent", kind="numeric_result", description="Year-over-year revenue growth percentage"),
                *_cond_outputs(),
            ),
        )

    # 5h. Effective Tax Rate Comparison (2 FYs)
    if re.search(r"\beffective\s+(?:income\s+)?tax\s+rate\b", low) and (len(periods) == 2 or re.search(r"\b(?:chang\w*|compar\w*)\b", low)):
        ordered_p = tuple(sorted(periods, key=lambda x: int(x[-4:]) if x[-4:].isdigit() else 0))
        if len(ordered_p) == 1 and prior_fy:
            ordered_p = (prior_fy, ordered_p[0])
        inputs = []
        for p in ordered_p:
            inputs.append(_slot("income_tax_expense", p, "income_statement"))
            inputs.append(_slot("pretax_income", p, "income_statement"))
        return _CompiledOp(
            operation="effective_tax_rate_comparison",
            category="comparison",
            metric_definition="effective_tax_rate",
            format_kind="percentage_points",
            periods=ordered_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="etr_change", kind="numeric_result", description="Effective tax rate comparison and change"),
                *_cond_outputs(),
            ),
        )

    # 5i. Working Capital (conventional + operating working capital reconciliation)
    if re.search(r"\bworking\s+capital\b", low) and not re.search(
        r"\b(?:ratio|turnover|days|change\s+in\s+working\s+capital|net\s+working\s+capital\s+change)\b", low
    ):
        p = latest_fy
        return _CompiledOp(
            operation="working_capital",
            category="calculation",
            metric_definition="working_capital",
            format_kind="amount",
            periods=(p,) if p else (),
            inputs=(
                _slot("current_assets", p, "balance_sheet"),
                _slot("current_liabilities", p, "balance_sheet"),
                _slot("cash_and_equivalents", p, "balance_sheet"),
                _slot("short_term_investments", p, "balance_sheet"),
                _slot("short_term_debt", p, "balance_sheet"),
            ),
            outputs=(
                PlanOutputObligation(output_id="working_capital_amount", kind="numeric_result", description="Working capital and operating working capital"),
                *_cond_outputs(),
            ),
        )

    # 5j. Debt Movement across 2 FYs
    if len(periods) == 2 and re.search(r"\b(?:total\s+)?debt\b", low) and re.search(
        r"\b(?:increas\w*|decreas\w*|chang\w*|compar\w*|higher|lower)\b", low
    ) and not re.search(r"\b(?:ratio|equity|ebitda|registered|securities|interest)\b", low):
        ordered_p = tuple(sorted(periods, key=lambda x: int(x[-4:]) if x[-4:].isdigit() else 0))
        return _CompiledOp(
            operation="debt_movement",
            category="comparison",
            metric_definition="total_debt",
            format_kind="amount",
            periods=ordered_p,
            inputs=tuple(_slot("total_debt", p, "note_table") for p in ordered_p),
            outputs=(
                PlanOutputObligation(output_id="direct_direction_conclusion", kind="direction", description="Direction and exact amount of total debt change"),
                *_cond_outputs(),
            ),
        )

    # 6. Days Payable Outstanding (DPO)
    if re.search(r"\b(?:days\s+payable\s+outstanding|dpo)\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("cost_of_revenue", p, "income_statement"),
            _slot("accounts_payable", p, "balance_sheet"),
            _slot("net_inventory", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("accounts_payable", prior_fy, "balance_sheet"))
            inputs.append(_slot("net_inventory", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="dpo",
            category="calculation",
            metric_definition="dpo",
            format_kind="days",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="dpo", kind="numeric_result", description="Days Payable Outstanding (days)"),
                *_cond_outputs(),
            ),
        )

    # 7. Inventory turnover
    if re.search(r"\binventory\s+turnover\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("cost_of_revenue", p, "income_statement"),
            _slot("net_inventory", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("net_inventory", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="inventory_turnover",
            category="calculation",
            metric_definition="inventory_turnover",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="inventory_turnover", kind="numeric_result", description="Inventory turnover ratio"),
                *_cond_outputs(),
            ),
        )

    # 8. Return on Assets (ROA)
    if re.search(r"\b(?:return\s+on\s+assets|roa)\b", low):
        p = latest_fy
        open_p = (prior_fy,) if prior_fy else ()
        inputs = [
            _slot("net_income", p, "income_statement"),
            _slot("total_assets", p, "balance_sheet"),
        ]
        if prior_fy:
            inputs.append(_slot("total_assets", prior_fy, "balance_sheet"))
        return _CompiledOp(
            operation="roa",
            category="calculation",
            metric_definition="roa",
            format_kind="ratio",
            periods=(p,) if p else (),
            opening_periods=open_p,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id="roa", kind="numeric_result", description="Return on Assets"),
                *_cond_outputs(),
            ),
        )

    # 9. Dividend payout ratio
    if re.search(r"\bdividend\s+payout\s+ratio\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="dividend_payout_ratio",
            category="calculation",
            metric_definition="dividend_payout_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("cash_dividends_paid", p, "cash_flow_statement"),
                _slot("net_income", p, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="payout_ratio", kind="numeric_result", description="Dividend payout ratio"),
                *_cond_outputs(),
            ),
        )

    # 9b. Retention ratio (plowback ratio)
    if re.search(r"\b(?:retention|plowback)\s+ratio\b", low):
        p = latest_fy
        return _CompiledOp(
            operation="retention_ratio",
            category="calculation",
            metric_definition="retention_ratio",
            format_kind="ratio",
            periods=(p,) if p else (),
            inputs=(
                _slot("cash_dividends_paid", p, "cash_flow_statement"),
                _slot("net_income", p, "income_statement"),
            ),
            outputs=(
                PlanOutputObligation(output_id="retention_ratio", kind="numeric_result", description="Retention ratio"),
                *_cond_outputs(),
            ),
        )

    # 10. Multi-year average EBITDA margin, EBITDA less capex, or single-year unadjusted EBITDA / EBITDA margin
    if re.search(r"\bunadjusted\s+ebitda\b|\bebitda\s+margin\b|\bebitda\s+(?:less|minus)\s+(?:capex|capital\s+expenditures?)\b", low) and not re.search(r"\badjusted\s+ebitda\b", low):
        is_less_capex = bool(re.search(r"\bebitda\s+(?:less|minus)\s+(?:capex|capital\s+expenditures?)\b", low))
        is_avg = bool(re.search(r"\b(?:average|avg|mean)\b", low))
        is_margin = bool(re.search(r"\bmargin\b", low)) and not is_less_capex
        target_periods = periods or ((latest_fy,) if latest_fy else ())
        inputs = []
        for p in target_periods:
            inputs.append(_slot("operating_income", p, "income_statement"))
            inputs.append(_slot("depreciation_and_amortization", p, "cash_flow_statement"))
            if is_less_capex:
                inputs.append(_slot("capital_expenditures", p, "cash_flow_statement"))
            elif is_margin:
                inputs.append(_slot("revenue", p, "income_statement"))
        op_name = (
            "ebitda_less_capex"
            if is_less_capex
            else (
                "mean_annual_ebitda_margin"
                if (is_avg and is_margin and len(target_periods) >= 2)
                else ("ebitda_margin" if is_margin else "unadjusted_ebitda")
            )
        )
        return _CompiledOp(
            operation=op_name,
            category="calculation",
            metric_definition=op_name,
            format_kind="percent" if is_margin else "amount",
            periods=target_periods,
            inputs=tuple(inputs),
            outputs=(
                PlanOutputObligation(output_id=op_name, kind="numeric_result", description=f"Computed {op_name}"),
                *_cond_outputs(),
            ),
        )

    # 11. Multi-year average net/operating/gross profit margin or margin change
    low = low.replace("cost of goods sold", "cogs")
    for margin_label, num_id in (
        ("cogs", "cost_of_revenue"),
        ("operating", "operating_income"),
        ("gross", "gross_profit"),
        ("net", "net_income"),
    ):
        if re.search(rf"\b{margin_label}\s+(?:profit\s+|income\s+)?(?:%\s*)?margin\b", low):
            is_avg = bool(re.search(r"\b(?:average|avg|mean)\b", low))
            is_change = bool(re.search(r"\b(?:change|expand|contract|increase|decrease|by\s+how\s+much|how\s+many\s+(?:percentage\s+points?|bps))\b", low))
            is_why = bool(re.search(r"\b(?:why|what\s+drove|drivers?|reasons?|explain\s+why)\b", low))
            target_periods = periods or ((latest_fy,) if latest_fy else ())
            inputs = []
            for p in target_periods:
                inputs.append(_slot(num_id, p, "income_statement"))
                inputs.append(_slot("revenue", p, "income_statement"))
            if is_why:
                return _CompiledOp(
                    operation=f"{margin_label}_margin_driver",
                    category="explanation",
                    metric_definition=f"{margin_label}_margin",
                    format_kind="percentage_points",
                    periods=target_periods,
                    inputs=tuple(inputs),
                    outputs=(
                        PlanOutputObligation(output_id="margin_movement", kind="numeric_result", description=f"{margin_label.title()} margin movement"),
                        PlanOutputObligation(output_id="causal_drivers", kind="causal_explanation", description="Management-disclosed drivers"),
                        *_cond_outputs(),
                    ),
                )
            if is_avg and len(target_periods) >= 2:
                op_name = f"mean_annual_{margin_label}_margin"
                return _CompiledOp(
                    operation=op_name,
                    category="calculation",
                    metric_definition=f"{margin_label}_margin",
                    format_kind="percent",
                    periods=target_periods,
                    inputs=tuple(inputs),
                    outputs=(
                        PlanOutputObligation(output_id=op_name, kind="numeric_result", description=f"Average {margin_label} margin"),
                        *_cond_outputs(),
                    ),
                )
            if is_change and len(target_periods) >= 2:
                op_name = f"{margin_label}_margin_change"
                return _CompiledOp(
                    operation=op_name,
                    category="comparison",
                    metric_definition=f"{margin_label}_margin",
                    format_kind="percentage_points",
                    periods=target_periods,
                    inputs=tuple(inputs),
                    outputs=(
                        PlanOutputObligation(output_id=op_name, kind="numeric_result", description=f"{margin_label.title()} margin change in percentage points"),
                        PlanOutputObligation(output_id="direction", kind="direction", description="Direction of margin change"),
                        *_cond_outputs(),
                    ),
                )
            return _CompiledOp(
                operation=f"{margin_label}_margin",
                category="calculation",
                metric_definition=f"{margin_label}_margin",
                format_kind="percent",
                periods=target_periods,
                inputs=tuple(inputs),
                outputs=(
                    PlanOutputObligation(output_id=f"{margin_label}_margin", kind="numeric_result", description=f"{margin_label.title()} margin"),
                    *_cond_outputs(),
                ),
            )

    # 12. Segment / product category / cash flow ranking (preserving exclusions)
    if re.search(r"\b(?:which|what)\b.*\b(?:segment|business\s+line|product\s+categor|cash\s+flow|region)\b", low) and re.search(
        r"\b(?:most|least|highest|lowest|largest|smallest|best|worst|fastest|slowest|biggest|top|bottom|dragged)\b", low
    ):
        dims: list[str] = []
        if re.search(r"\bsegment|business\s+line\b", low):
            dims.append("segment")
        if re.search(r"\bproduct\s+categor", low):
            dims.append("product_category")
        if re.search(r"\bdomestic|international|geographic|region\b", low):
            dims.append("geography")
        if re.search(r"\bcash\s+flow\b", low):
            dims.append("cash_flow_category")
        ambiguity: list[str] = []
        if re.search(r"\bbest\b", low) and "product_category" in dims:
            ambiguity.append("best_category_can_mean_revenue_share_or_comparable_growth")
        return _CompiledOp(
            operation="ranking",
            category="ranking",
            metric_definition="segment_ranking" if "segment" in dims else (dims[0] if dims else "ranking"),
            format_kind="text",
            periods=periods,
            dimensions=tuple(dims),
            ambiguity=tuple(ambiguity),
            inputs=(
                _slot(
                    "cash_flow_categories" if "cash_flow_category" in dims else "segment_performance",
                    latest_fy,
                    "cash_flow_statement" if "cash_flow_category" in dims else "segment_table",
                    "consolidated" if "cash_flow_category" in dims else "segment",
                ),
            ),
            outputs=(
                PlanOutputObligation(output_id="winner", kind="ranking_winner", description="Identify ranked winner across complete eligible candidate set"),
                *_cond_outputs(),
            ),
        )

    # 13. Acquisition / product / region / securities list
    if re.search(r"\b(?:acquisitions?|acquired|businesses\s+acquired)\b", low):
        return _CompiledOp(
            operation="acquisitions_list",
            category="list",
            metric_definition="acquisitions",
            format_kind="text",
            periods=periods,
            inputs=(_slot("acquisitions", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="acquisitions_list", kind="entity_list", description="Complete list of qualifying acquisitions in period"),
                *_cond_outputs(),
            ),
        )

    # 14. Customer concentration
    if re.search(r"\b(?:primary|major|key|largest)\s+customers?\b|\bcustomer\s+concentration\b|\bsingle\s+customer\b|\b10%\s+of\s+(?:total\s+)?(?:revenue|net\s+sales)\b", low):
        return _CompiledOp(
            operation="customer_concentration",
            category="disclosure" if False else "lookup",
            metric_definition="customer_concentration",
            format_kind="text",
            periods=periods,
            inputs=(_slot("customer_concentration", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="customer_disclosure", kind="direct_answer", description="Realized customer concentration disclosure"),
                *_cond_outputs(),
            ),
        )

    # 15. Remaining expected cost / separation cost
    if re.search(r"\b(?:remaining|left\s+to\s+be\s+incurred|expected\s+to\s+be\s+incurred)\b", low) and re.search(
        r"\b(?:cost|expense|separation|spin[\s-]?off|restructuring)\b", low
    ):
        return _CompiledOp(
            operation="remaining_expected_cost",
            category="calculation",
            metric_definition="remaining_expected_cost",
            format_kind="amount",
            periods=periods,
            inputs=(_slot("expected_separation_cost", latest_fy, "disclosure"),),
            outputs=(
                PlanOutputObligation(output_id="remaining_cost", kind="numeric_result", description="Remaining estimated cost"),
                *_cond_outputs(),
            ),
        )

    # 16. Fallback to existing requirements / capability decision
    if capability is not None and capability.supported and capability.match is not None:
        cap_op = capability.operation_id or capability.match.operation_id
        cat: OperationCategory = "lookup"
        if cap_op in {"quick_ratio", "quick_ratio_change", "user_defined_ratio", "effective_tax_rate_change"}:
            cat = "calculation"
        elif cap_op in {"cash_flow_category_ranking", "balance_sheet_category_ranking", "note_member_ranking", "segment_ebitdar_share"}:
            cat = "ranking"
        elif cap_op in {"debt_movement", "segment_sales_comparison"}:
            cat = "comparison"
        elif cap_op in {"acquisitions_disclosure", "geographic_regions_disclosure", "registered_debt_securities"}:
            cat = "list"
        return _CompiledOp(
            operation=cap_op,
            category=cat,
            metric_definition=cap_op,
            format_kind="text",
            periods=capability.match.periods or periods,
            inputs=tuple(_slot(ev.metric_id, ev.period) for ev in requirements.evidence),
            outputs=(
                PlanOutputObligation(output_id="direct_answer", kind="direct_answer", description=f"Answer {cap_op}"),
                *_cond_outputs(),
            ),
        )

    op = requirements.operations[0].operation if requirements.operations else "lookup"
    cat_map: dict[str, OperationCategory] = {
        "lookup": "lookup",
        "growth": "comparison",
        "compare": "comparison",
        "difference": "calculation",
        "ratio": "calculation",
        "percentage": "calculation",
        "average": "calculation",
        "explain": "explanation",
        "working_capital": "calculation",
        "inventory_turnover": "calculation",
        "mean_annual_ratio": "calculation",
        "unadjusted_ebitda": "calculation",
        "ebitda_margin": "calculation",
        "ebitda_less_capex": "calculation",
    }
    category = cat_map.get(op, "lookup")
    if re.search(r"\b(?:why|what\s+drove|drivers?|reasons?)\b", low):
        category = "explanation"
    elif re.search(r"\b(?:did|has|is|are|was|were)\b", low[:25]) and re.search(
        r"\b(?:healthy|capital\s+intensive|high\s+growth|consistent|meaningful)\b", low
    ):
        category = "assessment"

    metric_def = requirements.metrics[0].metric_id if requirements.metrics else None
    fmt: FormatKind = "percent" if op in {"growth", "percentage", "mean_annual_ratio", "ebitda_margin"} else (
        "ratio" if op in {"ratio", "inventory_turnover"} else (
            "amount" if requirements.metrics and requirements.metrics[0].quantitative else "text"
        )
    )
    return _CompiledOp(
        operation=op,
        category=category,
        metric_definition=metric_def,
        format_kind=fmt,
        periods=periods,
        inputs=tuple(_slot(ev.metric_id, ev.period) for ev in requirements.evidence),
        outputs=(
            PlanOutputObligation(output_id="direct_answer", kind="direct_answer", description=f"Direct answer for {op}"),
            *_cond_outputs(),
        ),
    )


def resolve_issuer_with_context(
    question: str,
    catalog: CompanyCatalog,
    issuer_context: str | IssuerContext | None = None,
) -> tuple[tuple[EvidenceEntity, ...], IssuerResolutionSource, str | None, tuple[str, ...]]:
    """Resolve entity scope from explicit question mentions validated against authorized issuer_context.

    Rules:
    - Question mentions no issuer + valid issuer_context -> resolve via workspace_context.
    - Question mentions issuer matching issuer_context -> confirmed_both.
    - Question mentions issuer contradicting issuer_context -> FAIL CLOSED (conflict).
    - Neither provides an issuer -> unresolved.
    """
    ctx_name = issuer_context.issuer if isinstance(issuer_context, IssuerContext) else (
        issuer_context.strip() if isinstance(issuer_context, str) and issuer_context.strip() else None
    )
    ctx_entity_id = issuer_context.entity_id if isinstance(issuer_context, IssuerContext) else None

    explicit_matches = catalog.identify(question)
    explicit_entities = tuple(
        EvidenceEntity(entity_id=m.entity_id, canonical_name=m.canonical_name, matched_alias=m.matched_alias)
        for m in explicit_matches
    )

    if ctx_name is None:
        if explicit_entities:
            return explicit_entities, "explicit_question", None, ()
        return (), "unresolved", None, ("company_not_resolved",)

    # Resolve ctx_name via catalog (try direct entity_id, metadata_entity_id, then identify)
    ctx_resolved: EvidenceEntity | None = None
    if ctx_entity_id:
        ctx_resolved = EvidenceEntity(entity_id=ctx_entity_id, canonical_name=ctx_name, matched_alias=ctx_name)
    else:
        meta_id = catalog.metadata_entity_id(ctx_name)
        if meta_id:
            ctx_resolved = EvidenceEntity(entity_id=meta_id, canonical_name=ctx_name, matched_alias=ctx_name)
        else:
            found = catalog.identify(ctx_name)
            if len(found) == 1:
                m = found[0]
                ctx_resolved = EvidenceEntity(entity_id=m.entity_id, canonical_name=m.canonical_name, matched_alias=m.matched_alias)
            else:
                norm_id = normalize_entity(ctx_name).replace(" ", "_")
                if norm_id:
                    ctx_resolved = EvidenceEntity(entity_id=norm_id, canonical_name=ctx_name, matched_alias=ctx_name)

    if ctx_resolved is None:
        return (), "conflict", ctx_name, ("issuer_context_unresolved",)

    if not explicit_entities:
        return (ctx_resolved,), "workspace_context", ctx_name, ()

    # Validate explicit mentions agree with supplied workspace issuer context
    explicit_ids = {e.entity_id for e in explicit_entities}
    if ctx_resolved.entity_id in explicit_ids and len(explicit_ids) == 1:
        return explicit_entities, "confirmed_both", ctx_name, ()

    # Allow match by normalized canonical name / alias if catalog IDs differ slightly
    ctx_norm = normalize_entity(ctx_name)
    if len(explicit_entities) == 1 and (
        normalize_entity(explicit_entities[0].canonical_name) == ctx_norm
        or ctx_norm in {normalize_entity(a) for a in catalog.aliases_for(explicit_entities[0].entity_id)}
    ):
        return explicit_entities, "confirmed_both", ctx_name, ()

    return (), "conflict", ctx_name, ("issuer_context_conflict",)


def compile_financial_question_plan(
    question: str,
    *,
    extractor: EvidenceRequirementExtractor | None = None,
    issuer_context: str | IssuerContext | None = None,
    precomputed_requirements: QuestionRequirements | None = None,
) -> FinancialQuestionPlan:
    """Compile a question + optional issuer context into one unified FinancialQuestionPlan."""
    active_extractor = extractor or EvidenceRequirementExtractor()
    original = question or ""
    normalized, norm_notes = normalize_financial_question(original)
    if not normalized:
        return FinancialQuestionPlan(
            original_question=original or " ",
            normalized_question=" ",
            supported=False,
            unsupported_reasons=("empty_question",),
        )

    source_constraints = _extract_source_constraints(normalized)
    form_constraints = _extract_form_constraints(normalized)
    conditionals = _extract_conditionals(normalized)
    exclusions = _extract_exclusions(normalized)
    explicit_def_match = _EXPLICIT_DEF_RE.search(normalized)
    explicit_def = explicit_def_match.group(1).strip() if explicit_def_match else None

    # Strip conditional non-applicable tail only when running legacy extractor so
    # "if not meaningful, explain why" does not corrupt metric/operation detection.
    extraction_text = _CONDITIONAL_NON_APP_RE.sub(" ", normalized).strip()
    entities, res_source, auth_issuer, issuer_errors = resolve_issuer_with_context(
        extraction_text, active_extractor.catalog, issuer_context
    )

    # Extract legacy QuestionRequirements (injecting authorized issuer if absent from text and non-conflicting)
    req_input = extraction_text
    if res_source == "workspace_context" and auth_issuer:
        req_input = f"{auth_issuer}: {extraction_text}"
    requirements = precomputed_requirements if precomputed_requirements is not None else active_extractor.extract(req_input)
    if requirements.question != original:
        requirements = requirements.model_copy(update={"question": original})
    capability = resolve_capability(extraction_text, requirements)

    compiled = _compile_operation(normalized, requirements, capability, exclusions, conditionals)

    presentation = PresentationContract(
        decimal_places=_extract_decimals(normalized, requirements.requested_decimal_places),
        scale=_extract_scale(normalized, requirements.requested_scale),
        currency=requirements.requested_currency,
        unit="days" if compiled.format_kind == "days" else (
            "%" if compiled.format_kind == "percent" else (
                "pp" if compiled.format_kind == "percentage_points" else None
            )
        ),
        format_kind=compiled.format_kind,
    )

    unsupported: list[str] = list(issuer_errors)
    if res_source == "conflict":
        supported = False
    elif res_source == "unresolved":
        supported = False
    else:
        supported = True

    low_norm = normalized.casefold()
    requested_measure: str | None = compiled.metric_definition
    comparison_basis: str | None = None
    comparison_universe: str | None = None
    geographical_scope: str | None = None
    period_basis: str | None = (
        "quarterly_standalone"
        if any(p.startswith("Q") for p in compiled.periods)
        else ("annual" if compiled.periods else None)
    )
    currency_basis: str | None = None
    adjustment_basis: str | None = (
        "non_gaap_adjusted_operational"
        if re.search(r"\badjusted\s+operational\b", low_norm)
        else ("non_gaap_adjusted" if re.search(r"\badjusted\b", low_norm) and "unadjusted" not in low_norm else "gaap_reported")
    )
    alt_interps: list[str] = []
    assumptions: list[str] = []
    ambiguity_list: list[str] = list(compiled.ambiguity)

    if compiled.operation == "domestic_category_revenue":
        geographical_scope = "domestic"
        comparison_universe = "domestic_product_categories"
        if re.search(r"\b(?:comparable\s+sales|comp\s+sales|same[\s-]store)\b", low_norm):
            requested_measure = "comp_sales_growth"
        elif re.search(r"\b(?:highest|largest|most)\s+(?:dollar\s+)?(?:revenue|sales)\b", low_norm):
            requested_measure = "absolute_revenue"
        else:
            requested_measure = "ambiguous_top_line"
            ambiguity_list.append("top_line_performance_level_vs_growth")
            alt_interps.extend(["absolute_revenue", "comp_sales_growth"])
    elif compiled.operation in {"business_line_min_revenue", "business_line_max_income"}:
        if re.search(r"\breconcil(?:ing|iation)\b", low_norm):
            comparison_universe = "reconciling_items_only"
        elif re.search(
            r"\b(?:operating\s+segments?\s+only|reportable\s+business\s+lines?\s+only|major\s+operating|excluding\s+corporate)\b",
            low_norm,
        ):
            comparison_universe = "operating_segments_only"
        else:
            comparison_universe = "all_identified_segments"
            alt_interps.append("operating_segments_only")
    elif compiled.operation == "guidance_acceleration":
        requested_measure = "adjusted_eps_growth_midpoint"
        comparison_basis = "historical_vs_forecast_midpoint"
        if "operational" not in low_norm:
            currency_basis = "ambiguous_reported_vs_operational"
            ambiguity_list.append("adjusted_vs_adjusted_operational_guidance")
            alt_interps.extend(["adjusted_eps_reported_currency", "adjusted_operational_eps_constant_currency"])
        else:
            currency_basis = "operational_constant_currency"
    elif compiled.operation == "book_value_scenario":
        requested_measure = "liquidation_value_per_share"
        ambiguity_list.append("hypothetical_liquidation_valuation_basis")
        alt_interps.extend(["tangible_book_value_per_share", "book_value_per_share"])
        assumptions.append("Actual liquidation proceeds cannot be established from carrying values alone.")
    elif compiled.operation == "store_count_change":
        geographical_scope = "consolidated_with_geographic_breakdown"
        if len(compiled.periods) == 2 and any(p.startswith("Q") for p in compiled.periods) and any(p.startswith("FY") for p in compiled.periods):
            comparison_basis = "ambiguous_fy_end_vs_yoy_quarter"
            ambiguity_list.append("fy_end_vs_prior_year_quarter_store_comparison")
            alt_interps.extend(["fy_year_end_comparison", "yoy_quarter_comparison"])
    elif compiled.operation == "geographic_sales_growth":
        geographical_scope = "us_vs_international"
    elif "domestic" in low_norm:
        geographical_scope = "domestic"
    elif "international" in low_norm:
        geographical_scope = "international"
    else:
        geographical_scope = "consolidated"

    compiled_formula = compile_explicit_formula(normalized)
    pay_years = tuple(int(d) for d in compiled.dimensions if re.fullmatch(r"(?:19|20)\d{2}", d)) if compiled.operation == "future_benefit_payment" else ()
    task_contract = build_task_contract(
        operation=compiled.operation,
        periods=compiled.periods,
        opening_periods=compiled.opening_periods,
        entity_scope=tuple(e.entity_id for e in entities),
        source_constraints=source_constraints,
        required_input_metrics=tuple(inp.metric_id for inp in compiled.inputs),
        required_output_ids=tuple(out.output_id for out in compiled.outputs),
        currency=presentation.currency,
        scale=presentation.scale,
        precision=presentation.decimal_places,
        accounting_basis=adjustment_basis,
        comparison_direction=comparison_basis,
        alternative_interpretations=tuple(dict.fromkeys(alt_interps)),
        filing_period_scope=compiled.periods,
        target_payment_years=pay_years,
    )

    return FinancialQuestionPlan(
        original_question=original,
        normalized_question=normalized,
        normalization_notes=norm_notes,
        entity_scope=tuple(e.entity_id for e in entities),
        entity_names=tuple(e.canonical_name for e in entities),
        authorized_issuer=auth_issuer,
        issuer_resolution_source=res_source,
        operation=compiled.operation,
        operation_category=compiled.category,
        metric_definition=compiled.metric_definition,
        definition_variant="explicit_user_definition" if explicit_def else "standard",
        explicit_user_definition=explicit_def,
        periods=compiled.periods,
        opening_periods=compiled.opening_periods,
        dimensions=compiled.dimensions,
        required_inputs=compiled.inputs,
        required_outputs=compiled.outputs,
        source_constraints=source_constraints,
        filing_form_constraints=form_constraints,
        exclusions=exclusions,
        presentation=presentation,
        conditional_requirements=conditionals,
        ambiguity=tuple(dict.fromkeys(ambiguity_list)),
        requested_measure=requested_measure,
        comparison_basis=comparison_basis,
        comparison_universe=comparison_universe,
        geographical_scope=geographical_scope,
        period_basis=period_basis,
        currency_basis=currency_basis,
        adjustment_basis=adjustment_basis,
        alternative_interpretations=tuple(dict.fromkeys(alt_interps)),
        assumptions=tuple(dict.fromkeys(assumptions)),
        supported=supported,
        unsupported_reasons=tuple(dict.fromkeys(unsupported)),
        requirements=requirements,
        capability=capability,
        task_contract=task_contract,
        compiled_formula=compiled_formula,
        target_payment_years=pay_years,
    )
