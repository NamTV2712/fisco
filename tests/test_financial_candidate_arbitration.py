"""WP9 tests: strict numeric verification, summary integrity, candidate arbitration, and CitationResolver."""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.runtime.groq_structured_prompts import STRUCTURED_PROPOSAL_SCHEMA, build_task_system_prompt, schema_sha256
from src.decision.financial_question_plan import compile_financial_question_plan
from src.verification.candidate_arbitration import CandidateAssessment, arbitrate_candidates
from src.verification.citation_resolver import CitationResolver
from src.verification.numeric_identity import filter_verified_summary_strict, verify_numeric_identity


@pytest.mark.parametrize("bad_val", ["-123", "124", "123000", "1.23", "123000000", "-123.00"])
def test_strict_number_supported_rejects_sign_flip_off_by_one_and_undeclared_scales(bad_val):
    pool = {Decimal("123")}
    assert verify_numeric_identity(Decimal("123"), pool) is True
    assert verify_numeric_identity(Decimal(bad_val), pool) is False


def test_strict_number_supported_allows_exact_display_rounding_only():
    pool = {Decimal("4.1842"), Decimal("2.8141")}
    assert verify_numeric_identity(Decimal("4.18"), pool) is True
    assert verify_numeric_identity(Decimal("4.2"), pool) is True
    assert verify_numeric_identity(Decimal("2.8"), pool) is True
    assert verify_numeric_identity(Decimal("4.19"), pool) is False
    assert verify_numeric_identity(Decimal("-4.18"), pool) is False


def test_summary_filter_blocks_unverified_numbers_and_rejected_claim_laundering():
    # Only 100 and 25 survived claim verification; synthetic pairwise 4.0 or 125 must NOT slip through unverified!
    summary = "Revenue was $100 million. The unverified ratio jumped to 4.0x. Net income was $25 million."
    filtered = filter_verified_summary_strict(summary, {Decimal("100"), Decimal("25")})
    assert "Revenue was $100 million." in filtered
    assert "Net income was $25 million." in filtered
    assert "4.0x" not in filtered


def test_candidate_arbitration_prefers_complete_calculation_over_incomplete_verified_lookup():
    # Lookup returned VERIFIED with only raw D&A (missing terminal margin calculation);
    # Calculation branch produced the verified terminal calculation!
    raw_lookup = CandidateAssessment(
        candidate_id="raw_lookup",
        reader_name="specialist_graph",
        disposition="VERIFIED",
        required_outputs_total=1,
        required_outputs_covered=0,
        supported_fact_count=1,
        requires_calculation=True,
        has_terminal_calculation=False,
        is_deterministic=True,
    )
    calc_branch = CandidateAssessment(
        candidate_id="calc_branch",
        reader_name="evidence_gated_llm_reader",
        disposition="PARTIAL",
        required_outputs_total=1,
        required_outputs_covered=1,
        supported_fact_count=2,
        verified_calculation_count=1,
        requires_calculation=True,
        has_terminal_calculation=True,
        is_deterministic=False,
    )
    policy_violator = CandidateAssessment(
        candidate_id="violator",
        reader_name="bad_reader",
        disposition="VERIFIED",
        source_policy_compliant=False,
        required_outputs_total=1,
        required_outputs_covered=1,
        has_terminal_calculation=True,
    )
    winner = arbitrate_candidates((raw_lookup, calc_branch, policy_violator))
    assert winner is not None
    assert winner.candidate_id == "calc_branch"

    # When both are equally complete and valid, prefer simpler deterministic branch
    det_complete = calc_branch.model_copy(update={"candidate_id": "det_engine", "is_deterministic": True, "disposition": "VERIFIED"})
    llm_complete = calc_branch.model_copy(update={"candidate_id": "llm_reader", "is_deterministic": False, "disposition": "VERIFIED"})
    tie_winner = arbitrate_candidates((llm_complete, det_complete))
    assert tie_winner is not None and tie_winner.candidate_id == "det_engine"


def test_citation_resolver_reopens_raw_normalized_table_cell_and_cover_recovery():
    class _Pages:
        pdf_sha256 = {"DOC1": "sha256:" + "a" * 64}

        def get(self, doc, pg):
            if doc == "DOC1" and pg == 0:
                return ""
            if doc == "DOC1" and pg == 58:
                return "Total   current\nliabilities   $   2,213,556   $   1,900,000"
            return None

        def recover_page_text(self, doc, pg):
            if doc == "DOC1" and pg == 0:
                return type("R", (), {"text": "Common Stock JNJ New York Stock Exchange", "method": "pdfium_native_page"})()
            return None

    pages = _Pages()
    # 1. Table cell inside whitespace-normalized row span
    res_cell = CitationResolver.resolve(
        {"id": "s1", "document": "DOC1", "page": 59, "value": "2,213,556", "table_cell_id": "cell-1", "page_text_span": [0, 40]},
        pages,
    )
    assert res_cell.reopened is True
    assert "normalized" in res_cell.match_method

    # 2. Empty cached cover reopened via native PDFium fallback
    res_cov = CitationResolver.resolve(
        {"id": "s2", "document": "DOC1", "page": 1, "value": "Common Stock JNJ"},
        pages,
    )
    assert res_cov.reopened is True
    assert "pdfium_native_page" in res_cov.match_method

    # 3. Nonexistent value fails cleanly
    res_bad = CitationResolver.resolve(
        {"id": "s3", "document": "DOC1", "page": 59, "value": "9,999,999"},
        pages,
    )
    assert res_bad.reopened is False


def test_wp8_task_prompt_templates_and_strict_schema():
    plan_why = compile_financial_question_plan("Why did Acme Corp's FY2022 operating margin decline?", issuer_context="Acme Corp")
    prompt, tmpl, effort = build_task_system_prompt(plan_why)
    assert tmpl == "causal_explanation"
    assert effort == "medium"
    assert "management" in prompt.casefold()
    assert STRUCTURED_PROPOSAL_SCHEMA["strict"] is True
    assert len(schema_sha256()) == 64
