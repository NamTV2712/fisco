"""M4.4 tests for adaptive_v2 and adaptive_v2_no_rerank targeted adaptive retrieval."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.retrieval.canonical_json import sha256_file
from src.retrieval.financial_statement_ranker import FinancialStatementRanker
from src.retrieval.frozen_artifacts import corpus_fingerprint
from src.retrieval.frozen_dense import ADAPTIVE_V2_RERANK_LIMIT, FrozenDenseRetriever
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.retrieval.retrieval_timing import RetrievalTimingRecorder
from src.retrieval.sparse_fts5 import SparseFts5Index, build_sparse_sidecar


class _StubEmbedder:
    def embed_query(self, query: str) -> list[float]:
        return [1.0, 0.0, 0.0]


class _CountingReranker:
    def __init__(self):
        self.calls: list[int] = []

    def predict(self, pairs: list[tuple[str, str]], batch_size: int = 4) -> list[float]:
        self.calls.append(len(pairs))
        return [0.9 if "five year" in text.lower() or "4,200,000,000" in text else 0.1 for _, text in pairs]


def _setup_corpus(tmp_path: Path, texts: list[str], vectors: list[list[float]]) -> tuple[list[dict[str, Any]], np.ndarray, FrozenPdfPages, SparseFts5Index]:
    pages_path = tmp_path / "pages.jsonl"
    chunks = []
    page_rows = []
    for idx, txt in enumerate(texts):
        page_rows.append({"doc_name": "PEP_2023_8K", "page_number": idx, "text": txt})
        chunks.append({
            "chunk_id": f"pep-p{idx}",
            "document_id": "PEP_2023_8K",
            "doc_name": "PEP_2023_8K",
            "company": "PepsiCo",
            "ticker": "PEP",
            "doc_type": "8-K",
            "reporting_periods": ["2023"],
            "page_number": idx,
            "section": "document",
            "source_url": "https://www.sec.gov/Archives/edgar/data/77476/pep.pdf",
            "text": txt,
        })
    pages_path.write_text("".join(json.dumps(r) + "\n" for r in page_rows), encoding="utf-8")
    index_dir = tmp_path / "index"
    index_dir.mkdir()
    chunks_path = index_dir / "corpus_chunks.jsonl"
    chunks_path.write_text("".join(json.dumps(c) + "\n" for c in chunks), encoding="utf-8")
    fp = corpus_fingerprint(chunks)
    (index_dir / "index_manifest.json").write_text(json.dumps({
        "index_id": "pep-idx", "corpus_fingerprint": fp, "point_count": len(chunks),
    }), encoding="utf-8")
    sidecar_dir = tmp_path / "sparse"
    build_sparse_sidecar(index_dir, pages_path, sidecar_dir)
    sparse = SparseFts5Index(
        sidecar_dir, index_id="pep-idx", corpus_fingerprint_value=fp,
        chunks_sha256=sha256_file(chunks_path), pages_sha256=sha256_file(pages_path),
    )
    pages = FrozenPdfPages(pages_path, expected_sha256=sha256_file(pages_path))
    return chunks, np.array(vectors, dtype=np.float32), pages, sparse


def test_adaptive_v2_makes_zero_fts5_and_zero_reranker_calls_when_requirements_empty(tmp_path: Path):
    texts = [
        "General corporate overview and risk factors.",
        "Forward looking statements and cautionary note.",
        "Signature page and exhibits.",
    ]
    vecs = [[0.9, 0.1, 0.0], [0.8, 0.2, 0.0], [0.7, 0.3, 0.0]]
    chunks, vectors, pages, sparse = _setup_corpus(tmp_path, texts, vecs)
    reranker = _CountingReranker()
    ranker = FinancialStatementRanker(pages, EvidenceRequirementExtractor.from_document_rows(chunks))
    recorder = RetrievalTimingRecorder()
    retriever = FrozenDenseRetriever(
        chunks, vectors, _StubEmbedder(),
        pdf_pages=pages, statement_ranker=ranker,
        retrieval_policy="adaptive_v2", sparse_index=sparse, reranker=reranker,
    )
    retriever.timing_recorder = recorder
    out = retriever.retrieve("What is management's strategic outlook?", top_k=2, document_ids=("PEP_2023_8K",))
    assert len(out) == 2
    assert reranker.calls == []
    rec = recorder.drain()[0]
    assert rec["escalation_trigger"] == "empty_requirements"
    assert rec["sparse_hit_count"] == 0
    assert rec["rerank_pair_count"] == 0


def test_adaptive_v2_escalates_for_missing_disclosure_and_caps_minilm_at_4_pairs(tmp_path: Path):
    # 6 chunks: chunks 0..4 are boilerplate with high dense scores, chunk 5 has partial credit agreement text
    # so disclosure stays unresolved after FTS5 and triggers bounded <=4 MiniLM reranking at cutoff boundary.
    texts = [
        "Cover page of Form 8-K for PepsiCo Inc.",
        "Securities registered pursuant to Section 12(b) senior notes.",
        "Item 9.01 Exhibits table listing credit agreement exhibits.",
        "Signatures page signed by corporate secretary.",
        "General revolving credit agreement boilerplate definitions.",
        "Credit agreement borrowing terms and revolving credit facility covenants for PepsiCo.",
    ]
    vecs = [
        [0.95, 0.05, 0.0],
        [0.93, 0.07, 0.0],
        [0.91, 0.09, 0.0],
        [0.89, 0.11, 0.0],
        [0.88, 0.12, 0.0],
        [0.87, 0.13, 0.0],
    ]
    chunks, vectors, pages, sparse = _setup_corpus(tmp_path, texts, vecs)
    reranker = _CountingReranker()
    ranker = FinancialStatementRanker(pages, EvidenceRequirementExtractor.from_document_rows(chunks))
    recorder = RetrievalTimingRecorder()
    retriever = FrozenDenseRetriever(
        chunks, vectors, _StubEmbedder(),
        pdf_pages=pages, statement_ranker=ranker,
        retrieval_policy="adaptive_v2", sparse_index=sparse, reranker=reranker,
    )
    retriever.timing_recorder = recorder
    q = "By how much did PepsiCo increase its five year revolving credit agreement on May 26, 2023?"
    retriever.retrieve(q, top_k=3, document_ids=("PEP_2023_8K",))
    rec = recorder.drain()[0]
    assert rec["triggering_requirement"] == "credit_facility_increase"
    assert rec["rerank_pair_count"] <= ADAPTIVE_V2_RERANK_LIMIT
    assert reranker.calls and max(reranker.calls) <= 4

    # Ablation: adaptive_v2_no_rerank makes 0 reranker calls
    reranker_ablation = _CountingReranker()
    ret_no_rerank = FrozenDenseRetriever(
        chunks, vectors, _StubEmbedder(),
        pdf_pages=pages, statement_ranker=ranker,
        retrieval_policy="adaptive_v2_no_rerank", sparse_index=sparse, reranker=None,
    )
    ret_no_rerank.timing_recorder = recorder
    ret_no_rerank.retrieve(q, top_k=3, document_ids=("PEP_2023_8K",))
    rec2 = recorder.drain()[0]
    assert rec2["triggering_requirement"] == "credit_facility_increase"
    assert rec2["rerank_pair_count"] == 0
    assert reranker_ablation.calls == []
