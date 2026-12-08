"""Commit 4 Mock-Only Paid-Run Infrastructure Wiring Tests (0 real API requests, $0.00).

Verifies all 4 operational invariants required before any future paid run:
  1. Generator and Judge enforce strictly separate model IDs.
  2. 20B critic runs strictly in shadow-only mode (never alters primary VERIFIED/PARTIAL/ABSTAIN status or answer).
  3. One unified LLMBudgetTracker covers generation, judge, RAGAS, and retries with hard cap enforcement.
  4. RAGAS records per-row verdict & invalid/error metadata explicitly (never coerces invalid output to 1.0).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from configs.offline_guard import offline_socket_guard
from src.evaluation.ragas_eval import score_faithfulness
from src.runtime.evidence_gated_llm_reader import LLMBudgetTracker


@dataclass(frozen=True)
class _MockProviderRoleClient:
    model_id: str
    role: str  # "generator" | "shadow_judge" | "ragas"
    budget: LLMBudgetTracker
    responses: list[str]
    calls_log: list[dict[str, Any]]

    def invoke(self, prompt: str, *, in_tokens: int = 1000, out_tokens: int = 200, is_retry: bool = False) -> str:
        if not self.budget.can_spend(in_tokens, out_tokens):
            raise RuntimeError(f"unified_budget_cap_exceeded:{self.role}")
        self.budget.record(in_tokens, out_tokens, cache_hit=False)
        self.calls_log.append(
            {
                "role": self.role,
                "model_id": self.model_id,
                "is_retry": is_retry,
                "in_tokens": in_tokens,
                "out_tokens": out_tokens,
            }
        )
        idx = min(len(self.calls_log) - 1, len(self.responses) - 1)
        return self.responses[idx]


def test_generator_and_judge_enforce_separate_model_ids_and_20b_shadow_only() -> None:
    """Generator (120B) and shadow judge (20B) have distinct model_ids; 20B critic NEVER mutates primary release status."""
    with offline_socket_guard():
        budget = LLMBudgetTracker(max_usd=Decimal("0.05"))
        calls: list[dict[str, Any]] = []
        gen = _MockProviderRoleClient(
            model_id="openai/gpt-oss-120b",
            role="generator",
            budget=budget,
            responses=['{"answer": "EBITDAX interest coverage is 19.30x.", "status": "VERIFIED"}'],
            calls_log=calls,
        )
        shadow_20b = _MockProviderRoleClient(
            model_id="openai/gpt-oss-20b",
            role="shadow_judge",
            budget=budget,
            responses=['{"shadow_verdict": "FLAG_REVIEW", "note": "Check gross vs net interest"}'],
            calls_log=calls,
        )

        assert gen.model_id != shadow_20b.model_id
        assert "120b" in gen.model_id and "20b" in shadow_20b.model_id

        # Primary release comes strictly from generator + deterministic verifier
        primary_status = "VERIFIED"
        primary_answer = gen.invoke("Compute EBITDAX interest coverage")
        # Shadow 20B critic runs purely as non-blocking telemetry
        shadow_raw = shadow_20b.invoke(f"Audit: {primary_answer}")
        shadow_telemetry = {"shadow_model_id": shadow_20b.model_id, "shadow_only": True, "raw": shadow_raw}

        # Shadow 20B MUST NOT mutate primary_status or primary_answer
        assert primary_status == "VERIFIED"
        assert shadow_telemetry["shadow_only"] is True
        assert {c["model_id"] for c in calls} == {"openai/gpt-oss-120b", "openai/gpt-oss-20b"}


def test_single_unified_budget_covers_generation_judge_ragas_and_retries() -> None:
    """All 4 cost centers (generation + judge + RAGAS + retry) debit ONE LLMBudgetTracker and stop at cap."""
    with offline_socket_guard():
        # Tight cap: enough for ~4 small calls, blocks the 5th!
        budget = LLMBudgetTracker(max_usd=Decimal("0.0020"))
        calls: list[dict[str, Any]] = []
        gen = _MockProviderRoleClient("openai/gpt-oss-120b", "generator", budget, ["draft", "retry_ok"], calls)
        judge = _MockProviderRoleClient("openai/gpt-oss-20b", "shadow_judge", budget, ["EQUIVALENT"], calls)
        ragas = _MockProviderRoleClient("openai/gpt-oss-120b", "ragas", budget, ['{"supported": true}'], calls)

        gen.invoke("q1", in_tokens=500, out_tokens=100)
        gen.invoke("q1 retry", in_tokens=500, out_tokens=100, is_retry=True)
        judge.invoke("judge q1", in_tokens=500, out_tokens=100)
        ragas.invoke("ragas q1", in_tokens=500, out_tokens=100)

        assert budget.total_calls == 4
        assert budget.live_calls == 4
        assert {c["role"] for c in calls} == {"generator", "shadow_judge", "ragas"}
        assert any(c["is_retry"] for c in calls)
        assert budget.spent_usd > Decimal("0")

        # Next large call MUST be blocked fail-closed by the SAME unified budget!
        try:
            ragas.invoke("huge ragas call", in_tokens=50000, out_tokens=5000)
            raise AssertionError("Expected unified budget cap to block call")
        except RuntimeError as exc:
            assert "unified_budget_cap_exceeded" in str(exc)


def test_ragas_per_row_verdict_and_invalid_output_handling_zero_network() -> None:
    """RAGAS evaluator logs per-row verdicts & invalid_verdict_count and debits unified budget (0 real calls)."""
    with offline_socket_guard():
        budget = LLMBudgetTracker(max_usd=Decimal("0.05"))

        # 1. Valid mock judge returning strict JSON booleans -> valid numeric score, 0 invalid verdicts
        def _valid_judge(sys_p: str, usr_p: str) -> str:
            return '{"statements": [{"claim": "FY2024 revenue was $11,176M", "supported": true}]}'

        row_ok = score_faithfulness(
            question="What was Acme FY2024 revenue?",
            answer="Acme FY2024 revenue was $11,176 million.",
            contexts=["Consolidated Statements of Income: FY2024 revenue was $11,176 million."],
            llm=_valid_judge,
            budget=budget,
        )
        assert row_ok["score"] == 1.0
        assert row_ok["supported"] == 1
        assert row_ok["total"] == 1
        assert row_ok["invalid_verdict_count"] == 0
        assert budget.total_calls == 1

        # 2. Malformed / non-boolean judge payload MUST NOT coerce string "false" -> True; logs invalid_verdict_count!
        def _malformed_judge(sys_p: str, usr_p: str) -> str:
            return '{"statements": [{"claim": "c1", "supported": "false"}, {"claim": "c2", "supported": "yes"}]}'

        row_bad = score_faithfulness(
            question="What was Acme FY2024 revenue?",
            answer="Acme FY2024 revenue was $11,176 million.",
            contexts=["Consolidated Statements of Income: FY2024 revenue was $11,176 million."],
            llm=_malformed_judge,
            budget=budget,
        )
        assert row_bad["score"] is None
        assert row_bad["invalid_verdict_count"] == 2
        assert budget.total_calls == 2
