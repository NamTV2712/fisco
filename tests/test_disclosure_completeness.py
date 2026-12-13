"""WP7 tests: disclosure completeness, causal validation, customer concentration, guidance basis, and non-applicability."""

from __future__ import annotations

from src.runtime.disclosure_analysis import (
    GuidanceBasis,
    check_financial_institution_metric_applicability,
    validate_causal_attribution,
    validate_customer_concentration_evidence,
    validate_guidance_comparison,
    validate_transaction_status_claim,
    verify_acquisition_list_against_note,
)


def test_customer_concentration_rejects_risk_factor_and_accepts_realized_disclosure():
    risk_text = "Item 1A. Risk Factors: The loss of any of our key customers could adversely affect our business and operating results."
    bad = validate_customer_concentration_evidence(risk_text)
    assert not bad.valid
    assert bad.classification == "risk_factor_boilerplate"

    realized = "In 2022, one customer accounted for 16% of our consolidated net revenue."
    good = validate_customer_concentration_evidence(realized)
    assert good.valid
    assert good.classification == "realized_disclosure"


def test_causal_attribution_requires_management_link_to_outcome_and_driver():
    quote = "Operating income decreased in 2022 primarily due to higher amortization of acquisition-related intangible assets."
    ok = validate_causal_attribution(
        outcome_terms=("operating income", "operating margin"),
        driver_terms=("amortization", "acquisition"),
        management_quote=quote,
    )
    assert ok.valid

    unrelated = "Selling, general and administrative expenses increased by $200 million in 2022."
    bad = validate_causal_attribution(
        outcome_terms=("operating income",),
        driver_terms=("selling",),
        management_quote=unrelated,
    )
    assert not bad.valid
    assert bad.classification == "analyst_inference_only"


def test_completed_spin_off_with_continuing_costs_not_pending():
    passage = (
        "The Upjohn separation was completed in November 2020. "
        "We expect approximately $700 million in total remaining separation costs."
    )
    bad = validate_transaction_status_claim(passage_text=passage, claimed_pending_or_active=True)
    assert not bad.valid
    assert "completed_transaction_mischaracterized" in bad.reason

    good = validate_transaction_status_claim(passage_text=passage, claimed_pending_or_active=False)
    assert good.valid


def test_guidance_basis_mismatch_and_financial_institution_non_applicability():
    early = GuidanceBasis(
        issuance_date="2023-01-24",
        metric_name="Adjusted Operational EPS Growth",
        reporting_basis="adjusted_operational",
        gaap_basis="non-GAAP",
        scope="consolidated",
    )
    later = GuidanceBasis(
        issuance_date="2023-08-30",
        metric_name="Adjusted EPS Growth",
        reporting_basis="reported",
        gaap_basis="non-GAAP",
        scope="continuing_post_separation",
    )
    res = validate_guidance_comparison(early, later)
    assert not res.valid
    assert "incompatible_guidance_reporting_bases" in res.reason

    bank_is = (
        "Consolidated Statements of Income\n"
        "Net interest income $ 66,710\n"
        "Noninterest revenue $ 61,985\n"
        "Provision for credit losses $ 6,389\n"
    )
    bank_chk = check_financial_institution_metric_applicability(bank_is, "gross_margin")
    assert not bank_chk.valid
    assert bank_chk.classification == "non_applicable_financial_institution"


def test_acquisition_list_verification_rejects_disposals_and_historical_substitutions():
    note = (
        "2. Acquisitions. In 2022, the company completed the acquisition of Arena Pharmaceuticals, "
        "Biohaven Pharmaceutical, Global Blood Therapeutics, and ReViral. "
        "In 2021, the company acquired Trillium Therapeutics. "
        "In 2020, the company completed the divestiture of Upjohn. "
        "Pharmacia was acquired in 2003."
    )
    # Wrong substitution (Pharmacia instead of Trillium for 2021-2022) fails!
    ok_bad, checks_bad = verify_acquisition_list_against_note(
        note, ["Arena Pharmaceuticals", "Pharmacia", "Upjohn"], requested_years=[2021, 2022]
    )
    assert not ok_bad
    by_name = {c.entity: c for c in checks_bad}
    assert by_name["Pharmacia"].is_out_of_period is True
    assert by_name["Upjohn"].is_disposal_only is True

    ok_good, _ = verify_acquisition_list_against_note(
        note, ["Arena Pharmaceuticals", "Biohaven Pharmaceutical", "Trillium Therapeutics"], requested_years=[2021, 2022]
    )
    assert ok_good
