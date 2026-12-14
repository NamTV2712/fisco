"""Synthetic & Metamorphic Regression Suite for Market Readiness Plan (WP3-WP8, Table H.2 & H.3).

All tests use fictional issuers, synthetic financial values, alternative period labels,
and generated page layouts. Zero benchmark IDs or FinanceBench data are referenced.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts.verify_financial_readiness import integrity_errors
from src.decision.financial_question_plan import compile_financial_question_plan
from src.decision.models import MetricRequirement, QuestionRequirements
from src.generation.grounded_writer import calculation_sentence
from src.ledger.evidence_ledger import EvidenceLedger
from src.ledger.models import DerivedCalculation, EvidenceRecord, EvidenceSourceType
from src.retrieval.financial_cell_index import FinancialCell
from src.runtime.filing_passages import (
    GuidanceRecord,
    compare_guidance_series,
    propose_passages,
)
from src.runtime.financial_operation_engine import (
    compute_remaining_expected_cost,
    execute_financial_operation,
    record_operation_to_ledger,
)
from src.runtime.groq_structured_prompts import build_financial_refinement_user_payload
from src.verification.candidate_arbitration import CandidateAssessment, arbitrate_candidates
from src.verification.financial_risk_assessor import assess_financial_answer_risk
from src.verification.models import ClaimStatus, ResponseDisposition, VerificationResult


def _sha(ch: str) -> str:
    return "sha256:" + (ch * 64)


class _SynthPages:
    def __init__(self, pages: dict[tuple[str, int], str], digests: dict[str, str]):
        self._pages = pages
        self._digests = digests

    def page_numbers(self, doc: str) -> list[int]:
        return sorted(pg for d, pg in self._pages if d == doc)

    def get(self, doc: str, pg: int) -> str | None:
        return self._pages.get((doc, pg))

    def digest(self, doc: str) -> str | None:
        return self._digests.get(doc)


class _MiniCellIndex:
    def __init__(self, cells: list[FinancialCell], pages: _SynthPages | None = None, inventory: dict | None = None):
        self._cells = cells
        self.pages = pages
        self.inventory = inventory or {}

    def lookup(self, metric, *, period=None, documents=(), statement_family=None, prefer_attributable=False):
        return [
            c
            for c in self._cells
            if c.canonical_metric == metric
            and (period is None or c.fiscal_period == period)
            and (not documents or c.document_id in documents)
            and (statement_family is None or c.statement_family == statement_family)
        ]

    def cells_for_document(self, doc: str):
        return [c for c in self._cells if c.document_id == doc]


def _mk_cell(
    cid: str,
    metric: str,
    period: str,
    val: int | Decimal,
    fam: str,
    label: str,
    *,
    doc: str = "SYNTH_10K",
    scale: str = "millions",
    page_0: int = 1,
    period_end: date | None = None,
) -> FinancialCell:
    mult = {"units": Decimal("1"), "thousands": Decimal("1000"), "millions": Decimal("1000000")}[scale]
    dval = Decimal(str(val))
    return FinancialCell(
        cell_id=cid,
        document_id=doc,
        pdf_sha256=_sha("a"),
        page_0based=page_0,
        page_1based=page_0 + 1,
        table_title=fam,
        statement_family=fam,
        row_label=label,
        canonical_metric=metric,
        printed_value=f"{val:,}",
        decimal_value=dval,
        currency="USD",
        scale=scale,
        base_amount=dval * mult,
        fiscal_period=period,
        period_end=period_end,
        header_evidence=period,
        row_index=1,
        column_index=0,
        raw_span=(0, 4),
        normalized_span=(0, 4),
        raw_row_text=f"{label} {val}",
    )


def test_h2_percentage_point_vs_relative_growth_and_primary_conclusion_first():
    """H.2 #1 & WP3: 80% -> 100% is +20.00 percentage points, distinct from +25.00% relative growth; primary claim leads."""
    idx = _MiniCellIndex([
        _mk_cell("c1", "operating_cash_flow", "FY2021", 100, "cash_flow_statement", "Operating cash flow"),
        _mk_cell("c2", "capital_expenditures", "FY2021", -20, "cash_flow_statement", "Capital expenditures"),
        _mk_cell("c3", "net_income", "FY2021", 100, "income_statement", "Net income"),
        _mk_cell("c4", "operating_cash_flow", "FY2022", 130, "cash_flow_statement", "Operating cash flow"),
        _mk_cell("c5", "capital_expenditures", "FY2022", -30, "cash_flow_statement", "Capital expenditures"),
        _mk_cell("c6", "net_income", "FY2022", 100, "income_statement", "Net income"),
    ])
    plan = compile_financial_question_plan(
        "Does NovaCorp have an improving Free cashflow conversion as of FY2022?",
        issuer_context="NovaCorp",
    )
    res = execute_financial_operation(plan, idx, ("SYNTH_10K",))
    assert res.succeeded
    assert res.primary_conclusion is not None
    assert res.primary_conclusion.quantity_kind == "percentage_point_change"
    assert "+20.00 percentage points" in (res.rendered_answer or "")
    assert "+25.00%" in (res.rendered_answer or "")

    ledger = EvidenceLedger("req-fcf-order")
    answer, ver, _ = record_operation_to_ledger(res, plan=plan, ledger=ledger, request_id="req-fcf-order")
    # WP3: Primary conclusion MUST lead serialized answer BEFORE supporting cell lines!
    first_line = answer.splitlines()[0]
    assert first_line.startswith("Yes. NovaCorp's free cash flow (FCF) conversion")
    assert "+20.00 percentage points" in first_line
    assert ver.claims[0].claim_type == "calculation"


def test_h2_full_precision_subtraction_before_single_stage_rounding():
    """H.2 #2: Subtract unrounded margins before rounding to 1 decimal place (4.04% -> 4.26% => +0.2%, not +0.3%)."""
    idx = _MiniCellIndex([
        _mk_cell("c1", "operating_income", "FY2018", 404, "income_statement", "Operating income"),
        _mk_cell("c2", "revenue", "FY2018", 10000, "income_statement", "Total revenue"),
        _mk_cell("c3", "operating_income", "FY2019", 426, "income_statement", "Operating income"),
        _mk_cell("c4", "revenue", "FY2019", 10000, "income_statement", "Total revenue"),
    ])
    plan = compile_financial_question_plan(
        "What is the FY2018 - FY2019 change in unadjusted operating income % margin for ApexCo? Round to one decimal place.",
        issuer_context="ApexCo",
    )
    res = execute_financial_operation(plan, idx, ("SYNTH_10K",))
    assert res.succeeded
    # Unrounded diff = 4.26 - 4.04 = +0.22 -> +0.2 pp (whereas rounded 4.3 - 4.0 would erroneously give +0.3 pp!)
    assert res.formatted_result == "+0.2 percentage points"
    assert res.primary_conclusion is not None
    assert "+0.2%" in res.primary_conclusion.direct_answer


def test_h2_financial_aliases_preserve_user_terminology():
    """H.2 #3: PPNE, PP&E, and full name preserve recognized terminology and positive YoY direction."""
    calc = DerivedCalculation.create(
        request_id="req-alias",
        operation="growth",
        formula="(120 - 100) / 100 * 100",
        input_evidence_ids=("ev1", "ev2"),
        normalized_inputs=("100", "120"),
        result=Decimal("20.00"),
        metric_id="net_property_plant_and_equipment",
        company="OrionBio",
        fiscal_period="FY2020 to FY2021",
        unit="%",
        rounding_policy="ROUND_HALF_UP:2",
    )
    for q, expected_tok in (
        ("Did OrionBio grow its PPNE between FY20 and FY21?", "PPNE"),
        ("Did OrionBio grow its PP&E between FY20 and FY21?", "PP&E"),
        ("Did OrionBio grow its net property, plant and equipment between FY20 and FY21?", "net property, plant and equipment"),
    ):
        reqs = QuestionRequirements(
            question=q,
            metrics=(MetricRequirement(metric_id="net_property_plant_and_equipment", display_name="net property, plant and equipment", aliases=("ppne", "pp&e")),),
        )
        sent = calculation_sentence(calc, [1], None, reqs)
        assert sent.startswith("Yes,")
        assert expected_tok in sent
        assert "positive year-over-year change" in sent


def test_h2_quick_ratio_strict_vs_proxy_with_material_prepaid_assets():
    """H.2 #4: Material prepaid expenses separate strict liquid quick ratio from proxy quick ratio."""
    idx = _MiniCellIndex([
        _mk_cell("c1", "cash_and_equivalents", "Q2 FY2023", 400, "balance_sheet", "Cash"),
        _mk_cell("c2", "current_net_accounts_receivable", "Q2 FY2023", 400, "balance_sheet", "Accounts receivable"),
        _mk_cell("c3", "current_assets", "Q2 FY2023", 1500, "balance_sheet", "Total current assets"),
        _mk_cell("c4", "net_inventory", "Q2 FY2023", 500, "balance_sheet", "Inventories"),
        _mk_cell("c5", "current_liabilities", "Q2 FY2023", 1000, "balance_sheet", "Total current liabilities"),
    ])
    plan = compile_financial_question_plan(
        "Does VertexInd have a reasonably healthy liquidity profile based on its quick ratio for Q2 of FY2023?",
        issuer_context="VertexInd",
    )
    res = execute_financial_operation(plan, idx, ("SYNTH_10K",))
    assert res.succeeded
    # Strict = (400+400)/1000 = 0.80; Proxy = (1500-500)/1000 = 1.00
    assert res.formatted_result == "0.80"
    assert "Explicit liquid assets convention" in (res.methodology_disclosure or "")
    assert "1.00x" in (res.methodology_disclosure or "")


def test_h2_historical_continuity_missing_intervening_year_never_bridged():
    """H.2 #5: Four annual periods with missing FY2020 must NOT compare FY2019 directly to FY2021."""
    idx = _MiniCellIndex([
        _mk_cell("g18", "gross_profit", "FY2018", 200, "income_statement", "Gross profit"),
        _mk_cell("r18", "revenue", "FY2018", 1000, "income_statement", "Revenue"),
        _mk_cell("g19", "gross_profit", "FY2019", 205, "income_statement", "Gross profit"),
        _mk_cell("r19", "revenue", "FY2019", 1000, "income_statement", "Revenue"),
        # FY2020 missing! Huge jump to 30% in FY2021 should NOT be treated as an adjacent-year fluctuation
        _mk_cell("g21", "gross_profit", "FY2021", 300, "income_statement", "Gross profit"),
        _mk_cell("r21", "revenue", "FY2021", 1000, "income_statement", "Revenue"),
        _mk_cell("g22", "gross_profit", "FY2022", 290, "income_statement", "Gross profit"),
        _mk_cell("r22", "revenue", "FY2022", 1000, "income_statement", "Revenue"),
    ])
    plan = compile_financial_question_plan(
        "Are HelixRetail's gross margins historically consistent (not fluctuating more than roughly 2% each year)?",
        issuer_context="HelixRetail",
    )
    res = execute_financial_operation(plan, idx, ("SYNTH_10K",))
    assert res.succeeded
    assert res.terminal_value == Decimal("-1")  # FY2021->FY2022 (-1.00 pp), NOT FY2019->FY2021 (+9.5 pp)!
    assert any("FY2020" in lim for lim in res.limitations)


def test_h2_guidance_basis_incompatibility_blocks_cross_basis_conclusion():
    """H.2 #10 & WP5: Never fall back to constant-currency operational forecast vs reported historical."""
    hist = GuidanceRecord(
        metric="eps", adjusted=True, operational=False, currency_assumption="reported",
        historical_or_forecast="historical", guidance_low=None, guidance_high=None,
        guidance_midpoint=Decimal("10.00"), growth_low=None, growth_high=None,
        growth_midpoint=Decimal("4.0"), applicable_period="FY2022",
    )
    f_op_only = GuidanceRecord(
        metric="eps", adjusted=True, operational=True, currency_assumption="constant_currency",
        historical_or_forecast="forecast", guidance_low=Decimal("10.20"), guidance_high=Decimal("10.40"),
        guidance_midpoint=Decimal("10.30"), growth_low=Decimal("2.0"), growth_high=Decimal("4.0"),
        growth_midpoint=Decimal("3.0"), applicable_period="FY2023",
    )
    comp = compare_guidance_series(hist, [f_op_only], requested_operational=False)
    assert comp["matched"] is False
    assert comp["reason"] == "no_compatible_forecast_basis"
    assert comp["primary_forecast"] is None
    assert comp["alternatives"][0]["comparable"] is False
    assert comp["alternatives"][0]["accelerates"] is None


def test_h2_transaction_chronology_pending_vs_completed_vs_post_completion_costs():
    """H.2 #7 & #19: Only an active pending spin-off produces Yes; completed spin-off + later separation costs produce No."""
    p_comp = (
        "Note 12. Indemnifications. In November 2020, we completed the transaction to spin-off our LegacyChem "
        "Business and combine it with PartnerCo to form SpinEntity."
    )
    p_cost = (
        "MD&A. We expect to incur costs of approximately $500 million in connection with separating LegacyChem, "
        "of which approximately 85% has been incurred through Q2 2023."
    )
    pages_completed = _SynthPages({("SYNTH_Q2", 10): p_comp, ("SYNTH_Q2", 14): p_cost}, {"SYNTH_Q2": _sha("b")})
    inv_completed = {
        "SYNTH_Q2": SimpleNamespace(
            conflicts=(), pdf_sha256=_sha("b"), filing_form="10-Q", fiscal_year_label=2023, fiscal_quarter=2
        )
    }
    plan = compile_financial_question_plan(
        "As of Q2'2023, is MeridianBio spinning off any large business segments?",
        issuer_context="MeridianBio",
    )
    assert plan.operation == "transaction_status"
    passages = propose_passages(plan, SimpleNamespace(inventory=inv_completed, pages=pages_completed), ("SYNTH_Q2",))
    assert len(passages) == 2
    assert passages[0].statement.startswith("No")
    assert "November 2020" in passages[0].statement
    assert passages[1].page == 14  # cites separation-cost disclosure independently

    # Now test a filing with a genuinely announced pending spin-off -> Yes!
    p_pending = (
        "Item 2. In May 2023, we announced plans to spin off our Diagnostics Division as an independent public company."
    )
    pages_pending = _SynthPages({("SYNTH_Q2_P", 5): p_pending}, {"SYNTH_Q2_P": _sha("c")})
    inv_pending = {
        "SYNTH_Q2_P": SimpleNamespace(
            conflicts=(), pdf_sha256=_sha("c"), filing_form="10-Q", fiscal_year_label=2023, fiscal_quarter=2
        )
    }
    p_yes = propose_passages(plan, SimpleNamespace(inventory=inv_pending, pages=pages_pending), ("SYNTH_Q2_P",))
    assert len(p_yes) == 1
    assert p_yes[0].statement.startswith("Yes.")


def test_h2_adjacent_page_causal_provenance_and_removal_omits_explanation():
    """H.2 #12 & WP4: Table on page N + explanation on page N+1 registers both; removing page N+1 omits explanation."""
    p_rev = (
        "11. Segments\n"
        "Reportable segment and product category revenue information was as follows ($ in millions):\n"
        "                                          Three Months Ended              Six Months Ended\n"
        "                                    July 29, 2023   July 30, 2022   July 29, 2023   July 30, 2022\n"
        "Revenue by product category\n"
        "  Domestic:\n"
        "    Hardware                            $     800       $     850       $   1,600       $   1,700\n"
        "    Media                                     200             160             380             320\n"
        "      Total Domestic revenue            $   1,000       $   1,010       $   1,980       $   2,020\n"
    )
    p_comp = (
        "Domestic segment revenue mix percentages and comparable sales percentage changes by revenue category were as follows:\n"
        "                                        Revenue Mix                     Comparable Sales\n"
        "                                    Three Months Ended                 Three Months Ended\n"
        "                              July 29, 2023   July 30, 2022       July 29, 2023   July 30, 2022\n"
        "Hardware                            80 %            84 %              (4.0)%          (2.0)%\n"
        "Media                               20 %            16 %              12.0 %          (1.0)%\n"
        " Total                             100 %           100 %              (1.2)%          (1.8)%\n"
    )
    p_driver = (
        "Notable comparable sales changes by revenue category were as follows:\n"
        "Media: The 12.0% comparable sales growth was driven primarily by streaming subscriptions.\n"
    )
    inv = {
        "RET_Q2": SimpleNamespace(
            conflicts=(), pdf_sha256=_sha("d"), fiscal_year_label=2024, fiscal_quarter=2, reporting_end_date=date(2023, 7, 29)
        )
    }
    plan = compile_financial_question_plan(
        "Which SynthMart product category performed the best (by top line) in the domestic (USA) Market during Q2 of FY2024?",
        issuer_context="SynthMart",
    )

    # With page N+1 present -> narrative evidence registered on page 16 (0-based 15) and linked as its own claim!
    pages_with = _SynthPages({("RET_Q2", 10): p_rev, ("RET_Q2", 14): p_comp, ("RET_Q2", 15): p_driver}, {"RET_Q2": _sha("d")})
    res_with = execute_financial_operation(plan, SimpleNamespace(inventory=inv, pages=pages_with), ("RET_Q2",))
    assert res_with.succeeded and len(res_with.narrative_evidence) == 1
    assert res_with.narrative_evidence[0].page_1based == 16
    ledger = EvidenceLedger("req-prov")
    ans_with, ver_with, _ = record_operation_to_ledger(res_with, plan=plan, ledger=ledger, request_id="req-prov")
    assert "streaming subscriptions" in ans_with
    snap = ledger.snapshot()
    text_evs = [e for e in snap.evidence_records if e.source_type == EvidenceSourceType.TEXT_EVIDENCE]
    assert len(text_evs) == 1 and text_evs[0].page == 16

    # Metamorphic removal of page N+1 -> numerical ranking preserved, explanation cleanly omitted!
    pages_without = _SynthPages({("RET_Q2", 10): p_rev, ("RET_Q2", 14): p_comp}, {"RET_Q2": _sha("d")})
    res_without = execute_financial_operation(plan, SimpleNamespace(inventory=inv, pages=pages_without), ("RET_Q2",))
    assert res_without.succeeded and len(res_without.narrative_evidence) == 0
    assert "streaming subscriptions" not in (res_without.rendered_answer or "")


def test_h2_remaining_expected_cost_and_expense_vs_cash_distinction():
    """H.2 #15: Remaining expected cost = total * (1 - pct/100) and distinguishes accrued expense from cash payments."""
    res = compute_remaining_expected_cost(Decimal("900"), Decimal("90"))
    assert res.succeeded and res.terminal_value == Decimal("90")
    assert "distinct from actual future cash payment timing" in (res.interpretation or "")


def test_h2_candidate_arbitration_and_evidence_isolation_and_prompt_guard():
    """H.2 #16, #17, #21: Deterministic beats unsupported LLM; ledger snapshot restores cleanly; reference metadata rejected."""
    det = CandidateAssessment(
        candidate_id="deterministic", reader_name="financial_operation_engine", disposition="VERIFIED",
        required_outputs_total=2, required_outputs_covered=2, requires_calculation=True,
        has_terminal_calculation=True, unsupported_claim_count=0, is_deterministic=True,
    )
    llm_unsup = CandidateAssessment(
        candidate_id="evidence_gated_llm", reader_name="evidence_grounded_refinement", disposition="VERIFIED",
        required_outputs_total=2, required_outputs_covered=2, requires_calculation=True,
        has_terminal_calculation=True, unsupported_claim_count=1, is_deterministic=False,
    )
    assert arbitrate_candidates((det, llm_unsup)) == det

    # Ledger isolation check: mutating a forked ledger never contaminates the snapshot
    base_ledger = EvidenceLedger("req-iso")
    ev1 = EvidenceRecord.from_source(
        request_id="req-iso", document_id="DOC1", page=2, raw_value="100", metric="revenue",
        source_type=EvidenceSourceType.TABLE_EVIDENCE, discovered_by=("det",),
    )
    base_ledger.add_evidence(ev1)
    snap = base_ledger.snapshot()
    fork = EvidenceLedger.from_snapshot(snap)
    ev_bad = EvidenceRecord.from_source(
        request_id="req-iso", document_id="DOC1", page=9, raw_value="999", metric="bad",
        source_type=EvidenceSourceType.TEXT_EVIDENCE, discovered_by=("llm",),
    )
    fork.add_evidence(ev_bad)
    restored = EvidenceLedger.from_snapshot(snap)
    assert len(restored.snapshot().evidence_records) == 1
    assert restored.snapshot().evidence_records[0].evidence_id == ev1.evidence_id

    # Runtime rejection of benchmark/evaluator metadata in Groq refinement payload
    with pytest.raises(ValueError, match="Forbidden benchmark/evaluator metadata"):
        build_financial_refinement_user_payload(
            question="What was revenue?", authorized_issuer="SynthCo", filing_excerpts=[],
            candidate_answer="$100M", deterministic_calculations=[], required_outputs=["revenue"],
            risk_signals=[], presentation_requirements={},
            extra_metadata={"reference_answer": "$100M"},
        )


def test_h5_integrity_gate_catches_unlinked_management_explanation_and_temporal_contradiction():
    """H.5: Expanded integrity_errors detects 01902-style unlinked causal claims even when all citations reopen."""
    row_unlinked = {
        "measurement": "EXECUTED",
        "status": "VERIFIED",
        "answer": "Entertainment grew 9.0%, driven primarily by gaming. [Source 1]",
        "sources": [
            {
                "id": "ev1", "source_type": "table_evidence", "table_cell_id": "cell-1",
                "span_reopened": True, "resolved_pdf_sha256": _sha("1"), "resolved_raw_span": [0, 5],
            }
        ],
        "calculations": [],
        "verification": {
            "claims": [
                {"status": "SUPPORTED", "statement": "Entertainment grew 9.0%, driven primarily by gaming.", "source_ids": ["ev1"]}
            ]
        },
    }
    errs = integrity_errors(row_unlinked)
    assert "unlinked_management_explanation" in errs

    row_contra = {
        **row_unlinked,
        "answer": "The spin-off was completed in 2020 and the company is currently spinning off the division.",
        "verification": {"claims": [{"status": "SUPPORTED", "statement": "Summary", "source_ids": ["ev1"]}]},
    }
    assert "contradictory_temporal_statement" in integrity_errors(row_contra)


def test_h3_metamorphic_unit_scaling_and_sign_reversal():
    """H.3 Metamorphic: scaling units thousands->millions preserves ratio; reversing cash-flow signs flips winner."""
    idx_m = _MiniCellIndex([
        _mk_cell("c1", "operating_cash_flow", "FY2022", 500, "cash_flow_statement", "OCF", scale="millions"),
        _mk_cell("c2", "current_liabilities", "FY2022", 250, "balance_sheet", "CL", scale="millions"),
    ])
    idx_k = _MiniCellIndex([
        _mk_cell("c1", "operating_cash_flow", "FY2022", 500_000, "cash_flow_statement", "OCF", scale="thousands"),
        _mk_cell("c2", "current_liabilities", "FY2022", 250_000, "balance_sheet", "CL", scale="thousands"),
    ])
    plan_ocf = compile_financial_question_plan("What is SynthCo's FY2022 operating cash flow ratio?", issuer_context="SynthCo")
    r_m = execute_financial_operation(plan_ocf, idx_m, ("SYNTH_10K",))
    r_k = execute_financial_operation(plan_ocf, idx_k, ("SYNTH_10K",))
    assert r_m.succeeded and r_k.succeeded and r_m.terminal_value == r_k.terminal_value == Decimal("2")

    # Risk assessor flags raw-cell leading answer, while clean primary conclusion passes with should_refine=False
    plan_clean = compile_financial_question_plan("What is SynthCo's FY2022 operating cash flow ratio?", issuer_context="SynthCo")
    ver_ok = VerificationResult(
        disposition=ResponseDisposition.VERIFIED, claims=(), reason_codes=("ok",),
        valid_citation_count=2, invalid_citation_count=0, supported_claim_count=1,
        partial_claim_count=0, unsupported_claim_count=0, contradicted_claim_count=0, unverifiable_claim_count=0,
    )
    risk_clean = assess_financial_answer_risk(
        question=plan_clean.original_question, plan=plan_clean,
        answer="SynthCo's FY2022 operating cash flow ratio is 2.00.",
        verification=ver_ok,
    )
    assert risk_clean.should_refine is False
    risk_raw = assess_financial_answer_risk(
        question=plan_clean.original_question, plan=plan_clean,
        answer="Operating cash flow (FY2022): 500 (USD millions) [Source 1]",
        verification=ver_ok,
    )
    assert risk_raw.should_refine is True
    assert "potential_primary_conclusion_mismatch" in risk_raw.risk_signals
