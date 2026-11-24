"""Sequential two-policy comparison on the same verified corpus generation."""

from __future__ import annotations

from dataclasses import replace
from time import perf_counter
from typing import Any

from src.agent.specialist_graph import SpecialistResearchGraph
from src.agent.stage_trace import StageTrace
from src.local_research import public_result
from src.retrieval.financial_statement_ranker import FinancialStatementRanker
from src.retrieval.frozen_dense import FrozenDenseRetriever, RETRIEVAL_POLICIES
from src.retrieval.retrieval_timing import RetrievalTimingRecorder
from src.runtime.application import answer_question


POLICY_LABELS: dict[str, str] = {
    "statement": "Statement-aware dense (default)",
    "dense": "Raw dense control",
    "hybrid_statement": "FTS5 hybrid + statement ranking",
    "statement_rerank": "Statement-aware dense + MiniLM Cross-Encoder",
    "hybrid_statement_rerank": "FTS5 hybrid + statement ranking + MiniLM Cross-Encoder",
    "adaptive_no_rerank": "Adaptive escalation (FTS5 only, no rerank)",
    "adaptive": "Adaptive escalation (FTS5 + bounded MiniLM ≤8)",
    "adaptive_v2_no_rerank": "Adaptive v2 (typed requirements, FTS5 only)",
    "adaptive_v2": "Adaptive v2 (typed requirements, FTS5 + MiniLM ≤4)",
}

CHALLENGER_POLICIES: tuple[str, ...] = (
    "dense",
    "hybrid_statement",
    "statement_rerank",
    "hybrid_statement_rerank",
    "adaptive_no_rerank",
    "adaptive",
    "adaptive_v2_no_rerank",
    "adaptive_v2",
)


def describe_policy_availability(
    retriever: Any,
    *,
    sparse_index: Any | None = None,
    reranker: Any | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Return allowlisted available policies and unavailable policies with reasons."""
    available: list[dict[str, str]] = []
    unavailable: list[dict[str, str]] = []
    is_frozen = isinstance(retriever, FrozenDenseRetriever)
    has_pages = bool(is_frozen and retriever.pdf_pages is not None)
    has_sparse = sparse_index is not None or (is_frozen and retriever.sparse_index is not None)
    has_reranker = reranker is not None or (is_frozen and retriever.reranker is not None)

    for policy in ("statement", *CHALLENGER_POLICIES):
        label = POLICY_LABELS[policy]
        reason: str | None = None
        if not is_frozen:
            reason = "Dense retrieval index is not loaded in this server mode."
        elif policy != "dense" and not has_pages:
            reason = "Pinned filing page cache is required for statement-aware retrieval."
        elif policy in {"hybrid_statement", "hybrid_statement_rerank", "adaptive_no_rerank", "adaptive", "adaptive_v2_no_rerank", "adaptive_v2"} and not has_sparse:
            reason = "Verified FTS5 sidecar is not loaded. Launch with .\\demo.ps1 -ResearchLab."
        elif policy in {"statement_rerank", "hybrid_statement_rerank", "adaptive", "adaptive_v2"} and not has_reranker:
            reason = "Pinned MiniLM Cross-Encoder is not loaded. Launch with .\\demo.ps1 -ResearchLab."

        if reason is None:
            available.append({"policy": policy, "label": label})
        else:
            unavailable.append({"policy": policy, "label": label, "reason": reason})
    return available, unavailable


def _retriever_view(
    base: FrozenDenseRetriever,
    *,
    policy: str,
    router: Any,
    sparse_index: Any | None,
    reranker: Any | None,
    recorder: RetrievalTimingRecorder,
) -> FrozenDenseRetriever:
    """Create a lightweight policy view sharing loaded vectors, models, and indexes."""
    ranker = (
        None
        if policy == "dense"
        else base.statement_ranker or (
            FinancialStatementRanker(base.pdf_pages, router.extractor) if base.pdf_pages is not None else None
        )
    )
    view = FrozenDenseRetriever(
        base.chunks,
        base.vectors,
        base.embedder,
        pdf_pages=base.pdf_pages,
        statement_ranker=ranker,
        trusted_statement_documents=base.trusted_statement_documents,
        retrieval_policy=policy,
        sparse_index=sparse_index if policy in {"hybrid_statement", "hybrid_statement_rerank", "adaptive_no_rerank", "adaptive", "adaptive_v2_no_rerank", "adaptive_v2"} else None,
        reranker=reranker if policy in {"statement_rerank", "hybrid_statement_rerank", "adaptive", "adaptive_v2"} else None,
    )
    view.model_lock = base.model_lock
    view.timing_recorder = recorder
    return view


def _summarize_calls(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summarized: list[dict[str, Any]] = []
    for call in calls:
        top_pages = []
        for idx, cand in enumerate(call.get("candidates", ()), start=1):
            page = cand.get("page_number")
            top_pages.append({
                "rank": idx,
                "document": cand.get("document_id"),
                "page": page + 1 if isinstance(page, int) and page >= 0 else None,
                "chunk_id": cand.get("chunk_id"),
                "method": cand.get("retrieval_method"),
                "score": round(float(cand["score"]), 4) if isinstance(cand.get("score"), (int, float)) else None,
            })
        summarized.append({
            "method": call.get("method"),
            "branch": call.get("branch"),
            "total_ms": call.get("total_ms"),
            "stages_ms": call.get("stages_ms", {}),
            "dense_pool_size": call.get("dense_pool_size", 0),
            "sparse_hit_count": call.get("sparse_hit_count", 0),
            "rerank_pair_count": call.get("rerank_pair_count", 0),
            "top_pages": top_pages,
        })
    return summarized


def _primary_top_pages(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str | None, int | None]] = set()
    ordered: list[dict[str, Any]] = []
    for call in calls:
        if call.get("method") != "retrieve":
            continue
        for item in call.get("top_pages", ()):
            key = (item.get("document"), item.get("page"))
            if key in seen or key[1] is None:
                continue
            seen.add(key)
            ordered.append({
                "rank": len(ordered) + 1,
                "document": key[0],
                "page": key[1],
                "method": item.get("method"),
                "score": item.get("score"),
            })
            if len(ordered) == 10:
                return ordered
    return ordered


def _run_arm(
    *,
    policy: str,
    question: str,
    mode: str,
    language: str,
    base_graph: SpecialistResearchGraph,
    filing_runtime: Any | None,
    sparse_index: Any | None,
    reranker: Any | None,
    translator: Any | None,
    source_links_fn: Any | None,
) -> dict[str, Any]:
    base_retriever = base_graph.retriever
    if not isinstance(base_retriever, FrozenDenseRetriever):
        raise RuntimeError("Policy comparison requires a FrozenDenseRetriever workspace")
    recorder = RetrievalTimingRecorder()
    view = _retriever_view(
        base_retriever,
        policy=policy,
        router=base_graph.router,
        sparse_index=sparse_index or base_retriever.sparse_index,
        reranker=reranker or base_retriever.reranker,
        recorder=recorder,
    )
    arm_graph = SpecialistResearchGraph(
        router=base_graph.router,
        retriever=view,
        sec_client=base_graph.sec_client,
        inline_energy_fact=base_graph.inline_energy_fact,
        generator=base_graph.generator,
        provider_limits=base_graph.provider_writer.limits if base_graph.provider_writer else None,
        max_correction_passes=base_graph.max_correction_passes,
        verifier=base_graph.verifier,
        ticker_by_company=dict(base_graph.ticker_by_company),
        retriever_concurrency_safe=base_graph.retriever_concurrency_safe,
        use_evidence_policy=base_graph.candidate_gate is not None,
    )
    if base_graph.provider_writer is not None:
        arm_graph.provider_writer = base_graph.provider_writer
    target = replace(filing_runtime, graph=arm_graph, retriever=view, retrieval_policy=policy) if filing_runtime else arm_graph
    traces: list[StageTrace] = []
    started = perf_counter()
    execution = answer_question(
        target,
        question,
        language=language,
        mode=mode,
        translator=translator,
        on_stage_trace=traces.append,
    )
    request_ms = round((perf_counter() - started) * 1000, 3)
    result = public_result(execution)
    if source_links_fn is not None:
        result = source_links_fn(result)
    calls = _summarize_calls(recorder.drain())
    retrieve_calls = [call for call in calls if call.get("method") == "retrieve"]
    isolated_ms = round(sum(float(call.get("total_ms") or 0.0) for call in retrieve_calls), 3)
    return {
        "policy": policy,
        "label": POLICY_LABELS[policy],
        "result": result,
        "route": result.get("route"),
        "source_capability": result.get("source_capability"),
        "retrieval_invoked": bool(retrieve_calls),
        "retrieval_calls": len(retrieve_calls),
        "isolated_retrieval_ms": isolated_ms,
        "request_wall_ms": request_ms,
        "stages_executed": [trace.stage for trace in traces],
        "calls": calls,
        "top_pages": _primary_top_pages(calls),
    }


def compare_policies(
    *,
    question: str,
    mode: str,
    language: str,
    challenger: str,
    base_graph: SpecialistResearchGraph,
    filing_runtime: Any | None = None,
    sparse_index: Any | None = None,
    reranker: Any | None = None,
    translator: Any | None = None,
    source_links_fn: Any | None = None,
) -> dict[str, Any]:
    """Run statement baseline and an allowlisted challenger sequentially on one corpus."""
    if challenger not in RETRIEVAL_POLICIES or challenger == "statement":
        raise ValueError(f"challenger must be one of {list(CHALLENGER_POLICIES)}")
    available, unavailable = describe_policy_availability(
        base_graph.retriever, sparse_index=sparse_index, reranker=reranker,
    )
    available_names = {item["policy"] for item in available}
    if "statement" not in available_names:
        reason = next((item["reason"] for item in unavailable if item["policy"] == "statement"), "Baseline unavailable.")
        raise ValueError(reason)
    if challenger not in available_names:
        reason = next((item["reason"] for item in unavailable if item["policy"] == challenger), "Challenger unavailable.")
        raise ValueError(reason)

    baseline = _run_arm(
        policy="statement",
        question=question,
        mode=mode,
        language=language,
        base_graph=base_graph,
        filing_runtime=filing_runtime,
        sparse_index=sparse_index,
        reranker=reranker,
        translator=translator,
        source_links_fn=source_links_fn,
    )
    challenger_arm = _run_arm(
        policy=challenger,
        question=question,
        mode=mode,
        language=language,
        base_graph=base_graph,
        filing_runtime=filing_runtime,
        sparse_index=sparse_index,
        reranker=reranker,
        translator=translator,
        source_links_fn=source_links_fn,
    )

    base_pages = [(item["document"], item["page"]) for item in baseline["top_pages"]]
    chal_pages = [(item["document"], item["page"]) for item in challenger_arm["top_pages"]]
    base_rank = {key: idx for idx, key in enumerate(base_pages, start=1)}
    chal_rank = {key: idx for idx, key in enumerate(chal_pages, start=1)}
    deltas = []
    for key in dict.fromkeys((*base_pages, *chal_pages)):
        b_pos = base_rank.get(key)
        c_pos = chal_rank.get(key)
        if b_pos != c_pos:
            deltas.append({
                "document": key[0],
                "page": key[1],
                "baseline_rank": b_pos,
                "challenger_rank": c_pos,
            })

    return {
        "question": question,
        "mode": mode,
        "language": language,
        "index_id": filing_runtime.corpus.index_id if filing_runtime else None,
        "baseline": baseline,
        "challenger": challenger_arm,
        "diff": {
            "same_status": baseline["result"]["status"] == challenger_arm["result"]["status"],
            "same_answer": baseline["result"]["answer"] == challenger_arm["result"]["answer"],
            "same_route": (
                baseline["route"] == challenger_arm["route"]
                and baseline["source_capability"] == challenger_arm["source_capability"]
            ),
            "retrieval_skipped": not baseline["retrieval_invoked"] and not challenger_arm["retrieval_invoked"],
            "top_pages_changed": base_pages != chal_pages,
            "page_rank_deltas": deltas,
        },
    }
