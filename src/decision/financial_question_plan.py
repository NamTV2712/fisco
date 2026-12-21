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
    from src.decision.question_plan_compilers import _PlanCompileContext, compile_operation_rules

    low = normalized.casefold()
    base_periods = requirements.periods
    if not base_periods:
        q_hits = [f"Q{m.group(1)} FY{m.group(2)}" for m in re.finditer(r"\bQ([1-4])\s+FY((?:19|20)\d{2})\b", normalized)]
        fy_hits = [f"FY{m.group(1)}" for m in re.finditer(r"(?<!Q[1-4] )\bFY((?:19|20)\d{2})\b", normalized)]
        base_periods = tuple(dict.fromkeys([*q_hits, *fy_hits]))
    periods = _expand_year_range(normalized, base_periods)
    fy_years = _fy_years(periods)
    latest_fy = f"FY{fy_years[-1]}" if fy_years else (periods[-1] if periods else None)
    prior_fy = f"FY{fy_years[-1] - 1}" if fy_years else None
    ctx = _PlanCompileContext(
        normalized=normalized,
        low=low,
        requirements=requirements,
        capability=capability,
        exclusions=exclusions,
        conditionals=conditionals,
        periods=periods,
        fy_years=fy_years,
        latest_fy=latest_fy,
        prior_fy=prior_fy,
    )
    return compile_operation_rules(ctx)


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
