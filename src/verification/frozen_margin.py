"""Verify frozen SEC row locators and record the released claims in the request ledger."""

import re
from time import perf_counter
from collections import defaultdict
from decimal import Decimal

from src.decision.models import CoverageStatus, DecisionAction, DecisionResult, EvidenceCoverage, EvidenceFinding
from src.generation.answer_generator import AnswerGenerationResult
from src.verification.response_policy import INSUFFICIENT_EVIDENCE_ANSWER
from src.ingestion.statement_blocks import statement_rows
from src.ledger.models import DerivedCalculation, EvidenceRecord, EvidenceSourceType, GeneratedClaim
from src.verification.models import CitationStatus, ClaimAssessment, ClaimStatus, ResponseDisposition, VerificationResult


def verify_frozen_margin(context, proposal, candidates, scope):
    started = perf_counter()
    chunks = {c["chunk_id"]: c for c in candidates if scope.contains(c)}
    pages = defaultdict(list)
    for c in chunks.values():
        pages[(c.get("document_id") or c["doc_name"], c["page_number"])].append(c)

    def present(loc):
        ch = chunks.get(loc["chunk_id"])
        if ch is None or (ch.get("document_id") or ch["doc_name"], ch["page_number"]) != (loc["document_id"], loc["page"]):
            return False
        span = loc["quoted_span"]
        if "line_index" in loc:
            lines = ch["text"].splitlines()
            return 0 <= loc["line_index"] < len(lines) and span == lines[loc["line_index"]].strip()
        return bool(span) and " ".join(span.split()) in " ".join(ch["text"].split())

    sources = proposal.get("sources", [])
    valid = bool(sources) and all(present(s) for s in sources)
    operand_values = []
    for s in sources:
        if s.get("header"):
            valid &= present(s["header"])
        values = []
        for cell in s.get("cells", ()):
            _, rows = statement_rows(pages[cell["document_id"], cell["page"]])
            valid &= any(r.cell(cell["year"]) == cell for r in rows)
            values.append(Decimal(cell["value"]))
        if s["role"] in {"prior_value", "current_value"}:
            expected = proposal[s["role"]]
            if len(values) not in (1, 2) or (len(values) == 2 and values[1] == 0):
                valid = False
                continue
            calculated = values[0] / values[1] if len(values) == 2 else values[0]
            valid &= calculated == Decimal(expected["raw_value"])
            operand_values.append(calculated if len(values) == 2 else calculated / 100)
    if operand_values:
        valid &= len(operand_values) == 2 and (operand_values[1] - operand_values[0]) * 100 == Decimal(proposal["change"]["delta_pp_exact"])

    status = ResponseDisposition(proposal["status"]) if valid else ResponseDisposition.ABSTAIN
    answer = proposal["answer"] if valid else INSUFFICIENT_EVIDENCE_ANSWER
    citation_ids, claims, proof_ids, operand_ids = [], [], [], []
    context.register_plan()
    for s in (sources if valid else []):
        ids = []
        for loc in s.get("cells") or [s]:
            ch = chunks[loc["chunk_id"]]
            table = "column" in loc
            record = EvidenceRecord.from_source(
                request_id=context.request_id, source_type=EvidenceSourceType.TABLE_EVIDENCE if table else EvidenceSourceType.TEXT_EVIDENCE,
                document_id=loc["document_id"], chunk_id=loc["chunk_id"], page=loc["page"]+1,
                form_type=ch.get("doc_type"), section=ch.get("section"), filing_date=ch.get("filing_date"),
                company=ch.get("company") or scope.entity, source_url=ch.get("source_url"),
                table_row=loc.get("line_index") if table else None, table_column=loc.get("column"),
                unit=loc.get("unit"), original_scale=loc.get("scale"), table_title=loc.get("table_title"),
                row_label=loc.get("label"), raw_value=loc.get("raw_value", loc["quoted_span"]),
                normalized_value=loc.get("value"), fiscal_period=f"FY{loc['year']}" if table else None,
                metric=loc.get("label", s["role"]), discovered_by=("frozen_margin_reader",))
            ids.append(context.ledger.add_evidence(record).evidence_id)
            header = loc.get("header")
            if header:
                record = EvidenceRecord.from_source(request_id=context.request_id, source_type=EvidenceSourceType.TEXT_EVIDENCE,
                    document_id=header["document_id"], chunk_id=header["chunk_id"], page=header["page"]+1,
                    raw_value=header["quoted_span"], metric="period_header", source_url=chunks[header["chunk_id"]].get("source_url"))
                ids.append(context.ledger.add_evidence(record).evidence_id)
        citation_ids.append(ids[0])
        proof_ids.append(tuple(dict.fromkeys(ids)))
        if s["role"] in {"prior_value", "current_value"}:
            operand_ids.extend(x for x in ids if context.ledger.evidence(x).table_column is not None)
    derived_id = None
    if valid and operand_ids:
        values = tuple(context.ledger.evidence(e).normalized_value for e in operand_ids)
        calc = DerivedCalculation.create(request_id=context.request_id, operation="margin_change",
            formula="current_percent - prior_percent" if len(values) == 2 else "100 * (current_income/current_sales - prior_income/prior_sales)",
            input_evidence_ids=tuple(operand_ids), normalized_inputs=values,
            result=Decimal(proposal["change"]["delta_pp_exact"]), metric_id=proposal["metric_id"], company=scope.entity,
            fiscal_period=proposal["current_period"], unit="pp", rounding_policy="exact_decimal", validation_status="VALID")
        derived_id = context.ledger.add_calculation(calc).evidence_id
        context.calculations.append(calc)
    for line in answer.splitlines() if valid else ():
        refs = tuple(dict.fromkeys(int(n) for n in re.findall(r"\[Source (\d+)\]", line)))
        if not refs:
            continue
        ids = tuple(dict.fromkeys(e for n in refs for e in proof_ids[n-1]))
        calc_claim = derived_id and 1 in refs and 2 in refs and operand_ids
        support = ids
        claim_type = "calculation" if calc_claim else "qualitative"
        record = GeneratedClaim.create(request_id=context.request_id, claim_text=line, claim_type=claim_type,
            cited_evidence_ids=ids, supporting_evidence_ids=support,
            calculation_id=context.calculations[-1].calculation_id if calc_claim else None)
        context.ledger.add_claim(record)
        claims.append(ClaimAssessment(claim_id=record.claim_id, statement=line, claim_type=claim_type,
            status=ClaimStatus.SUPPORTED, citation_status=CitationStatus.VALID, citations=refs,
            evidence_ids=ids, supporting_evidence_ids=tuple(support)))
    reason = proposal.get("first_stop_stage", "missing_operand") if valid or not sources else "locator_verification_failed"
    verification = VerificationResult(disposition=status, claims=tuple(claims), reason_codes=(reason,),
        valid_citation_count=len(citation_ids), invalid_citation_count=0 if valid else len(sources),
        supported_claim_count=len(claims), partial_claim_count=0, unsupported_claim_count=0,
        contradicted_claim_count=0, unverifiable_claim_count=0)
    context.ledger.add_verification(verification, verifier_id="frozen-margin-source-verifier", verifier_version="2")
    context.margin_citations = tuple(citation_ids)
    context.coverage = EvidenceCoverage(requirements=context.requirements,
        findings=tuple(EvidenceFinding(requirement_id=req.requirement_id, entity_id=req.entity_id, metric_id=req.metric_id,
            period=req.period, status=CoverageStatus.FOUND if valid else CoverageStatus.MISSING,
            evidence_ids=tuple(s["chunk_id"] for s in sources) if valid else ())
            for req in context.requirements.evidence), sufficient=status == ResponseDisposition.VERIFIED,
        operation_gaps=() if status == ResponseDisposition.VERIFIED else (reason,))
    context.decision = DecisionResult(action=DecisionAction.ANSWER if valid else DecisionAction.ABSTAIN,
        reason_code=reason, coverage=context.coverage, rationale=reason)
    context.generation = AnswerGenerationResult(answer=answer, model_id="deterministic-frozen-margin",
                                               latency_ms=(perf_counter()-started)*1000)
    return answer, verification
