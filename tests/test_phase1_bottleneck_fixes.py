"""Focused offline synthetic regression tests for Phase 1 confirmed bottlenecks."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from src.agent.complexity_router import RouteBudget
from src.agent.specialists import FilingResearchWorker, SpecialistRuntime
from src.decision.financial_question_plan import compile_financial_question_plan
from src.decision.financial_task_contract import OPERATION_SPECS
from src.decision.models import EvidenceRequirement, QuestionRequirements
from src.ledger.evidence_ledger import EvidenceLedger
from src.ledger.models import EvidenceRecord, EvidenceSourceType
from src.research.planner import PlanningMode, ResearchPlan, ResearchTask, SourceAvailability
from src.retrieval.financial_cell_index import FinancialCell
from src.runtime.evidence_gated_llm_reader import _locate_number_span_on_page
from src.runtime.financial_operation_engine import execute_financial_operation
from src.verification.financial_risk_assessor import assess_financial_answer_risk
from src.verification.models import CitationStatus, ClaimAssessment, ClaimStatus, ResponseDisposition, VerificationResult


class _SyntheticCellIndex:
    def __init__(self, cells: list[FinancialCell]):
        self._cells = list(cells)

    def lookup(
        self,
        metric_id: str,
        *,
        period: str | None = None,
        documents: tuple[str, ...] | None = None,
        statement_family: str | None = None,
        prefer_attributable: bool = False,
    ) -> tuple[FinancialCell, ...]:
        hits = []
        for cell in self._cells:
            if cell.canonical_metric != metric_id:
                continue
            if period is not None and cell.fiscal_period != period:
                continue
            if documents is not None and cell.document_id not in documents:
                continue
            if statement_family is not None and cell.statement_family != statement_family:
                continue
            hits.append(cell)
        return tuple(hits)


def _make_cell(
    *,
    doc_id: str,
    page_1based: int,
    family: str,
    metric: str,
    label: str,
    period: str,
    printed: str,
    decimal_value: str,
    scale: str = "millions",
    row: int = 1,
) -> FinancialCell:
    mult = {"units": 1, "thousands": 1000, "millions": 1_000_000, "billions": 1_000_000_000}[scale]
    val = Decimal(decimal_value)
    return FinancialCell(
        cell_id=f"cell-{doc_id}-{metric}-{period}-{row}",
        document_id=doc_id,
        page_0based=page_1based - 1,
        page_1based=page_1based,
        table_title=family,
        statement_family=family,
        row_label=label,
        canonical_metric=metric,
        printed_value=printed,
        decimal_value=val,
        currency="USD",
        scale=scale,
        base_amount=val * Decimal(mult),
        fiscal_period=period,
        header_evidence=f"Header {period}",
        row_index=row,
        column_index=0,
        raw_span=(0, 10),
        normalized_span=(0, 10),
        raw_row_text=f"{label}  {printed}",
    )


def test_operation_registry_includes_fcf_and_cagr() -> None:
    assert "free_cash_flow" in OPERATION_SPECS
    assert "revenue_cagr" in OPERATION_SPECS
    assert OPERATION_SPECS["free_cash_flow"].execution_layer == "financial_operation_engine"
    assert OPERATION_SPECS["revenue_cagr"].execution_layer == "financial_operation_engine"


def test_free_cash_flow_compiles_and_executes_deterministically() -> None:
    q = (
        "According to the information provided in the statement of cash flows, "
        "what is the FY2020 free cash flow (FCF) for Acme Foods? "
        "FCF here is defined as: (cash from operations - capex). Answer in USD millions."
    )
    plan = compile_financial_question_plan(q, issuer_context="Acme Foods")
    assert plan.operation == "free_cash_flow"
    assert plan.periods == ("FY2020",)

    idx = _SyntheticCellIndex([
        _make_cell(
            doc_id="ACME_2020_10K",
            page_1based=52,
            family="cash_flow_statement",
            metric="operating_cash_flow",
            label="Net cash provided by operating activities",
            period="FY2020",
            printed="3,676.2",
            decimal_value="3676.2",
            row=1,
        ),
        _make_cell(
            doc_id="ACME_2020_10K",
            page_1based=52,
            family="cash_flow_statement",
            metric="capital_expenditures",
            label="Land, buildings, and equipment",
            period="FY2020",
            printed="(460.8)",
            decimal_value="-460.8",
            row=2,
        ),
    ])
    res = execute_financial_operation(plan, idx, ("ACME_2020_10K",))
    assert res.succeeded is True
    assert res.terminal_value == Decimal("3215400000")
    assert "$3,215.40 million" in res.rendered_answer
    assert len(res.cells) == 2

    # Missing capex must fail closed
    idx_missing = _SyntheticCellIndex([idx._cells[0]])
    res_missing = execute_financial_operation(plan, idx_missing, ("ACME_2020_10K",))
    assert res_missing.succeeded is False
    assert "missing_capex_FY2020" in res_missing.failure_reasons


def test_revenue_cagr_compiles_and_executes_deterministically() -> None:
    q = (
        "What is Apex Aero's 2 year total revenue CAGR from FY2020 to FY2022 "
        "(in units of percents and round to one decimal place)? "
        "Provide a response to the question by primarily using the statement of income."
    )
    plan = compile_financial_question_plan(q, issuer_context="Apex Aero")
    assert plan.operation == "revenue_cagr"
    assert plan.periods == ("FY2020", "FY2022")

    idx = _SyntheticCellIndex([
        _make_cell(
            doc_id="APEX_2022_10K",
            page_1based=61,
            family="income_statement",
            metric="revenue",
            label="Total net sales",
            period="FY2020",
            printed="65,398",
            decimal_value="65398",
            row=1,
        ),
        _make_cell(
            doc_id="APEX_2022_10K",
            page_1based=61,
            family="income_statement",
            metric="revenue",
            label="Total net sales",
            period="FY2022",
            printed="65,984",
            decimal_value="65984",
            row=2,
        ),
    ])
    res = execute_financial_operation(plan, idx, ("APEX_2022_10K",))
    assert res.succeeded is True
    assert res.terminal_value is not None
    assert abs(res.terminal_value - Decimal("0.44702")) < Decimal("0.001")
    assert "0.4%" in res.formatted_result


def test_locate_number_span_allows_unique_parenthesized_capex_outflow_but_blocks_sign_flip() -> None:
    cf_page = "Cash Flows from Investing Activities\nCapital expenditures    (460.8)\nTotal investing    (512.0)"
    span = _locate_number_span_on_page(cf_page, Decimal("460.8"), (0, len(cf_page)))
    assert span is not None
    assert cf_page[span[0]:span[1]] == "(460.8)"

    # Arbitrary sign flip on an income/net-loss line MUST STILL BE REJECTED
    is_page = "Consolidated Statement of Operations\nNet loss    (123.0)\nOperating loss    (45.0)"
    assert _locate_number_span_on_page(is_page, Decimal("123.0"), (0, len(is_page))) is None
    assert _locate_number_span_on_page(is_page, Decimal("45.0"), (0, len(is_page))) is None


def test_risk_assessor_ignores_conditional_non_applicability_explain_why_boilerplate() -> None:
    q = (
        "Does SynthCorp have positive working capital based on FY2022 data? "
        "If working capital is not a useful or relevant metric for this company, "
        "then please state that and explain why."
    )
    plan = compile_financial_question_plan(q, issuer_context="SynthCorp")
    ver = VerificationResult(
        disposition=ResponseDisposition.VERIFIED,
        claims=(
            ClaimAssessment(
                claim_id="c1",
                statement="Yes. SynthCorp's FY2022 working capital is positive at $1,200.00 million.",
                status=ClaimStatus.SUPPORTED,
                citation_status=CitationStatus.VALID,
            ),
        ),
        supported_claim_count=1,
        valid_citation_count=1,
        invalid_citation_count=0,
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    table_rec = EvidenceRecord.from_source(
        request_id="req1",
        source_type=EvidenceSourceType.TABLE_EVIDENCE,
        document_id="SYNTH_2022_10K",
        page=50,
    )
    assessment = assess_financial_answer_risk(
        question=q,
        plan=plan,
        answer="Yes. SynthCorp's FY2022 working capital is positive at $1,200.00 million.",
        verification=ver,
        evidence_records=(table_rec,),
    )
    assert "missing_management_explanation" not in assessment.risk_signals
    assert assessment.should_refine is False

    # Genuine causal explanation question without narrative text MUST STILL trigger refinement
    q_driver = "What drove SynthCorp's operating margin decline in FY2022 and why?"
    plan_driver = compile_financial_question_plan(q_driver, issuer_context="SynthCorp")
    driver_assessment = assess_financial_answer_risk(
        question=q_driver,
        plan=plan_driver,
        answer="SynthCorp's operating margin declined by -1.5 percentage points in FY2022.",
        verification=ver,
        evidence_records=(table_rec,),
    )
    assert "missing_management_explanation" in driver_assessment.risk_signals
    assert driver_assessment.should_refine is True


def test_filing_worker_reuses_request_scoped_retrieval_cache() -> None:
    class _CountingRetriever:
        supports_document_scope = True

        def __init__(self) -> None:
            self.calls: list[tuple[str, int, tuple[str, ...]]] = []

        def retrieve(self, query: str, top_k: int = 5, **kwargs: Any) -> list[dict[str, Any]]:
            scope = tuple(kwargs.get("document_ids") or ())
            self.calls.append((query, top_k, scope))
            return [
                {
                    "chunk_id": "ch_1",
                    "doc_name": "SYNTH_2022_10K",
                    "company": "SynthCorp",
                    "page_number": 42,
                    "text": "Cash from operations 3676.2",
                    "score": 0.9,
                }
            ]

    retriever = _CountingRetriever()
    task = ResearchTask(
        task_id="t1",
        requirement_ids=("req_1",),
        entity_id="synthcorp",
        company_name="SynthCorp",
        metric_id="operating_cash_flow",
        period="FY2022",
        query="SynthCorp FY2022 cash from operations",
        target_document_ids=("SYNTH_2022_10K",),
        source_availability=SourceAvailability.AVAILABLE,
        availability_reason="local_index",
    )
    reqs = QuestionRequirements(
        question="What was SynthCorp FY2022 cash from operations?",
        evidence=(EvidenceRequirement(requirement_id="req_1", entity_id="synthcorp", metric_id="operating_cash_flow", period="FY2022"),),
    )
    plan = ResearchPlan(question=reqs.question, planning_mode=PlanningMode.CORPUS_AWARE, tasks=(task,))
    runtime = SpecialistRuntime(
        request_id="req_cache_test",
        ledger=EvidenceLedger(request_id="req_cache_test"),
        budget=RouteBudget(
            max_graph_steps=8,
            max_tool_calls=6,
            max_retrieval_calls=6,
            max_llm_calls=0,
            max_candidate_chunks=20,
            max_context_tokens=4000,
            max_concurrency=1,
            max_wall_time_seconds=30.0,
            max_planned_tasks=4,
        ),
        requirements=reqs,
        plan=plan,
        retriever=retriever,
    )
    worker = FilingResearchWorker()
    r1 = worker.run((task,), runtime)
    r2 = worker.run((task,), runtime)
    assert len(retriever.calls) == 1
    assert r1.retrieval_calls == 1
    assert r2.retrieval_calls == 0
    assert runtime.deduplicated_query_count == 1
