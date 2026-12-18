"""Bounded specialist graph over the existing router, ledger, and P2/P4 APIs."""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime
from functools import wraps
from typing import Annotated, Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send
from pydantic import BaseModel, ConfigDict, Field

from src.agent.complexity_router import (
    ComplexityRouter, ExecutionPath, RouteBudget, RouterExecution, SourceCapability, SourceInventory,
)
from src.agent.research_progress import ResearchProgress
from src.agent.stage_trace import (
    ExecutionRouteTrace,
    StageFailure,
    StageRecorder,
    StageStatus,
    StageTrace,
    trace_id,
)
from src.agent.specialists import (
    EvidenceAnalyst,
    FilingResearchWorker,
    FinancialReasoner,
    SpecialistObservation,
    SpecialistRuntime,
    SpecialistStatus,
    SpecialistTaskAssignment,
    SpecialistTaskResult,
    StructuredFinancialDataWorker,
    TableEvidenceWorker,
    _normalize_filing_statements,
    filing_scope,
)
from src.decision.capability_registry import resolve_capability
from src.decision.financial_formulas import COMPOUND_FORMULA_OPERATIONS
from src.decision.financial_question_plan import (
    FinancialQuestionPlan,
    compile_financial_question_plan,
    resolve_issuer_with_context,
)
from src.runtime.financial_operation_engine import execute_financial_operation, record_operation_to_ledger
from src.decision.models import CoverageStatus, DecisionResult, EvidenceCoverage, EvidenceFact
from src.decision.company_catalog import DEFAULT_COMPANY_ALIASES
from src.decision.policy import EvidenceDecisionLayer
from src.generation.answer_generator import (
    AnswerGenerationResult,
    AnswerGenerator,
    is_fallback_answer,
)
from src.generation.grounded_writer import (
    ApprovedSource, DeterministicWriter, GroundedReportInput, OptionalProviderWriter, ProviderLimits,
    calculation_sentence, fact_sentence,
)
from src.ingestion.sec_client import SECEdgarClient
from src.ingestion.company_facts import ResolvedCompanyFact, RevisionPolicy, requested_revision_policies
from src.ingestion.chunker import count_tokens
from src.ledger.evidence_ledger import EvidenceLedger, LedgerConflictError, LedgerReferenceError
from src.ledger.models import (
    CalculationValidationStatus,
    DerivedCalculation,
    EvidenceRecord,
    GeneratedClaim,
    LedgerSnapshot,
)
from src.policy.candidate_gate import CandidateEvidenceGate
from src.policy.evidence_policy import EvidencePolicyDecision
from src.research.planner import ResearchPlan, ResearchTask
from src.research.filing_scope import FilingScope, ScopedFilingRetriever
from src.retrieval.filing_sections import FilingSectionIndex
from src.runtime.evidence_gated_llm_reader import (
    LLMBudgetTracker, _abstain_result, hard_source_policy_reason, run_evidence_gated_llm_reader,
)
from src.runtime.offline_recovery import OfflineRecoveryResult, run_single_pass_offline_recovery
from src.runtime.neuro_symbolic import LLMCompletionFn
from src.runtime.sec_capability_ops import run_capability_operation
from src.decision.capability_registry import FINANCIAL_NOTE_OPERATIONS
from src.runtime.sec_disclosure_reader import DISCLOSURE_OPERATION_IDS, run_disclosure_operation
from src.runtime.sec_frozen_variance import detect_sec_margin_variance_question, try_answer_frozen_sec_margin_variance
from src.verification.frozen_margin import verify_frozen_margin
from src.verification.atomic_claim_verifier import AtomicClaimVerifier
from src.verification.candidate_arbitration import CandidateAssessment, arbitrate_candidates
from src.verification.claim_verifier import ClaimLevelVerifier
from src.verification.models import ClaimAssessment, ClaimStatus, ResponseDisposition, VerificationResult
from src.verification.response_policy import verify_and_release


SpecialistExecutionStatus = Literal[
    "VERIFIED", "PARTIAL", "REJECTED", "ABSTAIN", "UNSUPPORTED"
]
_DIRECT_LOOKUP = frozenset({SourceCapability.DIRECT_XBRL, SourceCapability.DIRECT_TABLE})


class SpecialistUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    graph_steps: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    retrieval_calls: int = Field(ge=0)
    llm_calls: int = Field(ge=0)
    correction_passes: int = Field(default=0, ge=0, le=1)
    candidate_chunks: int = Field(ge=0)
    parallel_task_count: int = Field(default=0, ge=0)
    max_concurrency: int = Field(default=0, ge=0)
    peak_parallel_tasks: int = Field(default=0, ge=0)
    deduplicated_query_tasks: int = Field(default=0, ge=0)
    duplicate_candidate_chunks: int = Field(default=0, ge=0)
    context_tokens: int = Field(ge=0)
    input_tokens: int | None = Field(default=0, ge=0)
    output_tokens: int | None = Field(default=0, ge=0)
    evidence_tokens: int = Field(default=0, ge=0)
    wall_time_ms: float = Field(ge=0, allow_inf_nan=False)


class SpecialistExecution(BaseModel):
    """Inspectable M7 result with source text omitted from the public state."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    request_id: str = Field(min_length=1)
    question: str
    selected_path: ExecutionPath
    status: SpecialistExecutionStatus
    route: RouterExecution
    graph_trace: tuple[str, ...]
    stage_traces: tuple[StageTrace, ...] = ()
    execution_trace: ExecutionRouteTrace | None = None
    specialist_results: tuple[SpecialistTaskResult, ...]
    usage: SpecialistUsage
    evidence_ids: tuple[str, ...]
    citation_evidence_ids: tuple[str, ...] = ()
    candidate_decisions: tuple[EvidencePolicyDecision, ...] = ()
    filing_assignments: tuple[SpecialistTaskAssignment, ...] = ()
    answer: str
    generation: AnswerGenerationResult | None = None
    coverage: EvidenceCoverage | None = None
    decision: DecisionResult | None = None
    verification: VerificationResult | None = None
    calculations: tuple[DerivedCalculation, ...] = ()
    recovery_passes: int = Field(default=0, ge=0, le=1)
    ledger_snapshot: LedgerSnapshot


class ParallelFilingReceipt(BaseModel):
    """Metadata-only result from one isolated retrieval worker."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    assignment_id: str = Field(min_length=1)
    task_result: SpecialistTaskResult
    ledger_snapshot: LedgerSnapshot


def _merge_filing_receipts(
    current: dict[str, ParallelFilingReceipt],
    incoming: dict[str, ParallelFilingReceipt],
) -> dict[str, ParallelFilingReceipt]:
    """Associative, commutative reducer for disjoint or identical task writes."""
    merged = dict(current)
    for assignment_id, receipt in incoming.items():
        existing = merged.get(assignment_id)
        if existing is not None and existing != receipt:
            raise ValueError(f"conflicting parallel filing receipt: {assignment_id}")
        merged[assignment_id] = receipt
    return {key: merged[key] for key in sorted(merged)}


class _SpecialistGraphState(TypedDict, total=False):
    request_id: str
    question: str
    route: RouterExecution
    plan: ResearchPlan | None
    trace: list[str]
    specialist_results: list[SpecialistTaskResult]
    evidence_ids: list[str]
    answer: str
    generation: AnswerGenerationResult | None
    verification: VerificationResult | None
    status: str
    filing_assignments: list[SpecialistTaskAssignment]
    filing_pre_results: list[SpecialistTaskResult]
    filing_assignment: SpecialistTaskAssignment
    filing_receipts: Annotated[dict[str, ParallelFilingReceipt], _merge_filing_receipts]


ENGINE_OPERATIONS = frozenset({
    "operating_cash_flow_ratio",
    "working_capital_ratio",
    "working_capital",
    "operating_working_capital",
    "quick_ratio",
    "da_margin",
    "free_cash_flow",
    "fcf_conversion",
    "inventory_turnover",
    "fixed_asset_turnover",
    "total_asset_turnover",
    "cash_conversion_cycle",
    "dio",
    "dso",
    "roa",
    "dividend_payout_ratio",
    "retention_ratio",
    "dpo",
    "revenue_cagr",
    "revenue_growth",
    "gross_margin_profile",
    "capital_intensity",
    "effective_tax_rate_comparison",
    "unadjusted_ebitda",
    "ebitda_less_capex",
    "ebitda_margin",
    "mean_annual_ebitda_margin",
    "gross_margin_consistency", "operating_margin_driver", "gross_margin_driver",
    "business_line_max_income", "business_line_min_revenue", "domestic_category_revenue",
    "quarterly_earnings_margin_change", "segment_revenue_growth",
    "operating_income_growth", "cogs_margin", "mean_annual_net_margin",
    "inventory_amount", "cash_balance_change", "operating_cash_flow_amount", "common_dividends_paid",
    "mean_annual_operating_margin",
    "mean_annual_gross_margin",
    "operating_margin_change",
    "gross_margin_change",
    "net_margin_change",
})

PASSAGE_OPERATIONS = frozenset({
    "member_retention", "restructuring_purpose", "book_value_scenario",
    "bank_margin_applicability", "material_income_event", "acquisitions_list",
    "guidance_acceleration", "growth_assessment", "product_portfolio",
    "revenue_drivers", "customer_concentration", "geographic_sales_growth", "store_count_change",
    "discontinued_segment", "transaction_status", "separation_gain", "separation_cash", "quarterly_risk",
    "derivative_notional_ranking", "future_benefit_payment", "debt_movement", "revenue_concentration",
    "quarterly_expenditure_share", "expense_driver_explanation", "expense_component_direction",
    "statement_line_absence", "production_guidance", "business_cyclicality",
    "executive_experience_assessment", "voting_results_comparison", "legal_proceedings_disclosure",
})

DISCLOSURE_OPERATIONS = frozenset({
    "registered_debt_securities",
    "explicit_disclosure_or_absence",
})


class SpecialistResearchGraph:
    """Execute a fixed FAST or RESEARCH sequence with route-specific ceilings.

    FAST has four execution stages and RESEARCH has eight. Concurrent-safe
    retrievers can fan out the RESEARCH filing stage. UNSUPPORTED terminates
    without downstream calls.
    """

    def __init__(
        self,
        *,
        router: ComplexityRouter | None = None,
        retriever: Any | None = None,
        sec_client: SECEdgarClient | None = None,
        inline_energy_fact: ResolvedCompanyFact | None = None,
        generator: AnswerGenerator | None = None,
        provider_limits: ProviderLimits | None = None,
        max_correction_passes: Literal[0, 1] = 1,
        verifier: ClaimLevelVerifier | None = None,
        ticker_by_company: dict[str, str] | None = None,
        retriever_concurrency_safe: bool | None = None,
        use_evidence_policy: bool = True,
        enable_margin_variance_reader: bool = True,
        use_filing_sections: bool = False,
        enable_llm_fallback: bool = False,
        enable_financial_refinement: bool = False,
        force_financial_refinement: bool = False,
        llm_proposer: LLMCompletionFn | None = None,
        llm_budget_tracker: LLMBudgetTracker | None = None,
        enable_offline_recovery: bool = False,
    ):
        if max_correction_passes not in (0, 1):
            raise ValueError("The release policy supports zero or one correction pass")
        self.router = router or ComplexityRouter()
        self.enable_margin_variance_reader = enable_margin_variance_reader
        self.enable_llm_fallback = enable_llm_fallback
        self.enable_financial_refinement = enable_financial_refinement
        self.force_financial_refinement = force_financial_refinement
        self.llm_proposer = llm_proposer
        self.llm_budget_tracker = llm_budget_tracker
        self.enable_offline_recovery = enable_offline_recovery
        self.filing_sections = FilingSectionIndex(retriever.chunks) if use_filing_sections and hasattr(retriever, "chunks") else None
        self.retriever = retriever
        self.sec_client = sec_client
        self.inline_energy_fact = inline_energy_fact
        self.generator = generator
        self.provider_writer = OptionalProviderWriter(generator, provider_limits) if generator is not None else None
        self.deterministic_writer = DeterministicWriter()
        self.max_correction_passes = max_correction_passes
        self.verifier = verifier or AtomicClaimVerifier(catalog=self.router.extractor.catalog)
        self.candidate_gate = CandidateEvidenceGate() if use_evidence_policy else None
        self.ticker_by_company = _ticker_lookup(self.router, ticker_by_company or {})
        inventory = getattr(sec_client, "issuers", None)
        catalog = self.router.extractor.catalog
        self.source_inventory = SourceInventory(
            xbrl_entities=frozenset(
                entity for company, ticker in self.ticker_by_company.items()
                if (inventory is None or ticker in inventory)
                and (entity := catalog.metadata_entity_id(ticker, company)) is not None
            ) if sec_client is not None else frozenset(),
            statement_documents=frozenset(getattr(retriever, "statement_document_ids", ())),
            inline_energy_revenue=inline_energy_fact is not None,
        )
        self.retriever_concurrency_safe = (
            retriever is not None
            and (
                getattr(retriever, "supports_concurrent_retrieval", False) is True
                if retriever_concurrency_safe is None
                else retriever_concurrency_safe
            )
        )
        self.graph = self._build_graph()

    def run(
        self,
        question: str,
        *,
        request_id: str | None = None,
        route: RouterExecution | None = None,
        ledger: EvidenceLedger | None = None,
        on_progress: Callable[[ResearchProgress], None] | None = None,
        force_research: bool = False,
        pinned_document: str | None = None,
        published_by: date | None = None,
        filing_scope: FilingScope | None = None,
        issuer_context: str | None = None,
        on_stage_trace: Callable[[StageTrace], None] | None = None,
    ) -> SpecialistExecution:
        request_id = request_id or f"request-{uuid.uuid4().hex}"
        recorder = StageRecorder(request_id)
        if on_progress:
            on_progress(ResearchProgress.UNDERSTANDING_QUESTION)
        _, issuer_source, auth_issuer, _ = resolve_issuer_with_context(
            question, self.router.extractor.catalog, issuer_context
        )
        effective_question = (
            f"{auth_issuer}: {question}"
            if issuer_source == "workspace_context" and auth_issuer
            else question
        )
        routing_started = datetime.now(UTC)
        try:
            if route is None:
                route = self.router.route(
                    effective_question, force_research=force_research, source_inventory=self.source_inventory,
                )
                if effective_question != question:
                    updated_plan = (
                        route.research_plan.model_copy(update={"question": question})
                        if route.research_plan is not None
                        else None
                    )
                    route = route.model_copy(update={"question": question, "research_plan": updated_plan})
        except Exception:
            recorder.add("routing", routing_started, StageStatus.FAILED, failure_reason=StageFailure.STAGE_ERROR)
            if on_stage_trace:
                on_stage_trace(recorder.snapshot()[0])
            raise
        recorder.add("routing", routing_started, StageStatus.COMPLETE)
        if route.question != question:
            raise ValueError("router execution belongs to a different question")
        requirements = self.router.extractor.extract(effective_question)
        if effective_question != question and requirements.question != question:
            requirements = requirements.model_copy(update={"question": question})
        question_plan: FinancialQuestionPlan = compile_financial_question_plan(
            question,
            extractor=self.router.extractor,
            issuer_context=issuer_context,
            precomputed_requirements=None if issuer_context else requirements,
        )
        if route.selected_path == ExecutionPath.UNSUPPORTED:
            allowed_steps = route.budget.max_graph_steps
        else:
            allowed_steps = route.budget.max_graph_steps
            if route.research_plan is None:
                raise ValueError("supported routes must include a bounded research plan")
            if len(route.research_plan.tasks) > route.budget.max_planned_tasks:
                raise ValueError("research plan exceeds the selected planned-task budget")
            if route.research_plan.retrieval_call_count > route.budget.max_retrieval_calls:
                raise ValueError("research plan exceeds the selected retrieval-call budget")
            if route.source_capability in _DIRECT_LOOKUP and (
                route.selected_path != ExecutionPath.FAST
                or len(route.research_plan.tasks) != (len(requirements.evidence) if requirements.statement_date is not None
                                                     else 2 if requirements.requires_period_pair else 1)
            ):
                raise ValueError("a direct source lookup requires the complete FAST task set")
        if ledger is not None and ledger.request_id != request_id:
            raise ValueError("ledger request_id must match the specialist run")
        revisions = requested_revision_policies(question)
        capability = resolve_capability(question, requirements)
        if on_progress:
            on_progress(ResearchProgress.IDENTIFYING_REQUIREMENTS)
        active_retriever = self.retriever
        bounded = pinned_document is not None or published_by is not None or filing_scope is not None
        def request_scope() -> FilingScope | None:
            if self.router.corpus_map is None:
                return None
            authorized_docs = None
            pin, cutoff = pinned_document, published_by
            if filing_scope is not None:
                authorized_docs = frozenset(filing_scope.documents)
                if filing_scope.allowed_documents is not None:
                    authorized_docs &= filing_scope.allowed_documents
                if filing_scope.pinned_document:
                    authorized_docs &= {filing_scope.pinned_document}
                    pin = pin or filing_scope.pinned_document
                dates = [d for d in (published_by, filing_scope.published_by) if d is not None]
                cutoff = min(dates) if dates else None
            return FilingScope.resolve(
                question, self.router.corpus_map, pinned_document=pin, published_by=cutoff,
                allowed_documents=authorized_docs, workspace_id=filing_scope.workspace_id if filing_scope else None,
                corpus_generation=filing_scope.corpus_generation if filing_scope else None,
                explicit_form=filing_scope.explicit_form if filing_scope else None,
                issuer_context=issuer_context,
            )

        resolved_scope = request_scope() if self.enable_offline_recovery or bounded or issuer_context else None
        policy_block = (
            "source_prohibited:issuer_context_conflict"
            if question_plan.issuer_resolution_source == "conflict"
            else (hard_source_policy_reason(question) if self.enable_offline_recovery else None)
        )
        if (filing_scope is not None and resolved_scope is not None and active_retriever is not None
                and resolved_scope.documents):
            guard = ScopedFilingRetriever(active_retriever, resolved_scope)
            if not guard.eligible_documents():
                policy_block = "source_prohibited:missing_scope_metadata"
        capability_scope: FilingScope | None = None
        if (
            (route.selected_path == ExecutionPath.UNSUPPORTED or capability.operation_id in FINANCIAL_NOTE_OPERATIONS)
            and capability.supported
            and capability.match is not None
            and active_retriever is not None
            and self.router.corpus_map is not None
        ):
            capability_scope = resolved_scope or FilingScope.resolve(
                question, self.router.corpus_map, pinned_document=pinned_document, published_by=published_by,
                issuer_context=issuer_context,
            )
            active_retriever = ScopedFilingRetriever(active_retriever, capability_scope)
        elif active_retriever is not None and self.router.corpus_map is not None and (
                bounded or self.enable_margin_variance_reader and detect_sec_margin_variance_question(question)):
            scope = resolved_scope or FilingScope.resolve(
                question, self.router.corpus_map, pinned_document=pinned_document, published_by=published_by,
                issuer_context=issuer_context,
            )
            active_retriever = ScopedFilingRetriever(active_retriever, scope)
        elif bounded:
            active_retriever = None
        runtime = SpecialistRuntime(
            request_id=request_id,
            ledger=ledger or EvidenceLedger(request_id=request_id),
            budget=route.budget,
            requirements=requirements,
            plan=route.research_plan,
            retriever=active_retriever,
            sec_client=None if bounded else self.sec_client,
            inline_energy_fact=None if bounded else self.inline_energy_fact,
            ticker_by_company=self.ticker_by_company,
            generator=self.generator,
            decision_layer=EvidenceDecisionLayer(extractor=self.router.extractor),
            candidate_gate=self.candidate_gate,
            verifier=self.verifier,
            xbrl_revision_policy=next(iter(revisions), RevisionPolicy.AS_REPORTED),
            require_structured_facts=bool(revisions),
            deterministic_lookup=route.source_capability in _DIRECT_LOOKUP,
            on_progress=on_progress,
            stage_recorder=recorder,
        )
        concurrency = 1
        if route.selected_path == ExecutionPath.RESEARCH and self.retriever_concurrency_safe:
            concurrency = max(1, route.budget.max_concurrency)
        initial: _SpecialistGraphState = {
            "request_id": request_id,
            "question": question,
            "route": route,
            "plan": route.research_plan,
            "trace": [],
            "specialist_results": [],
            "evidence_ids": [],
            "answer": "",
            "generation": None,
            "verification": None,
            "status": "ABSTAIN",
            "filing_assignments": [],
            "filing_pre_results": [],
            "filing_receipts": {},
        }
        if capability_scope is not None and capability.match is not None and capability_scope.entity:
            allowed_steps = max(allowed_steps, 3)
        executed_reader = "specialist_research_graph"
        fallback_reason: str | None = None
        recovery_passes = 0
        _ENGINE_OPERATIONS = ENGINE_OPERATIONS
        _PASSAGE_OPERATIONS = PASSAGE_OPERATIONS
        try:
            op_handled = False
            if policy_block or bounded and (resolved_scope is None or not resolved_scope.documents):
                executed_reader = "source_policy"
                fallback_reason = policy_block or "eligible_filing_missing:no_in_scope_documents"
                answer, runtime.verification = _abstain_result(context=runtime, reason=fallback_reason)
                state = {**initial, "answer": answer, "verification": runtime.verification}
                op_handled = True
            elif (question_plan.operation in _PASSAGE_OPERATIONS
                  and resolved_scope is not None and resolved_scope.documents
                  and getattr(self.retriever, "cell_index", None) is not None):
                from src.runtime.filing_passages import propose_passages, record_passages
                index = self.retriever.cell_index
                docs = index.inventory.rank_documents(question_plan, resolved_scope.documents)
                passages = propose_passages(question_plan, index, docs)
                if passages:
                    answer, verification, evidence = record_passages(question_plan, passages, runtime.ledger, request_id)
                    runtime.verification = verification
                    runtime.margin_citations = evidence
                    executed_reader = "sec_disclosure_reader"
                    state = {**initial, "answer": answer, "verification": verification,
                             "status": verification.disposition.value, "evidence_ids": list(evidence),
                             "trace": ["question_plan", "sec_disclosure_reader", "claim_verifier"]}
                    allowed_steps = max(allowed_steps, 3)
                    op_handled = True
            elif (
                resolved_scope is not None
                and resolved_scope.documents
                and self.retriever is not None
                and getattr(self.retriever, "cell_index", None) is not None
                and (not question_plan.exclusions or question_plan.operation == "segment_revenue_growth")
                and (
                    question_plan.operation in _ENGINE_OPERATIONS
                    or (
                        question_plan.operation in {"ranking", "cash_flow_category_ranking"}
                        and "cash_flow_category" in question_plan.dimensions
                    )
                )
            ):
                op_started = datetime.now(UTC)
                inventory = getattr(self.retriever, "filing_inventory", None)
                ranked_docs = (
                    inventory.rank_documents(question_plan, resolved_scope.documents)
                    if inventory is not None and hasattr(inventory, "rank_documents")
                    else resolved_scope.documents
                )
                from src.runtime.financial_analysis import analyze
                from src.runtime.filing_passages import record_passages
                op_res, explanations = analyze(question_plan, self.retriever.cell_index, ranked_docs)
                if op_res is None and explanations:
                    answer, verification, evidence = record_passages(question_plan, explanations, runtime.ledger, request_id)
                    runtime.verification = verification
                    runtime.margin_citations = evidence
                    executed_reader = "sec_disclosure_reader"
                    state = {**initial, "answer": answer, "verification": verification,
                             "status": verification.disposition.value, "evidence_ids": list(evidence),
                             "trace": ["question_plan", "sec_disclosure_reader", "claim_verifier"]}
                    allowed_steps = max(allowed_steps, 3)
                    op_handled = True
                if op_res is not None and op_res.succeeded:
                    op_answer, op_ver, op_cits = record_operation_to_ledger(
                        op_res, plan=question_plan, ledger=runtime.ledger, request_id=request_id
                    )
                    if explanations:
                        extra, proof, refs = record_passages(question_plan, explanations, runtime.ledger, request_id,
                                                              citation_offset=len(op_cits))
                        op_answer += "\n" + extra
                        op_cits += refs
                        op_ver = op_ver.model_copy(update={"claims": op_ver.claims + proof.claims,
                            "valid_citation_count":len(op_cits),
                            "supported_claim_count":len(op_ver.claims)+len(proof.claims)})
                        runtime.ledger.add_verification(op_ver,verifier_id="combined_margin",verifier_version="1")
                    executed_reader = "financial_operation_engine"
                    runtime.verification = op_ver
                    runtime.margin_citations = op_cits
                    recorder.add("financial_operation_engine", op_started, StageStatus.COMPLETE)
                    op_task = SpecialistTaskResult(
                        worker_id="financial_operation_engine",
                        status=SpecialistStatus.COMPLETE,
                        evidence_ids=op_cits,
                        observations=(
                            SpecialistObservation(key="operation", value=op_res.operation),
                            SpecialistObservation(key="formatted_result", value=op_res.formatted_result or ""),
                        ),
                    )
                    runtime.save_result(op_task)
                    state = {
                        **initial,
                        "trace": ["question_plan", "financial_operation_engine", "claim_verifier"],
                        "specialist_results": [op_task],
                        "evidence_ids": list(op_cits),
                        "answer": op_answer,
                        "generation": None,
                        "verification": op_ver,
                        "status": op_ver.disposition.value,
                    }
                    allowed_steps = max(allowed_steps, 3)
                    op_handled = True
            if op_handled:
                pass
            elif capability_scope is not None and capability.match is not None and capability_scope.entity:
                catalog = self.router.extractor.catalog
                aliases = catalog.aliases_for(capability_scope.entity)
                company_name = aliases[0] if aliases else capability_scope.entity
                cap_started = datetime.now(UTC)
                if capability.match.operation_id in DISCLOSURE_OPERATION_IDS:
                    executed_reader = "sec_disclosure_reader"
                    cap_answer, cap_verification = run_disclosure_operation(
                        capability.match,
                        question=question,
                        context=runtime,
                        scope=capability_scope,
                        aliases=aliases,
                        company_name=company_name,
                    )
                else:
                    executed_reader = "sec_capability_ops"
                    cap_answer, cap_verification = run_capability_operation(
                        capability.match,
                        question=question,
                        context=runtime,
                        scope=capability_scope,
                        aliases=aliases,
                        company_name=company_name,
                    )
                if route.selected_path == ExecutionPath.UNSUPPORTED:
                    fallback_reason = "initial_route_unsupported_dispatched_to_capability"
                elif capability.match.operation_id in FINANCIAL_NOTE_OPERATIONS:
                    fallback_reason = "financial_note_capability_priority"
                runtime.verification = cap_verification
                recorder.add("capability_executor", cap_started, StageStatus.COMPLETE)
                cap_task = SpecialistTaskResult(
                    worker_id="capability_executor",
                    status=(
                        SpecialistStatus.COMPLETE
                        if cap_verification.disposition == ResponseDisposition.VERIFIED
                        else SpecialistStatus.PARTIAL
                    ),
                    evidence_ids=tuple(runtime.margin_citations or ()),
                    observations=(
                        SpecialistObservation(key="operation_id", value=capability.match.operation_id),
                        SpecialistObservation(key="formula_variant", value=capability.match.formula_variant),
                        SpecialistObservation(key="reason", value=",".join(cap_verification.reason_codes)),
                    ),
                )
                runtime.save_result(cap_task)
                state = {
                    **initial,
                    "trace": ["capability_router", "capability_executor", "claim_verifier"],
                    "specialist_results": [cap_task],
                    "evidence_ids": list(runtime.margin_citations or ()),
                    "answer": cap_answer,
                    "generation": runtime.generation,
                    "verification": cap_verification,
                    "status": cap_verification.disposition.value,
                }
            else:
                state = self.graph.invoke(
                    initial,
                    context=runtime,
                    config={"recursion_limit": max(2, allowed_steps + 3), "max_concurrency": concurrency},
                )
                if route.selected_path == ExecutionPath.UNSUPPORTED:
                    executed_reader = "unsupported_route"
                elif runtime.margin_citations is not None:
                    executed_reader = "sec_margin_variance_reader"
                if (
                    _execution_status(state.get("status", "ABSTAIN"), runtime.verification) == "ABSTAIN"
                    and capability.supported
                    and capability.match is not None
                    and capability.match.operation_id in DISCLOSURE_OPERATION_IDS
                    and self.retriever is not None
                    and self.router.corpus_map is not None
                ):
                    disc_scope = resolved_scope or FilingScope.resolve(
                        question, self.router.corpus_map, pinned_document=pinned_document, published_by=published_by,
                        issuer_context=issuer_context,
                    )
                    if disc_scope.entity:
                        executed_reader = "sec_disclosure_fallback_reader"
                        fallback_reason = "graph_abstain_disclosure_fallback"
                        runtime.retriever = ScopedFilingRetriever(self.retriever, disc_scope)
                        catalog = self.router.extractor.catalog
                        aliases = catalog.aliases_for(disc_scope.entity)
                        company_name = aliases[0] if aliases else disc_scope.entity
                        disc_answer, disc_verification = run_disclosure_operation(
                            capability.match,
                            question=question,
                            context=runtime,
                            scope=disc_scope,
                            aliases=aliases,
                            company_name=company_name,
                        )
                        if disc_verification.disposition == ResponseDisposition.VERIFIED:
                            runtime.verification = disc_verification
                            state = {
                                **state,
                                "answer": disc_answer,
                                "generation": runtime.generation,
                                "verification": disc_verification,
                                "status": disc_verification.disposition.value,
                            }
            cur_status = _execution_status(state.get("status", "ABSTAIN"), runtime.verification)
            multipart_gap = (
                cur_status == "VERIFIED"
                and _has_uncovered_multipart_clause(question, str(state.get("answer") or ""))
            )
            from src.verification.financial_risk_assessor import assess_financial_answer_risk

            det_snap_for_risk = runtime.ledger.snapshot()
            risk_assessment = assess_financial_answer_risk(
                question=question,
                plan=question_plan,
                answer=str(state.get("answer") or ""),
                verification=runtime.verification,
                evidence_records=det_snap_for_risk.evidence_records,
                multipart_gap=multipart_gap,
            )
            should_run_fallback = (
                self.enable_llm_fallback
                and executed_reader != "source_policy"
                and (cur_status in {"UNSUPPORTED", "ABSTAIN", "PARTIAL"} or multipart_gap)
                and self.retriever is not None
                and self.router.corpus_map is not None
            )
            should_run_refinement = (
                (self.enable_financial_refinement or self.force_financial_refinement)
                and not should_run_fallback
                and executed_reader != "source_policy"
                and cur_status == "VERIFIED"
                and (self.force_financial_refinement or risk_assessment.should_refine)
                and self.llm_proposer is not None
                and self.retriever is not None
                and self.router.corpus_map is not None
            )
            if should_run_fallback or should_run_refinement:
                llm_scope = resolved_scope or FilingScope.resolve(
                    question, self.router.corpus_map, pinned_document=pinned_document, published_by=published_by,
                    issuer_context=issuer_context,
                )
                # WP6 F.7 / WP8 Section 12.2: Strict Atomic Candidate Isolation.
                # Snapshot ALL mutable deterministic runtime state and run the LLM branch on a
                # brand-new isolated EvidenceLedger so neither candidate can contaminate the other!
                prev_ledger_snapshot = runtime.ledger.snapshot()
                prev_retriever = runtime.retriever
                prev_verification = runtime.verification
                prev_decision = runtime.decision
                prev_generation = runtime.generation
                prev_coverage = runtime.coverage
                prev_margin_citations = runtime.margin_citations
                prev_calculations = list(runtime.calculations)
                llm_started = datetime.now(UTC)
                runtime.ledger = EvidenceLedger(request_id=request_id)
                runtime.calculations = []
                runtime.margin_citations = None
                if llm_scope.entity and llm_scope.documents:
                    runtime.retriever = ScopedFilingRetriever(self.retriever, llm_scope)
                catalog = self.router.extractor.catalog
                aliases = catalog.aliases_for(llm_scope.entity) if llm_scope.entity else ()
                company_name = aliases[0] if aliases else (llm_scope.entity or "")
                refinement_diag: dict[str, Any] | None = None
                if should_run_refinement:
                    from src.runtime.evidence_gated_llm_reader import run_evidence_grounded_refinement

                    llm_answer, llm_verification, refinement_diag = run_evidence_grounded_refinement(
                        question=question,
                        context=runtime,
                        scope=llm_scope,
                        plan=question_plan,
                        candidate_answer=str(state.get("answer") or ""),
                        candidate_verification=prev_verification,
                        risk_signals=risk_assessment.risk_signals,
                        llm_proposer=self.llm_proposer,
                        company_name=company_name,
                        budget_tracker=self.llm_budget_tracker,
                        prior_ledger_snapshot=prev_ledger_snapshot,
                    )
                    recorder.add("evidence_grounded_refinement", llm_started, StageStatus.COMPLETE)
                else:
                    llm_answer, llm_verification = run_evidence_gated_llm_reader(
                        question=question,
                        context=runtime,
                        scope=llm_scope,
                        llm_proposer=self.llm_proposer,
                        company_name=company_name,
                        budget_tracker=self.llm_budget_tracker,
                    )
                    recorder.add("evidence_gated_llm_reader", llm_started, StageStatus.COMPLETE)
                new_status = llm_verification.disposition.value
                requires_calc = question_plan.operation_category == "calculation"
                cur_ans_str = str(state.get("answer") or "")
                cur_supported = prev_verification.supported_claim_count if prev_verification is not None else 0
                cur_unsupported = prev_verification.unsupported_claim_count if prev_verification is not None else 0
                cur_contra = prev_verification.contradicted_claim_count if prev_verification is not None else 0
                cur_has_calc = bool(
                    prev_verification is not None
                    and any(
                        (c.claim_type == "calculation" or c.calculation is not None) and c.status == ClaimStatus.SUPPORTED
                        for c in prev_verification.claims
                    )
                ) and not _missing_percentage_margin(question, cur_ans_str)
                llm_has_calc = any(
                    (c.claim_type == "calculation" or c.calculation is not None) and c.status == ClaimStatus.SUPPORTED
                    for c in llm_verification.claims
                ) and not _missing_percentage_margin(question, llm_answer)
                req_out_total = max(1, sum(1 for o in question_plan.required_outputs if o.required))
                cur_covered = 0 if cur_status not in {"VERIFIED", "PARTIAL"} else (
                    max(0, req_out_total - (1 if multipart_gap else 0))
                )
                llm_gap = _has_uncovered_multipart_clause(question, llm_answer)
                llm_covered = 0 if new_status not in {"VERIFIED", "PARTIAL"} else (
                    max(0, req_out_total - (1 if llm_gap else 0))
                )
                cur_direct = "potential_primary_conclusion_mismatch" not in risk_assessment.risk_signals
                llm_risk = assess_financial_answer_risk(
                    question=question,
                    plan=question_plan,
                    answer=llm_answer,
                    verification=llm_verification,
                    evidence_records=runtime.ledger.snapshot().evidence_records,
                    multipart_gap=llm_gap,
                )
                llm_direct = "potential_primary_conclusion_mismatch" not in llm_risk.risk_signals
                det_assessment = CandidateAssessment(
                    candidate_id="deterministic",
                    reader_name=executed_reader,
                    disposition=cur_status,
                    source_policy_compliant=True,
                    unresolved_contradictions=cur_contra,
                    required_outputs_total=req_out_total,
                    required_outputs_covered=cur_covered,
                    supported_fact_count=cur_supported,
                    verified_calculation_count=1 if cur_has_calc else 0,
                    requires_calculation=requires_calc,
                    has_terminal_calculation=cur_has_calc,
                    unsupported_claim_count=cur_unsupported,
                    direct_primary_conclusion=cur_direct,
                    is_deterministic=True,
                )
                llm_assessment = CandidateAssessment(
                    candidate_id="evidence_gated_llm",
                    reader_name="evidence_grounded_refinement" if should_run_refinement else "evidence_gated_llm_reader",
                    disposition=new_status,
                    source_policy_compliant=True,
                    unresolved_contradictions=llm_verification.contradicted_claim_count,
                    required_outputs_total=req_out_total,
                    required_outputs_covered=llm_covered,
                    supported_fact_count=llm_verification.supported_claim_count,
                    verified_calculation_count=1 if llm_has_calc else 0,
                    requires_calculation=requires_calc,
                    has_terminal_calculation=llm_has_calc,
                    unsupported_claim_count=llm_verification.unsupported_claim_count,
                    direct_primary_conclusion=llm_direct,
                    is_deterministic=False,
                )
                kept_by_model = bool(refinement_diag and refinement_diag.get("decision") == "KEEP")
                winner = None if kept_by_model else arbitrate_candidates((det_assessment, llm_assessment))
                if winner is not None and winner.candidate_id == "evidence_gated_llm" and new_status in {"VERIFIED", "PARTIAL"}:
                    if refinement_diag is not None:
                        refinement_diag["adopted"] = True
                    executed_reader = "evidence_grounded_refinement" if should_run_refinement else "evidence_gated_llm_reader"
                    fallback_reason = (
                        "financial_risk_refinement_adopted"
                        if should_run_refinement
                        else (
                            "deterministic_multipart_gap_escalated_to_evidence_gated_llm"
                            if multipart_gap
                            else f"deterministic_{cur_status.lower()}_escalated_to_evidence_gated_llm"
                        )
                    )
                    runtime.verification = llm_verification
                    state = {
                        **state,
                        "answer": llm_answer,
                        "generation": runtime.generation,
                        "verification": llm_verification,
                        "status": new_status,
                        "evidence_ids": sorted(
                            rec.evidence_id for rec in runtime.ledger.snapshot().evidence_records
                        ),
                    }
                else:
                    # WP6 F.7 / WP8 Section 12.2: Atomically restore deterministic EvidenceLedger & ALL mutable runtime state!
                    runtime.ledger = EvidenceLedger.from_snapshot(prev_ledger_snapshot)
                    runtime.retriever = prev_retriever
                    runtime.verification = prev_verification
                    runtime.decision = prev_decision
                    runtime.generation = prev_generation
                    runtime.coverage = prev_coverage
                    runtime.margin_citations = prev_margin_citations
                    runtime.calculations = prev_calculations
                    if cur_status not in {"VERIFIED", "PARTIAL"} and llm_verification is not None:
                        runtime.ledger.add_verification(
                            llm_verification,
                            verifier_id="evidence_gated_llm_rejection",
                            verifier_version="1",
                        )
                if refinement_diag is not None:
                    self._last_refinement_diag = {
                        **refinement_diag,
                        "winner": winner.candidate_id if winner else ("deterministic" if kept_by_model else "none"),
                        "det_assessment": det_assessment.model_dump(),
                        "llm_assessment": llm_assessment.model_dump(),
                    }

            cur_status_after_llm = _execution_status(state.get("status", "ABSTAIN"), runtime.verification)
            if (
                self.enable_offline_recovery
                and self.retriever is not None
                and resolved_scope is not None and resolved_scope.documents
                and executed_reader != "source_policy"
                and _may_recover(route, requirements.unsupported_reasons, runtime.verification)
                and (cur_status_after_llm != "VERIFIED"
                     or _has_uncovered_multipart_clause(question, str(state.get("answer") or "")))
            ):
                rec_started = datetime.now(UTC)
                rec_res = run_single_pass_offline_recovery(
                    question=question, scope=resolved_scope, retriever=self.retriever,
                    issuer=resolved_scope.entity, request_id=request_id,
                )
                recovery_passes = rec_res.recovery_passes_used
                recorder.add("offline_single_pass_recovery", rec_started, StageStatus.COMPLETE)
                merged = _accept_recovery(question, runtime, str(state.get("answer") or ""), rec_res)
                if merged is not None:
                    answer, rec_ver, citations = merged
                    executed_reader = "offline_single_pass_recovery"
                    fallback_reason = f"single_pass_offline_recovery:{rec_res.family}"
                    runtime.verification = rec_ver
                    runtime.margin_citations = citations
                    runtime.generation = None
                    state = {**state, "answer": answer, "verification": rec_ver, "status": rec_ver.disposition.value}
                elif rec_res.reason_codes and cur_status_after_llm in {"UNSUPPORTED", "ABSTAIN", "REJECTED"}:
                    fallback_reason = rec_res.reason_codes[0]
            if (
                runtime.verification is not None
                and runtime.verification.disposition == ResponseDisposition.VERIFIED
                and (self.enable_offline_recovery or _missing_percentage_margin(question, str(state.get("answer") or "")))
                and _has_uncovered_multipart_clause(question, str(state.get("answer") or ""))
            ):
                runtime.verification = runtime.verification.model_copy(update={
                    "disposition": ResponseDisposition.PARTIAL,
                    "reason_codes": (*runtime.verification.reason_codes, "missing_multipart_requirements"),
                })
                runtime.ledger.add_verification(
                    runtime.verification, verifier_id="whole-question-release", verifier_version="1",
                )
                state = {**state, "verification": runtime.verification, "status": "PARTIAL"}
        finally:
            stage_traces = recorder.snapshot()
            if on_stage_trace:
                for trace in stage_traces:
                    on_stage_trace(trace)
        runtime.emit_progress(ResearchProgress.FINALIZING_ANSWER)
        steps = len(state.get("trace", ()))
        if steps > allowed_steps:
            raise RuntimeError("specialist graph exceeded its route step budget")
        snapshot = runtime.ledger.snapshot()
        report_chunks = _ordered_report_chunks(runtime)
        usage = SpecialistUsage(
            graph_steps=steps,
            tool_calls=runtime.budget_tracker.tool_calls,
            retrieval_calls=runtime.budget_tracker.retrieval_calls,
            llm_calls=runtime.budget_tracker.llm_calls,
            correction_passes=runtime.correction_passes,
            candidate_chunks=runtime.budget_tracker.candidate_chunks,
            parallel_task_count=runtime.parallel_task_count,
            max_concurrency=runtime.effective_max_concurrency,
            peak_parallel_tasks=runtime.parallel_task_tracker.peak,
            deduplicated_query_tasks=runtime.deduplicated_query_count,
            duplicate_candidate_chunks=runtime.duplicate_candidate_chunks,
            context_tokens=runtime.budget_tracker.context_tokens,
            input_tokens=runtime.budget_tracker.input_tokens,
            output_tokens=runtime.budget_tracker.output_tokens,
            evidence_tokens=sum(chunk.get("token_count") or count_tokens(chunk.get("text", "")) for chunk in report_chunks),
            wall_time_ms=max(0.0, (time.perf_counter() - runtime.budget_tracker.started) * 1000),
        )
        evidence_ids = set(state.get("evidence_ids", ()))
        evidence_ids.update(record.evidence_id for record in snapshot.evidence_records)
        status = _execution_status(state.get("status", "ABSTAIN"), runtime.verification)
        final_answer = state.get("answer", "")
        citation_eids = tuple(
            runtime.preferred_evidence_by_chunk_id[chunk["chunk_id"]]
            for chunk in report_chunks
        )

        if runtime.margin_citations is not None:
            citation_eids = runtime.margin_citations

        execution_trace = _build_execution_trace(
            route=route,
            requirements=requirements,
            capability=capability,
            executed_reader=executed_reader,
            fallback_reason=fallback_reason,
            coverage=runtime.coverage,
            verification=runtime.verification,
            final_status=status,
        )

        return SpecialistExecution(
            request_id=request_id,
            question=question,
            selected_path=(
                ExecutionPath.RESEARCH
                if capability_scope is not None and capability.match is not None and capability_scope.entity
                else route.selected_path
            ),
            status=status,
            route=route,
            graph_trace=tuple(state.get("trace", ())),
            stage_traces=stage_traces,
            execution_trace=execution_trace,
            specialist_results=tuple(state.get("specialist_results", ())),
            usage=usage,
            evidence_ids=tuple(sorted(evidence_ids)),
            citation_evidence_ids=citation_eids,
            candidate_decisions=runtime.candidate_decisions,
            filing_assignments=tuple(state.get("filing_assignments", ())),
            answer=final_answer,
            generation=runtime.generation,
            coverage=runtime.coverage,
            decision=runtime.decision,
            verification=runtime.verification,
            calculations=(
                snapshot.calculations
                if executed_reader in {"financial_operation_engine", "sec_disclosure_reader"}
                else tuple(runtime.calculations)
            ),
            recovery_passes=recovery_passes,
            ledger_snapshot=snapshot,
        )

    def _build_graph(self):
        graph = StateGraph(_SpecialistGraphState, context_schema=SpecialistRuntime)
        for stage, node in (
            ("supervisor", self._supervisor_node), ("filing_worker", self._filing_node),
            ("direct_sources", self._direct_sources_node), ("parallel_filing_worker", self._parallel_filing_node),
            ("structured_data_worker", self._structured_node), ("table_worker", self._table_node),
            ("evidence_analyst", self._analyst_node), ("financial_reasoner", self._reasoner_node),
            ("report_writer", self._writer_node), ("claim_verifier", self._verifier_node),
            ("unsupported_path", self._unsupported_node),
        ):
            graph.add_node(stage, _trace_node(stage, node))
        graph.add_conditional_edges(
            START,
            self._entry,
            {
                ExecutionPath.FAST.value: "filing_worker",
                "direct_sources": "direct_sources",
                ExecutionPath.RESEARCH.value: "supervisor",
                ExecutionPath.UNSUPPORTED.value: "unsupported_path",
            },
        )
        graph.add_conditional_edges("supervisor", self._fan_out_filing_tasks)
        graph.add_edge("parallel_filing_worker", "structured_data_worker")
        graph.add_edge("direct_sources", "evidence_analyst")
        graph.add_conditional_edges(
            "filing_worker",
            lambda state: state["route"].selected_path.value,
            {"FAST": "evidence_analyst", "RESEARCH": "structured_data_worker"},
        )
        graph.add_edge("structured_data_worker", "table_worker")
        graph.add_edge("table_worker", "evidence_analyst")
        graph.add_edge("financial_reasoner", "report_writer")
        graph.add_edge("report_writer", "claim_verifier")
        graph.add_edge("claim_verifier", END)
        graph.add_conditional_edges(
            "evidence_analyst",
            self._after_analyst,
            {
                "fast": "report_writer",
                "research": "financial_reasoner",
            },
        )
        graph.add_edge("unsupported_path", END)
        return graph.compile()

    @staticmethod
    def _entry(state: _SpecialistGraphState) -> str:
        route = state["route"]
        if route.selected_path == ExecutionPath.FAST and route.source_capability in _DIRECT_LOOKUP:
            return "direct_sources"
        return route.selected_path.value

    def _direct_sources_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime],
    ) -> dict[str, Any]:
        context = runtime.context
        context.register_plan()
        tasks = tuple(state["plan"].tasks)
        receipts = []
        sufficient = False
        issuer_specific_pair = len(tasks) > 1 and context.requirements.has_filing_instants
        if state["route"].source_capability == SourceCapability.DIRECT_XBRL:
            context.emit_progress(ResearchProgress.SEARCHING_STRUCTURED_FACTS)
            receipt = StructuredFinancialDataWorker(context.sec_client).run(
                tasks, context, reserve_tools=int(context.retriever is not None and not issuer_specific_pair),
            )
            receipts.append(receipt)
            sufficient = bool(receipt.evidence_ids and not receipt.missing_requirement_ids)
            if sufficient and (context.requirements.requires_period_pair or context.requirements.has_filing_instants):
                sufficient = context.decision_layer.analyzer.analyze(
                    context.requirements, context.source_chunks.values(),
                ).sufficient
            if sufficient and not issuer_specific_pair:
                # Retain an exact PDF statement locator alongside the SEC fact
                # when the same reported cell can be found in the frozen filing.
                context.emit_progress(ResearchProgress.INSPECTING_TABLES)
                table_worker = TableEvidenceWorker()
                table_receipts = [
                    receipt for task in tasks
                    if (receipt := table_worker.run_direct(task, context)) is not None
                ]
                if table_receipts:
                    receipts.extend(table_receipts)
                    _normalize_filing_statements(context)
        if not sufficient and (not issuer_specific_pair or state["route"].source_capability == SourceCapability.DIRECT_TABLE):
            context.emit_progress(ResearchProgress.INSPECTING_TABLES)
            table_worker = TableEvidenceWorker()
            table_receipts = [
                receipt for task in (tasks if issuer_specific_pair else tasks[:1])
                if (receipt := table_worker.run_direct(task, context)) is not None
            ]
            if table_receipts:
                receipts.extend(table_receipts)
                _normalize_filing_statements(context)
                candidates = [chunk for chunk in context.source_chunks.values() if chunk.get("normalized_facts")]
                sufficient = context.decision_layer.analyzer.analyze(context.requirements, candidates).sufficient
        if not sufficient:
            context.emit_progress(ResearchProgress.SEARCHING_FILINGS)
            receipts.append(FilingResearchWorker().run(tasks, context))
        return {
            "trace": [*state.get("trace", ()), "direct_sources"],
            "specialist_results": [*state.get("specialist_results", ()), *receipts],
            "evidence_ids": sorted({evidence_id for receipt in receipts for evidence_id in receipt.evidence_ids}),
        }

    @staticmethod
    def _after_analyst(state: _SpecialistGraphState) -> str:
        return "fast" if state["route"].selected_path == ExecutionPath.FAST else "research"

    def _supervisor_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        context.register_plan()
        assignments: list[SpecialistTaskAssignment] = []
        pre_results: list[SpecialistTaskResult] = []
        if self.retriever_concurrency_safe:
            groups = _filing_query_groups(state.get("plan"), context.retriever)
            context.deduplicated_query_count = sum(len(group) - 1 for group in groups.values())
            assignments, pre_results = _build_filing_assignments(
                plan=state.get("plan"),
                groups=groups,
                budget=state["route"].budget,
                wall_time_remaining=self._remaining_wall_time(context),
            )
        context.parallel_task_count = len(assignments)
        context.effective_max_concurrency = min(context.budget.max_concurrency, len(assignments))
        if assignments:
            context.emit_progress(ResearchProgress.SEARCHING_FILINGS)
        result = SpecialistTaskResult(
            worker_id="research_supervisor",
            status=SpecialistStatus.COMPLETE,
            task_ids=tuple(task.task_id for task in (state.get("plan").tasks if state.get("plan") else ())),
            observations=(SpecialistObservation(
                key="planned_tasks",
                value=str(len(state.get("plan").tasks if state.get("plan") else ())),
            ), *(
                (SpecialistObservation(
                    key="planning_warnings",
                    value=",".join(state["plan"].warnings),
                ),) if state.get("plan") and state["plan"].warnings else ()
            ), SpecialistObservation(
                key="retrieval_assignments",
                value=str(len(assignments)),
            ), SpecialistObservation(
                key="deduplicated_query_tasks",
                value=str(context.deduplicated_query_count),
            ), SpecialistObservation(
                key="max_concurrency",
                value=str(context.effective_max_concurrency),
            )),
        )
        context.save_result(result)
        return {
            "trace": [*state.get("trace", ()), "supervisor"],
            "specialist_results": [*state.get("specialist_results", ()), result],
            "filing_assignments": assignments,
            "filing_pre_results": pre_results,
        }

    def _fan_out_filing_tasks(
        self,
        state: _SpecialistGraphState,
    ) -> list[Send] | str:
        if not self.retriever_concurrency_safe:
            return "filing_worker"
        assignments = state.get("filing_assignments", ())
        if not assignments:
            return "structured_data_worker"
        return [
            Send(
                "parallel_filing_worker",
                {"filing_assignment": assignment},
            )
            for assignment in assignments
        ]

    def _filing_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        context.emit_progress(ResearchProgress.SEARCHING_FILINGS)
        task_result = FilingResearchWorker().run(
            tuple(state.get("plan").tasks if state.get("plan") else ()),
            context,
        )
        return {
            "trace": [*state.get("trace", ()), "filing_worker"],
            "specialist_results": [*state.get("specialist_results", ()), task_result],
            "evidence_ids": sorted(set(state.get("evidence_ids", ())) | set(task_result.evidence_ids)),
        }

    def _parallel_filing_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        assignment = state["filing_assignment"]
        budget = assignment.budget.model_copy(update={
            "max_wall_time_seconds": min(
                assignment.budget.max_wall_time_seconds, self._remaining_wall_time(context)
            ),
        })
        worker_runtime = SpecialistRuntime(
            request_id=context.request_id,
            ledger=EvidenceLedger(request_id=context.request_id),
            budget=budget,
            requirements=context.requirements,
            plan=context.plan,
            retriever=context.retriever,
            ticker_by_company=context.ticker_by_company,
        )
        started = time.perf_counter()
        snapshot = LedgerSnapshot(request_id=context.request_id)
        context.parallel_task_tracker.enter()
        try:
            task_result = FilingResearchWorker().run(assignment.tasks, worker_runtime).model_copy(
                update={"task_ids": assignment.task_ids},
            )
            snapshot = worker_runtime.ledger.snapshot()
            context.stage_retrieval_artifacts(assignment.task_id, worker_runtime)
        except Exception as error:
            task_result = SpecialistTaskResult(
                worker_id="filing_research_worker",
                status=SpecialistStatus.FAILED,
                task_ids=assignment.task_ids,
                missing_requirement_ids=assignment.evidence_requirement_ids,
                observations=(SpecialistObservation(
                    key="isolated_worker_failure",
                    value=type(error).__name__,
                ),),
                tool_calls=worker_runtime.budget_tracker.tool_calls,
                retrieval_calls=worker_runtime.budget_tracker.retrieval_calls,
                candidate_chunks=worker_runtime.budget_tracker.candidate_chunks,
                elapsed_ms=max(0.0, (time.perf_counter() - started) * 1000),
                error_code=type(error).__name__,
            )
        finally:
            context.parallel_task_tracker.exit()
        receipt = ParallelFilingReceipt(
            assignment_id=assignment.task_id,
            task_result=task_result,
            ledger_snapshot=snapshot,
        )
        return {"filing_receipts": {assignment.task_id: receipt}}

    @staticmethod
    def _remaining_wall_time(context: SpecialistRuntime) -> float:
        return max(0.0, context.budget.max_wall_time_seconds - context.budget_tracker.elapsed_seconds)

    def _structured_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        filing_results, filing_evidence = self._merge_parallel_filing_results(state, context)
        if context.sec_client is not None:
            context.emit_progress(ResearchProgress.SEARCHING_STRUCTURED_FACTS)
        task_result = StructuredFinancialDataWorker(context.sec_client).run(
            tuple(state.get("plan").tasks if state.get("plan") else ()),
            context,
        )
        trace = list(state.get("trace", ()))
        if self.retriever_concurrency_safe:
            trace.append("filing_worker")
        return {
            "trace": [*trace, "structured_data_worker"],
            "specialist_results": [
                *state.get("specialist_results", ()),
                *filing_results,
                task_result,
            ],
            "evidence_ids": sorted(
                set(state.get("evidence_ids", ()))
                | filing_evidence
                | set(task_result.evidence_ids)
            ),
        }

    @staticmethod
    def _merge_parallel_filing_results(
        state: _SpecialistGraphState,
        context: SpecialistRuntime,
    ) -> tuple[list[SpecialistTaskResult], set[str]]:
        receipts = state.get("filing_receipts", {})
        assignments = {item.task_id: item for item in state.get("filing_assignments", ())}
        workers = {
            key: context.take_retrieval_artifacts(key)
            for key, receipt in receipts.items()
            if receipt.task_result.status != SpecialistStatus.FAILED
        }
        chunk_versions: dict[str, tuple[str, Any]] = {}
        conflicted_chunks: set[str] = set()
        for worker in workers.values():
            for chunk_id, chunk in worker.source_chunks.items():
                version = (worker.evidence_id_by_chunk_id[chunk_id], chunk.get("text"))
                if chunk_versions.setdefault(chunk_id, version) != version:
                    conflicted_chunks.add(chunk_id)
        results = list(state.get("filing_pre_results", ()))
        evidence_ids: set[str] = set()
        candidate_ids: set[str] = set()
        total_candidates = 0
        for assignment_id in sorted(receipts):
            receipt = receipts[assignment_id]
            result = receipt.task_result
            context.budget_tracker.tool_calls += result.tool_calls
            context.budget_tracker.retrieval_calls += result.retrieval_calls
            context.budget_tracker.candidate_chunks += result.candidate_chunks
            if result.status != SpecialistStatus.FAILED:
                worker = workers[assignment_id]
                try:
                    if conflicted_chunks.intersection(worker.source_chunks):
                        raise LedgerConflictError("retrieval workers disagreed on chunk identity")
                    context.ledger.merge(receipt.ledger_snapshot)
                except (LedgerConflictError, LedgerReferenceError) as error:
                    assignment = assignments[assignment_id]
                    result = result.model_copy(update={
                        "status": SpecialistStatus.FAILED,
                        "task_ids": assignment.task_ids,
                        "evidence_ids": (),
                        "missing_requirement_ids": assignment.evidence_requirement_ids,
                        "error_code": type(error).__name__,
                    })
                else:
                    context.merge_retrieval_artifacts(worker)
                    candidate_ids.update(worker.source_chunks)
                    total_candidates += len(worker.source_chunks)
            results.append(result)
            evidence_ids.update(result.evidence_ids)
        context.duplicate_candidate_chunks = total_candidates - len(candidate_ids)
        results.sort(key=lambda item: (item.worker_id, item.task_ids, item.status.value))
        return results, evidence_ids

    def _table_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        context.emit_progress(ResearchProgress.INSPECTING_TABLES)
        prior_results = state.get("specialist_results", ())
        retry_ids = {task_id for result in prior_results for task_id in result.retryable_task_ids}
        retry_results = []
        if retry_ids and context.budget_tracker.can_start(retrieval=True):
            assigned_tasks = [task for assignment in state.get("filing_assignments", ()) for task in assignment.tasks]
            tasks = assigned_tasks or list(state["plan"].tasks)
            retry_tasks = tuple(task for task in tasks if task.task_id in retry_ids)
            if retry_tasks:
                context.emit_progress(ResearchProgress.ADDITIONAL_RETRIEVAL)
                receipt = FilingResearchWorker().run(retry_tasks, context)
                retry_results.append(receipt.model_copy(update={"observations": (
                    *receipt.observations, SpecialistObservation(key="recovery", value="filing_retry"),
                )}))
        task_result = TableEvidenceWorker().run(context)
        if task_result.retrieval_calls:
            context.emit_progress(ResearchProgress.ADDITIONAL_RETRIEVAL)
        return {
            "trace": [*state.get("trace", ()), "table_worker"],
            "specialist_results": [*prior_results, *retry_results, task_result],
            "evidence_ids": sorted(set(state.get("evidence_ids", ())) | {
                evidence_id for result in (*retry_results, task_result) for evidence_id in result.evidence_ids
            }),
        }

    def _analyst_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        context.emit_progress(ResearchProgress.CHECKING_COVERAGE)
        task_result = EvidenceAnalyst().run(state["question"], context)
        if context.coverage is not None and not context.coverage.sufficient:
            context.emit_progress(ResearchProgress.MISSING_EVIDENCE)
        task_results = [task_result]
        if (
            state["route"].selected_path == ExecutionPath.FAST
            and any(
                item.operation in {"growth", "difference", "percentage"}
                or item.operation in COMPOUND_FORMULA_OPERATIONS
                for item in context.requirements.operations
            )
        ):
            task_results.append(FinancialReasoner().run(context))
        return {
            "trace": [*state.get("trace", ()), "evidence_analyst"],
            "specialist_results": [*state.get("specialist_results", ()), *task_results],
            "evidence_ids": sorted(
                set(state.get("evidence_ids", ()))
                | {evidence_id for result in task_results for evidence_id in result.evidence_ids}
            ),
        }

    def _reasoner_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        task_result = FinancialReasoner().run(runtime.context)
        return {
            "trace": [*state.get("trace", ()), "financial_reasoner"],
            "specialist_results": [*state.get("specialist_results", ()), task_result],
            "evidence_ids": sorted(set(state.get("evidence_ids", ())) | set(task_result.evidence_ids)),
        }

    def _writer_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        tools_before = context.budget_tracker.tool_calls
        llm_before = context.budget_tracker.llm_calls
        report = _approved_report_input(context)
        context.report_input = report
        answer = self._write_report(report, context)
        result = SpecialistTaskResult(
            worker_id="report_writer",
            status=SpecialistStatus.PARTIAL if is_fallback_answer(answer.answer) else SpecialistStatus.COMPLETE,
            task_ids=tuple(task.task_id for task in (state.get("plan").tasks if state.get("plan") else ())),
            evidence_ids=tuple(sorted(source.records[0].evidence_id for source in report.sources)),
            observations=(SpecialistObservation(
                key="writer",
                value="fallback" if is_fallback_answer(answer.answer) else answer.model_id,
            ),),
            tool_calls=context.budget_tracker.tool_calls - tools_before,
            llm_calls=context.budget_tracker.llm_calls - llm_before,
            context_tokens=context.budget_tracker.context_tokens,
        )
        context.save_result(result)
        return {
            "trace": [*state.get("trace", ()), "report_writer"],
            "specialist_results": [*state.get("specialist_results", ()), result],
            "answer": answer.answer,
            "generation": answer,
        }

    def _verifier_node(
        self, state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        context.emit_progress(ResearchProgress.CHECKING_CLAIMS)
        answer = state.get("answer", "")
        chunks = _ordered_report_chunks(context)
        verifier = context.verifier
        if isinstance(context.retriever, ScopedFilingRetriever) and detect_sec_margin_variance_question(state["question"]):
            answer, verification = self._verify_margin(state["question"], context)
        elif isinstance(verifier, AtomicClaimVerifier):
            release = verify_and_release(
                verifier, state["question"], answer, chunks, context.requirements,
                can_correct=lambda: self.max_correction_passes == 1 and context.budget_tracker.can_start(tools=0),
            )
            context.correction_passes = release.correction_passes
            if release.correction_passes:
                self._record_verification(release.initial, context, "M11-draft")
            answer = release.answer
            verification = self._record_verification(release.result, context, "M11")
        else:
            verification = self._record_verification(verifier.verify(state["question"], answer, chunks), context, "P4")
        context.verification = verification
        if any(claim.calculation and claim.calculation.passed for claim in verification.claims):
            context.emit_progress(ResearchProgress.CALCULATIONS_VERIFIED)
        context.emit_progress(ResearchProgress.CLAIM_CHECKS_COMPLETE)
        generation = state.get("generation")
        if generation is not None and context.margin_citations is None:
            context.generation = generation.model_copy(update={"answer": answer})
        result = SpecialistTaskResult(
            worker_id="claim_verifier",
            status=(
                SpecialistStatus.COMPLETE
                if verification.disposition == ResponseDisposition.VERIFIED
                else SpecialistStatus.PARTIAL
                if verification.disposition == ResponseDisposition.PARTIAL
                else SpecialistStatus.UNKNOWN
            ),
            evidence_ids=tuple(sorted({item for claim in verification.claims for item in claim.evidence_ids})),
            observations=(
                SpecialistObservation(key="disposition", value=verification.disposition.value),
                SpecialistObservation(key="correction_passes", value=str(context.correction_passes)),
            ),
        )
        context.save_result(result)
        return {
            "trace": [*state.get("trace", ()), "claim_verifier"],
            "specialist_results": [*state.get("specialist_results", ()), result],
            "status": verification.disposition.value,
            "answer": answer,
        }

    def _verify_margin(self, question, context):
        retriever = context.retriever
        scope = retriever.scope
        spec = detect_sec_margin_variance_question(question)
        budget = context.budget_tracker
        pool = {cid: ch for cid, ch in context.source_chunks.items() if scope.contains(ch)}
        queries = [
            f"{scope.entity} Consolidated Statements of Income Net sales Gross profit Operating income {spec.target_year} {spec.prior_year}",
            f"{scope.entity} Results of Operations Operating Expenses Percent of net sales SG&A {spec.target_year} {spec.prior_year}",
        ]
        proposal = try_answer_frozen_sec_margin_variance(question, list(pool.values()), scope=scope)
        for idx, query in enumerate(queries if spec.require_explanation else queries[:1]):
            if proposal["status"] == "VERIFIED" or not scope.documents:
                break
            top_k = min(10, budget.remaining_candidates())
            if not top_k or not budget.can_start(retrieval=True):
                break
            budget.charge(retrieval=True)
            if idx == 0 and self.filing_sections:
                found = self.filing_sections.retrieve(scope, spec, top_k=top_k)
            else:
                found = retriever.retrieve(query, top_k=top_k)
            siblings = getattr(retriever, "get_page_chunks", None)
            if callable(siblings):
                # A retrieved statement heading and its continued rows form one
                # parent page. Charge its original children against the same budget.
                expanded = []
                for item in found:
                    if re.search(r"consolidated statements? of (?:income|operations|earnings)", item["text"], re.I):
                        expanded.extend(siblings(item.get("document_id") or item["doc_name"], item["page_number"]))
                found = list({ch["chunk_id"]: ch for ch in [*expanded, *found]}.values())[:top_k]
            for ch in found:
                if scope.contains(ch) and ch["chunk_id"] not in pool:
                    pool[ch["chunk_id"]] = ch
                    budget.candidate_chunks += 1
            proposal = try_answer_frozen_sec_margin_variance(question, list(pool.values()), scope=scope)
        return verify_frozen_margin(context, proposal, pool.values(), scope)

    def _record_verification(
        self, verification: VerificationResult, context: SpecialistRuntime, version: str,
    ) -> VerificationResult:
        linked = self._link_verification_to_ledger(verification, context)
        rendered_calculations = {
            statement.splitlines()[-1]: calculation.calculation_id
            for calculation, statement in self.deterministic_writer.calculation_entries(context.report_input)
        } if context.report_input else {}
        assessments = []
        for assessment in linked.claims:
            legacy = assessment.claim_type is None
            claim = GeneratedClaim.create(
                claim_id=assessment.claim_id if legacy else None,
                request_id=context.request_id,
                claim_text=assessment.statement,
                claim_type=assessment.claim_type or assessment.status.value,
                supporting_evidence_ids=assessment.evidence_ids if legacy else assessment.supporting_evidence_ids,
                cited_evidence_ids=None if legacy else assessment.evidence_ids,
                calculation_id=rendered_calculations.get(assessment.statement),
                requirement_ids=(
                    tuple(item.requirement_id for item in context.requirements.evidence)
                    if legacy else assessment.requirement_ids
                ),
            )
            context.ledger.add_claim(claim)
            assessments.append(assessment.model_copy(update={"claim_id": claim.claim_id}))
        linked = linked.model_copy(update={"claims": tuple(assessments)})
        context.ledger.add_verification(linked, verifier_id="claim-level-verifier", verifier_version=version)
        return linked

    @staticmethod
    def _unsupported_node(
        state: _SpecialistGraphState, runtime: Runtime[SpecialistRuntime]
    ) -> dict[str, Any]:
        context = runtime.context
        result = SpecialistTaskResult(
            worker_id="unsupported_route",
            status=SpecialistStatus.SKIPPED,
            observations=(SpecialistObservation(
                key="route_reason",
                value=",".join(state["route"].decision.reason_codes) or "unsupported_request",
            ),),
        )
        context.save_result(result)
        return {
            "trace": [*state.get("trace", ()), "unsupported_path"],
            "specialist_results": [*state.get("specialist_results", ()), result],
            "status": "UNSUPPORTED",
        }

    def _write_report(self, report: GroundedReportInput, runtime: SpecialistRuntime) -> AnswerGenerationResult:
        budget = runtime.budget_tracker

        def start_attempt(tokens: int) -> None:
            budget.charge(llm=True)
            budget.context_tokens = tokens
            budget.input_tokens = budget.output_tokens = None
            budget.estimated_cost = None

        if self.provider_writer is not None:
            timeout = getattr(self.provider_writer.generator, "timeout_seconds", None) or 0.0
            generated = self.provider_writer.write(
                report, max_context_tokens=runtime.budget.max_context_tokens,
                can_attempt=lambda: budget.can_start(llm=True) and timeout <= self._remaining_wall_time(runtime),
                start_attempt=start_attempt,
            )
            if generated is not None:
                budget.input_tokens = generated.prompt_tokens
                budget.output_tokens = generated.completion_tokens
                budget.estimated_cost = generated.estimated_cost_usd
                budget.context_tokens = max(budget.context_tokens, generated.prompt_tokens or 0)
                if not is_fallback_answer(generated.answer):
                    return generated
        return self.deterministic_writer.write(report)

    @staticmethod
    def _link_verification_to_ledger(
        verification: VerificationResult,
        runtime: SpecialistRuntime,
    ) -> VerificationResult:
        cells_by_chunk = defaultdict(list)
        facts_by_chunk = defaultdict(list)
        for record in runtime.ledger.snapshot().evidence_records:
            if record.metric_id and record.raw_value and record.chunk_id:
                facts_by_chunk[record.chunk_id].append(record)
            if record.table_row is not None and record.table_column is not None and record.metric_id:
                cells_by_chunk[record.chunk_id].append(record)

        def ledger_ids(chunk_ids, requirement_ids):
            found = set()
            for chunk_id in chunk_ids:
                cells = [r.evidence_id for r in cells_by_chunk[chunk_id]
                         if set(requirement_ids).intersection(r.requirement_ids)]
                # A comparative page may contain several years. Link the uniquely
                # matching requirement to its fact instead of the page-level record.
                facts = [r for r in facts_by_chunk[chunk_id]
                         if set(requirement_ids).intersection(r.requirement_ids)]
                if cells:
                    found.update(cells)
                elif len(facts) == 1 and len(requirement_ids) == 1:
                    found.add(facts[0].evidence_id)
                elif base := runtime.preferred_evidence_by_chunk_id.get(chunk_id) or runtime.evidence_id_by_chunk_id.get(chunk_id):
                    found.add(base)
            return tuple(sorted(found))

        linked_claims: list[ClaimAssessment] = []
        for claim in verification.claims:
            linked_claims.append(claim.model_copy(update={
                "evidence_ids": ledger_ids(claim.evidence_ids, claim.requirement_ids),
                "supporting_evidence_ids": ledger_ids(claim.supporting_evidence_ids, claim.requirement_ids),
            }))
        return verification.model_copy(update={"claims": tuple(linked_claims)})


def _ticker_lookup(router: ComplexityRouter, explicit: dict[str, str]) -> dict[str, str]:
    lookup = {
        alias.casefold(): ticker
        for ticker, aliases in DEFAULT_COMPANY_ALIASES.items()
        for alias in (ticker, *aliases)
    }
    corpus_map = getattr(router, "corpus_map", None)
    if corpus_map is not None:
        ticker_sets: dict[str, set[str]] = defaultdict(set)
        for document in corpus_map.documents:
            for company in document.company_names:
                ticker_sets[" ".join(company.casefold().split())].update(document.tickers)
        for company, tickers in ticker_sets.items():
            if len(tickers) == 1:
                lookup[company] = next(iter(tickers)).upper()
            elif len(tickers) > 1:
                lookup.pop(company, None)
    lookup.update({" ".join(key.casefold().split()): value.upper() for key, value in explicit.items()})
    return lookup


def _task_specific_query(task: ResearchTask) -> str:
    if not (task.company_name and task.metric_id and task.period):
        return (task.query or "").strip()
    metric = task.metric_id.replace("_", " ")
    return " ".join((task.company_name, metric, task.period, *task.form_types))


def _filing_query_groups(
    plan: ResearchPlan | None, retriever: Any,
) -> dict[tuple[str, tuple[str, ...]], tuple[ResearchTask, ...]]:
    grouped: dict[tuple[str, tuple[str, ...]], list[ResearchTask]] = defaultdict(list)
    if plan is None:
        return {}
    for task in plan.tasks:
        if task.query is None or task.source_availability.value == "MISSING":
            continue
        query = _task_specific_query(task)
        normalized = " ".join(query.casefold().split())
        if normalized:
            grouped[normalized, filing_scope(retriever, task)].append(task.model_copy(update={"query": query}))
    return {
        key: tuple(sorted(grouped[key], key=lambda item: item.task_id))
        for key in sorted(grouped)
    }


def _build_filing_assignments(
    *,
    plan: ResearchPlan | None,
    groups: dict[tuple[str, tuple[str, ...]], tuple[ResearchTask, ...]],
    budget: RouteBudget,
    wall_time_remaining: float,
) -> tuple[list[SpecialistTaskAssignment], list[SpecialistTaskResult]]:
    tasks = plan.tasks if plan else ()
    if not tasks:
        return [], []
    max_assignments = min(
        len(groups),
        budget.max_tool_calls,
        budget.max_retrieval_calls,
    )
    if wall_time_remaining <= 0 or budget.max_concurrency == 0:
        max_assignments = 0
    selected_groups = list(groups.items())[:max_assignments]
    selected_task_ids = {
        task.task_id for _, grouped_tasks in selected_groups for task in grouped_tasks
    }
    omitted_tasks = [
        task for task in tasks
        if task.task_id not in selected_task_ids
    ]
    pre_results: list[SpecialistTaskResult] = []
    if omitted_tasks:
        reason = "worker_budget_or_wall_time_reached" if groups else "task_has_no_retrieval_query"
        pre_results.append(SpecialistTaskResult(
            worker_id="filing_research_worker",
            status=SpecialistStatus.PARTIAL,
            task_ids=tuple(sorted(task.task_id for task in omitted_tasks)),
            missing_requirement_ids=tuple(sorted({req for task in omitted_tasks for req in task.requirement_ids})),
            observations=(SpecialistObservation(key="skipped_tasks", value=reason),),
        ))

    if not selected_groups:
        return [], pre_results

    base_candidates, extra_candidates = divmod(
        budget.max_candidate_chunks,
        len(selected_groups),
    )
    assignments: list[SpecialistTaskAssignment] = []
    for index, ((normalized_query, scope), grouped_tasks) in enumerate(selected_groups):
        candidate_limit = min(10, base_candidates + int(index < extra_candidates))
        if candidate_limit <= 0:
            pre_results.append(SpecialistTaskResult(
                worker_id="filing_research_worker",
                status=SpecialistStatus.PARTIAL,
                task_ids=tuple(task.task_id for task in grouped_tasks),
                missing_requirement_ids=tuple(sorted({req for task in grouped_tasks for req in task.requirement_ids})),
                observations=(SpecialistObservation(key="budget", value="candidate_budget_exhausted"),),
            ))
            continue
        task_ids = tuple(sorted(task.task_id for task in grouped_tasks))
        requirement_ids = tuple(sorted({req for task in grouped_tasks for req in task.requirement_ids}))
        signature = "\0".join((normalized_query, *scope))
        assignment_id = f"query-{hashlib.sha256(signature.encode('utf-8')).hexdigest()[:16]}"
        representative = grouped_tasks[0]
        metric = (representative.metric_id or "financial fact").replace("_", " ")
        objective = (
            f"Find {metric} for {representative.company_name or 'the requested company'}"
            + (f" in {representative.period}" if representative.period else "")
        )
        worker_budget = RouteBudget(
            max_graph_steps=1,
            max_tool_calls=1,
            max_retrieval_calls=1,
            max_llm_calls=0,
            max_candidate_chunks=candidate_limit,
            max_context_tokens=0,
            max_concurrency=1,
            max_wall_time_seconds=max(0.0, min(budget.max_wall_time_seconds, wall_time_remaining)),
            max_planned_tasks=len(grouped_tasks),
        )
        assignments.append(SpecialistTaskAssignment(
            task_id=assignment_id,
            task_ids=task_ids,
            objective=objective,
            allowed_tools=("filing_retriever.retrieve",),
            evidence_requirement_ids=requirement_ids,
            source_document_ids=scope,
            budget=worker_budget,
            tasks=grouped_tasks,
        ))
    return assignments, pre_results


def _approved_report_input(runtime: SpecialistRuntime) -> GroundedReportInput:
    coverage = runtime.coverage
    facts_by_chunk: dict[str, list[EvidenceFact]] = defaultdict(list)
    if coverage is not None:
        for finding in coverage.findings:
            if finding.status == CoverageStatus.FOUND:
                for fact in finding.facts:
                    facts_by_chunk[fact.evidence_id].append(fact)
    records_by_chunk: dict[str, list[EvidenceRecord]] = defaultdict(list)
    for record in runtime.ledger.snapshot().evidence_records:
        if record.chunk_id in facts_by_chunk:
            records_by_chunk[record.chunk_id].append(record)
    sources = []
    for chunk in _ordered_report_chunks(runtime):
        chunk_id = chunk["chunk_id"]
        preferred = runtime.preferred_evidence_by_chunk_id.get(chunk_id)
        records = records_by_chunk.get(chunk_id, ())
        # A single approved cell is the precise landing point for this source marker.
        facts = facts_by_chunk[chunk_id]
        if facts and all(f.table_row is not None and f.table_column is not None for f in facts):
            slots = {(f.metric_id, f.period, f.table_row, f.table_column) for f in facts}
            if len(slots) == 1:
                cell = next((r for r in records if (r.metric_id, r.fiscal_period, r.table_row, r.table_column)
                             in slots), None)
                if cell is not None:
                    preferred = runtime.preferred_evidence_by_chunk_id[chunk_id] = cell.evidence_id
        if preferred is not None and any(record.evidence_id == preferred for record in records):
            ordered_records = tuple(sorted(records, key=lambda record: (record.evidence_id != preferred, record.evidence_id)))
            sources.append(ApprovedSource(dict(chunk), ordered_records, tuple(facts_by_chunk[chunk_id])))
    return GroundedReportInput(
        requirements=runtime.requirements, coverage=coverage, sources=tuple(sources),
        calculations=tuple(calculation for calculation in runtime.calculations
                           if calculation.validation_status == CalculationValidationStatus.VALID),
        revision_policy=runtime.xbrl_revision_policy if runtime.require_structured_facts else None,
        deterministic_lookup=runtime.deterministic_lookup,
    )


def _ordered_report_chunks(runtime: SpecialistRuntime) -> list[dict[str, Any]]:
    if runtime.report_input is not None:
        return runtime.report_input.verification_chunks
    return [
        runtime.source_chunks[key] for key in sorted(runtime.source_chunks)
        if key not in runtime.rejected_chunk_ids
        and (not runtime.require_structured_facts or key in runtime.xbrl_chunk_ids)
    ]


def _citation_number(runtime: SpecialistRuntime, chunk_id: str, order: dict[str, int]) -> int | None:
    index = order.get(chunk_id)
    if index is not None:
        return index
    record_id = runtime.preferred_evidence_by_chunk_id.get(chunk_id) or runtime.evidence_id_by_chunk_id.get(chunk_id)
    if record_id is None:
        try:
            record_id = runtime.ledger.evidence(chunk_id).evidence_id
        except Exception:
            return None
    record = runtime.ledger.evidence(record_id)
    return order.get(record.chunk_id or "")


def _lookup_fact_statement_rank(
    runtime: SpecialistRuntime,
    question: str,
    metric_id: str,
    evidence_id: str,
) -> tuple[int, int]:
    """Prefer the requested or natural primary financial statement over secondary copies (e.g. Net income on Income Statement vs Cash Flow Statement)."""
    q_low = (question or "").casefold()
    ev_id = runtime.preferred_evidence_by_chunk_id.get(evidence_id) or runtime.evidence_id_by_chunk_id.get(evidence_id)
    ev = runtime.ledger.evidence(ev_id) if ev_id else None
    chunk = runtime.source_chunks.get(evidence_id) or {}
    title = " ".join(
        part for part in (
            str(getattr(ev, "table_title", None) or ""),
            str(chunk.get("table_title") or ""),
            str(chunk.get("section") or ""),
            str(chunk.get("text") or "")[:240],
        )
        if part
    ).casefold()
    is_cf = "cash flow" in title
    is_ci = "comprehensive income" in title or "comprehensive loss" in title
    is_bs = "balance sheet" in title or "financial position" in title
    is_is = (
        ("statements of operations" in title or "statement of operations" in title
         or "statements of income" in title or "statement of income" in title
         or "statements of earnings" in title or "statement of earnings" in title)
        and not is_cf
        and not is_ci
    )

    wants_is = bool(re.search(r"\b(?:income\s+statement|statement\s+of\s+(?:operations|income|earnings))\b", q_low))
    wants_cf = bool(re.search(r"\bcash\s+flow\s+statement|statement\s+of\s+cash\s+flows\b", q_low))
    wants_bs = bool(re.search(r"\bbalance\s+sheet\b", q_low))
    income_metrics = {
        "net_income", "net_income_attributable", "revenue", "gross_profit", "operating_income",
        "cost_of_revenue", "ebit", "ebitda", "income_tax_expense", "interest_expense", "sga", "rd",
    }

    if wants_is or (metric_id in income_metrics and not wants_cf and not wants_bs):
        stmt_rank = 0 if is_is else (1 if is_ci else (3 if is_cf else 2))
    elif wants_cf:
        stmt_rank = 0 if is_cf else 2
    elif wants_bs:
        stmt_rank = 0 if is_bs else 2
    else:
        stmt_rank = 1
    page = int(getattr(ev, "page", None) or chunk.get("page") or 9999)
    return (stmt_rank, page)


def _render_lookup(runtime: SpecialistRuntime) -> str:
    coverage = runtime.coverage
    if coverage is None:
        return ""
    chunks = _ordered_report_chunks(runtime)
    order = {str(item["chunk_id"]): index for index, item in enumerate(chunks, start=1)}
    sentences: list[str] = []
    for finding in coverage.findings:
        value_facts = [fact for fact in finding.facts if fact.value]
        if len(value_facts) > 1:
            req_metric = getattr(finding, "metric_id", None) or (
                finding.requirement_id.split(":")[1] if ":" in finding.requirement_id else ""
            )
            value_facts = sorted(
                value_facts,
                key=lambda f: _lookup_fact_statement_rank(
                    runtime,
                    coverage.requirements.question,
                    req_metric,
                    f.evidence_id,
                ),
            )
        for fact in value_facts[:1]:
            citation_number = _citation_number(runtime, fact.evidence_id, order)
            citations = [citation_number] if citation_number is not None else []
            if not citations:
                continue
            markers = " ".join(f"[Source {number}]" for number in citations)
            evidence_id = runtime.preferred_evidence_by_chunk_id.get(fact.evidence_id)
            provenance = runtime.ledger.evidence(evidence_id).xbrl_provenance if evidence_id else None
            revision = provenance.revision_kind if provenance is not None and runtime.require_structured_facts else None
            sentences.append(f"{fact_sentence(coverage.requirements, fact, revision)} {markers}")
    return " ".join(sentences)


def _render_calculations(runtime: SpecialistRuntime) -> str:
    return " ".join(statement for _, statement in _render_calculation_entries(runtime))


def _render_calculation_entries(runtime: SpecialistRuntime) -> list[tuple[DerivedCalculation, str]]:
    if not runtime.calculations:
        return []
    chunks = _ordered_report_chunks(runtime)
    order = {str(item["chunk_id"]): index for index, item in enumerate(chunks, start=1)}
    entries: list[tuple[DerivedCalculation, str]] = []
    snapshot = runtime.ledger.snapshot()
    evidence_by_id = {item.evidence_id: item for item in snapshot.evidence_records}
    for calculation in runtime.calculations:
        source_chunk_ids = {
            evidence_by_id[evidence_id].chunk_id
            for evidence_id in calculation.input_evidence_ids
            if evidence_id in evidence_by_id
            and evidence_by_id[evidence_id].chunk_id
        }
        citations = sorted({
            number for chunk_id in source_chunk_ids
            if (number := order.get(str(chunk_id))) is not None
        })
        if not citations:
            continue
        revision = runtime.xbrl_revision_policy if runtime.require_structured_facts else None
        entries.append((calculation, calculation_sentence(calculation, citations, revision, runtime.requirements)))
    return entries


_COMPOUND_FIN_PHRASES_RE = re.compile(
    r"\b(?:oil\s*(?:&|and)\s*gas|property,?\s*plant\s*(?:&|and)\s*equipment|"
    r"research\s*(?:&|and)\s*development|selling,?\s*general\s*(?:&|and)\s*administrative|"
    r"cash\s*(?:&|and)\s*cash\s+equivalents|commitments\s*(?:&|and)\s*contingencies|"
    r"acquisitions?\s*(?:&|and)\s*divestitures?|exploration\s*(?:&|and)\s*production|"
    r"depreciation,?\s*depletion\s*(?:&|and)\s*amortization|depreciation\s*(?:&|and)\s*amortization|"
    r"gathering,?\s*processing\s*(?:&|and)\s*(?:transportation|marketing)|"
    r"interest,?\s*taxes|assets\s*(?:&|and)\s*liabilities|general\s*(?:&|and)\s*administrative|"
    r"marketing\s*(?:&|and)\s*midstream|midstream\s*(?:&|and)\s*marketing|"
    r"crude\s+oil\s*(?:&|and)\s*condensate|natural\s+gas\s*(?:&|and)\s*ngl)\b",
    re.I,
)

_MULTIPART_METRIC_CUES = frozenset({
    "price", "prices", "asking", "realized", "dividend", "dividends", "payout", "yield",
    "buyback", "buybacks", "repurchase", "repurchases", "revenue", "sales", "margin",
    "margins", "capex", "production", "volumes", "volume", "debt", "cash", "ebitda",
    "ebitdax", "income", "earnings", "eps", "reserves", "inventory", "inventories",
    "litigation", "lawsuit", "risk", "risks", "guidance", "ratio", "acreage", "tax",
    "taxes", "cost", "costs", "expense", "expenses", "growth", "fcf", "fcfe", "roe",
    "roic", "wacc", "leverage", "liquidity", "backlog", "segment", "segments", "bbls",
    "boe", "barrels", "capital",
})


def _clause_metric_tokens(text: str) -> set[str]:
    toks = set(re.findall(r"[a-z]{3,}", (text or "").casefold()))
    return toks & _MULTIPART_METRIC_CUES


def _output_clauses(question: str) -> list[set[str]]:
    """Separate requested outputs from references to statements and formula inputs."""
    text = question.split("Filing context:", 1)[0]
    # Strip explicit formula definition clauses ("X is defined as: ...", "Address the question by using ...")
    # so formula operand names are never mistaken for separate multi-part output obligations.
    text = re.sub(
        r"\b[A-Za-z][A-Za-z0-9 /&()-]{0,40}\s+is\s+defined\s+as\s*:[^.?]*\.?",
        " ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\b(?:address|answer)\s+the\s+question\s+by\s+using\b[^.?]*\.?",
        " ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\(\s*(?:using|defined\s+as|based\s+on)\b[^)]*\)",
        " ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\b(?:statements? of (?:cash flows?|income|financial position|operations)|"
        r"(?:income|cash flow|profit and loss|p&l) statements?|balance sheets?)\b",
        " ", text, flags=re.I,
    )
    masked = _COMPOUND_FIN_PHRASES_RE.sub(" ", text)
    return [tokens for part in re.split(r"\s+(?:&|and)\s+", masked, flags=re.I)
            if (tokens := _clause_metric_tokens(part))]


def _missing_percentage_margin(question: str, answer: str) -> bool:
    """Currency observations alone cannot answer an explicit percentage margin request."""
    q = question.partition("Filing context:")[0]
    if not re.search(r"(?:%|\bpercent(?:age)?)\s+margin\b", q, re.I):
        return False
    return not re.search(r"\d\s*(?:%|percent\b|percentage\s+points?\b|pp\b)", answer.partition("Missing / unverified:")[0], re.I)


def _has_uncovered_multipart_clause(question: str, answer: str) -> bool:
    """Detect when a multi-part question ('X & Y' or 'X and Y') has a distinct metric clause omitted by the answer."""
    if _missing_percentage_margin(question, answer):
        return True
    clause_sets = _output_clauses(question)
    ans_toks = set(re.findall(r"[a-z]{3,}", (answer or "").casefold()))
    distinct_clauses: list[set[str]] = []
    for cs in clause_sets:
        if not any(cs <= prev or prev <= cs for prev in distinct_clauses):
            distinct_clauses.append(cs)
    if len(distinct_clauses) < 2:
        return False
    covered = sum(1 for cs in distinct_clauses if cs & ans_toks)
    return covered < len(distinct_clauses)


def _clause_coverage_count(question: str, answer: str) -> int:
    ans_toks = set(re.findall(r"[a-z]{3,}", (answer or "").casefold()))
    return sum(bool(tokens & ans_toks) for tokens in _output_clauses(question))


_RECOVERABLE_ROUTE_GAPS = frozenset({
    "metric_not_recognized", "question_requirements_unresolved", "insufficient_period_scope",
    "operation_missing_required_period_scope", "required_structured_financial_source_unavailable",
    "fiscal_year_pair_scope_unresolved", "narrative_driver_requires_explicit_fiscal_period",
})


def _may_recover(route: RouterExecution, reasons: tuple[str, ...], verification: VerificationResult | None) -> bool:
    if route.selected_path == ExecutionPath.UNSUPPORTED and not set(route.decision.reason_codes) <= _RECOVERABLE_ROUTE_GAPS:
        return False
    if set(reasons) - _RECOVERABLE_ROUTE_GAPS:
        return False
    return not any(
        reason.startswith(("policy_blocked:", "authorization", "unsupported:", "source_prohibited"))
        for reason in (verification.reason_codes if verification else ())
    )


def _accept_recovery(
    question: str, runtime: SpecialistRuntime, original: str, recovery: OfflineRecoveryResult,
) -> tuple[str, VerificationResult, tuple[str, ...]] | None:
    verification = recovery.verification
    if not recovery.recovered or verification is None or recovery.snapshot is None or not verification.claims:
        return None
    previous = tuple(c for c in (runtime.verification.claims if runtime.verification else ())
                     if c.status == ClaimStatus.SUPPORTED)
    previous_statements = {re.sub(r"\s*\[Source \d+\]", "", c.statement).strip() for c in previous}
    new_statements = {c.statement for c in verification.claims}
    if previous_statements and new_statements <= previous_statements:
        return None
    if _clause_coverage_count(question, recovery.answer) < _clause_coverage_count(question, original) and not previous:
        return None
    if previous_statements - new_statements:
        old_requirements = {r for c in previous for r in c.requirement_ids}
        new_requirements = {r for c in verification.claims for r in c.requirement_ids}
        # Keep a previously supported financial delta when adding a validated
        # explanation. A competing numeric claim cannot silently replace it.
        add_cause = recovery.family == "F5_qualitative_causal_grounded" and all(
            c.claim_type in {"financial_fact", "calculation", "comparison"} for c in previous
        ) and not any(re.search(r"\d+(?:[.,]\d+)?\s*(?:%|million|billion|bps)", c.statement, re.I)
                      for c in verification.claims)
        distinct = bool(new_requirements) and old_requirements.isdisjoint(new_requirements)
        if not (add_cause or distinct):
            return None
        existing = {c.claim_id for c in runtime.ledger.snapshot().claims}
        if any(c.claim_id not in existing or not c.supporting_evidence_ids for c in previous):
            return None
        added = tuple(c for c in verification.claims if c.statement not in previous_statements)
        claims = (*previous, *added)
        cites = tuple(dict.fromkeys(eid for c in claims for eid in c.supporting_evidence_ids))
        numbering = {eid: i for i, eid in enumerate(cites, 1)}
        claims = tuple(c.model_copy(update={"citations": tuple(numbering[eid] for eid in c.supporting_evidence_ids)})
                       for c in claims)
        answer = "\n".join(
            re.sub(r"\s*\[Source \d+\]", "", c.statement).strip() + " "
            + " ".join(f"[Source {number}]" for number in c.citations) for c in claims
        )
        verification = verification.model_copy(update={
            "claims": claims, "supported_claim_count": len(claims), "valid_citation_count": len(cites),
            "disposition": ResponseDisposition.PARTIAL,
            "reason_codes": (*verification.reason_codes, "preserved_supported_claims:multipart_review"),
        })
    else:
        answer, cites = recovery.answer, recovery.evidence_ids
        if _has_uncovered_multipart_clause(question, answer) and verification.disposition == ResponseDisposition.VERIFIED:
            verification = verification.model_copy(update={
                "disposition": ResponseDisposition.PARTIAL, "reason_codes": ("missing_multipart_requirements",),
            })
    runtime.ledger.merge(recovery.snapshot)
    if verification != recovery.verification:
        runtime.ledger.add_verification(verification, verifier_id="offline-recovery-release", verifier_version="2")
    runtime.calculations.extend(c for c in recovery.calculations if c.calculation_id not in {
        existing.calculation_id for existing in runtime.calculations
    })
    return answer, verification, cites


def _execution_status(status: str, verification: VerificationResult | None) -> str:
    if status == "UNSUPPORTED":
        return "UNSUPPORTED"
    if verification is None:
        return "ABSTAIN"
    return verification.disposition.value


def _trace_node(stage: str, node):
    @wraps(node)
    def invoke(state, runtime: Runtime[SpecialistRuntime]):
        context = runtime.context
        recorder = context.stage_recorder
        if recorder is None:
            return node(state, runtime)
        started = datetime.now(UTC)
        budget = context.budget_tracker
        prior_usage = budget.tool_calls, budget.retrieval_calls, budget.llm_calls
        result = None
        try:
            result = node(state, runtime)
            return result
        finally:
            tool_calls, retrieval_calls, llm_calls = (
                used - prior for used, prior in zip(
                    (budget.tool_calls, budget.retrieval_calls, budget.llm_calls), prior_usage, strict=True,
                )
            )
            reason = None
            status = StageStatus.COMPLETE
            records = ()
            if result is None:
                status, reason = StageStatus.FAILED, StageFailure.STAGE_ERROR
            elif stage == "parallel_filing_worker":
                receipt, = result["filing_receipts"].values()
                worker = receipt.task_result
                records = receipt.ledger_snapshot.evidence_records
                tool_calls, retrieval_calls, llm_calls = worker.tool_calls, worker.retrieval_calls, worker.llm_calls
                if worker.status == SpecialistStatus.FAILED or worker.retryable_task_ids:
                    status, reason = StageStatus.FAILED, StageFailure.WORKER_ERROR
            else:
                previous = len(state.get("specialist_results", ()))
                receipts = result.get("specialist_results", ())[previous:]
                if stage == "structured_data_worker":
                    # Parallel filing usage was already recorded in the worker spans.
                    worker = receipts[-1]
                    tool_calls, retrieval_calls, llm_calls = worker.tool_calls, worker.retrieval_calls, worker.llm_calls
                    receipts = (worker,)
                evidence_ids = {key for receipt in receipts for key in receipt.evidence_ids}
                records = tuple(context.ledger.evidence(key) for key in sorted(evidence_ids))
                if stage == "unsupported_path":
                    status, reason = StageStatus.SKIPPED, StageFailure.UNSUPPORTED_REQUEST
                elif stage == "claim_verifier" and result["status"] != "VERIFIED":
                    status = StageStatus.PARTIAL if result["status"] == "PARTIAL" else StageStatus.SKIPPED
                    reason = StageFailure.RELEASE_WITHHELD
                elif stage == "report_writer" and llm_calls and result["generation"].model_id.startswith("filingscope-"):
                    status, reason = StageStatus.PARTIAL, StageFailure.PROVIDER_FALLBACK
                elif any(receipt.status == SpecialistStatus.FAILED or receipt.retryable_task_ids for receipt in receipts):
                    status, reason = StageStatus.PARTIAL, StageFailure.WORKER_ERROR
                elif any(receipt.status in {SpecialistStatus.PARTIAL, SpecialistStatus.UNKNOWN} for receipt in receipts):
                    status, reason = StageStatus.PARTIAL, StageFailure.EVIDENCE_INCOMPLETE
            provider_usage = {"input_tokens": budget.input_tokens, "output_tokens": budget.output_tokens,
                              "estimated_cost": budget.estimated_cost} if llm_calls else {}
            recorder.add(stage, started, status, failure_reason=reason, tool_calls=tool_calls,
                         retrieval_calls=retrieval_calls, llm_calls=llm_calls,
                         source_ids=tuple(sorted({trace_id(record.document_id) for record in records})),
                         evidence_ids=tuple(sorted({trace_id(record.evidence_id) for record in records})),
                         **provider_usage)

    return invoke


def _sanitize_trace_token(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9_.:/-]+", "_", str(raw)).strip("_")
    return cleaned[:96] if cleaned else None


def _build_execution_trace(
    *,
    route: RouterExecution,
    requirements: Any,
    capability: Any,
    executed_reader: str,
    fallback_reason: str | None,
    coverage: EvidenceCoverage | None,
    verification: VerificationResult | None,
    final_status: str,
) -> ExecutionRouteTrace:
    initial_route = _sanitize_trace_token(str(route.selected_path)) or "UNKNOWN"
    initial_cap = _sanitize_trace_token(str(route.source_capability)) or "UNKNOWN"
    cap_op = _sanitize_trace_token(capability.operation_id if capability is not None else None)
    cap_family = _sanitize_trace_token(
        capability.capability.family
        if capability is not None and getattr(capability, "capability", None) is not None
        else None
    )

    resolved: list[str] = []
    if coverage is not None:
        for finding in coverage.findings:
            if finding.status == CoverageStatus.FOUND:
                tok = _sanitize_trace_token(f"{finding.metric_id}:{finding.period or 'any'}")
                if tok and tok not in resolved:
                    resolved.append(tok)
    if final_status == "VERIFIED" and cap_op and cap_op not in resolved and not resolved:
        resolved.append(cap_op)

    first_unmet: str | None = None
    if final_status != "VERIFIED":
        candidates: list[str | None] = []
        if verification is not None and verification.reason_codes:
            candidates.extend(verification.reason_codes)
        if coverage is not None:
            for finding in coverage.findings:
                if finding.status != CoverageStatus.FOUND:
                    candidates.append(finding.missing_reason or f"missing:{finding.metric_id}")
            candidates.extend(coverage.operation_gaps)
        if requirements is not None:
            candidates.extend(getattr(requirements, "unsupported_reasons", ()))
        if route.decision.reason_codes:
            candidates.extend(route.decision.reason_codes)
        for cand in candidates:
            tok = _sanitize_trace_token(cand)
            if tok is not None:
                first_unmet = tok
                break

    reconciled = (
        (initial_cap == "UNSUPPORTED" or initial_route == "UNSUPPORTED")
        and executed_reader != "unsupported_route"
    )
    return ExecutionRouteTrace(
        initial_route=initial_route,
        initial_source_capability=initial_cap,
        capability_supported=bool(capability.supported) if capability is not None else False,
        capability_operation_id=cap_op,
        capability_family=cap_family,
        executed_reader=_sanitize_trace_token(executed_reader) or "specialist_research_graph",
        fallback_reason=_sanitize_trace_token(fallback_reason),
        resolved_requirements=tuple(resolved[:16]),
        first_unmet_requirement=first_unmet,
        final_disposition=_sanitize_trace_token(final_status) or "ABSTAIN",
        reconciled_transition=reconciled,
    )


__all__ = [
    "ExecutionRouteTrace",
    "SpecialistExecution",
    "SpecialistExecutionStatus",
    "SpecialistResearchGraph",
    "SpecialistUsage",
]
