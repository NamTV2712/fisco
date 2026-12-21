"""WP6/WP8 evidence-grounded specialist refinement stage over scoped physical pages."""

from __future__ import annotations

import json
from typing import Any, Sequence

from src.generation.answer_generator import AnswerGenerationResult
from src.ingestion.chunker import count_tokens
from src.ledger.models import EvidenceRecord, EvidenceSourceType, GeneratedClaim
from src.research.filing_scope import FilingScope
from src.runtime.evidence_reader_retrieval import (
    _build_page_entry,
    _narrow_scope_documents,
    _retrieve_candidate_pages,
    _retrieve_followup_pages,
    _unsupported_current_transaction,
)
from src.runtime.evidence_reader_verifier import (
    _abstain_result,
    _extract_decimal_tokens,
    _normalize_punct,
    _verify_proposed_claims,
)
from src.runtime.neuro_symbolic import LLMCompletionFn, _extract_json_payload
from src.verification.conclusion_verifier import (
    PostRenderClaimInput,
    resolve_unified_disposition,
    verify_rendered_conclusion,
)
from src.verification.models import (
    CitationStatus,
    ClaimAssessment,
    ClaimStatus,
    VerificationResult,
)

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.runtime.evidence_gated_llm_reader import LLMBudgetTracker

def run_evidence_grounded_refinement(
    *,
    question: str,
    context: Any,
    scope: FilingScope | None,
    plan: Any,
    candidate_answer: str,
    candidate_verification: VerificationResult | None,
    risk_signals: Sequence[str],
    llm_proposer: LLMCompletionFn | None,
    company_name: str = "",
    budget_tracker: LLMBudgetTracker | None = None,
    max_pages: int = 12,
    max_chars_per_page: int = 3200,
    prior_ledger_snapshot: Any = None,
    max_recovery_passes: int = 1,
) -> tuple[str, VerificationResult, dict[str, Any]]:
    """WP6/WP8 evidence-grounded Groq medium specialist stage over scoped physical pages.

    Selects Strategy A (numerical_calculation_planner), Strategy B (disclosure_narrative_analyst),
    or Strategy C (financial_answer_reviewer) strictly from runtime plan and candidate status.
    Supports one bounded second recovery pass when the specialist explicitly requests additional
    evidence and follow-up retrieval adds new in-scope pages. Executes inside the caller's
    isolated ledger without mutating the deterministic candidate's ledger.
    """
    from src.runtime.evidence_gated_llm_reader import check_pre_gate
    from src.runtime.groq_structured_prompts import (
        REFINEMENT_PROMPT_VERSION,
        build_financial_refinement_user_payload,
        get_specialist_system_prompt,
        refinement_prompt_sha256,
        select_refinement_strategy,
    )

    cand_status = (
        candidate_verification.disposition.value
        if candidate_verification is not None and hasattr(candidate_verification, "disposition")
        else "ABSTAIN"
    )
    strategy = select_refinement_strategy(
        plan,
        candidate_status=cand_status,
        risk_signals=tuple(risk_signals),
    )
    sys_prompt = get_specialist_system_prompt(strategy)
    diag: dict[str, Any] = {
        "invoked": False,
        "prompt_version": REFINEMENT_PROMPT_VERSION,
        "strategy": strategy,
        "prompt_sha256": refinement_prompt_sha256(strategy),
        "risk_signals": list(risk_signals),
        "decision": None,
        "adopted": False,
        "passes": 0,
        "verified_operand_count": 0,
        "reason": None,
    }
    allowed, _stop_cat, stop_reason = check_pre_gate(question, scope, context.retriever)
    if not allowed or scope is None or llm_proposer is None:
        diag["reason"] = stop_reason or "refinement_unavailable"
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]))
        return ans, ver, diag

    target_docs = _narrow_scope_documents(scope, question, context.retriever)
    if not target_docs:
        diag["reason"] = "evidence_missing:no_scoped_documents"
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]))
        return ans, ver, diag

    # Gather bounded local evidence: deterministic cited pages + adjacent pages + top scoped retrieval pages
    page_entries: list[dict[str, Any]] = []
    seen_doc_pg: set[tuple[str, int]] = set()

    def _add_doc_page(doc_id: str, pg0: int, role_hint: str) -> bool:
        if len(page_entries) >= max_pages or pg0 < 0 or (doc_id, pg0) in seen_doc_pg:
            return False
        entry = _build_page_entry(
            context.retriever,
            scope,
            doc_id,
            pg0,
            max_chars_per_page=max_chars_per_page,
        )
        if entry is not None:
            entry["section_header"] = entry.get("section_header") or role_hint
            seen_doc_pg.add((doc_id, pg0))
            page_entries.append(entry)
            return True
        return False

    # 1. Include all pages cited by the prior deterministic candidate + adjacent pages (p-1, p+1)
    snap = prior_ledger_snapshot if prior_ledger_snapshot is not None else context.ledger.snapshot()
    for ev in snap.evidence_records:
        if ev.document_id and ev.page is not None:
            pg0 = int(ev.page) - 1
            _add_doc_page(ev.document_id, pg0, "Cited Evidence")
            _add_doc_page(ev.document_id, pg0 + 1, "Adjacent Next Page")
            _add_doc_page(ev.document_id, pg0 - 1, "Adjacent Previous Page")

    # 2. Fill remaining budget with scoped retrieval candidates
    if len(page_entries) < max_pages:
        retrieved = _retrieve_candidate_pages(
            context.retriever,
            scope,
            question,
            max_pages=max_pages,
            max_chars_per_page=max_chars_per_page,
        )
        for cand in retrieved:
            key = (cand["document_id"], cand["page_0based"])
            if key not in seen_doc_pg and len(page_entries) < max_pages:
                seen_doc_pg.add(key)
                page_entries.append(cand)

    if not page_entries:
        diag["reason"] = "evidence_missing:no_refinement_pages"
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]))
        return ans, ver, diag

    # 3. Collect verified typed FinancialCell operands (WP4/WP8) for Strategy A/C grounding
    verified_operands: list[dict[str, Any]] = []
    cell_index = getattr(context.retriever, "cell_index", None)
    if cell_index is not None and hasattr(cell_index, "cells_for_document"):
        plan_periods = set(getattr(plan, "periods", ()) or ())
        for doc_id in target_docs[:4]:
            for cell in cell_index.cells_for_document(doc_id):
                if plan_periods and cell.fiscal_period not in plan_periods:
                    continue
                verified_operands.append(
                    {
                        "cell_id": cell.cell_id,
                        "metric": cell.canonical_metric,
                        "row_label": cell.row_label,
                        "value": str(cell.decimal_value),
                        "currency": cell.currency,
                        "scale": cell.scale,
                        "period": cell.fiscal_period,
                        "document_id": cell.document_id,
                        "page_1based": cell.page_0based + 1,
                    }
                )
                if len(verified_operands) >= 24:
                    break
            if len(verified_operands) >= 24:
                break
    diag["verified_operand_count"] = len(verified_operands)

    det_calcs = [
        {
            "operation": c.operation,
            "formula": c.formula,
            "result": str(c.result),
            "unit": c.unit,
            "period": c.fiscal_period,
        }
        for c in snap.calculations
    ]
    req_outputs = [
        o.description for o in getattr(plan, "required_outputs", ()) if getattr(o, "required", True)
    ] or [getattr(plan, "operation", "financial_answer")]
    pres = getattr(plan, "presentation", None)
    pres_dict = (
        {
            "decimal_places": pres.decimal_places,
            "scale": pres.scale,
            "unit": pres.unit,
            "format_kind": pres.format_kind,
        }
        if pres is not None
        else {}
    )
    tc = getattr(plan, "task_contract", None)
    tc_dict = (
        {
            "primary_operation": tc.primary_operation,
            "required_outputs": list(tc.required_outputs),
            "required_financial_metrics": list(tc.required_financial_metrics),
            "missing_information_policy": tc.missing_information_policy,
        }
        if tc is not None
        else None
    )
    model_id = str(getattr(llm_proposer, "model_id", "evidence-grounded-refiner"))

    parsed: dict[str, Any] | None = None
    decision = ""
    total_passes = 0
    max_total_passes = 1 + max(0, max_recovery_passes)
    while total_passes < max_total_passes:
        excerpts_payload = [
            {
                "document_id": c["document_id"],
                "page_1based": c["page_1based"],
                "section_header": c.get("section_header") or "Filing Body",
                "text": c["excerpt"],
            }
            for c in page_entries
        ]
        user_payload = build_financial_refinement_user_payload(
            question=question,
            authorized_issuer=company_name or scope.entity or "",
            filing_excerpts=excerpts_payload,
            candidate_answer=candidate_answer,
            deterministic_calculations=det_calcs,
            required_outputs=req_outputs,
            risk_signals=list(risk_signals),
            presentation_requirements=pres_dict,
            strategy=strategy,
            verified_operands=verified_operands or None,
            task_contract=tc_dict,
        )
        user_prompt = json.dumps(user_payload, ensure_ascii=False)
        prompt_tokens = count_tokens(sys_prompt) + count_tokens(user_prompt)

        if budget_tracker is not None and not budget_tracker.can_spend(prompt_tokens, 1200):
            diag["reason"] = "budget_exhausted:llm_usd_cap_reached"
            ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
            return ans, ver, diag

        diag["invoked"] = True
        total_passes += 1
        diag["passes"] = total_passes
        try:
            raw_response = llm_proposer(sys_prompt, user_prompt)
        except Exception as exc:
            diag["reason"] = f"llm_error:{type(exc).__name__}"
            ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
            return ans, ver, diag

        usage_info = getattr(llm_proposer, "last_usage", None) or {}
        diag["usage"] = dict(usage_info) if isinstance(usage_info, dict) else {}
        is_cache_hit = bool(usage_info.get("cache_hit", False)) if isinstance(usage_info, dict) else False
        actual_in_tok = (
            int(usage_info["prompt_tokens"])
            if isinstance(usage_info, dict) and isinstance(usage_info.get("prompt_tokens"), int) and usage_info["prompt_tokens"] > 0
            else prompt_tokens
        )
        output_tokens = (
            int(usage_info["completion_tokens"])
            if isinstance(usage_info, dict) and isinstance(usage_info.get("completion_tokens"), int) and usage_info["completion_tokens"] > 0
            else count_tokens(raw_response or "")
        )
        context.budget_tracker.llm_calls += 1
        context.budget_tracker.input_tokens += actual_in_tok
        context.budget_tracker.output_tokens += output_tokens
        if budget_tracker is not None:
            budget_tracker.record(actual_in_tok, output_tokens, cache_hit=is_cache_hit)

        parsed = _extract_json_payload(raw_response or "")
        if not isinstance(parsed, dict):
            diag["reason"] = "invalid_refinement_json"
            ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
            return ans, ver, diag

        decision = str(parsed.get("decision") or "").strip().upper()
        diag["decision"] = decision
        diag["requested_metric"] = parsed.get("requested_metric")
        diag["financial_basis"] = parsed.get("financial_basis")
        diag["scope"] = parsed.get("scope")
        diag["period"] = parsed.get("period")
        diag["verified_operand_ids"] = parsed.get("verified_operand_ids") or []
        diag["limitations"] = parsed.get("limitations") or []
        diag["missing_evidence"] = parsed.get("missing_evidence") or []

        # Bounded second recovery pass ONLY when specialist requests additional evidence & retrieval adds new pages
        if decision == "REQUEST_ADDITIONAL_EVIDENCE" and total_passes < max_total_passes:
            missing_queries = [str(m).strip() for m in (parsed.get("missing_evidence") or []) if str(m).strip()]
            if missing_queries:
                added_any = False
                extra_pages = _retrieve_followup_pages(
                    context.retriever,
                    scope,
                    target_docs=tuple(target_docs),
                    follow_up_queries=missing_queries[:3],
                    requested_pages=[],
                    already_seen=seen_doc_pg,
                    max_new_pages=4,
                    max_chars_per_page=max_chars_per_page,
                )
                for cand in extra_pages:
                    key = (cand["document_id"], cand["page_0based"])
                    if key not in seen_doc_pg:
                        seen_doc_pg.add(key)
                        page_entries.append(cand)
                        added_any = True
                if added_any:
                    continue
        break

    assert parsed is not None
    if decision == "KEEP":
        diag["reason"] = "model_kept_deterministic_candidate"
        if candidate_verification is not None:
            return candidate_answer, candidate_verification, diag
        ans, ver = _abstain_result(context=context, reason="keep_without_candidate", model_id=model_id)
        return ans, ver, diag

    if decision not in {"REFINE", "WITHHOLD_UNSUPPORTED_CLAIM"}:
        diag["reason"] = f"refinement_decision:{decision or 'unknown'}"
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
        return ans, ver, diag

    raw_claims = parsed.get("proposed_claims")
    if not isinstance(raw_claims, list) or not raw_claims:
        diag["reason"] = "refinement_no_proposed_claims"
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
        return ans, ver, diag

    # Normalize proposed_claims to _verify_proposed_claims schema
    norm_claims: list[dict[str, Any]] = []
    for rc in raw_claims:
        if not isinstance(rc, dict):
            continue
        norm_claims.append(
            {
                "statement": str(rc.get("statement") or "").strip(),
                "verbatim_quote": str(rc.get("verbatim_quote") or rc.get("quote") or "").strip(),
                "document_id": str(rc.get("document_id") or "").strip(),
                "page_1based": rc.get("page_1based") or rc.get("page"),
                "formula_steps": rc.get("formula_steps") or [],
            }
        )

    page_lookup = {(c["document_id"], c["page_1based"]): c for c in page_entries}
    v_items, d_reasons, _ = _verify_proposed_claims(
        raw_claims=norm_claims,
        question=question,
        scope=scope,
        page_lookup=page_lookup,
        retriever=context.retriever,
    )
    prim_concl = str(parsed.get("primary_conclusion") or "").strip()
    if _unsupported_current_transaction(question, prim_concl, v_items):
        diag["reason"] = "refinement_rejected:unsupported_current_transaction"
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
        return ans, ver, diag

    if not v_items:
        diag["reason"] = "refinement_rejected:no_verified_claims"
        diag["dropped_reasons"] = list(d_reasons)
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
        return ans, ver, diag

    # Post-render conclusion verification (sign, period, absent year, scope, line-item, proxy, causal, multi-part)
    post_audit = verify_rendered_conclusion(
        question=question,
        claims=[
            PostRenderClaimInput(
                statement=vi.statement,
                verbatim_quote=vi.verbatim_quote,
                full_page_text=vi.full_page_text,
                document_id=vi.document_id,
                page_1based=vi.page_0based + 1,
                fiscal_period=vi.fiscal_period,
                formula=vi.formula,
                calc_result=vi.calc_result,
                scope_label=vi.scope_label,
                operands=vi.operands,
            )
            for vi in v_items
        ],
        summary=prim_concl,
        prior_drop_reasons=d_reasons,
    )
    rejected_set = set(post_audit.rejected_claim_indices)
    surviving_v_items = [vi for idx, vi in enumerate(v_items) if idx not in rejected_set]
    safe_prim_concl = post_audit.safe_summary if (post_audit.safe_summary and not rejected_set) else ""

    if not surviving_v_items:
        diag["reason"] = "refinement_rejected:post_render_audit"
        diag["dropped_reasons"] = list(d_reasons)
        ans, ver = _abstain_result(context=context, reason=str(diag["reason"]), model_id=model_id)
        return ans, ver, diag

    # Register verified refinement evidence & claims into the isolated ledger
    get_sha = getattr(context.retriever, "get_document_sha256", None)
    issuer_label = company_name or scope.entity
    ledger_req_id = getattr(context.ledger, "request_id", None) or context.request_id
    citation_ids: list[str] = []
    claim_assessments: list[ClaimAssessment] = []
    rendered_lines: list[str] = []

    for idx, vi in enumerate(surviving_v_items, start=1):
        ch = vi.chunk
        doc_hash = get_sha(vi.document_id) if callable(get_sha) else None
        ev_rec = EvidenceRecord.from_source(
            request_id=ledger_req_id,
            source_type=EvidenceSourceType.TEXT_EVIDENCE,
            document_id=vi.document_id,
            chunk_id=vi.chunk_id,
            page=vi.page_0based + 1,
            pdf_sha256=doc_hash,
            page_text_span=vi.page_span,
            form_type=ch.get("doc_type"),
            section=ch.get("section") or "Filing Body",
            filing_date=ch.get("filing_date"),
            company=ch.get("company") or issuer_label,
            fiscal_period=vi.fiscal_period if vi.fiscal_period != "UNSPECIFIED" else None,
            source_url=ch.get("source_url"),
            raw_value=vi.verbatim_quote,
            metric="evidence_grounded_refinement",
            discovered_by=("evidence_grounded_refinement",),
        )
        ev_id = context.ledger.add_evidence(ev_rec).evidence_id
        citation_ids.append(ev_id)
        stmt = f"{vi.statement.rstrip()} [Source {idx}]"
        rendered_lines.append(stmt)
        cid = f"refine_claim_{idx}"
        context.ledger.add_claim(
            GeneratedClaim(
                claim_id=cid,
                request_id=ledger_req_id,
                claim_text=stmt,
                claim_type="calculation" if vi.formula else "qualitative",
                supporting_evidence_ids=(ev_id,),
                cited_evidence_ids=(ev_id,),
                verification_status=ClaimStatus.SUPPORTED,
            )
        )
        claim_assessments.append(
            ClaimAssessment(
                claim_id=cid,
                claim_type="calculation" if vi.formula else "qualitative",
                statement=stmt,
                status=ClaimStatus.SUPPORTED,
                citation_status=CitationStatus.VALID,
                citations=(idx,),
                evidence_ids=(ev_id,),
                supporting_evidence_ids=(ev_id,),
                reason_codes=("verified_evidence_grounded_refinement",),
            )
        )

    # Prepend verified primary conclusion when it does not introduce ungrounded numbers
    if safe_prim_concl and not any(safe_prim_concl.casefold() in ln.casefold() for ln in rendered_lines):
        prim_nums = _extract_decimal_tokens(safe_prim_concl)
        verified_num_pool = _extract_decimal_tokens(
            " ".join(vi.statement + " " + vi.verbatim_quote for vi in surviving_v_items)
        )
        if not prim_nums or prim_nums.issubset(verified_num_pool):
            all_cit_tags = " ".join(f"[Source {i}]" for i in range(1, len(citation_ids) + 1))
            lead_stmt = f"{safe_prim_concl.rstrip()} {all_cit_tags}"
            rendered_lines.insert(0, lead_stmt)
            lead_cid = "refine_claim_0"
            sorted_cits = tuple(sorted(set(citation_ids)))
            context.ledger.add_claim(
                GeneratedClaim(
                    claim_id=lead_cid,
                    request_id=ledger_req_id,
                    claim_text=lead_stmt,
                    claim_type="qualitative",
                    supporting_evidence_ids=sorted_cits,
                    cited_evidence_ids=sorted_cits,
                    verification_status=ClaimStatus.SUPPORTED,
                )
            )
            claim_assessments.insert(
                0,
                ClaimAssessment(
                    claim_id=lead_cid,
                    claim_type="qualitative",
                    statement=lead_stmt,
                    status=ClaimStatus.SUPPORTED,
                    citation_status=CitationStatus.VALID,
                    citations=tuple(range(1, len(citation_ids) + 1)),
                    evidence_ids=sorted_cits,
                    supporting_evidence_ids=sorted_cits,
                    reason_codes=("verified_refinement_primary_conclusion",),
                ),
            )

    disp, final_reason_codes = resolve_unified_disposition(
        supported_claim_count=len(claim_assessments),
        drop_reasons=d_reasons,
        post_render_audit=post_audit,
        verified_reason="evidence_grounded_refinement_verified",
    )
    final_answer = _normalize_punct("\n".join(rendered_lines))
    verification = VerificationResult(
        disposition=disp,
        claims=tuple(claim_assessments),
        reason_codes=final_reason_codes,
        valid_citation_count=len(citation_ids),
        invalid_citation_count=0,
        supported_claim_count=len(claim_assessments),
        partial_claim_count=0,
        unsupported_claim_count=0,
        contradicted_claim_count=0,
        unverifiable_claim_count=0,
    )
    context.ledger.add_verification(verification, verifier_id="evidence-grounded-refiner", verifier_version="1")
    context.margin_citations = tuple(citation_ids)
    context.generation = AnswerGenerationResult(
        answer=final_answer,
        model_id=model_id,
        prompt_version=REFINEMENT_PROMPT_VERSION,
        latency_ms=0.0,
    )
    diag["dropped_reasons"] = list(d_reasons)
    diag["verified_claims_count"] = len(claim_assessments)
    diag["disposition"] = disp.value
    return final_answer, verification, diag
