"""WP1 tests: unified FinancialQuestionPlan, normalization, and issuer-context enforcement."""

from __future__ import annotations

import pytest

from src.decision.company_catalog import CompanyCatalog
from src.decision.financial_question_plan import (
    IssuerContext,
    compile_financial_question_plan,
    normalize_financial_question,
)
from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.research.corpus_map import CorpusMap
from src.research.filing_scope import FilingScope


def _catalog_extractor() -> EvidenceRequirementExtractor:
    return EvidenceRequirementExtractor(
        CompanyCatalog.from_document_rows([
            {"company": "Acme Corp", "ticker": "ACME"},
            {"company": "Beta Holdings", "ticker": "BETA"},
            {"company": "Gamma Financial", "ticker": "GAMM"},
        ])
    )


def test_normalization_equivalences_preserve_meaning_and_produce_same_plan():
    ext = _catalog_extractor()
    pairs = [
        (
            "What was Acme Corp's FY22 D&A % margin using the P&L and cashflow statement?",
            "What was Acme Corp's FY 2022 depreciation and amortization % margin using the income statement and cash flow statement?",
        ),
        (
            "What was Acme Corp's Q22023 quick ratio?",
            "What was Acme Corp's 2023 Q2 quick ratio?",
        ),
        (
            "What was Acme Corp's Q2 of FY2023 quick ratio?",
            "What was Acme Corp's FY2023 Q2 quick ratio?",
        ),
        (
            "Did Acme Corp's PPNE grow in FY2022?",
            "Did Acme Corp's PP&E grow in FY22?",
        ),
        (
            "Calculate Acme Corp's FY2022 inventory turnover using COGS.",
            "Calculate Acme Corp's FY 2022 inventory turnover using cost of goods sold.",
        ),
    ]
    for q_a, q_b in pairs:
        plan_a = compile_financial_question_plan(q_a, extractor=ext)
        plan_b = compile_financial_question_plan(q_b, extractor=ext)
        assert plan_a.operation == plan_b.operation
        assert plan_a.periods == plan_b.periods
        assert plan_a.entity_scope == plan_b.entity_scope
        assert plan_a.required_inputs == plan_b.required_inputs
        assert plan_a.original_question == q_a


def test_issuer_resolution_with_valid_missing_and_contradictory_context():
    ext = _catalog_extractor()
    q_no_issuer = "How much did cash decrease from FY2023 to Q2 FY2024?"

    # Missing issuer without context -> unresolved
    unresolved = compile_financial_question_plan(q_no_issuer, extractor=ext)
    assert unresolved.issuer_resolution_source == "unresolved"
    assert not unresolved.supported
    assert "company_not_resolved" in unresolved.unsupported_reasons

    # Missing issuer with valid workspace context -> resolved
    resolved = compile_financial_question_plan(
        q_no_issuer, extractor=ext, issuer_context=IssuerContext(issuer="Acme Corp")
    )
    assert resolved.issuer_resolution_source == "workspace_context"
    assert resolved.supported
    assert resolved.authorized_issuer == "Acme Corp"
    assert len(resolved.entity_scope) == 1

    # Matching explicit issuer + workspace context -> confirmed_both
    confirmed = compile_financial_question_plan(
        "What was Acme Corp's FY2022 operating cash flow ratio?",
        extractor=ext,
        issuer_context="Acme Corp",
    )
    assert confirmed.issuer_resolution_source == "confirmed_both"
    assert confirmed.supported

    # Contradictory workspace context -> fail closed
    conflict = compile_financial_question_plan(
        "What was Acme Corp's FY2022 operating cash flow ratio?",
        extractor=ext,
        issuer_context="Beta Holdings",
    )
    assert conflict.issuer_resolution_source == "conflict"
    assert not conflict.supported
    assert "issuer_context_conflict" in conflict.unsupported_reasons

    # FilingScope.resolve also fails closed on contradictory issuer_context and resolves missing issuer
    corpus = CorpusMap.from_chunks([
        {"document_id": "ACME_2023_10K", "company": "Acme Corp", "ticker": "ACME", "doc_type": "10-K", "reporting_periods": ["2023"]},
        {"document_id": "BETA_2023_10K", "company": "Beta Holdings", "ticker": "BETA", "doc_type": "10-K", "reporting_periods": ["2023"]},
    ])
    scope_ok = FilingScope.resolve(q_no_issuer, corpus, issuer_context="Acme Corp")
    assert scope_ok.documents == ("ACME_2023_10K",)
    scope_conflict = FilingScope.resolve(
        "What was Acme Corp's FY2023 revenue?", corpus, issuer_context="Beta Holdings"
    )
    assert scope_conflict.documents == ()
    assert scope_conflict.entity == ""


def test_source_constraints_formatting_and_conditional_requirements_separated():
    ext = _catalog_extractor()
    q = (
        "Using the statement of financial position and statement of cash flows, what is Acme Corp's "
        "FY2022 operating cash flow ratio? Give your answer rounded to one decimal place. "
        "If not meaningful, explain why."
    )
    plan = compile_financial_question_plan(q, extractor=ext)
    assert plan.operation == "operating_cash_flow_ratio"
    assert "balance_sheet" in plan.source_constraints
    assert "cash_flow_statement" in plan.source_constraints
    assert plan.presentation.decimal_places == 1
    assert plan.presentation.format_kind == "ratio"
    assert len(plan.conditional_requirements) == 1
    assert plan.conditional_requirements[0].trigger == "metric_non_applicable"
    required_outs = [o for o in plan.required_outputs if o.required]
    conditional_outs = [o for o in plan.required_outputs if not o.required]
    assert len(required_outs) == 1
    assert required_outs[0].kind == "numeric_result"
    assert len(conditional_outs) == 1
    assert conditional_outs[0].conditional_on == "metric_non_applicable"


def test_exclusions_and_multi_year_operand_expansion():
    ext = _catalog_extractor()
    # Ranking with explicit exclusion
    q_excl = "Excluding Embedded, which Acme Corp segment had the highest revenue growth in FY2022?"
    plan_excl = compile_financial_question_plan(q_excl, extractor=ext)
    assert plan_excl.operation == "ranking"
    assert plan_excl.exclusions == ("Embedded",)

    # 3-year average EBITDA margin expands to 3 years x 3 operands
    q_ebitda = "What is Acme Corp's 3-year average unadjusted EBITDA margin from FY2018 to FY2020? Round to one decimal place."
    plan_ebitda = compile_financial_question_plan(q_ebitda, extractor=ext)
    assert plan_ebitda.operation == "mean_annual_ebitda_margin"
    assert plan_ebitda.periods == ("FY2018", "FY2019", "FY2020")
    assert len(plan_ebitda.required_inputs) == 9
    assert plan_ebitda.presentation.decimal_places == 1

    # DPO expands opening period for AP and inventory
    q_dpo = "What is Acme Corp's FY2018 DPO? Round to two decimal places."
    plan_dpo = compile_financial_question_plan(q_dpo, extractor=ext)
    assert plan_dpo.operation == "dpo"
    assert plan_dpo.periods == ("FY2018",)
    assert plan_dpo.opening_periods == ("FY2017",)
    assert plan_dpo.presentation.format_kind == "days"
    assert plan_dpo.presentation.decimal_places == 2

    # Inventory turnover expands opening period for inventory
    q_inv = "Calculate Acme Corp's FY2022 inventory turnover."
    plan_inv = compile_financial_question_plan(q_inv, extractor=ext)
    assert plan_inv.operation == "inventory_turnover"
    assert plan_inv.opening_periods == ("FY2021",)

    # Normalize helper records notes cleanly
    norm, notes = normalize_financial_question("FY22 COGS and D&A from P&L for Q22023")
    assert "FY2022" in norm and "cost of goods sold" in norm and "depreciation and amortization" in norm
    assert "income statement" in norm and "Q2 FY2023" in norm
    assert len(notes) >= 5


def test_all_105_exposed_questions_compile_with_authorized_issuer():
    from scripts import financebench_105 as fb105

    roster = fb105.roster()
    catalog = CompanyCatalog.from_document_rows([{"company": q.issuer} for q in roster])
    ext = EvidenceRequirementExtractor(catalog)
    for item in roster:
        plan = compile_financial_question_plan(item.question, extractor=ext, issuer_context=item.issuer)
        assert plan.issuer_resolution_source in {"confirmed_both", "workspace_context"}, (
            f"Unresolved or conflicting issuer on {item.id}: {plan.issuer_resolution_source}"
        )
        assert plan.entity_scope, f"Empty entity scope on {item.id}"
        assert plan.operation, f"Missing operation on {item.id}"
