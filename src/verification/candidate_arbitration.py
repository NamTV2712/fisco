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
    """Comparable assessment of one candidate execution branch."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    candidate_id: str = Field(min_length=1)
    reader_name: str = Field(min_length=1)
    disposition: str = Field(min_length=1)
    source_policy_compliant: bool = True
    unresolved_contradictions: int = Field(default=0, ge=0)
    required_outputs_total: int = Field(default=1, ge=0)
    required_outputs_covered: int = Field(default=0, ge=0)
    supported_fact_count: int = Field(default=0, ge=0)
    verified_calculation_count: int = Field(default=0, ge=0)
    requires_calculation: bool = False
    has_terminal_calculation: bool = False
    unsupported_claim_count: int = Field(default=0, ge=0)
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
        if self.required_outputs_total > 0 and self.required_outputs_covered < self.required_outputs_total:
            return False
        if self.requires_calculation and not self.has_terminal_calculation:
            return False
        return self.unsupported_claim_count == 0

    def rank_key(self) -> tuple[int, int, int, int, int, int, int, int]:
        """WP9 strict priority ordering:
        1. Source-policy compliance & zero unresolved contradictions (eligible)
        2. Fully supported complete required outputs
        3. Greater complete requirement coverage
        4. Accurate source-linked terminal calculation when required
        5. Fewer unsupported claims
        6. Higher disposition (VERIFIED > PARTIAL)
        7. Simpler deterministic branch when otherwise equivalent
        8. More verified supporting facts / calculations
        """
        disp_score = {"VERIFIED": 2, "PARTIAL": 1}.get(self.disposition, 0)
        return (
            1 if self.is_eligible else 0,
            1 if self.is_complete else 0,
            self.required_outputs_covered,
            1 if (not self.requires_calculation or self.has_terminal_calculation) else 0,
            -self.unsupported_claim_count,
            disp_score,
            1 if self.is_deterministic else 0,
            self.verified_calculation_count + self.supported_fact_count,
        )


def arbitrate_candidates(candidates: Sequence[CandidateAssessment]) -> CandidateAssessment | None:
    """Select the highest-priority candidate under the WP9 arbitration policy."""
    if not candidates:
        return None
    eligible = [c for c in candidates if c.source_policy_compliant and c.unresolved_contradictions == 0]
    pool = eligible if eligible else list(candidates)
    return max(pool, key=lambda c: c.rank_key())
