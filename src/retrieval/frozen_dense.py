"""In-process dense retrieval over a validated, normalized corpus snapshot."""

from __future__ import annotations

import threading
from time import perf_counter
from typing import Any

import numpy as np

from src.decision.credit_facilities import CREDIT_FACILITY_METRICS, evaluate_credit_facility_question
from src.decision.filing_disclosures import (
    BUSINESS_DISCLOSURE_METRICS, filing_industry_relations, filing_segment_disclosures,
    is_segment_list_question, segment_kind_matches,
)
from src.decision.shareholder_votes import SHAREHOLDER_VOTE_METRIC, match_shareholder_proposal
from src.decision.statement_columns import issuer_names_balance_sheet, issuer_names_statement, item8_statement_date
from src.ingestion.period_identity import PeriodKind
from src.research.filing_inventory import FilingDocumentInventory
from src.retrieval.financial_statement_ranker import STATEMENT_CANDIDATE_POOL, FinancialStatementRanker
from src.retrieval.pdf_page_cache import FrozenPdfPages
from src.retrieval.retrieval_timing import (
    RetrievalTimingRecorder, candidate_identities, query_fingerprint, rounded_stages,
)
from src.retrieval.sparse_fts5 import SparseFts5Index


CROSS_ENCODER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
CROSS_ENCODER_REVISION = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
RETRIEVAL_POLICIES = frozenset({
    "statement", "dense", "statement_rerank", "hybrid_statement", "hybrid_statement_rerank",
    "adaptive_no_rerank", "adaptive", "adaptive_v2_no_rerank", "adaptive_v2",
})
RERANK_POOL_SIZE = 20
ADAPTIVE_RERANK_LIMIT = 8
ADAPTIVE_V2_RERANK_LIMIT = 4
ADAPTIVE_V2_COMPETITION_MARGIN = 0.15
HYBRID_DENSE_CANDIDATES = 100
HYBRID_SPARSE_CANDIDATES = 20


class FrozenDenseRetriever:
    supports_concurrent_retrieval = True
    supports_document_scope = True

    def __init__(
        self, chunks: list[dict[str, Any]], vectors: np.ndarray, embedder: Any, *,
        pdf_pages: FrozenPdfPages | None = None, statement_ranker: FinancialStatementRanker | None = None,
        filing_inventory: FilingDocumentInventory | None = None,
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
        self.filing_inventory = filing_inventory or getattr(statement_ranker, "inventory", None)
        self._cell_index = None
        self.trusted_statement_documents = trusted_statement_documents
        if retrieval_policy not in RETRIEVAL_POLICIES:
            raise ValueError(f"retrieval_policy must be one of {sorted(RETRIEVAL_POLICIES)}")
        self.retrieval_policy = retrieval_policy
        self.sparse_index = sparse_index
        self.reranker = reranker
        # Benchmark-only observer; retrieval logic never reads measurements back.
        self.timing_recorder: RetrievalTimingRecorder | None = None
        self._position_by_chunk_id = {row["chunk_id"]: position for position, row in enumerate(chunks)}
        self._tie_order = np.empty(len(chunks), dtype=np.int64)
        for rank, cid in enumerate(sorted(self._position_by_chunk_id)):
            self._tie_order[self._position_by_chunk_id[cid]] = rank
        self._page_chunks = {}
        self._document_metadata: dict[str, dict[str, Any]] = {}
        statement_keys = {
            (doc, page) for doc, pages in pdf_pages.statements.items() for page, _ in pages
        } if pdf_pages else set()
        self._statement_chunks: dict[tuple[str, int], dict[str, Any]] = {}
        for chunk in chunks:
            key = chunk["document_id"], chunk.get("page_number")
            previous_doc = self._document_metadata.get(key[0])
            if previous_doc is None or chunk["chunk_id"] < previous_doc["chunk_id"]:
                self._document_metadata[key[0]] = chunk
            self._page_chunks.setdefault(key, []).append(chunk)
            if key in statement_keys:
                previous = self._statement_chunks.get(key)
                if previous is None or chunk["chunk_id"] < previous["chunk_id"]:
                    self._statement_chunks[key] = chunk
        self.statement_document_ids = frozenset(doc for doc, _ in self._statement_chunks)

    @property
    def cell_index(self):
        if self._cell_index is None and self.pdf_pages is not None:
            from src.retrieval.financial_cell_index import FinancialCellIndex

            self._cell_index = FinancialCellIndex(
                self.pdf_pages,
                self.filing_inventory,
                trusted_documents=self.trusted_statement_documents or None,
            )
        return self._cell_index

    def get_source_page(self, document: str, page_number: int) -> str | None:
        return self.pdf_pages.get(document, page_number) if self.pdf_pages is not None else None

    def get_document_sha256(self, document: str) -> str | None:
        return self.pdf_pages.pdf_sha256.get(document) if self.pdf_pages is not None else None

    def get_document_metadata(self, document: str):
        base = self._document_metadata.get(document)
        inv = self.filing_inventory.get(document) if self.filing_inventory is not None else None
        if inv is None:
            return base
        enriched = dict(base or {})
        if inv.fiscal_year_label is not None:
            enriched.setdefault("fiscal_year", inv.fiscal_year_label)
        if inv.fiscal_quarter is not None:
            enriched.setdefault("fiscal_quarter", f"Q{inv.fiscal_quarter}")
        if inv.reporting_end_date is not None:
            enriched.setdefault("reporting_end_date", inv.reporting_end_date.isoformat())
        if inv.filing_form is not None:
            enriched.setdefault("verified_form", inv.filing_form)
        return enriched

    def get_cover_recovery(self, document: str, page_number: int):
        return self.pdf_pages.cover_recovery(document, page_number) if self.pdf_pages is not None else None

    def get_note_pages(self, document: str) -> tuple[int, ...]:
        return self.pdf_pages.note_pages.get(document, ()) if self.pdf_pages is not None else ()

    def get_note_tables(self, document: str, page_number: int):
        return self.pdf_pages.note_tables(document, page_number) if self.pdf_pages is not None else ()

    def get_page_chunks(self, document: str, page_number: int):
        return sorted(self._page_chunks.get((document, page_number), ()), key=lambda chunk: chunk["chunk_id"])

    def has_issuer_balance_sheet(self, document: str, page_number: int, aliases: tuple[str, ...]) -> bool:
        """Corroborate indexed metadata with the printed name on the pinned physical page."""
        parent = self._statement_chunks.get((document, page_number))
        if not parent or parent.get("doc_name") != document or parent.get("metadata_conflicts"):
            return False
        text = self.get_source_page(document, page_number)
        return bool(text and issuer_names_balance_sheet(text, aliases))

    def has_issuer_statement(self, document: str, page_number: int, aliases: tuple[str, ...]) -> bool:
        """Corroborate indexed metadata with the printed registrant on a consolidated financial statement page."""
        parent = self._statement_chunks.get((document, page_number))
        if not parent or parent.get("doc_name") != document or parent.get("metadata_conflicts"):
            return False
        text = self.get_source_page(document, page_number)
        return bool(text and issuer_names_statement(text, aliases))

    def get_item8_report_end(self, document: str, page_number: int, aliases: tuple[str, ...]):
        parent = self._statement_chunks.get((document, page_number))
        if not parent or parent.get("doc_name") != document or parent.get("metadata_conflicts"):
            return None
        cover = self.get_source_page(document, 0)
        page = self.get_source_page(document, page_number)
        return item8_statement_date(cover, page, aliases) if cover and page else None

    def get_document_unit_declaration(self, document: str):
        return self.pdf_pages.monetary_declaration(document) if self.pdf_pages is not None else None

    def retrieve_statement_candidates(
        self, document_ids: tuple[str, ...], kind: PeriodKind, *, top_k: int,
    ) -> list[dict[str, Any]]:
        started = perf_counter()
        matches = self._statement_candidates(document_ids, kind, top_k=top_k)
        recorder = self.timing_recorder
        if recorder is not None:
            recorder.record({
                "method": "retrieve_statement_candidates",
                "retrieval_policy": self.retrieval_policy,
                "top_k": top_k,
                "document_scope_count": len(document_ids),
                "branch": "physical_statement_page",
                "total_ms": round((perf_counter() - started) * 1000, 3),
                "stages_ms": {},
                "candidates": candidate_identities(matches),
            })
        return matches

    def _statement_candidates(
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
        timing: dict[str, Any] = {}
        started = perf_counter()
        results = self._retrieve(query, top_k, document_ids=document_ids, eligible=eligible, timing=timing)
        recorder = self.timing_recorder
        if recorder is not None:
            recorder.record({
                "method": "retrieve",
                "retrieval_policy": self.retrieval_policy,
                "query_sha256": query_fingerprint(query),
                "top_k": top_k,
                "document_scope_count": len(document_ids),
                "eligible_scope": eligible is not None,
                "branch": timing.get("branch", "empty"),
                "dense_pool_size": timing.get("dense_pool_size", 0),
                "sparse_hit_count": timing.get("sparse_hit_count", 0),
                "rerank_pair_count": timing.get("rerank_pair_count", 0),
                **({"escalation_trigger": timing["escalation_trigger"],
                    "escalation_outcome": timing.get("escalation_outcome")}
                   if "escalation_trigger" in timing else {}),
                **({"triggering_requirement": timing["triggering_requirement"]}
                   if "triggering_requirement" in timing else {}),
                **({"added_evidence_count": timing["added_evidence_count"]}
                   if "added_evidence_count" in timing else {}),
                "total_ms": round((perf_counter() - started) * 1000, 3),
                "stages_ms": rounded_stages(timing),
                "candidates": candidate_identities(results),
            })
        return results

    def _retrieve(
        self, query: str, top_k: int, *,
        document_ids: tuple[str, ...], eligible: np.ndarray | None, timing: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if top_k <= 0:
            return []
        lock_started = perf_counter()
        with self.model_lock:
            embed_started = perf_counter()
            query_vector = np.asarray(self.embedder.embed_query(query), dtype=np.float32)
        dense_started = perf_counter()
        timing["embedding_lock_wait_ms"] = (embed_started - lock_started) * 1000
        timing["query_embedding_ms"] = (dense_started - embed_started) * 1000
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
        analysis_started = perf_counter()
        timing["dense_search_ms"] = (analysis_started - dense_started) * 1000
        ranker = self.statement_ranker if document_ids else None
        wanted = ranker.requirements(query) if ranker is not None else frozenset()
        topics = {metric.metric_id for metric in ranker.extractor.extract(query).metrics} if ranker is not None else set()
        industry_lookup = "industry" in topics
        segment_lookup = len(topics) == 1 and topics <= BUSINESS_DISCLOSURE_METRICS and is_segment_list_question(query)
        bound_lookup = topics == {"customer_concentration"}
        is_adaptive = self.retrieval_policy in {"adaptive_no_rerank", "adaptive"}
        is_adaptive_v2 = self.retrieval_policy in {"adaptive_v2_no_rerank", "adaptive_v2"}
        is_hybrid = self.retrieval_policy in {"hybrid_statement", "hybrid_statement_rerank"}
        use_reranker = self.retrieval_policy in {"statement_rerank", "hybrid_statement_rerank"}
        if (is_hybrid or is_adaptive or is_adaptive_v2) and self.sparse_index is None:
            raise RuntimeError("The selected hybrid/adaptive retrieval policy requires its verified FTS5 sidecar")
        if (use_reranker or self.retrieval_policy in {"adaptive", "adaptive_v2"}) and self.reranker is None:
            raise RuntimeError("The selected retrieval policy requires the pinned Cross-Encoder")
        specialized_lookup = industry_lookup or segment_lookup or bound_lookup
        if is_hybrid or use_reranker or is_adaptive or is_adaptive_v2:
            pool_size = max(top_k, HYBRID_DENSE_CANDIDATES)
        else:
            pool_size = max(top_k, STATEMENT_CANDIDATE_POOL) if wanted or specialized_lookup else top_k
        sort_started = perf_counter()
        timing["query_analysis_ms"] = (sort_started - analysis_started) * 1000
        ties = self._tie_order if positions is None else self._tie_order[positions]
        local_order = [int(position) for position in np.lexsort((ties, -scores))[:pool_size]
                       if np.isfinite(scores[position])]
        order = local_order if positions is None else [int(positions[position]) for position in local_order]
        dense_scores = dict(zip(order, scores[local_order], strict=True))
        branch_started = perf_counter()
        timing["dense_search_ms"] += (branch_started - sort_started) * 1000
        timing["dense_pool_size"] = len(order)
        if ranker is not None and bound_lookup:
            timing["branch"] = "bound_disclosure"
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
            timing["disclosure_scan_ms"] = (perf_counter() - branch_started) * 1000
            return [
                {**self.chunks[position], "text": matched_pages[position], "token_count": count_tokens(matched_pages[position]),
                 "score": float(dense_scores[position]),
                 "score_kind": "dense", "retrieval_method": "filing_disclosure"}
                if position in matched_pages else
                {**self.chunks[position], "score": float(dense_scores[position]), "score_kind": "dense"}
                for position in order[:top_k]
            ]
        if is_adaptive_v2 and not specialized_lookup:
            return self._retrieve_adaptive_v2(
                query, top_k, order, dense_scores, query_vector, scope,
                document_ids=document_ids, wanted=wanted, topics=topics,
                allow_rerank=self.retrieval_policy == "adaptive_v2",
                timing=timing, has_eligible_mask=eligible is not None,
                branch_started=branch_started,
            )
        if is_adaptive and not specialized_lookup:
            return self._retrieve_adaptive(
                query, top_k, order, dense_scores, query_vector, scope,
                document_ids=document_ids, wanted=wanted,
                allow_rerank=self.retrieval_policy == "adaptive",
                timing=timing, has_eligible_mask=eligible is not None,
                branch_started=branch_started,
            )
        if (is_hybrid or use_reranker) and not specialized_lookup:
            timing["branch"] = "policy_candidates"
            return self._rank_policy_candidates(
                query, top_k, order, dense_scores, query_vector, scope,
                document_ids=document_ids, wanted=wanted,
                use_hybrid=is_hybrid, use_reranker=use_reranker, timing=timing,
                has_eligible_mask=eligible is not None,
            )
        if ranker is not None and wanted:
            ranked = sorted(order, key=lambda position: -ranker.priority(self.chunks[position], wanted))
            timing["statement_rank_ms"] = (perf_counter() - branch_started) * 1000
            timing["branch"] = "statement_slot_rank"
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

            disclosure_started = perf_counter()
            order = sorted(order, key=lambda position: not explicit_disclosure(position))
            timing["disclosure_scan_ms"] = (perf_counter() - disclosure_started) * 1000
            timing["branch"] = "disclosure_order"
        timing.setdefault("branch", "dense")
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
        timing: dict[str, Any] | None = None,
        has_eligible_mask: bool = True,
    ) -> list[dict[str, Any]]:
        timing = {} if timing is None else timing
        candidates = list(dense_order[:HYBRID_DENSE_CANDIDATES])
        channel_scores: dict[int, float] = {}
        sparse_hits: list[dict[str, Any]] = []
        if use_hybrid:
            scope_started = perf_counter()
            eligible_ids = None
            if has_eligible_mask and scope is not None:
                eligible_ids = frozenset(
                    self.chunks[int(position)]["chunk_id"] for position in np.flatnonzero(scope)
                )
            sparse_index = self.sparse_index
            if sparse_index is None:
                raise RuntimeError("The selected hybrid retrieval policy has no verified FTS5 sidecar")
            search_started = perf_counter()
            timing["sparse_scope_ms"] = (search_started - scope_started) * 1000
            sparse_hits = sparse_index.search(
                query,
                document_ids=document_ids,
                eligible_chunk_ids=eligible_ids,
                top_k=HYBRID_SPARSE_CANDIDATES,
            )
            timing["sparse_search_ms"] = (perf_counter() - search_started) * 1000
            timing["sparse_hit_count"] = len(sparse_hits)
        fusion_started = perf_counter()
        if use_hybrid:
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
        timing["fusion_ms"] = (perf_counter() - fusion_started) * 1000
        if use_reranker and candidates:
            reranked = candidates[:RERANK_POOL_SIZE]
            pairs = [(query, str(self.chunks[position].get("text", ""))) for position in reranked]
            reranker = self.reranker
            if reranker is None:
                raise RuntimeError("The selected retrieval policy has no pinned Cross-Encoder")
            timing["rerank_pair_count"] = len(pairs)
            rerank_lock_started = perf_counter()
            with self.model_lock:
                rerank_started = perf_counter()
                scores = reranker.predict(pairs, batch_size=4)
            timing["cross_encoder_lock_wait_ms"] = (rerank_started - rerank_lock_started) * 1000
            timing["cross_encoder_ms"] = (perf_counter() - rerank_started) * 1000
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

    def _retrieve_adaptive(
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
        allow_rerank: bool,
        timing: dict[str, Any],
        has_eligible_mask: bool,
        branch_started: float,
    ) -> list[dict[str, Any]]:
        """Start with statement; escalate once to scoped FTS5, and bounded MiniLM <=8 only on cutoff competition."""
        ranker = self.statement_ranker if document_ids else None
        if ranker is not None and wanted:
            ranked = sorted(dense_order, key=lambda position: -ranker.priority(self.chunks[position], wanted))
            timing["statement_rank_ms"] = (perf_counter() - branch_started) * 1000
            covered: set[tuple[str, str | None]] = set()
            for position in ranked[:top_k]:
                covered.update(ranker.matched_slots(self.chunks[position], wanted))
            if wanted.issubset(covered):
                timing["branch"] = "adaptive_statement_direct"
                timing["escalation_trigger"] = "none"
                timing["escalation_outcome"] = "statement_satisfied"
                if ranked[:top_k] != dense_order[:top_k]:
                    return [
                        {
                            **self.chunks[position],
                            "score": float(len(ranked) - rank),
                            "score_kind": "rank",
                            "dense_score": float(dense_scores[position]),
                            "retrieval_policy": self.retrieval_policy,
                            "retrieval_method": "statement_slot_rank",
                            "escalation_trigger": "none",
                        }
                        for rank, position in enumerate(ranked[:top_k])
                    ]
                return [
                    {
                        **self.chunks[position],
                        "score": float(dense_scores[position]),
                        "score_kind": "dense",
                        "retrieval_policy": self.retrieval_policy,
                        "escalation_trigger": "none",
                    }
                    for position in ranked[:top_k]
                ]

        # Escalation stage 1: reuse dense scores + scoped FTS5 once for missing named requirement.
        scope_started = perf_counter()
        eligible_ids = None
        if has_eligible_mask and scope is not None:
            eligible_ids = frozenset(
                self.chunks[int(position)]["chunk_id"] for position in np.flatnonzero(scope)
            )
        sparse_index = self.sparse_index
        if sparse_index is None:
            raise RuntimeError("Adaptive retrieval requires its verified FTS5 sidecar")
        search_started = perf_counter()
        timing["sparse_scope_ms"] = (search_started - scope_started) * 1000
        sparse_hits = sparse_index.search(
            query,
            document_ids=document_ids,
            eligible_chunk_ids=eligible_ids,
            top_k=HYBRID_SPARSE_CANDIDATES,
        )
        timing["sparse_search_ms"] = (perf_counter() - search_started) * 1000
        timing["sparse_hit_count"] = len(sparse_hits)

        fusion_started = perf_counter()
        candidates = list(dense_order[:HYBRID_DENSE_CANDIDATES])
        channel_scores: dict[int, float] = {}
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
        priorities = {
            position: ranker.priority(self.chunks[position], wanted) if ranker is not None and wanted else 0
            for position in candidates
        }
        candidates.sort(key=lambda position: (
            -priorities[position], -fused_scores[position], self.chunks[position]["chunk_id"],
        ))
        timing["fusion_ms"] = (perf_counter() - fusion_started) * 1000

        # Check if FTS5 escalation alone satisfied all named requirements cleanly.
        hybrid_satisfied = False
        if ranker is not None and wanted:
            hybrid_covered: set[tuple[str, str | None]] = set()
            for position in candidates[:top_k]:
                hybrid_covered.update(ranker.matched_slots(self.chunks[position], wanted))
            hybrid_satisfied = wanted.issubset(hybrid_covered)

        # Escalation stage 2: rerank <=8 competing same-priority candidates straddling the top_k cutoff.
        reranker_scores: dict[int, float] = {}
        trigger = "missing_requirement"
        outcome = "hybrid_only"
        if allow_rerank and not hybrid_satisfied and len(candidates) > top_k:
            cutoff_priority = priorities[candidates[top_k - 1]]
            tier_indices = [idx for idx, pos in enumerate(candidates) if priorities[pos] == cutoff_priority]
            above = [idx for idx in tier_indices if idx < top_k]
            below = [idx for idx in tier_indices if idx >= top_k]
            if above and below:
                half = ADAPTIVE_RERANK_LIMIT // 2
                take_above = min(len(above), half)
                take_below = min(len(below), ADAPTIVE_RERANK_LIMIT - take_above)
                if take_above + take_below < ADAPTIVE_RERANK_LIMIT and len(above) > take_above:
                    take_above = min(len(above), ADAPTIVE_RERANK_LIMIT - take_below)
                window_indices = above[-take_above:] + below[:take_below]
                window_positions = [candidates[idx] for idx in window_indices]
                reranker = self.reranker
                if reranker is None:
                    raise RuntimeError("Adaptive retrieval requires the pinned Cross-Encoder")
                pairs = [(query, str(self.chunks[pos].get("text", ""))) for pos in window_positions]
                timing["rerank_pair_count"] = len(pairs)
                rerank_lock_started = perf_counter()
                with self.model_lock:
                    rerank_started = perf_counter()
                    scores = reranker.predict(pairs, batch_size=4)
                timing["cross_encoder_lock_wait_ms"] = (rerank_started - rerank_lock_started) * 1000
                timing["cross_encoder_ms"] = (perf_counter() - rerank_started) * 1000
                score_values = np.asarray(scores, dtype=np.float64).reshape(-1)
                if len(score_values) != len(window_positions) or not np.all(np.isfinite(score_values)):
                    raise ValueError("The pinned Cross-Encoder returned invalid candidate scores")
                reranker_scores = {
                    pos: float(score) for pos, score in zip(window_positions, score_values, strict=True)
                }
                reranked_window = sorted(
                    window_positions,
                    key=lambda pos: (-reranker_scores[pos], self.chunks[pos]["chunk_id"]),
                )
                for idx, pos in zip(window_indices, reranked_window, strict=True):
                    candidates[idx] = pos
                trigger = "missing_requirement_cutoff_competition"
                outcome = "hybrid_plus_bounded_rerank"

        timing["branch"] = f"adaptive_{outcome}"
        timing["escalation_trigger"] = trigger
        timing["escalation_outcome"] = outcome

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
                "retrieval_method": (
                    "adaptive_fts5_cross_encoder" if position in reranker_scores else "adaptive_fts5"
                ),
                "escalation_trigger": trigger,
                "escalation_outcome": outcome,
            }
            if position in reranker_scores:
                row["cross_encoder_score"] = reranker_scores[position]
            result.append(row)
        return result

    def _disclosure_requirement_satisfied(
        self,
        *,
        query: str,
        topics: set[str],
        positions: list[int],
        ranker: FinancialStatementRanker | None,
    ) -> bool:
        """Check whether structured disclosure requirements (credit facilities, shareholder votes) are already satisfied."""
        if not topics:
            return True
        disclosure_topics = topics & (CREDIT_FACILITY_METRICS | {SHAREHOLDER_VOTE_METRIC})
        if not disclosure_topics:
            return True
        company = "company"
        if ranker is not None:
            req = ranker.extractor.extract(query)
            if req.entities:
                company = req.entities[0].canonical_name
        for pos in positions:
            text = str(self.chunks[pos].get("text") or "")
            for metric_id in disclosure_topics:
                if metric_id in CREDIT_FACILITY_METRICS:
                    if evaluate_credit_facility_question(question=query, company=company, text=text) is not None:
                        return True
                elif metric_id == SHAREHOLDER_VOTE_METRIC:
                    if match_shareholder_proposal(question=query, company=company, text=text) is not None:
                        return True
        return False

    def _retrieve_adaptive_v2(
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
        topics: set[str],
        allow_rerank: bool,
        timing: dict[str, Any],
        has_eligible_mask: bool,
        branch_started: float,
    ) -> list[dict[str, Any]]:
        """M4.4 targeted adaptive challenger: typed numeric+disclosure requirements, <=4 MiniLM cap, 0 rerank on empty requirements."""
        ranker = self.statement_ranker if document_ids else None
        disclosure_reqs = tuple(sorted(topics & (CREDIT_FACILITY_METRICS | {SHAREHOLDER_VOTE_METRIC})))
        has_typed_reqs = bool(wanted or disclosure_reqs)

        # Compute statement baseline order first.
        if ranker is not None and wanted:
            statement_order = sorted(dense_order, key=lambda pos: -ranker.priority(self.chunks[pos], wanted))
            timing["statement_rank_ms"] = (perf_counter() - branch_started) * 1000
        else:
            statement_order = list(dense_order)

        def _return_statement(trigger: str, outcome: str) -> list[dict[str, Any]]:
            timing["branch"] = f"adaptive_v2_{outcome}"
            timing["escalation_trigger"] = trigger
            timing["escalation_outcome"] = outcome
            timing["triggering_requirement"] = None
            timing["added_evidence_count"] = 0
            if ranker is not None and wanted and statement_order[:top_k] != dense_order[:top_k]:
                return [
                    {
                        **self.chunks[pos],
                        "score": float(len(statement_order) - rank),
                        "score_kind": "rank",
                        "dense_score": float(dense_scores[pos]),
                        "retrieval_policy": self.retrieval_policy,
                        "retrieval_method": "statement_slot_rank",
                        "escalation_trigger": trigger,
                        "escalation_outcome": outcome,
                    }
                    for rank, pos in enumerate(statement_order[:top_k])
                ]
            return [
                {
                    **self.chunks[pos],
                    "score": float(dense_scores[pos]),
                    "score_kind": "dense",
                    "retrieval_policy": self.retrieval_policy,
                    "escalation_trigger": trigger,
                    "escalation_outcome": outcome,
                }
                for pos in statement_order[:top_k]
            ]

        # Rule 1: ZERO escalation and ZERO reranker calls when typed requirement list is empty!
        if not has_typed_reqs:
            return _return_statement("empty_requirements", "statement_direct_no_requirements")

        # Rule 2: Check whether statement top_k already satisfies ALL typed numeric + disclosure requirements.
        missing_numeric: list[str] = []
        if ranker is not None and wanted:
            covered: set[tuple[str, str | None]] = set()
            for pos in statement_order[:top_k]:
                covered.update(ranker.matched_slots(self.chunks[pos], wanted))
            for slot in sorted(wanted, key=lambda s: (s[0], s[1] or "")):
                if slot not in covered:
                    missing_numeric.append(f"{slot[0]}:{slot[1] or 'any'}")
        disclosure_ok = self._disclosure_requirement_satisfied(
            query=query, topics=topics, positions=statement_order[:top_k], ranker=ranker,
        )
        missing_disclosures = [] if disclosure_ok else list(disclosure_reqs)
        missing_all = missing_numeric + missing_disclosures
        if not missing_all:
            return _return_statement("none", "statement_satisfied")

        triggering_req = missing_all[0]
        statement_top_set = set(statement_order[:top_k])

        # Stage 1 escalation: scoped FTS5 + Nomic fusion once for missing named requirement.
        scope_started = perf_counter()
        eligible_ids = None
        if has_eligible_mask and scope is not None:
            eligible_ids = frozenset(
                self.chunks[int(pos)]["chunk_id"] for pos in np.flatnonzero(scope)
            )
        sparse_index = self.sparse_index
        if sparse_index is None:
            raise RuntimeError("Adaptive v2 retrieval requires its verified FTS5 sidecar")
        search_started = perf_counter()
        timing["sparse_scope_ms"] = (search_started - scope_started) * 1000
        sparse_hits = sparse_index.search(
            query,
            document_ids=document_ids,
            eligible_chunk_ids=eligible_ids,
            top_k=HYBRID_SPARSE_CANDIDATES,
        )
        timing["sparse_search_ms"] = (perf_counter() - search_started) * 1000
        timing["sparse_hit_count"] = len(sparse_hits)

        fusion_started = perf_counter()
        candidates = list(dense_order[:HYBRID_DENSE_CANDIDATES])
        channel_scores: dict[int, float] = {}
        for hit in sparse_hits:
            pos = self._position_by_chunk_id[hit["chunk_id"]]
            channel_scores[pos] = float(hit["score"])
            if pos not in dense_scores:
                dense_scores[pos] = float(self.vectors[pos] @ query_vector)
                candidates.append(pos)

        dense_values = {pos: float(dense_scores[pos]) for pos in candidates}
        dense_min = min(dense_values.values(), default=0.0)
        dense_max = max(dense_values.values(), default=dense_min)
        dense_span = dense_max - dense_min
        dense_normalized = {
            pos: (dense_values[pos] - dense_min) / dense_span if dense_span > 0 else 0.0
            for pos in candidates
        }
        sparse_values = {pos: -score for pos, score in channel_scores.items()}
        sparse_min = min(sparse_values.values(), default=0.0)
        sparse_max = max(sparse_values.values(), default=sparse_min)
        sparse_span = sparse_max - sparse_min
        sparse_normalized = {
            pos: (val - sparse_min) / sparse_span if sparse_span > 0 else 0.0
            for pos, val in sparse_values.items()
        }
        fused_scores = {
            pos: 0.8 * dense_normalized[pos] + 0.2 * sparse_normalized.get(pos, 0.0)
            for pos in candidates
        }
        priorities = {
            pos: ranker.priority(self.chunks[pos], wanted) if ranker is not None and wanted else 0
            for pos in candidates
        }
        candidates.sort(key=lambda pos: (-priorities[pos], -fused_scores[pos], self.chunks[pos]["chunk_id"]))
        timing["fusion_ms"] = (perf_counter() - fusion_started) * 1000

        # Re-check missing requirement after FTS5 fusion.
        hybrid_numeric_ok = True
        if ranker is not None and wanted:
            h_cov: set[tuple[str, str | None]] = set()
            for pos in candidates[:top_k]:
                h_cov.update(ranker.matched_slots(self.chunks[pos], wanted))
            hybrid_numeric_ok = wanted.issubset(h_cov)
        hybrid_disc_ok = self._disclosure_requirement_satisfied(
            query=query, topics=topics, positions=candidates[:top_k], ranker=ranker,
        )
        hybrid_satisfied = hybrid_numeric_ok and hybrid_disc_ok

        # Stage 2 escalation: invoke MiniLM ONLY if requirement remains unresolved AND genuinely competing candidates straddle cutoff (<=4 pairs).
        reranker_scores: dict[int, float] = {}
        trigger = f"missing_requirement:{triggering_req}"
        outcome = "hybrid_satisfied" if hybrid_satisfied else "hybrid_only"

        if allow_rerank and not hybrid_satisfied and len(candidates) > top_k:
            cutoff_priority = priorities[candidates[top_k - 1]]
            cutoff_score = fused_scores[candidates[top_k - 1]]
            next_score = fused_scores[candidates[top_k]]
            genuinely_competing = (
                priorities[candidates[top_k]] == cutoff_priority
                and abs(cutoff_score - next_score) <= ADAPTIVE_V2_COMPETITION_MARGIN
            )
            if genuinely_competing:
                tier_indices = [idx for idx, pos in enumerate(candidates) if priorities[pos] == cutoff_priority]
                above = [idx for idx in tier_indices if idx < top_k]
                below = [idx for idx in tier_indices if idx >= top_k]
                if above and below:
                    half = ADAPTIVE_V2_RERANK_LIMIT // 2
                    take_above = min(len(above), half)
                    take_below = min(len(below), ADAPTIVE_V2_RERANK_LIMIT - take_above)
                    if take_above + take_below < ADAPTIVE_V2_RERANK_LIMIT and len(above) > take_above:
                        take_above = min(len(above), ADAPTIVE_V2_RERANK_LIMIT - take_below)
                    window_indices = above[-take_above:] + below[:take_below]
                    window_positions = [candidates[idx] for idx in window_indices]
                    reranker = self.reranker
                    if reranker is None:
                        raise RuntimeError("Adaptive v2 retrieval requires the pinned Cross-Encoder")
                    pairs = [(query, str(self.chunks[pos].get("text", ""))) for pos in window_positions]
                    timing["rerank_pair_count"] = len(pairs)
                    rerank_lock_started = perf_counter()
                    with self.model_lock:
                        rerank_started = perf_counter()
                        scores = reranker.predict(pairs, batch_size=4)
                    timing["cross_encoder_lock_wait_ms"] = (rerank_started - rerank_lock_started) * 1000
                    timing["cross_encoder_ms"] = (perf_counter() - rerank_started) * 1000
                    score_values = np.asarray(scores, dtype=np.float64).reshape(-1)
                    if len(score_values) != len(window_positions) or not np.all(np.isfinite(score_values)):
                        raise ValueError("The pinned Cross-Encoder returned invalid candidate scores")
                    reranker_scores = {
                        pos: float(score) for pos, score in zip(window_positions, score_values, strict=True)
                    }
                    reranked_window = sorted(
                        window_positions,
                        key=lambda pos: (-reranker_scores[pos], self.chunks[pos]["chunk_id"]),
                    )
                    for idx, pos in zip(window_indices, reranked_window, strict=True):
                        candidates[idx] = pos
                    outcome = "hybrid_plus_bounded_rerank_4"

        added_evidence = len(set(candidates[:top_k]) - statement_top_set)
        timing["branch"] = f"adaptive_v2_{outcome}"
        timing["escalation_trigger"] = trigger
        timing["escalation_outcome"] = outcome
        timing["triggering_requirement"] = triggering_req
        timing["added_evidence_count"] = added_evidence

        result = []
        for pos in candidates[:top_k]:
            row = {
                **self.chunks[pos],
                "score": dense_values[pos],
                "score_kind": "dense",
                "dense_score": dense_values[pos],
                "dense_score_normalized": dense_normalized[pos],
                "sparse_score": channel_scores.get(pos),
                "sparse_score_normalized": sparse_normalized.get(pos, 0.0),
                "fusion_score": fused_scores[pos],
                "retrieval_policy": self.retrieval_policy,
                "retrieval_method": (
                    "adaptive_v2_fts5_cross_encoder" if pos in reranker_scores else "adaptive_v2_fts5"
                ),
                "escalation_trigger": trigger,
                "escalation_outcome": outcome,
                "triggering_requirement": triggering_req,
            }
            if pos in reranker_scores:
                row["cross_encoder_score"] = reranker_scores[pos]
            result.append(row)
        return result
