"""Task-completion-first candidate arbitration (WP9 Problem C).

Evaluates competing execution branches (deterministic operation engine,
capability ops, specialist graph, disclosure reader, evidence-gated LLM reader,
and offline recovery) by source-policy compliance, complete required-output
coverage, source-linked calculations, and unsupported-claim minimization rather
than raw internal disposition rank alone.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field


class CandidateAssessment(BaseModel):
    """Comparable assessment of one candidate execution branch (WP6 F.6 13-tier arbitration)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate_id: str = Field(min_length=1)
    reader_name: str = Field(min_length=1)
    disposition: str = Field(min_length=1)
    source_policy_compliant: bool = True
    unresolved_contradictions: int = Field(default=0, ge=0)
    metric_correct: bool = True
    period_correct: bool = True
    scope_correct: bool = True
    basis_compatible: bool = True
    required_outputs_total: int = Field(default=1, ge=0)
    required_outputs_covered: int = Field(default=0, ge=0)
    supported_fact_count: int = Field(default=0, ge=0)
    verified_calculation_count: int = Field(default=0, ge=0)
    requires_calculation: bool = False
    has_terminal_calculation: bool = False
    unsupported_claim_count: int = Field(default=0, ge=0)
    citations_reopened: bool = True
    appropriate_uncertainty: bool = True
    direct_primary_conclusion: bool = True
    is_deterministic: bool = True

    @property
    def is_eligible(self) -> bool:
        return (
            self.source_policy_compliant
            and self.unresolved_contradictions == 0
            and self.disposition in {"VERIFIED", "PARTIAL"}
        )

    @property
    def is_complete(self) -> bool:
        if not self.is_eligible:
            return False
        if not (self.metric_correct and self.period_correct and self.scope_correct and self.basis_compatible):
            return False
        if self.required_outputs_total > 0 and self.required_outputs_covered < self.required_outputs_total:
            return False
        if self.requires_calculation and not self.has_terminal_calculation:
            return False
        return self.unsupported_claim_count == 0

    def rank_key(self) -> tuple[int, ...]:
        """WP6 F.6 strict 13-tier priority ordering:
        1. Source-policy compliance & zero unresolved contradictions (eligible)
        2. Financial metric correctness
        3. Fiscal-period correctness
        4. Reporting-scope correctness
        5. Accounting-basis compatibility
        6. Fully supported complete required outputs
        7. Greater complete requirement coverage
        8. Accurate source-linked terminal calculation when required
        9. Fewer unsupported claims & claim-level evidence coverage
        10. Citation and page reopening
        11. Appropriate uncertainty & higher disposition (VERIFIED > PARTIAL)
        12. Directness and clarity of primary conclusion
        13. Simpler deterministic branch when financially equivalent (tie-break: verified facts/calcs)
        """
        disp_score = {"VERIFIED": 2, "PARTIAL": 1}.get(self.disposition, 0)
        return (
            1 if self.is_eligible else 0,
            1 if self.metric_correct else 0,
            1 if self.period_correct else 0,
            1 if self.scope_correct else 0,
            1 if self.basis_compatible else 0,
            1 if self.is_complete else 0,
            self.required_outputs_covered,
            1 if (not self.requires_calculation or self.has_terminal_calculation) else 0,
            -self.unsupported_claim_count,
            1 if self.citations_reopened else 0,
            disp_score,
            1 if self.appropriate_uncertainty else 0,
            1 if self.direct_primary_conclusion else 0,
            1 if self.is_deterministic else 0,
            self.verified_calculation_count + self.supported_fact_count,
        )


def arbitrate_candidates(candidates: Sequence[CandidateAssessment]) -> CandidateAssessment | None:
    """Select the highest-priority candidate under the WP9 arbitration policy."""
    if not candidates:
        return None
    return max((c for c in candidates if c.is_eligible), key=lambda c: c.rank_key(), default=None)
