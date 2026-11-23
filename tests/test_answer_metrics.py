from src.evaluation.answer_metrics import (
    numeric_fact_signatures,
    score_numeric_answer,
    score_numeric_answer_in_requested_units,
    score_text_answer,
)


def test_numeric_answer_score_normalizes_financial_scales_and_ignores_citations() -> None:
    result = score_numeric_answer(
        "Revenue was $1,000 million in FY2024 [Source 1].",
        "Revenue was $1 billion in FY2024.",
    )

    assert result["scored"] is True
    assert result["exact_match"] is True
    assert result["precision"] == 1.0
    assert result["recall"] == 1.0


def test_numeric_answer_score_penalizes_extra_and_incorrect_numeric_claims() -> None:
    result = score_numeric_answer("Revenue was $90 million, up 12%.", "$100 million")

    assert result["exact_match"] is False
    assert result["true_positive_count"] == 0
    assert result["predicted_numeric_count"] == 2
    assert result["gold_numeric_count"] == 1


def test_numeric_signature_excludes_bare_reporting_years() -> None:
    assert numeric_fact_signatures("For FY2023, revenue was $100 million [Source 1].") == (
        ("amount", "USD", "100000000", "base", "fy2023"),
    )


def test_numeric_exact_match_requires_the_same_period() -> None:
    result = score_numeric_answer(
        "Revenue was $100 million in FY2023.",
        "Revenue was $100 million in FY2022.",
    )

    assert result["exact_match"] is False
    assert result["true_positive_count"] == 0


def test_requested_unit_score_matches_gold_that_omits_the_question_scale():
    prediction = "Costco reported total assets of USD 59,268 million in FY2021. [Source 1]"
    gold = "$59268.00"

    legacy = score_numeric_answer(prediction, gold)
    contextual = score_numeric_answer_in_requested_units(
        prediction, gold, requested_scale="million", requested_currency="USD",
    )

    assert legacy["exact_match"] is False
    assert contextual["exact_match"] is True


def test_requested_unit_score_does_not_hide_gold_precision_mismatches():
    result = score_numeric_answer_in_requested_units(
        "Netflix reported current liabilities of USD 5,466.312 million for FY2017.",
        "$5466.00",
        requested_scale="million",
        requested_currency="USD",
    )

    assert result["exact_match"] is False
    assert result["true_positive_count"] == 0


def test_requested_unit_score_matches_legacy_when_question_has_no_default_scale():
    prediction = "Revenue was USD 100 million in FY2024."
    gold = "Revenue was USD 100 million in FY2024."

    legacy = score_numeric_answer(prediction, gold)
    contextual = score_numeric_answer_in_requested_units(
        prediction, gold, requested_scale=None, requested_currency="USD",
    )

    assert contextual["exact_match"] == legacy["exact_match"]


def test_text_answer_metrics_ignore_punctuation_and_citation_markers() -> None:
    result = score_text_answer("Revenue grew 10% [Source 1].", "Revenue grew 10%!")

    assert result["exact_match"] is True
    assert result["f1"] == 1.0
