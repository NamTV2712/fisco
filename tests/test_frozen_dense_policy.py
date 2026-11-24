from __future__ import annotations

import numpy as np
import pytest

from src.retrieval.frozen_dense import FrozenDenseRetriever
from src.retrieval.retrieval_timing import RetrievalTimingRecorder


class QueryEmbedder:
    def embed_query(self, query: str) -> list[float]:
        return [1.0, 0.0]


class FakeSparseIndex:
    def __init__(self, hits: list[dict] | None = None):
        self.hits = hits or []
        self.last_scope: tuple[tuple[str, ...], frozenset[str] | None] | None = None

    def search(self, query: str, *, document_ids=(), eligible_chunk_ids=None, top_k=20):
        self.last_scope = (tuple(document_ids), eligible_chunk_ids)
        if eligible_chunk_ids is not None:
            return [hit for hit in self.hits if hit["chunk_id"] in eligible_chunk_ids][:top_k]
        return self.hits[:top_k]


class FakeCrossEncoder:
    def __init__(self):
        self.pairs: list[tuple[str, str]] = []

    def predict(self, pairs, *, batch_size):
        self.pairs = pairs
        return np.arange(1, len(pairs) + 1, dtype=np.float32)


def _rows(scores: list[float]) -> tuple[list[dict], np.ndarray]:
    chunks = [
        {"document_id": "D1" if index < 3 else "D2", "chunk_id": f"chunk-{index:02d}",
         "text": f"passage {index}", "page_number": index}
        for index in range(len(scores))
    ]
    vectors = np.array([[score, 0.0] for score in scores], dtype=np.float32)
    return chunks, vectors


def test_hybrid_fusion_uses_dense_fts5_and_preserves_dense_confidence():
    chunks, vectors = _rows([0.85, 0.75, 0.65, 0.10])
    sparse = FakeSparseIndex([
        {"chunk_id": "chunk-02", "document_id": "D1", "score": -10.0},
        {"chunk_id": "chunk-03", "document_id": "D2", "score": -2.0},
    ])
    retriever = FrozenDenseRetriever(
        chunks, vectors, QueryEmbedder(), retrieval_policy="hybrid_statement", sparse_index=sparse,
    )

    results = retriever.retrieve("revenue", top_k=3)

    assert [row["chunk_id"] for row in results] == ["chunk-00", "chunk-02", "chunk-01"]
    assert results[1]["score"] == results[1]["dense_score"] == pytest.approx(0.65)
    assert results[1]["score_kind"] == "dense"
    assert results[1]["sparse_score"] == -10.0
    assert results[1]["fusion_score"] == pytest.approx(0.7866667)
    assert results[1]["retrieval_method"] == "hybrid_fts5"


def test_hybrid_passes_document_and_eligible_chunk_scopes_to_sparse_search():
    chunks, vectors = _rows([0.9, 0.8, 0.7, 0.6])
    sparse = FakeSparseIndex([
        {"chunk_id": "chunk-00", "document_id": "D1", "score": -5.0},
        {"chunk_id": "chunk-01", "document_id": "D1", "score": -4.0},
        {"chunk_id": "chunk-02", "document_id": "D1", "score": -3.0},
    ])
    retriever = FrozenDenseRetriever(
        chunks, vectors, QueryEmbedder(), retrieval_policy="hybrid_statement", sparse_index=sparse,
    )
    eligible = np.array([True, False, True, False])

    results = retriever.retrieve("revenue", top_k=3, document_ids=("D1",), eligible=eligible)

    assert [row["chunk_id"] for row in results] == ["chunk-00", "chunk-02"]
    assert sparse.last_scope == (("D1",), frozenset({"chunk-00", "chunk-02"}))


def test_empty_sparse_channel_preserves_dense_order_and_can_rerank_only_top_twenty():
    chunks, vectors = _rows([float(100 - index) for index in range(25)])
    sparse = FakeSparseIndex()
    cross_encoder = FakeCrossEncoder()
    retriever = FrozenDenseRetriever(
        chunks, vectors, QueryEmbedder(), retrieval_policy="hybrid_statement_rerank",
        sparse_index=sparse, reranker=cross_encoder,
    )

    results = retriever.retrieve("revenue", top_k=25)

    assert len(cross_encoder.pairs) == 20
    assert [row["chunk_id"] for row in results[:20]] == [f"chunk-{index:02d}" for index in range(19, -1, -1)]
    assert [row["chunk_id"] for row in results[20:]] == ["chunk-20", "chunk-21", "chunk-22", "chunk-23", "chunk-24"]
    assert all(row["score_kind"] == "dense" for row in results)
    assert all(row["retrieval_method"] == "hybrid_fts5_cross_encoder" for row in results[:20])
    assert results[0]["cross_encoder_score"] == 20.0
    assert results[0]["score"] == 81.0


@pytest.mark.parametrize("policy", [
    "dense", "statement", "hybrid_statement", "statement_rerank", "hybrid_statement_rerank",
])
def test_timing_recorder_preserves_retrieval_ordering_and_records_stages(policy: str):
    chunks, vectors = _rows([0.92, 0.85, 0.78, 0.65, 0.55])
    sparse = FakeSparseIndex([
        {"chunk_id": "chunk-02", "document_id": "D1", "score": -9.0},
        {"chunk_id": "chunk-03", "document_id": "D2", "score": -4.0},
    ])
    cross_encoder = FakeCrossEncoder()
    plain = FrozenDenseRetriever(
        chunks, vectors, QueryEmbedder(), retrieval_policy=policy,
        sparse_index=sparse if "hybrid" in policy else None,
        reranker=cross_encoder if "rerank" in policy else None,
    )
    timed = FrozenDenseRetriever(
        chunks, vectors, QueryEmbedder(), retrieval_policy=policy,
        sparse_index=sparse if "hybrid" in policy else None,
        reranker=cross_encoder if "rerank" in policy else None,
    )
    recorder = RetrievalTimingRecorder()
    timed.timing_recorder = recorder

    expected = plain.retrieve("revenue", top_k=4)
    observed = timed.retrieve("revenue", top_k=4)
    calls = recorder.drain()

    assert observed == expected
    assert len(calls) == 1
    assert calls[0]["method"] == "retrieve"
    assert calls[0]["retrieval_policy"] == policy
    assert "text" not in calls[0]
    stages = calls[0]["stages_ms"]
    assert {"query_embedding_ms", "dense_search_ms"} <= set(stages)
    if "hybrid" in policy:
        assert {"sparse_scope_ms", "sparse_search_ms", "fusion_ms"} <= set(stages)
        assert calls[0]["sparse_hit_count"] == 2
    if "rerank" in policy:
        assert {"cross_encoder_lock_wait_ms", "cross_encoder_ms"} <= set(stages)
        assert calls[0]["rerank_pair_count"] == 5
    assert recorder.drain() == []


def test_adaptive_policy_skips_escalation_when_statement_satisfies_slots_and_bounds_rerank_to_eight():
    from src.retrieval.retrieval_timing import RetrievalTimingRecorder

    chunks = [
        {"chunk_id": f"c-{i}", "document_id": "DOC", "doc_name": "DOC", "page_number": i, "text": f"chunk {i}"}
        for i in range(12)
    ]
    vectors = np.eye(12, dtype=np.float32)

    class _Embedder:
        def embed_query(self, query):
            v = np.linspace(1.0, 0.1, 12, dtype=np.float32)
            return v / np.linalg.norm(v)

    class _Sparse:
        def __init__(self):
            self.calls = 0

        def search(self, query, *, document_ids=(), eligible_chunk_ids=None, top_k=20):
            self.calls += 1
            return [{"chunk_id": "c-7", "document_id": "DOC", "score": -5.0}]

    class _Reranker:
        def __init__(self):
            self.pair_counts: list[int] = []

        def predict(self, pairs, batch_size=4):
            self.pair_counts.append(len(pairs))
            # Promote the last candidate in the competing window to the top.
            return [float(i) for i in range(len(pairs))]

    class _Ranker:
        def __init__(self, satisfied: bool):
            self.satisfied = satisfied
            self.extractor = type("E", (), {"extract": lambda self, q: type("R", (), {"metrics": ()})()})()

        def requirements(self, query):
            return frozenset({("revenue", "FY2024")})

        def priority(self, chunk, wanted):
            return 1 if (self.satisfied and chunk["chunk_id"] == "c-0") else 0

        def matched_slots(self, chunk, wanted):
            return wanted if (self.satisfied and chunk["chunk_id"] == "c-0") else frozenset()

    # Case 1: Statement already covers the requested slot -> 0 FTS5 calls, 0 reranker calls!
    sparse_ok, reranker_ok = _Sparse(), _Reranker()
    ret_ok = FrozenDenseRetriever(
        chunks, vectors, _Embedder(), statement_ranker=_Ranker(satisfied=True),
        retrieval_policy="adaptive", sparse_index=sparse_ok, reranker=reranker_ok,
    )
    rec_ok = RetrievalTimingRecorder()
    ret_ok.timing_recorder = rec_ok
    res_ok = ret_ok.retrieve("Acme FY2024 revenue", top_k=5, document_ids=("DOC",))
    assert res_ok[0]["chunk_id"] == "c-0"
    assert sparse_ok.calls == 0
    assert reranker_ok.pair_counts == []
    calls_ok = rec_ok.drain()
    assert calls_ok[0]["escalation_trigger"] == "none"
    assert calls_ok[0]["escalation_outcome"] == "statement_satisfied"

    # Case 2: Missing named requirement + same-priority cutoff competition -> 1 FTS5 call, <=8 rerank pairs!
    sparse_esc, reranker_esc = _Sparse(), _Reranker()
    ret_esc = FrozenDenseRetriever(
        chunks, vectors, _Embedder(), statement_ranker=_Ranker(satisfied=False),
        retrieval_policy="adaptive", sparse_index=sparse_esc, reranker=reranker_esc,
    )
    rec_esc = RetrievalTimingRecorder()
    ret_esc.timing_recorder = rec_esc
    res_esc = ret_esc.retrieve("Acme FY2024 revenue", top_k=5, document_ids=("DOC",))
    assert len(res_esc) == 5
    assert sparse_esc.calls == 1
    assert reranker_esc.pair_counts == [8]
    calls_esc = rec_esc.drain()
    assert calls_esc[0]["escalation_trigger"] == "missing_requirement_cutoff_competition"
    assert calls_esc[0]["escalation_outcome"] == "hybrid_plus_bounded_rerank"
    assert calls_esc[0]["rerank_pair_count"] == 8

    # Case 3: adaptive_no_rerank -> 1 FTS5 call, 0 reranker calls!
    sparse_nr = _Sparse()
    ret_nr = FrozenDenseRetriever(
        chunks, vectors, _Embedder(), statement_ranker=_Ranker(satisfied=False),
        retrieval_policy="adaptive_no_rerank", sparse_index=sparse_nr, reranker=None,
    )
    rec_nr = RetrievalTimingRecorder()
    ret_nr.timing_recorder = rec_nr
    ret_nr.retrieve("Acme FY2024 revenue", top_k=5, document_ids=("DOC",))
    assert sparse_nr.calls == 1
    calls_nr = rec_nr.drain()
    assert calls_nr[0]["escalation_trigger"] == "missing_requirement"
    assert calls_nr[0]["escalation_outcome"] == "hybrid_only"
    assert calls_nr[0]["rerank_pair_count"] == 0
