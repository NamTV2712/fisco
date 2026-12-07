"""Offline unit tests for exact mathematical RAGAS 4-metric evaluator (M27)."""

from __future__ import annotations

import json
from decimal import Decimal

from src.evaluation.ragas_eval import (
    average_precision_at_k,
    cosine_similarity,
    score_answer_relevancy,
    score_context_precision,
    score_context_recall,
    score_faithfulness,
    summarize_ragas,
)
from src.runtime.evidence_gated_llm_reader import LLMBudgetTracker


def test_average_precision_and_cosine_math() -> None:
    assert average_precision_at_k([True, False, True]) == (1.0 + 2 / 3) / 2
    assert average_precision_at_k([True, True]) == 1.0
    assert average_precision_at_k([False, False]) == 0.0
    assert round(cosine_similarity([1.0, 0.0], [1.0, 0.0]), 4) == 1.0
    assert round(cosine_similarity([1.0, 0.0], [0.0, 1.0]), 4) == 0.0


def test_ragas_four_metrics_and_summary() -> None:
    def _mock_llm(sys_p: str, usr_p: str) -> str:
        if "Faithfulness" in sys_p:
            return json.dumps({"statements": [{"statement": "s1", "supported": True}, {"statement": "s2", "supported": True}]})
        if "Answer Relevancy" in sys_p:
            return json.dumps({"noncommittal": False, "generated_questions": ["What was FY2022 revenue?", "FY2022 revenue amount?", "Revenue for FY2022?"]})
        if "Context Precision" in sys_p:
            return json.dumps({"verdicts": [{"rank": 1, "relevant": True}, {"rank": 2, "relevant": False}]})
        if "Context Recall" in sys_p:
            return json.dumps({"statements": [{"statement": "g1", "attributed": True}, {"statement": "g2", "attributed": False}]})
        return "{}"

    def _mock_embed(text: str) -> list[float]:
        return [1.0, 0.0] if "revenue" in text.lower() else [0.0, 1.0]

    budget = LLMBudgetTracker(max_usd=Decimal("0.10"))
    f = score_faithfulness(question="What was FY2022 revenue?", answer="Revenue was $100M. [Source 1]", contexts=["FY2022 revenue was $100M."], llm=_mock_llm, budget=budget)
    ar = score_answer_relevancy(question="What was FY2022 revenue?", answer="Revenue was $100M.", llm=_mock_llm, embed_fn=_mock_embed, budget=budget)
    cp = score_context_precision(question="What was FY2022 revenue?", ground_truth="$100M", contexts=["FY2022 revenue was $100M.", "Unrelated risk text."], llm=_mock_llm, budget=budget)
    cr = score_context_recall(question="What was FY2022 revenue?", ground_truth="$100M and net income $20M", contexts=["FY2022 revenue was $100M."], llm=_mock_llm, budget=budget)

    assert f["score"] == 1.0
    assert ar["score"] == 1.0
    assert cp["score"] == 1.0
    assert cr["score"] == 0.5
    assert budget.total_calls == 4

    summary = summarize_ragas([
        {"released": True, "faithfulness": f["score"], "answer_relevancy": ar["score"], "context_precision": cp["score"], "context_recall": cr["score"]},
        {"released": False, "faithfulness": None, "answer_relevancy": 0.0, "context_precision": 0.5, "context_recall": 0.5},
    ])
    assert summary["faithfulness_on_released"] == 1.0
    assert summary["answer_relevancy_on_released"] == 1.0
    assert summary["answer_relevancy_all"] == 0.5
    assert summary["context_precision_all"] == 0.75
    assert summary["context_recall_all"] == 0.5
