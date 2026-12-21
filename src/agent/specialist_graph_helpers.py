"""Pure assignment, report-rendering, recovery-acceptance, and trace helpers for SpecialistResearchGraph."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import UTC, datetime
from functools import wraps
from typing import Any

from langgraph.runtime import Runtime

from src.agent.complexity_router import ComplexityRouter, ExecutionPath, RouteBudget, RouterExecution
from src.agent.specialists import (
    SpecialistObservation,
    SpecialistRuntime,
    SpecialistStatus,
    SpecialistTaskAssignment,
    SpecialistTaskResult,
    filing_scope,
)
from src.agent.stage_trace import (
    ExecutionRouteTrace,
    StageFailure,
    StageStatus,
    trace_id,
)
from src.decision.company_catalog import DEFAULT_COMPANY_ALIASES
from src.decision.models import CoverageStatus, EvidenceCoverage, EvidenceFact
from src.generation.grounded_writer import (
    ApprovedSource,
    GroundedReportInput,
    calculation_sentence,
    fact_sentence,
)
from src.ledger.models import CalculationValidationStatus, DerivedCalculation, EvidenceRecord
from src.research.planner import ResearchPlan, ResearchTask
from src.runtime.offline_recovery import OfflineRecoveryResult
from src.verification.models import ClaimStatus, ResponseDisposition, VerificationResult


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
            records: tuple[EvidenceRecord, ...] = ()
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
