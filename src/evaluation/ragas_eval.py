"""M27: Exact mathematical RAGAS 4-metric parallel evaluator (Es et al., 2023).

Implements the four canonical RAGAS metrics without heavyweight third-party
dependency conflicts, using FiSco's pinned Groq JSON completion callable
(`temperature=0`) and local pinned BGE embedder (`$0` embedding cost):
  1. Faithfulness: fraction of atomic claims in the answer supported by retrieved contexts.
  2. Answer Relevancy: mean cosine similarity between the original question and
     N reverse-generated questions inferred solely from the answer (0.0 if non-committal).
  3. Context Precision (Average Precision@K): rank-weighted precision of retrieved contexts
     relevant to answering the question against ground truth.
  4. Context Recall: fraction of ground-truth statements attributable to retrieved contexts.

Strictly parallel and non-breaking: never touches `M6_GRADER` or `grounded_grader_v2`.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from src.ingestion.chunker import count_tokens
from src.runtime.evidence_gated_llm_reader import LLMBudgetTracker
from src.runtime.neuro_symbolic import LLMCompletionFn, _extract_json_payload


EmbedFn = Callable[[str], Sequence[float]]


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(float(x) * float(y) for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(float(x) * float(x) for x in a))
    nb = math.sqrt(sum(float(y) * float(y) for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


def average_precision_at_k(relevance_flags: Sequence[bool]) -> float:
    """Standard RAGAS Context Precision = Average Precision@K over binary relevance judgments."""
    relevant_total = sum(1 for flag in relevance_flags if flag)
    if relevant_total == 0:
        return 0.0
    hits = 0
    prec_sum = 0.0
    for rank, is_rel in enumerate(relevance_flags, start=1):
        if is_rel:
            hits += 1
            prec_sum += hits / rank
    return prec_sum / relevant_total


def _call_llm_json(
    llm: LLMCompletionFn,
    system_prompt: str,
    user_payload: dict[str, Any],
    budget: LLMBudgetTracker | None = None,
) -> dict[str, Any]:
    user_prompt = json.dumps(user_payload, ensure_ascii=False)
    in_tok = count_tokens(system_prompt) + count_tokens(user_prompt)
    if budget is not None and not budget.can_spend(in_tok, 450):
        raise RuntimeError("ragas_budget_exhausted")
    raw = llm(system_prompt, user_prompt)
    out_tok = count_tokens(raw or "")
    if budget is not None:
        budget.record(in_tok, out_tok)
    parsed = _extract_json_payload(raw or "")
    return parsed if isinstance(parsed, dict) else {}


_FAITHFULNESS_PROMPT = (
    "You are a strict RAGAS Faithfulness evaluator. "
    "Decompose the candidate answer into short atomic factual statements, then check whether EACH statement "
    "can be directly inferred from the provided retrieved contexts (ignore citation markers like [Source 1]). "
    "Arithmetic directly derived from numbers present in the contexts counts as supported=true only if consistent. "
    "Respond strictly in JSON: "
    '{"statements": [{"statement": "...", "supported": true | false, "reason": "brief"}]}.'
)

_ANSWER_RELEVANCY_PROMPT = (
    "You are a RAGAS Answer Relevancy evaluator. "
    "Given ONLY the candidate answer (do NOT assume facts not in the answer), determine if the answer is "
    "non-committal (refuses, abstains, or says it lacks enough information to answer) and generate exactly 3 concise "
    "questions that this answer directly addresses. "
    "NOTE: Directly stating that a financial metric or item is not reported, not applicable, or none on a filing "
    "(e.g. 'Operating margin is not reported on this financial institution's income statement' or 'There are none') "
    "IS a committal direct answer (noncommittal=false), NOT an abstention. "
    "Respond strictly in JSON: "
    '{"noncommittal": true | false, "generated_questions": ["q1", "q2", "q3"]}.'
)

_CONTEXT_PRECISION_PROMPT = (
    "You are a RAGAS Context Precision evaluator. "
    "Given a question, its reference ground-truth answer, and a numbered list of retrieved contexts, "
    "judge for EACH context independently whether it contains useful evidence supporting the ground-truth answer "
    "(including financial tables or figures that provide the direct operands needed to compute a derived ground-truth value, "
    "or a primary income statement/balance sheet demonstrating that a line item such as gross margin or operating margin is not reported for that institution). "
    "Respond strictly in JSON: "
    '{"verdicts": [{"rank": 1, "relevant": true | false}]}.'
)

_CONTEXT_RECALL_PROMPT = (
    "You are a RAGAS Context Recall evaluator. "
    "Decompose the reference ground-truth answer into short atomic statements and check whether EACH statement "
    "can be attributed to at least one of the provided retrieved contexts "
    "(if the ground truth is a derived ratio, sum, difference, or financial conclusion whose underlying input figures appear in the contexts, "
    "or states that a metric like gross/operating margin is not reported and the retrieved income statement directly shows its absence, count it as attributed=true). "
    "Respond strictly in JSON: "
    '{"statements": [{"statement": "...", "attributed": true | false}]}.'
)


def _strict_bool(value: Any) -> bool | None:
    """Return bool ONLY when value is strictly a Python bool (never coerce strings like 'false' -> True)."""
    return value if type(value) is bool else None


def score_faithfulness(
    *,
    question: str,
    answer: str,
    contexts: Sequence[str],
    llm: LLMCompletionFn,
    budget: LLMBudgetTracker | None = None,
    use_full_snapshot: bool = False,
) -> dict[str, Any]:
    """Compute RAGAS Faithfulness = supported_statements / total_statements with strict boolean verdict checks."""
    clean_ans = re.sub(r"\[Source\s+\d+\]", "", answer or "").strip()
    if not clean_ans or not contexts:
        return {"score": None, "supported": 0, "total": 0, "invalid_verdict_count": 0}
    parsed = _call_llm_json(
        llm,
        _FAITHFULNESS_PROMPT,
        {
            "question": question,
            "answer": clean_ans if use_full_snapshot else clean_ans[:2400],
            "contexts": list(contexts) if use_full_snapshot else [c[:4200] for c in contexts[:6]],
        },
        budget=budget,
    )
    stmts = parsed.get("statements")
    if not isinstance(stmts, list) or not stmts:
        return {"score": None, "supported": 0, "total": 0, "invalid_verdict_count": 1}
    supported = 0
    valid_total = 0
    invalid = 0
    for s in stmts:
        if not isinstance(s, dict):
            invalid += 1
            continue
        verdict = _strict_bool(s.get("supported"))
        if verdict is None:
            invalid += 1
            continue
        valid_total += 1
        if verdict:
            supported += 1
    if valid_total == 0:
        return {"score": None, "supported": 0, "total": 0, "invalid_verdict_count": invalid}
    return {
        "score": round(supported / valid_total, 4),
        "supported": supported,
        "total": valid_total,
        "invalid_verdict_count": invalid,
    }


def score_answer_relevancy(
    *,
    question: str,
    answer: str,
    llm: LLMCompletionFn,
    embed_fn: EmbedFn,
    budget: LLMBudgetTracker | None = None,
    use_full_snapshot: bool = False,
) -> dict[str, Any]:
    """Compute RAGAS Answer Relevancy = mean cosine_sim(embed(question), embed(q_gen_i)) * (0 if noncommittal else 1)."""
    clean_ans = re.sub(r"\[Source\s+\d+\]", "", answer or "").strip()
    if not clean_ans:
        return {"score": 0.0, "noncommittal": True, "generated_questions": [], "invalid_verdict_count": 0}
    parsed = _call_llm_json(
        llm,
        _ANSWER_RELEVANCY_PROMPT,
        {"answer": clean_ans if use_full_snapshot else clean_ans[:2000]},
        budget=budget,
    )
    raw_nc = parsed.get("noncommittal")
    nc_strict = _strict_bool(raw_nc)
    invalid = 0 if nc_strict is not None else 1
    noncommittal = nc_strict if nc_strict is not None else True
    gen_qs = [str(q).strip() for q in (parsed.get("generated_questions") or []) if str(q).strip()][:3]
    if noncommittal or not gen_qs:
        return {
            "score": 0.0,
            "noncommittal": True,
            "generated_questions": gen_qs,
            "invalid_verdict_count": invalid,
        }
    q_vec = embed_fn(question)
    sims = [cosine_similarity(q_vec, embed_fn(gq)) for gq in gen_qs]
    return {
        "score": round(sum(sims) / len(sims), 4),
        "noncommittal": False,
        "generated_questions": gen_qs,
        "invalid_verdict_count": invalid,
    }


def score_context_precision(
    *,
    question: str,
    ground_truth: str,
    contexts: Sequence[str],
    llm: LLMCompletionFn,
    budget: LLMBudgetTracker | None = None,
    use_full_snapshot: bool = False,
) -> dict[str, Any]:
    """Compute RAGAS Context Precision = Average Precision@K with strict rank & boolean validation."""
    if not contexts or not ground_truth.strip():
        return {
            "score": 0.0,
            "relevant_count": 0,
            "total_contexts": len(contexts),
            "invalid_verdict_count": 0,
            "duplicate_rank_count": 0,
            "out_of_range_rank_count": 0,
        }
    numbered = [{"rank": idx, "text": ctx if use_full_snapshot else ctx[:4200]}
                for idx, ctx in enumerate(contexts if use_full_snapshot else contexts[:5], start=1)]
    parsed = _call_llm_json(
        llm,
        _CONTEXT_PRECISION_PROMPT,
        {"question": question, "ground_truth": ground_truth if use_full_snapshot else ground_truth[:1200], "contexts": numbered},
        budget=budget,
    )
    verdicts = parsed.get("verdicts")
    if not isinstance(verdicts, list):
        return {
            "score": 0.0,
            "relevant_count": 0,
            "total_contexts": len(numbered),
            "invalid_verdict_count": len(numbered),
            "duplicate_rank_count": 0,
            "out_of_range_rank_count": 0,
        }
    by_rank: dict[int, bool] = {}
    invalid = 0
    dup_ranks = 0
    oor_ranks = 0
    for v in verdicts:
        if not isinstance(v, dict):
            invalid += 1
            continue
        raw_rank = v.get("rank")
        if type(raw_rank) is not int:
            invalid += 1
            continue
        if raw_rank < 1 or raw_rank > len(numbered):
            oor_ranks += 1
            continue
        rel = _strict_bool(v.get("relevant"))
        if rel is None:
            invalid += 1
            continue
        if raw_rank in by_rank:
            dup_ranks += 1
            continue
        by_rank[raw_rank] = rel
    missing = len(numbered) - len(by_rank)
    flags = [by_rank.get(i, False) for i in range(1, len(numbered) + 1)]
    return {
        "score": round(average_precision_at_k(flags), 4),
        "relevant_count": sum(flags),
        "total_contexts": len(flags),
        "flags": flags,
        "invalid_verdict_count": invalid + max(0, missing),
        "duplicate_rank_count": dup_ranks,
        "out_of_range_rank_count": oor_ranks,
    }


def score_context_recall(
    *,
    question: str,
    ground_truth: str,
    contexts: Sequence[str],
    llm: LLMCompletionFn,
    budget: LLMBudgetTracker | None = None,
    use_full_snapshot: bool = False,
) -> dict[str, Any]:
    """Compute RAGAS Context Recall = attributed_ground_truth_statements / total_ground_truth_statements."""
    if not contexts or not ground_truth.strip():
        return {"score": 0.0, "attributed": 0, "total": 0, "invalid_verdict_count": 0}
    parsed = _call_llm_json(
        llm,
        _CONTEXT_RECALL_PROMPT,
        {
            "question": question,
            "ground_truth": ground_truth if use_full_snapshot else ground_truth[:1500],
            "contexts": list(contexts) if use_full_snapshot else [c[:4200] for c in contexts[:6]],
        },
        budget=budget,
    )
    stmts = parsed.get("statements")
    if not isinstance(stmts, list) or not stmts:
        return {"score": 0.0, "attributed": 0, "total": 0, "invalid_verdict_count": 1}
    attributed = 0
    valid_total = 0
    invalid = 0
    for s in stmts:
        if not isinstance(s, dict):
            invalid += 1
            continue
        attr = _strict_bool(s.get("attributed"))
        if attr is None:
            invalid += 1
            continue
        valid_total += 1
        if attr:
            attributed += 1
    if valid_total == 0:
        return {"score": 0.0, "attributed": 0, "total": 0, "invalid_verdict_count": invalid}
    return {
        "score": round(attributed / valid_total, 4),
        "attributed": attributed,
        "total": valid_total,
        "invalid_verdict_count": invalid,
    }


@dataclass(frozen=True)
class RagasCaseScores:
    case_id: str
    faithfulness: float | None
    answer_relevancy: float | None
    context_precision: float | None
    context_recall: float | None
    released: bool


def summarize_ragas(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate mean RAGAS metrics across both all cases and released-only cases."""
    def _mean(vals: list[float]) -> float | None:
        return round(sum(vals) / len(vals), 4) if vals else None

    rel = [r for r in rows if r.get("released")]
    return {
        "total_cases": len(rows),
        "released_cases": len(rel),
        "faithfulness_on_released": _mean([float(r["faithfulness"]) for r in rel if r.get("faithfulness") is not None]),
        "answer_relevancy_on_released": _mean([float(r["answer_relevancy"]) for r in rel if r.get("answer_relevancy") is not None]),
        "answer_relevancy_all": _mean([float(r["answer_relevancy"]) for r in rows if r.get("answer_relevancy") is not None]),
        "context_precision_all": _mean([float(r["context_precision"]) for r in rows if r.get("context_precision") is not None]),
        "context_recall_all": _mean([float(r["context_recall"]) for r in rows if r.get("context_recall") is not None]),
    }
