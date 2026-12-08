"""M35 regression tests for the parallel Final-Conclusion Financial Dual Scorer."""

from __future__ import annotations

from src.evaluation.financial_conclusion_scorer import (
    extract_financial_quantities,
    score_final_conclusion_numeric,
)


def test_cost_per_boe_raw_operands_without_division_is_missing_final_conclusion() -> None:
    """M35 rule: valid numerator & denominator without computed ratio MUST fail as missing_final_conclusion."""
    res = score_final_conclusion_numeric(
        prediction="Total capital expenditures for 2024 were $3,645 million. Total production for 2024 was 270 MMBoe.",
        gold_answer="The CapEx-to-total-production ratio is $13.55 per boe, annualized.",
        question="DVN CapEx-to-total-production ratio (p.a.)?",
        released=True,
    )
    assert res["scored"] is True
    assert res["conclusion_match"] is False
    assert res["failure_bucket"] == "missing_final_conclusion"
    assert "per_unit" in res["missing_derived_kinds"]


def test_ev_multiple_and_date_level_exclusions() -> None:
    """Multiples like 5.20x are parsed; calendar days and Level 2 labels are NOT parsed as dollar amounts."""
    qs_date = extract_financial_quantities(
        "As of February 13, 2025, EOG had 553,926,330 shares of common stock, par value $0.01 per share, outstanding [1]."
    )
    kinds_vals = [(q.kind, str(q.value)) for q in qs_date]
    assert ("volume_or_count", "553926330") in kinds_vals
    assert not any(v == "13" for _, v in kinds_vals)

    qs_lvl = extract_financial_quantities(
        "As of December 31, 2024, Level 2 fair value was $117 million [Source 1]."
    )
    assert len(qs_lvl) == 1
    assert qs_lvl[0].kind == "currency"
    assert str(qs_lvl[0].value) == "117000000"

    res_mult = score_final_conclusion_numeric(
        prediction="DVN EV/DACF is 5.20x based on EV of $36.2B and DACF of $6.96B.",
        gold_answer="DVNs current EV/DACF is 5.20x.",
        released=True,
    )
    assert res_mult["conclusion_match"] is True
    assert res_mult["exact_conclusion_match"] is True


def test_exact_answer_with_extra_supporting_numbers_preserves_historical_diff() -> None:
    """Dual scorer reports conclusion_match=True while preserving historical exact_match=False."""
    res = score_final_conclusion_numeric(
        prediction=(
            "EOG Resources' 2024 average composite crude oil price was $77.40 per barrel. "
            "The company paid $2,087 million in cash dividends during 2024. "
            "Repeat: $77.40 per barrel and $2,087 million."
        ),
        gold_answer="EOGs average asking price for crude oil was $77.40 per bbl, while paying in total a dividend of $2,087 million.",
        released=True,
    )
    assert res["conclusion_match"] is True
    assert res["historical_exact"] is False
    assert res["failure_bucket"] == "matched_conclusion_extra_supporting_or_parser_diff_in_historical"


def test_parenthetical_positive_percent_and_rounding_tolerance() -> None:
    """Parenthetical (53.90%) is NOT flipped to negative and 53.92% matches within policy tolerance."""
    res = score_final_conclusion_numeric(
        prediction="Combined future E&P costs total $44,425 million, which is 53.92% of future cash inflows ($82,422 million).",
        gold_answer="Future E&P costs were $44,425 million against future cash inflows of $82,422 million in 2024 (53.90%).",
        released=True,
    )
    assert res["conclusion_match"] is True
    assert res["exact_conclusion_match"] is False
    assert res["failure_bucket"] == "matched_conclusion_rounding_or_unit_diff_in_historical"


def test_not_released_scores_false_and_bucket_not_released() -> None:
    res = score_final_conclusion_numeric(
        prediction="",
        gold_answer="EOG incurred $1,249 million in production taxes in 2024.",
        released=False,
    )
    assert res["conclusion_match"] is False
    assert res["failure_bucket"] == "not_released"
