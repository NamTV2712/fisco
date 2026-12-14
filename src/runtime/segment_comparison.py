"""Deterministic segment, dimension-tree, and comparative ranking engine (WP6).

Preserves full multi-level header paths, distinguishes operating segments from
Corporate/central functions, consolidated totals, and eliminations, enforces
explicit exclusions and signed arithmetic, and blocks rankings over incomplete
or period-mismatched candidate sets.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DimensionKind = Literal[
    "business_line",
    "corporate_central",
    "geography",
    "product_category",
    "consolidated_total",
    "elimination_reconciliation",
]

MeasureKind = Literal[
    "value",
    "abs_growth",
    "pct_growth",
    "revenue_share",
    "comp_sales_growth",
]


class DimensionCell(BaseModel):
    """One verified multi-dimensional table cell with complete header path ownership."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str = Field(min_length=1)
    dimension_kind: DimensionKind
    metric: str = Field(min_length=1)
    period: str = Field(min_length=1)
    basis: Literal["quarter", "ytd", "annual", "instant"] = "annual"
    measure: MeasureKind = "value"
    value: Decimal
    currency: str = "USD"
    scale: str = "millions"
    header_path: tuple[str, ...] = ()
    document_id: str = ""
    page_1based: int = Field(default=1, ge=1)
    source_id: str | None = None


class RankingResult(BaseModel):
    """Deterministic ranking outcome over a complete verified candidate universe."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    succeeded: bool
    failure_reasons: tuple[str, ...] = ()
    direction: Literal["max", "min"] = "max"
    target_period: str = ""
    target_metric: str = ""
    target_measure: MeasureKind = "value"
    winners: tuple[str, ...] = ()
    winning_value: Decimal | None = None
    ordered_candidates: tuple[tuple[str, Decimal, DimensionKind], ...] = ()
    excluded_candidates: tuple[str, ...] = ()
    corporate_included: bool = True
    corporate_distinction_note: str | None = None
    alternative_interpretation_note: str | None = None


_TOTAL_RE = re.compile(
    r"^(?:sub\s*-?total|total(?:\s+(?:consolidated|company|segments?|revenue|net\s+revenue|net\s+income|domestic\s+revenue|international\s+revenue))?|consolidated(?:\s+total)?)$",
    re.I,
)
_ELIM_RE = re.compile(r"\b(?:eliminations?|intersegment|reconcil(?:ing|iation)|unallocated\s+eliminations?)\b", re.I)
_CORP_RE = re.compile(r"^(?:corporate(?:\s*(?:&|and)\s*(?:other|central|unallocated|treasury))?|corporate\s*/\s*other|all\s+other)$", re.I)


def classify_dimension_kind(label: str, *, default: DimensionKind = "business_line") -> DimensionKind:
    cleaned = " ".join((label or "").strip().split())
    if _ELIM_RE.search(cleaned):
        return "elimination_reconciliation"
    if _TOTAL_RE.fullmatch(cleaned):
        return "consolidated_total"
    if _CORP_RE.fullmatch(cleaned):
        return "corporate_central"
    return default


def _matches_exclusion(label: str, exclusions: Sequence[str]) -> bool:
    low = " ".join(label.casefold().split())
    for ex in exclusions:
        ex_low = " ".join(ex.casefold().split())
        if ex_low and (ex_low == low or ex_low in low):
            return True
    return False


def rank_dimension_candidates(
    candidates: Sequence[DimensionCell],
    *,
    target_period: str,
    target_metric: str,
    target_measure: MeasureKind = "value",
    target_basis: Literal["quarter", "ytd", "annual", "instant"] | None = None,
    allowed_kinds: frozenset[DimensionKind] = frozenset({"business_line", "corporate_central"}),
    exclude_labels: Sequence[str] = (),
    direction: Literal["max", "min"] = "max",
    expected_candidate_count: int | None = None,
) -> RankingResult:
    """Deterministically rank a complete, unit/period-consistent set of signed dimension cells."""
    # 1. Filter to exact requested period, metric, measure, and basis (prior-year cells can NEVER leak in!)
    scoped: list[DimensionCell] = []
    seen_labels: set[str] = set()
    for cell in candidates:
        if cell.period != target_period:
            continue
        if cell.metric.casefold() != target_metric.casefold():
            continue
        if cell.measure != target_measure:
            continue
        if target_basis is not None and cell.basis != target_basis:
            continue
        # Never let consolidated totals win; eliminations only allowed if explicitly in allowed_kinds
        if cell.dimension_kind == "consolidated_total":
            continue
        if cell.dimension_kind not in allowed_kinds:
            continue
        key = " ".join(cell.label.casefold().split())
        if key in seen_labels:
            return RankingResult(
                succeeded=False,
                failure_reasons=(f"duplicate_dimension:{cell.label}",),
                direction=direction,
                target_period=target_period,
                target_metric=target_metric,
                target_measure=target_measure,
            )
        seen_labels.add(key)
        scoped.append(cell)

    if not scoped:
        return RankingResult(
            succeeded=False,
            failure_reasons=("no_eligible_candidates_for_period_and_metric",),
            direction=direction,
            target_period=target_period,
            target_metric=target_metric,
            target_measure=target_measure,
        )

    # 2. Enforce unit / currency / scale consistency across ALL candidates
    currencies = {c.currency for c in scoped}
    scales = {c.scale for c in scoped}
    if len(currencies) > 1 or len(scales) > 1:
        return RankingResult(
            succeeded=False,
            failure_reasons=("inconsistent_candidate_units_or_scales",),
            direction=direction,
            target_period=target_period,
            target_metric=target_metric,
            target_measure=target_measure,
        )

    # 3. Check completeness before exclusions if expected count declared
    if expected_candidate_count is not None and len(scoped) < expected_candidate_count:
        return RankingResult(
            succeeded=False,
            failure_reasons=(f"incomplete_candidate_universe:{len(scoped)}<{expected_candidate_count}",),
            direction=direction,
            target_period=target_period,
            target_metric=target_metric,
            target_measure=target_measure,
        )

    # 4. Apply explicit exclusions BEFORE ranking
    excluded_names: list[str] = []
    eligible: list[DimensionCell] = []
    for cell in scoped:
        if _matches_exclusion(cell.label, exclude_labels):
            excluded_names.append(cell.label)
        else:
            eligible.append(cell)

    min_required = 1 if allowed_kinds == frozenset({"elimination_reconciliation"}) else 2
    if len(eligible) < min_required:
        return RankingResult(
            succeeded=False,
            failure_reasons=("insufficient_eligible_candidates_after_exclusions",),
            direction=direction,
            target_period=target_period,
            target_metric=target_metric,
            target_measure=target_measure,
            excluded_candidates=tuple(excluded_names),
        )

    # 5. Deterministic signed ordering preserving ties
    ordered = sorted(eligible, key=lambda c: c.value, reverse=(direction == "max"))
    best_val = ordered[0].value
    winners = tuple(c.label for c in ordered if c.value == best_val)

    corp_note: str | None = None
    has_corp = any(c.dimension_kind == "corporate_central" for c in eligible)
    if has_corp and any(c.dimension_kind == "corporate_central" and c.label in winners for c in eligible):
        op_only = [c for c in ordered if c.dimension_kind != "corporate_central"]
        if op_only:
            corp_note = (
                f"Including Corporate/Central ({winners[0]} = {best_val}), {winners[0]} ranks "
                f"{'highest' if direction == 'max' else 'lowest'}; among operating business lines alone, "
                f"{op_only[0].label} ({op_only[0].value}) ranks {'highest' if direction == 'max' else 'lowest'}."
            )

    return RankingResult(
        succeeded=True,
        direction=direction,
        target_period=target_period,
        target_metric=target_metric,
        target_measure=target_measure,
        winners=winners,
        winning_value=best_val,
        ordered_candidates=tuple((c.label, c.value, c.dimension_kind) for c in ordered),
        excluded_candidates=tuple(excluded_names),
        corporate_included=has_corp,
        corporate_distinction_note=corp_note,
    )


def compute_segment_growth_ranking(
    current_cells: Sequence[DimensionCell],
    prior_cells: Sequence[DimensionCell],
    *,
    current_period: str,
    prior_period: str,
    metric: str,
    exclude_labels: Sequence[str] = (),
    direction: Literal["max", "min"] = "max",
    measure: Literal["pct_growth", "abs_growth"] = "pct_growth",
) -> RankingResult:
    """Deterministically compute segment-level proportional or absolute growth and rank all eligible segments."""
    cur_by_label = {
        c.label.casefold(): c
        for c in current_cells
        if c.period == current_period
        and c.metric.casefold() == metric.casefold()
        and c.dimension_kind not in {"consolidated_total", "elimination_reconciliation"}
    }
    pri_by_label = {
        c.label.casefold(): c
        for c in prior_cells
        if c.period == prior_period
        and c.metric.casefold() == metric.casefold()
        and c.dimension_kind not in {"consolidated_total", "elimination_reconciliation"}
    }
    for records, period in ((current_cells, current_period), (prior_cells, prior_period)):
        labels = [c.label.casefold() for c in records if c.period == period
                  and c.metric.casefold() == metric.casefold()
                  and c.dimension_kind not in {"consolidated_total", "elimination_reconciliation"}]
        if len(set(labels)) != len(labels):
            return RankingResult(succeeded=False, failure_reasons=("duplicate_dimension",))
    if cur_by_label.keys() != pri_by_label.keys():
        return RankingResult(succeeded=False, failure_reasons=("incomplete_comparative_universe",))
    if len({c.basis for c in (*cur_by_label.values(), *pri_by_label.values())}) != 1:
        return RankingResult(succeeded=False, failure_reasons=("incompatible_period_basis",))
    growth_cells: list[DimensionCell] = []
    for key, cur in cur_by_label.items():
        pri = pri_by_label.get(key)
        if pri is None:
            continue
        if cur.currency != pri.currency or cur.scale != pri.scale:
            return RankingResult(succeeded=False, failure_reasons=("incompatible_growth_units",))
        if measure == "pct_growth":
            if pri.value <= 0:
                if _matches_exclusion(cur.label, exclude_labels):
                    continue
                return RankingResult(succeeded=False, failure_reasons=("nonpositive_growth_base",))
            val = ((cur.value - pri.value) / abs(pri.value)) * Decimal("100")
            unit_scale = "percent"
        else:
            val = cur.value - pri.value
            unit_scale = cur.scale
        growth_cells.append(
            DimensionCell(
                label=cur.label,
                dimension_kind=cur.dimension_kind,
                metric=metric,
                period=f"{prior_period}->{current_period}",
                basis=cur.basis,
                measure=measure,
                value=val,
                currency="%" if measure == "pct_growth" else cur.currency,
                scale=unit_scale,
                header_path=(prior_period, current_period),
                document_id=cur.document_id,
                page_1based=cur.page_1based,
            )
        )
    return rank_dimension_candidates(
        growth_cells,
        target_period=f"{prior_period}->{current_period}",
        target_metric=metric,
        target_measure=measure,
        exclude_labels=exclude_labels,
        direction=direction,
    )


def clarify_best_category_interpretations(
    candidates: Sequence[DimensionCell],
    *,
    target_period: str,
    target_metric: str = "revenue",
) -> dict[str, RankingResult]:
    """Separate revenue/share vs comparable sales growth rankings for 'best category' questions."""
    results: dict[str, RankingResult] = {}
    for measure in ("value", "revenue_share", "comp_sales_growth", "pct_growth"):
        subset = [c for c in candidates if c.measure == measure and c.period == target_period]
        if len(subset) >= 2:
            res = rank_dimension_candidates(
                subset,
                target_period=target_period,
                target_metric=target_metric,
                target_measure=measure,  # type: ignore[arg-type]
                allowed_kinds=frozenset({"product_category", "business_line", "geography"}),
            )
            if res.succeeded:
                results[measure] = res
    return results
