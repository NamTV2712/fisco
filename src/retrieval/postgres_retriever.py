"""PostgreSQL 17 + pgvector + tsvector GIN hybrid retriever implementing the ChunkRetriever contract.

Supports:
- Native pgvector cosine search (`embedding <=> query_vec::vector`) with HNSW index
- Native PostgreSQL GIN full-text search (`search_tsv @@ websearch_to_tsquery('simple', ...)`)
- Reciprocal Rank Fusion (`hybrid`, k=60) + optional bounded Cross-Encoder reranking
- Single-query SQL pushdown for `document_ids`, `market`, `published_on <= cutoff`, and `reporting_scope`
- Portable JSON-vector cosine fallback when running against plain PostgreSQL without `pgvector`
"""

from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from functools import cached_property
from typing import Any, Literal

import numpy as np

from src.decision.requirement_extractor import EvidenceRequirementExtractor
from src.decision.statement_columns import issuer_names_balance_sheet, issuer_names_statement, item8_statement_date
from src.ingestion.period_identity import PeriodKind
from src.retrieval.financial_statement_ranker import STATEMENT_CANDIDATE_POOL, FinancialStatementRanker
from src.storage.metadata_store import PostgresMetadataStore, _norm_iso_date, _vector_literal


RRF_K = 60


def _cosine_sim(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom <= 0.0 or not math.isfinite(denom):
        return 0.0
    return float(np.dot(va, vb) / denom)


class PostgresHybridRetriever:
    """PostgreSQL-backed dense, FTS, and RRF hybrid retriever compatible with SpecialistResearchGraph."""

    supports_concurrent_retrieval = True
    supports_document_scope = True

    def __init__(
        self,
        store: PostgresMetadataStore,
        *,
        embedder: Any | None = None,
        reranker: Any | None = None,
        retrieval_mode: Literal["hybrid", "dense", "fts"] = "hybrid",
        pdf_pages: Any | None = None,
        filing_inventory: Any | None = None,
        trusted_statement_documents: frozenset[str] = frozenset(),
        allowed_documents: frozenset[str] | None = None,
        default_market: str | None = None,
        default_published_by: str | None = None,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.reranker = reranker
        self.retrieval_mode = retrieval_mode
        self.pdf_pages = pdf_pages
        self.filing_inventory = filing_inventory
        self.trusted_statement_documents = trusted_statement_documents
        self.allowed_documents = allowed_documents
        self.default_market = default_market
        self.default_published_by = default_published_by
        self._cell_index: Any = None
        self._model_lock = threading.Lock()
        self._pgvector_enabled: bool | None = None

    @property
    def pgvector_enabled(self) -> bool:
        if self._pgvector_enabled is None:
            self._pgvector_enabled = self.store.has_pgvector()
        return self._pgvector_enabled

    @property
    def statement_document_ids(self) -> frozenset[str]:
        if self.pdf_pages is not None and hasattr(self.pdf_pages, "statements"):
            docs = frozenset(self.pdf_pages.statements)
            return docs if self.allowed_documents is None else docs & self.allowed_documents
        return frozenset()

    @cached_property
    def statement_ranker(self) -> FinancialStatementRanker | None:
        if self.pdf_pages is None or not self.statement_document_ids or self.filing_inventory is None:
            return None
        return FinancialStatementRanker(
            self.pdf_pages, EvidenceRequirementExtractor(), inventory=self.filing_inventory,
            trusted_statement_documents=self.trusted_statement_documents,
        )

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

    def _embed_query(self, query: str) -> list[float] | None:
        if self.embedder is None:
            return None
        with self._model_lock:
            vec = self.embedder.embed_query(query)
        return [float(x) for x in vec]

    @staticmethod
    def _build_where(
        *,
        document_ids: Sequence[str] | None = None,
        market: str | None = None,
        published_by: str | None = None,
        reporting_scope: str | None = None,
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = ["COALESCE(c.metadata_json->>'verification_status', 'VERIFIED') = 'VERIFIED'"]
        params: list[Any] = []
        if document_ids:
            clauses.append("c.filing_id = ANY(%s)")
            params.append(list(document_ids))
        if market:
            clauses.append("f.market = %s")
            params.append(market)
        cutoff = _norm_iso_date(published_by)
        if cutoff is not None:
            clauses.append("f.published_on IS NOT NULL AND f.published_on <= %s")
            params.append(cutoff)
        if reporting_scope:
            clauses.append("COALESCE(c.reporting_scope, f.reporting_scope) = %s")
            params.append(reporting_scope)
        return clauses, params

    @staticmethod
    def _row_to_chunk_payload(row: dict[str, Any], *, score: float, method: str) -> dict[str, Any]:
        meta = dict(row.get("metadata_json") or {})
        pub_raw = row.get("published_on")
        pub_iso = (
            pub_raw.isoformat()
            if pub_raw is not None and hasattr(pub_raw, "isoformat")
            else (str(pub_raw) if pub_raw else None)
        )
        payload: dict[str, Any] = {
            "chunk_id": row["chunk_id"],
            "document_id": row["filing_id"],
            "doc_name": row["filing_id"],
            "market": row["market"],
            "company": row["issuer_name"],
            "issuer_id": row["issuer_id"],
            "ticker": row["ticker"],
            "cik": row["cik"],
            "doc_type": row["form_type"],
            "filing_date": pub_iso,
            "fiscal_period": row["fiscal_period"],
            "reporting_scope": row["reporting_scope"],
            "page_number": row["page_0based"],
            "page_1based": row["page_1based"],
            "section": row["section"] or "document",
            "section_path": row["section_path"] or "",
            "table_id": row["table_id"],
            "line_code": row["line_code"],
            "row_label": row["row_label"],
            "unit": row["unit_label"],
            "text": row["chunk_text"] or "",
            "source_url": row["source_url"],
            "content_sha256": row["content_sha256"],
            "pdf_sha256": row["content_sha256"],
            "score": float(score),
            "retrieval_method": method,
            "backend": "postgres",
        }
        if row.get("span_start") is not None and row.get("span_end") is not None:
            payload["page_text_span"] = [int(row["span_start"]), int(row["span_end"])]
        if row.get("bbox_json") is not None:
            payload["bbox"] = row["bbox_json"]
        for key in ("token_count", "metadata_conflicts", "chunk_index"):
            if meta.get(key) is not None:
                payload[key] = meta[key]
        if row.get("reporting_periods"):
            payload["reporting_periods"] = row["reporting_periods"]
        return payload

    def _search_dense(
        self,
        query_vec: Sequence[float],
        *,
        limit: int,
        document_ids: Sequence[str] | None,
        market: str | None,
        published_by: str | None,
        reporting_scope: str | None,
    ) -> list[dict[str, Any]]:
        clauses, params = self._build_where(
            document_ids=document_ids,
            market=market,
            published_by=published_by,
            reporting_scope=reporting_scope,
        )
        select_cols = """
            c.chunk_id, c.filing_id, f.market, f.issuer_id, f.issuer_name, f.ticker, f.cik,
            f.form_type, f.published_on, COALESCE(c.fiscal_period, f.fiscal_period) AS fiscal_period,
            COALESCE(c.reporting_scope, f.reporting_scope) AS reporting_scope,
            c.page_0based, c.page_1based, c.span_start, c.span_end, c.bbox_json,
            c.section, c.section_path, c.table_id, c.line_code, c.row_label, c.unit_label,
            c.chunk_text, f.source_url, c.content_sha256, c.metadata_json
        """
        if self.pgvector_enabled and len(query_vec) == 768:
            vec_lit = _vector_literal(query_vec)
            clauses.append("c.embedding IS NOT NULL")
            where = "WHERE " + " AND ".join(clauses)
            sql = f"""
                SELECT {select_cols}, (1.0 - (c.embedding <=> %s::vector)) AS dense_score
                FROM chunk_metadata c
                JOIN filing_metadata f ON f.filing_id = c.filing_id
                {where}
                ORDER BY c.embedding <=> %s::vector ASC, c.chunk_id ASC
                LIMIT %s
            """
            with self.store._conn() as db:
                rows = db.execute(sql, (vec_lit, *params, vec_lit, limit)).fetchall()
            return [
                self._row_to_chunk_payload(r, score=float(r["dense_score"]), method="postgres_pgvector")
                for r in rows
            ]

        # Portable cosine fallback over embedding_json (works for non-768d synthetic dims or hosts without vector ext)
        clauses.append("c.embedding_json IS NOT NULL")
        where = "WHERE " + " AND ".join(clauses)
        sql = f"""
            SELECT {select_cols}, c.embedding_json
            FROM chunk_metadata c
            JOIN filing_metadata f ON f.filing_id = c.filing_id
            {where}
        """
        with self.store._conn() as db:
            rows = db.execute(sql, tuple(params)).fetchall()
        scored = [
            (_cosine_sim(query_vec, r["embedding_json"]), r["chunk_id"], r)
            for r in rows
            if isinstance(r.get("embedding_json"), list) and len(r["embedding_json"]) == len(query_vec)
        ]
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [
            self._row_to_chunk_payload(r, score=sc, method="postgres_json_cosine")
            for sc, _, r in scored[:limit]
        ]

    def _search_fts(
        self,
        query: str,
        *,
        limit: int,
        document_ids: Sequence[str] | None,
        market: str | None,
        published_by: str | None,
        reporting_scope: str | None,
    ) -> list[dict[str, Any]]:
        clean_q = " ".join((query or "").split())
        if not clean_q:
            return []
        clauses, params = self._build_where(
            document_ids=document_ids,
            market=market,
            published_by=published_by,
            reporting_scope=reporting_scope,
        )
        clauses.append("c.search_tsv @@ websearch_to_tsquery('simple', %s)")
        where = "WHERE " + " AND ".join(clauses)
        sql = f"""
            SELECT
                c.chunk_id, c.filing_id, f.market, f.issuer_id, f.issuer_name, f.ticker, f.cik,
                f.form_type, f.published_on, COALESCE(c.fiscal_period, f.fiscal_period) AS fiscal_period,
                COALESCE(c.reporting_scope, f.reporting_scope) AS reporting_scope,
                c.page_0based, c.page_1based, c.span_start, c.span_end, c.bbox_json,
                c.section, c.section_path, c.table_id, c.line_code, c.row_label, c.unit_label,
                c.chunk_text, f.source_url, c.content_sha256, c.metadata_json,
                ts_rank_cd(c.search_tsv, websearch_to_tsquery('simple', %s)) AS fts_score
            FROM chunk_metadata c
            JOIN filing_metadata f ON f.filing_id = c.filing_id
            {where}
            ORDER BY fts_score DESC, c.chunk_id ASC
            LIMIT %s
        """
        with self.store._conn() as db:
            rows = db.execute(sql, (clean_q, *params, clean_q, limit)).fetchall()
        return [
            self._row_to_chunk_payload(r, score=float(r["fts_score"]), method="postgres_fts_gin")
            for r in rows
        ]

    def retrieve(
        self,
        query: str,
        top_k: int = 5,
        *,
        document_ids: Sequence[str] | None = None,
        market: str | None = None,
        published_by: str | None = None,
        reporting_scope: str | None = None,
        mode: Literal["hybrid", "dense", "fts"] | None = None,
    ) -> list[dict[str, Any]]:
        if top_k <= 0:
            return []
        if self.allowed_documents is not None:
            selected = self.allowed_documents
            if document_ids is not None:
                selected = selected.intersection(document_ids)
            if not selected:
                return []
            document_ids = sorted(selected)
        active_mode = mode or self.retrieval_mode
        eff_market = market or self.default_market
        eff_cutoff = published_by or self.default_published_by
        ranker = self.statement_ranker if document_ids and active_mode == "hybrid" else None
        wanted = ranker.requirements(query) if ranker else frozenset()
        pool_k = max(top_k * 4, STATEMENT_CANDIDATE_POOL if wanted else 20)

        dense_hits: list[dict[str, Any]] = []
        fts_hits: list[dict[str, Any]] = []

        if active_mode in ("dense", "hybrid"):
            q_vec = self._embed_query(query)
            if q_vec is not None:
                dense_hits = self._search_dense(
                    q_vec,
                    limit=pool_k,
                    document_ids=document_ids,
                    market=eff_market,
                    published_by=eff_cutoff,
                    reporting_scope=reporting_scope,
                )
        if active_mode in ("fts", "hybrid"):
            fts_hits = self._search_fts(
                query,
                limit=pool_k,
                document_ids=document_ids,
                market=eff_market,
                published_by=eff_cutoff,
                reporting_scope=reporting_scope,
            )

        if active_mode == "dense":
            candidates = dense_hits[:top_k]
        elif active_mode == "fts":
            candidates = fts_hits[:top_k]
        else:
            # Reciprocal Rank Fusion (RRF) combining pgvector dense + PostgreSQL GIN FTS
            rrf_scores: dict[str, float] = {}
            by_id: dict[str, dict[str, Any]] = {}
            for rank, item in enumerate(dense_hits, start=1):
                cid = item["chunk_id"]
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
                by_id[cid] = item
            for rank, item in enumerate(fts_hits, start=1):
                cid = item["chunk_id"]
                rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (RRF_K + rank)
                by_id.setdefault(cid, item)
            ordered_ids = sorted(rrf_scores.keys(), key=lambda cid: (-rrf_scores[cid], cid))
            if ranker and wanted:
                ordered_ids.sort(key=lambda cid: -ranker.priority(by_id[cid], wanted))
            candidates = []
            for cid in ordered_ids[: max(top_k, 12)]:
                fused = dict(by_id[cid])
                fused["score"] = rrf_scores[cid]
                fused["retrieval_method"] = "postgres_hybrid_rrf"
                candidates.append(fused)

        if self.reranker is not None and len(candidates) > 1:
            rerank_pool = candidates[:12]
            with self._model_lock:
                pairs = [(query, c.get("text", "")) for c in rerank_pool]
                rr_scores = self.reranker.predict(pairs)
            rescored = [
                (float(sc), c["chunk_id"], {**c, "score": float(sc), "retrieval_method": f"{c['retrieval_method']}+rerank"})
                for sc, c in zip(rr_scores, rerank_pool, strict=True)
            ]
            rescored.sort(key=lambda item: (-item[0], item[1]))
            # The cross-encoder budget limits rescoring, not the caller's result count.
            candidates[:len(rerank_pool)] = [c for _, _, c in rescored]

        return candidates[:top_k]

    def get_source_page(self, document: str, page_number: int) -> str | None:
        if self.allowed_documents is not None and document not in self.allowed_documents:
            return None
        if self.pdf_pages is not None:
            return self.pdf_pages.get(document, page_number)
        chunks = self.get_page_chunks(document, page_number)
        if not chunks:
            return None
        return "\n".join(c.get("text", "") for c in chunks if c.get("text"))

    def get_page_chunks(self, document: str, page_number: int) -> list[dict[str, Any]]:
        return self.get_document_chunks((document,), pages=(page_number,))

    def get_document_chunks(
        self, document_ids: Sequence[str], *, pages: Sequence[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Read verified evidence in a bounded filing scope without fetching embeddings."""
        docs = [d for d in document_ids if self.allowed_documents is None or d in self.allowed_documents]
        if not docs or (pages is not None and not pages):
            return []
        clauses, params = self._build_where(
            document_ids=docs, market=self.default_market, published_by=self.default_published_by,
        )
        if pages is not None:
            clauses.append("c.page_0based = ANY(%s)")
            params.append(list(pages))
        with self.store._conn() as db:
            rows = db.execute(
                f"""SELECT
                       c.chunk_id, c.filing_id, f.market, f.issuer_id, f.issuer_name, f.ticker, f.cik,
                       f.metadata_json->'reporting_periods' AS reporting_periods,
                       f.form_type, f.published_on, COALESCE(c.fiscal_period, f.fiscal_period) AS fiscal_period,
                       COALESCE(c.reporting_scope, f.reporting_scope) AS reporting_scope,
                       c.page_0based, c.page_1based, c.span_start, c.span_end, c.bbox_json,
                       c.section, c.section_path, c.table_id, c.line_code, c.row_label, c.unit_label,
                       c.chunk_text, f.source_url, c.content_sha256, c.metadata_json
                   FROM chunk_metadata c
                   JOIN filing_metadata f ON f.filing_id = c.filing_id
                   WHERE {' AND '.join(clauses)}
                   ORDER BY c.filing_id, c.page_0based, c.chunk_id""",
                params,
            ).fetchall()
        return [self._row_to_chunk_payload(r, score=1.0, method="postgres_page_lookup") for r in rows]

    def retrieve_statement_candidates(
        self, document_ids: tuple[str, ...], kind: PeriodKind, *, top_k: int,
    ) -> list[dict[str, Any]]:
        """Use the physical statement order and the first indexed chunk on each page."""
        if top_k <= 0 or self.pdf_pages is None:
            return []
        matches = []
        for doc in document_ids:
            pages = [p for p, k in self.pdf_pages.statements.get(doc, ()) if k == kind]
            first: dict[int, dict[str, Any]] = {}
            for chunk in self.get_document_chunks((doc,), pages=pages):
                first.setdefault(chunk["page_number"], chunk)
            for page in pages:
                if page in first:
                    matches.append({**first[page], "retrieval_method": "physical_statement_page"})
                    if len(matches) == top_k:
                        return matches
        return matches

    def _statement_text(self, document: str, page: int) -> str | None:
        if self.pdf_pages is None or document not in self.statement_document_ids or not any(
            p == page for p, _ in self.pdf_pages.statements[document]
        ):
            return None
        chunks = self.get_page_chunks(document, page)
        if not chunks or chunks[0].get("metadata_conflicts"):
            return None
        return self.get_source_page(document, page)

    def has_issuer_balance_sheet(self, document: str, page: int, aliases: tuple[str, ...]) -> bool:
        text = self._statement_text(document, page)
        return bool(text and issuer_names_balance_sheet(text, aliases))

    def has_issuer_statement(self, document: str, page: int, aliases: tuple[str, ...]) -> bool:
        text = self._statement_text(document, page)
        return bool(text and issuer_names_statement(text, aliases))

    def get_item8_report_end(self, document: str, page: int, aliases: tuple[str, ...]):
        text = self._statement_text(document, page)
        cover = self.get_source_page(document, 0) if text else None
        return item8_statement_date(cover, text, aliases) if cover and text else None

    def get_note_pages(self, document: str) -> tuple[int, ...]:
        if self.pdf_pages is None or (self.allowed_documents is not None and document not in self.allowed_documents):
            return ()
        return self.pdf_pages.note_pages.get(document, ())

    def get_note_tables(self, document: str, page: int):
        if self.pdf_pages is None or page not in self.get_note_pages(document):
            return ()
        return self.pdf_pages.note_tables(document, page)

    def get_cover_recovery(self, document: str, page: int):
        if self.pdf_pages is None or (self.allowed_documents is not None and document not in self.allowed_documents):
            return None
        return self.pdf_pages.cover_recovery(document, page)

    def get_document_unit_declaration(self, document: str):
        if self.pdf_pages is None or (self.allowed_documents is not None and document not in self.allowed_documents):
            return None
        return self.pdf_pages.monetary_declaration(document)

    def get_document_sha256(self, document: str) -> str | None:
        if self.pdf_pages is not None and hasattr(self.pdf_pages, "pdf_sha256"):
            hit = self.pdf_pages.pdf_sha256.get(document)
            if hit:
                return hit
        filing = self.store.get_filing(document)
        return filing.content_sha256 if filing is not None else None

    def get_document_metadata(self, document: str) -> dict[str, Any] | None:
        filing = self.store.get_filing(document)
        if filing is None:
            return None
        metadata: dict[str, Any] = {
            "document_id": filing.filing_id,
            "doc_name": filing.filing_id,
            "market": filing.market,
            "company": filing.issuer_name,
            "issuer_id": filing.issuer_id,
            "ticker": filing.ticker,
            "cik": filing.cik,
            "doc_type": filing.form_type,
            "filing_date": filing.published_on,
            "fiscal_period": filing.fiscal_period,
            "reporting_scope": filing.reporting_scope,
            "source_url": filing.source_url,
            "content_sha256": filing.content_sha256,
        }
        if self.filing_inventory is not None and (record := self.filing_inventory.get(document)):
            if record.fiscal_year_label is not None:
                metadata["fiscal_year"] = record.fiscal_year_label
            if record.fiscal_quarter is not None:
                metadata["fiscal_quarter"] = f"Q{record.fiscal_quarter}"
            if record.reporting_end_date is not None:
                metadata["reporting_end_date"] = record.reporting_end_date.isoformat()
            if record.filing_form is not None:
                metadata["verified_form"] = record.filing_form
        return metadata


def verify_postgres_retrieval_parity(
    *,
    local_dense_fn: Any,
    pg_retriever: PostgresHybridRetriever,
    queries: Sequence[str],
    top_k: int = 5,
    document_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Compare dense top-K parity between local in-memory cosine and PostgreSQL pgvector."""
    per_query: list[dict[str, Any]] = []
    overlaps: list[float] = []
    for q in queries:
        local_ids = [item["chunk_id"] for item in local_dense_fn(q, top_k=top_k, document_ids=document_ids)]
        pg_dense_ids = [
            item["chunk_id"]
            for item in pg_retriever.retrieve(q, top_k=top_k, document_ids=document_ids, mode="dense")
        ]
        pg_hybrid_ids = [
            item["chunk_id"]
            for item in pg_retriever.retrieve(q, top_k=top_k, document_ids=document_ids, mode="hybrid")
        ]
        overlap = (
            len(set(local_ids) & set(pg_dense_ids)) / len(set(local_ids))
            if local_ids
            else 1.0
        )
        overlaps.append(overlap)
        per_query.append({
            "query": q,
            "dense_overlap": round(overlap, 4),
            "local_top_ids": local_ids,
            "pg_dense_top_ids": pg_dense_ids,
            "pg_hybrid_top_ids": pg_hybrid_ids,
        })
    mean_overlap = round(sum(overlaps) / len(overlaps), 4) if overlaps else 1.0
    return {
        "schema": "fisco-postgres-retrieval-parity-v1",
        "pgvector_enabled": pg_retriever.pgvector_enabled,
        "queries_checked": len(queries),
        "mean_dense_top_k_overlap": mean_overlap,
        "passed": mean_overlap >= 0.95 and len(queries) > 0,
        "details": per_query,
    }
