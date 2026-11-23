"""In-process dense retrieval over a validated, normalized corpus snapshot."""

from __future__ import annotations

import threading
from typing import Any

import numpy as np

from src.decision.filing_disclosures import (
    BUSINESS_DISCLOSURE_METRICS, filing_industry_relations, filing_segment_disclosures,
    is_segment_list_question, segment_kind_matches,
)
from src.ingestion.period_identity import PeriodKind
from src.retrieval.financial_statement_ranker import STATEMENT_CANDIDATE_POOL, FinancialStatementRanker
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.retrieval.sparse_fts5 import SparseFts5Index


CROSS_ENCODER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
CROSS_ENCODER_REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
RETRIEVAL_POLICIES = frozenset({
    "statement", "dense", "statement_rerank", "hybrid_statement", "hybrid_statement_rerank",
})
RERANK_POOL_SIZE = 20
HYBRID_DENSE_CANDIDATES = 100
HYBRID_SPARSE_CANDIDATES = 20


class FrozenDenseRetriever:
    supports_concurrent_retrieval = True
    supports_document_scope = True

    def __init__(
        self, chunks: list[dict[str, Any]], vectors: np.ndarray, embedder: Any, *,
        pdf_pages: FrozenPdfPages | None = None, statement_ranker: FinancialStatementRanker | None = None,
        trusted_statement_documents: frozenset[str] = frozenset(), retrieval_policy: str = "statement",
        sparse_index: SparseFts5Index | None = None, reranker: Any | None = None,
    ):
        self.chunks = chunks
        self.vectors = vectors
        self.embedder = embedder
        self.document_ids = np.array([item["document_id"] for item in chunks])
        self.model_lock = threading.Lock()
        self.pdf_pages = pdf_pages
        self.statement_ranker = statement_ranker
        self.trusted_statement_documents = trusted_statement_documents
        if retrieval_policy not in RETRIEVAL_POLICIES:
            raise ValueError(f"retrieval_policy must be one of {sorted(RETRIEVAL_POLICIES)}")
        self.retrieval_policy = retrieval_policy
        self.sparse_index = sparse_index
        self.reranker = reranker
        self._position_by_chunk_id = {row["chunk_id"]: position for position, row in enumerate(chunks)}
        statement_keys = {
            (doc, page) for doc, pages in pdf_pages.statements.items() for page, _ in pages
        } if pdf_pages else set()
        self._statement_chunks: dict[tuple[str, int], dict[str, Any]] = {}
        for chunk in chunks:
            key = chunk["document_id"], chunk.get("page_number")
            if key in statement_keys:
                self._statement_chunks.setdefault(key, chunk)
        self.statement_document_ids = frozenset(doc for doc, _ in self._statement_chunks)

    def get_source_page(self, document: str, page_number: int) -> str | None:
        return self.pdf_pages.get(document, page_number) if self.pdf_pages is not None else None

    def get_document_unit_declaration(self, document: str):
        return self.pdf_pages.monetary_declaration(document) if self.pdf_pages is not None else None

    def retrieve_statement_candidates(
        self, document_ids: tuple[str, ...], kind: PeriodKind, *, top_k: int,
    ) -> list[dict[str, Any]]:
        if self.pdf_pages is None or top_k <= 0:
            return []
        matches = []
        for document in document_ids:
            for page, page_kind in self.pdf_pages.statements.get(document, ()):
                chunk = self._statement_chunks.get((document, page))
                if page_kind == kind and chunk is not None:
                    matches.append({**chunk, "retrieval_method": "physical_statement_page"})
                    if len(matches) == top_k:
                        return matches
        return matches

    def retrieve(
        self, query: str, top_k: int = 10, *,
        document_ids: tuple[str, ...] = (), eligible: np.ndarray | None = None,
    ) -> list[dict[str, Any]]:
        if top_k <= 0:
            return []
        with self.model_lock:
            query_vector = np.asarray(self.embedder.embed_query(query), dtype=np.float32)
        norm = np.linalg.norm(query_vector)
        if not np.isfinite(norm) or norm == 0:
            raise ValueError("The query embedding must be finite and nonzero")
        scope = eligible
        if document_ids:
            document_scope = np.isin(self.document_ids, document_ids)
            scope = document_scope if scope is None else document_scope & scope
        query_vector = query_vector / norm
        if scope is None or np.count_nonzero(scope) * 2 >= len(self.vectors):
            scores = self.vectors @ query_vector
            if scope is not None:
                scores = np.where(scope, scores, -np.inf)
            positions = None
        else:
            positions = np.flatnonzero(scope)
            scores = self.vectors[positions] @ query_vector
        ranker = self.statement_ranker if document_ids else None
        wanted = ranker.requirements(query) if ranker is not None else frozenset()
        topics = {metric.metric_id for metric in ranker.extractor.extract(query).metrics} if ranker is not None else set()
        industry_lookup = "industry" in topics
        segment_lookup = len(topics) == 1 and topics <= BUSINESS_DISCLOSURE_METRICS and is_segment_list_question(query)
        bound_lookup = topics == {"customer_concentration"}
        is_hybrid = self.retrieval_policy in {"hybrid_statement", "hybrid_statement_rerank"}
        use_reranker = self.retrieval_policy in {"statement_rerank", "hybrid_statement_rerank"}
        if is_hybrid and self.sparse_index is None:
            raise RuntimeError("The selected hybrid retrieval policy requires its verified FTS5 sidecar")
        if use_reranker and self.reranker is None:
            raise RuntimeError("The selected retrieval policy requires the pinned Cross-Encoder")
        specialized_lookup = industry_lookup or segment_lookup or bound_lookup
        if is_hybrid or use_reranker:
            pool_size = max(top_k, HYBRID_DENSE_CANDIDATES)
        else:
            pool_size = max(top_k, STATEMENT_CANDIDATE_POOL) if wanted or specialized_lookup else top_k
        local_order = [int(position) for position in np.argsort(-scores, kind="stable")[:pool_size]
                       if np.isfinite(scores[position])]
        order = local_order if positions is None else [int(positions[position]) for position in local_order]
        dense_scores = dict(zip(order, scores[local_order], strict=True))
        if ranker is not None and bound_lookup:
            from src.decision.filing_bounds import filing_customer_bounds
            from src.ingestion.chunker import count_tokens

            requirements = ranker.extractor.extract(query)
            matched_pages = {}
            scanned_pages = set()
            for position in order:
                chunk = self.chunks[position]
                document, page = chunk.get("doc_name"), chunk.get("page_number")
                if not isinstance(document, str) or type(page) is not int or chunk.get("doc_type") != "10-K":
                    continue
                if (document, page) in scanned_pages:
                    continue
                scanned_pages.add((document, page))
                entity = ranker.extractor.catalog.metadata_entity_id(chunk.get("ticker"), chunk.get("company"), document)
                if entity not in requirements.companies:
                    continue
                source = ranker.pages.get(document, page) or ""
                aliases = ranker.extractor.catalog.aliases_for(entity)
                if any(bound.period in requirements.periods for bound in filing_customer_bounds(source, aliases)):
                    matched_pages[position] = source
            order.sort(key=lambda position: position not in matched_pages)
            return [
                {**self.chunks[position], "text": matched_pages[position], "token_count": count_tokens(matched_pages[position]),
                 "score": float(dense_scores[position]),
                 "score_kind": "dense", "retrieval_method": "filing_disclosure"}
                if position in matched_pages else
                {**self.chunks[position], "score": float(dense_scores[position]), "score_kind": "dense"}
                for position in order[:top_k]
            ]
        if (is_hybrid or use_reranker) and not specialized_lookup:
            return self._rank_policy_candidates(
                query, top_k, order, dense_scores, query_vector, scope,
                document_ids=document_ids, wanted=wanted,
                use_hybrid=is_hybrid, use_reranker=use_reranker,
            )
        if ranker is not None and wanted:
            ranked = sorted(order, key=lambda position: -ranker.priority(self.chunks[position], wanted))
            if ranked[:top_k] != order[:top_k]:
                return [
                    {**self.chunks[position], "score": float(len(ranked) - rank), "score_kind": "rank",
                     "dense_score": float(dense_scores[position]), "retrieval_method": "statement_slot_rank"}
                    for rank, position in enumerate(ranked[:top_k])
                ]
        if ranker is not None and (industry_lookup or segment_lookup):
            def explicit_disclosure(position: int) -> bool:
                chunk = self.chunks[position]
                entity = ranker.extractor.catalog.metadata_entity_id(
                    chunk.get("ticker"), chunk.get("company"), chunk.get("doc_name"), chunk.get("document_id"),
                )
                aliases = ranker.extractor.catalog.aliases_for(entity) if entity else ()
                if not aliases:
                    return False
                if segment_lookup:
                    return any(segment_kind_matches(query, kind, len(names))
                               for kind, names in filing_segment_disclosures(chunk["text"], aliases))
                return bool(filing_industry_relations(chunk["text"], aliases))

            order = sorted(order, key=lambda position: not explicit_disclosure(position))
        return [
            {**self.chunks[position], "score": float(dense_scores[position]), "score_kind": "dense"}
            for position in order[:top_k]
        ]

    def _rank_policy_candidates(
        self,
        query: str,
        top_k: int,
        dense_order: list[int],
        dense_scores: dict[int, float],
        query_vector: np.ndarray,
        scope: np.ndarray | None,
        *,
        document_ids: tuple[str, ...],
        wanted: frozenset[tuple[str, str | None]],
        use_hybrid: bool,
        use_reranker: bool,
    ) -> list[dict[str, Any]]:
        candidates = list(dense_order[:HYBRID_DENSE_CANDIDATES])
        channel_scores: dict[int, float] = {}
        if use_hybrid:
            eligible_ids = None
            if scope is not None:
                eligible_ids = frozenset(
                    chunk["chunk_id"] for position, chunk in enumerate(self.chunks) if scope[position]
                )
            sparse_index = self.sparse_index
            if sparse_index is None:
                raise RuntimeError("The selected hybrid retrieval policy has no verified FTS5 sidecar")
            sparse_hits = sparse_index.search(
                query,
                document_ids=document_ids,
                eligible_chunk_ids=eligible_ids,
                top_k=HYBRID_SPARSE_CANDIDATES,
            )
            for hit in sparse_hits:
                position = self._position_by_chunk_id[hit["chunk_id"]]
                channel_scores[position] = float(hit["score"])
                if position not in dense_scores:
                    dense_scores[position] = float(self.vectors[position] @ query_vector)
                    candidates.append(position)

        dense_values = {position: float(dense_scores[position]) for position in candidates}
        dense_min = min(dense_values.values(), default=0.0)
        dense_max = max(dense_values.values(), default=dense_min)
        dense_span = dense_max - dense_min
        dense_normalized = {
            position: (dense_values[position] - dense_min) / dense_span if dense_span > 0 else 0.0
            for position in candidates
        }

        sparse_values = {position: -score for position, score in channel_scores.items()}
        sparse_min = min(sparse_values.values(), default=0.0)
        sparse_max = max(sparse_values.values(), default=sparse_min)
        sparse_span = sparse_max - sparse_min
        sparse_normalized = {
            position: (value - sparse_min) / sparse_span if sparse_span > 0 else 0.0
            for position, value in sparse_values.items()
        }
        fused_scores = {
            position: 0.8 * dense_normalized[position] + 0.2 * sparse_normalized.get(position, 0.0)
            for position in candidates
        }
        ranker = self.statement_ranker if document_ids else None
        priorities = {
            position: ranker.priority(self.chunks[position], wanted) if ranker is not None and wanted else 0
            for position in candidates
        }
        candidates.sort(key=lambda position: (-priorities[position], -fused_scores[position],
                                              self.chunks[position]["chunk_id"]))
        reranker_scores: dict[int, float] = {}
        if use_reranker and candidates:
            reranked = candidates[:RERANK_POOL_SIZE]
            pairs = [(query, str(self.chunks[position].get("text", ""))) for position in reranked]
            reranker = self.reranker
            if reranker is None:
                raise RuntimeError("The selected retrieval policy has no pinned Cross-Encoder")
            with self.model_lock:
                scores = reranker.predict(pairs, batch_size=4)
            score_values = np.asarray(scores, dtype=np.float64).reshape(-1)
            if len(score_values) != len(reranked) or not np.all(np.isfinite(score_values)):
                raise ValueError("The pinned Cross-Encoder returned invalid candidate scores")
            reranker_scores = {
                position: float(score) for position, score in zip(reranked, score_values, strict=True)
            }
            reranked.sort(key=lambda position: (-priorities[position], -reranker_scores[position],
                                                self.chunks[position]["chunk_id"]))
            candidates = reranked + candidates[RERANK_POOL_SIZE:]

        result = []
        for position in candidates[:top_k]:
            row = {
                **self.chunks[position],
                "score": dense_values[position],
                "score_kind": "dense",
                "dense_score": dense_values[position],
                "dense_score_normalized": dense_normalized[position],
                "sparse_score": channel_scores.get(position),
                "sparse_score_normalized": sparse_normalized.get(position, 0.0),
                "fusion_score": fused_scores[position],
                "retrieval_policy": self.retrieval_policy,
                "retrieval_method": "hybrid_fts5" if use_hybrid else "cross_encoder_rerank",
            }
            if position in reranker_scores:
                row["cross_encoder_score"] = reranker_scores[position]
                row["retrieval_method"] = "hybrid_fts5_cross_encoder" if use_hybrid else "cross_encoder_rerank"
            result.append(row)
        return result
