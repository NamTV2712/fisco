"""Observable pre-scoring financial-quality risk assessment for selective Groq refinement (WP6 F.3).

Evaluates a deterministic candidate answer using strictly runtime-observable financial quality
and evidence signals. Never inspects benchmark IDs, reference answers, gold pages, or scorer
verdicts. Simple, unambiguous, fully evidenced numerical answers remain 100% deterministic.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.decision.financial_question_plan import FinancialQuestionPlan
from src.ledger.models import EvidenceSourceType
from src.verification.models import ClaimStatus, ResponseDisposition, VerificationResult


class FinancialRiskAssessment(BaseModel):
    """Pre-scoring risk evaluation deciding whether evidence-grounded refinement is warranted."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    should_refine: bool
    risk_signals: tuple[str, ...] = ()
    priority_score: int = Field(default=0, ge=0)
    summary: str = ""


_BASIS_AMBIGUITY_RE = re.compile(
    r"\b(?:adjusted\s+operational|constant[- ]currency|non-comparable|proxy\s+convention|"
    r"tangible\s+book\s+value|carrying-value\s+proxy|incurred\s+costs?\s+are\s+distinct|"
    r"separate(?:ly)?\s+disclosed\s+non-comparable\s+basis)\b",
    re.I,
)
_CHRONOLOGY_CUE_RE = re.compile(
    r"\b(?:spinning\s+off|spin[- ]?off|divest(?:ing|iture)|post-completion\s+separation)\b",
    re.I,
)
_EXPLANATION_QUESTION_RE = re.compile(
    r"\b(?:why\b|what\s+drove|drivers?\s+of|nature\s*(?:&|and)\s*purpose|explain\s+why|management\s+explan)\b",
    re.I,
)
_CONDITIONAL_NON_APPLICABILITY_CLAUSE_RE = re.compile(
    r"\bif\b[^.?!]{0,160}\b(?:not\s+(?:a\s+)?(?:useful|relevant|applicable|meaningful)|"
    r"irrelevant|inapplicable)\b[^.?!]{0,180}(?:[.?!]|$)",
    re.I,
)
_RAW_CELL_LEAD_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9 ,&/'()-]{2,80}\s*\((?:FY\d{4}|Q[1-4]\s+FY\d{4})\):\s*\$?\s*[\d,.()-]+\s*\((?:USD|EUR|GBP|%)",
    re.I,
)


def assess_financial_answer_risk(
    *,
    question: str,
    plan: FinancialQuestionPlan,
    answer: str,
    verification: VerificationResult | None,
    evidence_records: Sequence[Any] = (),
    multipart_gap: bool = False,
) -> FinancialRiskAssessment:
    """Assess observable financial-quality uncertainty prior to releasing an answer."""
    signals: list[str] = []
    q_low = (question or "").casefold()
    ans = (answer or "").strip()
    ans_low = ans.casefold()
    disp = verification.disposition if verification is not None else ResponseDisposition.ABSTAIN

    # 1. Incomplete / non-VERIFIED disposition or multipart gap
    if disp != ResponseDisposition.VERIFIED:
        signals.append(f"non_verified_disposition:{disp.value.lower()}")
    if multipart_gap:
        signals.append("missing_required_output")

    # 2. Check for unsupported / contradicted claims
    if verification is not None:
        if verification.contradicted_claim_count > 0:
            signals.append("contradicted_claim_present")
        if verification.unsupported_claim_count > 0:
            signals.append("unsupported_claim_present")
        supported_claims = [c for c in verification.claims if c.status == ClaimStatus.SUPPORTED]
    else:
        supported_claims = []

    # 3. Potential primary-conclusion vs serialized-answer mismatch (raw cell line first)
    first_line = ans.splitlines()[0].strip() if ans else ""
    if first_line and _RAW_CELL_LEAD_RE.match(first_line):
        signals.append("potential_primary_conclusion_mismatch")

    # 4. Ambiguous financial measure flagged by question compiler
    if plan.ambiguity:
        signals.append("ambiguous_financial_measure")

    # 5. Multiple plausible accounting / currency / valuation bases
    if _BASIS_AMBIGUITY_RE.search(ans):
        signals.append("multiple_plausible_accounting_bases")

    # 6. Missing intervening historical period disclosed in limitations
    if "missing intervening fiscal year" in ans_low:
        signals.append("missing_historical_comparison")

    # 7. Ambiguous geographic scope on count/store comparisons without explicit scope in question
    if (
        plan.operation == "store_count_change"
        and "domestic" not in q_low
        and "international" not in q_low
        and "consolidated" not in q_low
    ):
        signals.append("ambiguous_scope")

    # 8. Unresolved or subtle transaction chronology (completed historical vs ongoing)
    if plan.operation == "transaction_status" or (
        _CHRONOLOGY_CUE_RE.search(q_low) and "completed" in ans_low and "separation" in ans_low
    ):
        signals.append("unresolved_transaction_chronology")

    # 9. Missing management explanation when core question genuinely asks for drivers/purpose/explanation
    # Strip conditional metric-applicability boilerplate ("If X is not a useful or relevant metric..., explain why.")
    # so clean VERIFIED numerical calculations do not trigger wasted Groq refinement passes.
    core_q_low = _CONDITIONAL_NON_APPLICABILITY_CLAUSE_RE.sub(" ", q_low)
    has_text_ev = any(
        getattr(rec, "source_type", None) == EvidenceSourceType.TEXT_EVIDENCE
        or getattr(rec, "retrieval_method", "") == "structured_narrative_evidence"
        for rec in evidence_records
    )
    if _EXPLANATION_QUESTION_RE.search(core_q_low) and not has_text_ev and disp == ResponseDisposition.VERIFIED:
        signals.append("missing_management_explanation")

    # 10. Weakly supported qualitative conclusion (short single-claim qualitative answer with no numeric calc)
    if (
        disp == ResponseDisposition.VERIFIED
        and plan.operation_category in {"explanation", "assessment", "non_applicability"}
        and len(supported_claims) == 1
        and len(ans) < 120
    ):
        signals.append("weakly_supported_qualitative_conclusion")

    dedup_signals = tuple(dict.fromkeys(signals))

    # Selective production trigger: invoke Groq refinement for non-verified/multipart/contradicted answers,
    # missing explanations, or genuinely ambiguous/chronological/cross-basis financial interpretations.
    # Purely clean deterministic numerical lookups/calculations stay 100% deterministic ($0 Groq)!
    high_value_triggers = {
        "missing_required_output",
        "contradicted_claim_present",
        "unsupported_claim_present",
        "missing_management_explanation",
        "unresolved_transaction_chronology",
        "potential_primary_conclusion_mismatch",
        "weakly_supported_qualitative_conclusion",
    }
    should_refine = bool(
        any(s.startswith("non_verified_disposition:") for s in dedup_signals)
        or any(s in high_value_triggers for s in dedup_signals)
        or (len(dedup_signals) >= 2 and "ambiguous_financial_measure" in dedup_signals)
    )
    priority = len(dedup_signals) + (2 if any(s.startswith("non_verified_disposition:") for s in dedup_signals) else 0)
    summary = (
        f"Detected {len(dedup_signals)} financial risk signal(s): {', '.join(dedup_signals)}."
        if dedup_signals
        else "No material financial uncertainty signals detected; deterministic answer is clean."
    )
    return FinancialRiskAssessment(
        should_refine=should_refine,
        risk_signals=dedup_signals,
        priority_score=priority,
        summary=summary,
    )
