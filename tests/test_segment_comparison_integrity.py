"""WP6 tests: segment dimension trees, signed ranking integrity, exclusions, and multi-interpretation categories."""

from __future__ import annotations

from decimal import Decimal

from src.runtime.segment_comparison import (
    DimensionCell,
    clarify_best_category_interpretations,
    classify_dimension_kind,
    compute_segment_growth_ranking,
    rank_dimension_candidates,
)


def _seg(label, val, *, kind=None, period="Q1 FY2021", metric="net_revenue", measure="value", basis="quarter", currency="USD", scale="millions"):
    return DimensionCell(
        label=label,
        dimension_kind=kind or classify_dimension_kind(label),
        metric=metric,
        period=period,
        basis=basis,
        measure=measure,
        value=Decimal(str(val)),
        currency=currency,
        scale=scale,
        document_id="DOC1",
        page_1based=19,
    )


def test_negative_corporate_remains_eligible_and_consolidated_total_excluded():
    cells = [
        _seg("Consumer & Community Banking", "12517"),
        _seg("Corporate & Investment Bank", "14605"),
        _seg("Commercial Banking", "2393"),
        _seg("Asset & Wealth Management", "4077"),
        _seg("Corporate", "-473"),
        _seg("Total", "33119"),
    ]
    # Lowest net revenue must pick Corporate (-473), NOT Commercial Banking (2393), and explain operating distinction!
    low = rank_dimension_candidates(cells, target_period="Q1 FY2021", target_metric="net_revenue", direction="min")
    assert low.succeeded
    assert low.winners == ("Corporate",)
    assert low.winning_value == Decimal("-473")
    assert low.corporate_distinction_note is not None
    assert "Commercial Banking" in low.corporate_distinction_note

    # Highest net revenue must NEVER pick Total (33119)!
    high = rank_dimension_candidates(cells, target_period="Q1 FY2021", target_metric="net_revenue", direction="max")
    assert high.succeeded
    assert high.winners == ("Corporate & Investment Bank",)
    assert high.winning_value == Decimal("14605")


def test_exclusions_prior_year_isolation_and_incomplete_universe_protection():
    cur_22 = [
        _seg("Data Center", "6043", period="FY2022", basis="annual", metric="revenue"),
        _seg("Client", "6201", period="FY2022", basis="annual", metric="revenue"),
        _seg("Gaming", "6805", period="FY2022", basis="annual", metric="revenue"),
        _seg("Embedded", "4552", period="FY2022", basis="annual", metric="revenue"),
    ]
    pri_21 = [
        _seg("Data Center", "3694", period="FY2021", basis="annual", metric="revenue"),
        _seg("Client", "6887", period="FY2021", basis="annual", metric="revenue"),
        _seg("Gaming", "5607", period="FY2021", basis="annual", metric="revenue"),
        _seg("Embedded", "246", period="FY2021", basis="annual", metric="revenue"),
    ]
    # Without exclusion, Embedded (+1750%) wins; WITH explicit exclusion of Embedded, Data Center (~+63.6%) wins!
    with_excl = compute_segment_growth_ranking(
        cur_22, pri_21, current_period="FY2022", prior_period="FY2021", metric="revenue", exclude_labels=("Embedded",)
    )
    assert with_excl.succeeded
    assert with_excl.winners == ("Data Center",)
    assert with_excl.excluded_candidates == ("Embedded",)

    # Prior-year value cannot leak into current-quarter net-income ranking
    mixed = [
        _seg("Consumer & Community Banking", "3100", period="Q2 FY2022", metric="net_income"),
        _seg("Consumer & Community Banking", "5633", period="Q2 FY2021", metric="net_income"),
        _seg("Corporate & Investment Bank", "3725", period="Q2 FY2022", metric="net_income"),
    ]
    res_q2 = rank_dimension_candidates(mixed, target_period="Q2 FY2022", target_metric="net_income", direction="max")
    assert res_q2.succeeded
    assert res_q2.winners == ("Corporate & Investment Bank",)
    assert res_q2.winning_value == Decimal("3725")

    # Missing candidates block an exhaustive ranking claim
    incomplete = rank_dimension_candidates(
        mixed, target_period="Q2 FY2022", target_metric="net_income", expected_candidate_count=4
    )
    assert not incomplete.succeeded
    assert any("incomplete_candidate_universe" in r for r in incomplete.failure_reasons)


def test_ambiguous_best_product_category_separates_revenue_share_from_comp_growth():
    cells = [
        _seg("Computing and Mobile Phones", "43", kind="product_category", period="Q2 FY2024", metric="revenue", measure="revenue_share"),
        _seg("Consumer Electronics", "30", kind="product_category", period="Q2 FY2024", metric="revenue", measure="revenue_share"),
        _seg("Services", "6", kind="product_category", period="Q2 FY2024", metric="revenue", measure="revenue_share"),
        _seg("Computing and Mobile Phones", "-6.4", kind="product_category", period="Q2 FY2024", metric="revenue", measure="comp_sales_growth"),
        _seg("Consumer Electronics", "-5.7", kind="product_category", period="Q2 FY2024", metric="revenue", measure="comp_sales_growth"),
        _seg("Services", "7.6", kind="product_category", period="Q2 FY2024", metric="revenue", measure="comp_sales_growth"),
    ]
    interp = clarify_best_category_interpretations(cells, target_period="Q2 FY2024")
    assert interp["revenue_share"].winners == ("Computing and Mobile Phones",)
    assert interp["comp_sales_growth"].winners == ("Services",)
