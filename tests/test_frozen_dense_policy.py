from __future__ import annotations

import numpy as np
import pytest

from src.retrieval.frozen_dense import FrozenDenseRetriever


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

\n