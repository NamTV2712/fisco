"""Level 2 verification tests: PostgreSQL 17 + pgvector HNSW + GIN FTS hybrid retrieval & API."""

from __future__ import annotations

import json
import os
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from configs.settings import Settings
from src.ingestion.period_identity import PeriodKind
from src.research.filing_scope import FilingScope, ScopedFilingRetriever
from src.retrieval.postgres_retriever import (
    PostgresHybridRetriever,
    _cosine_sim,
    verify_postgres_retrieval_parity,
)
from src.storage.metadata_store import (
    ChunkMetadataRecord,
    FilingMetadataRecord,
    LocalMetadataStore,
    PostgresMetadataStore,
    _vector_literal,
    load_sec_texts_and_embeddings,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SEC_CHUNKS = REPO_ROOT / "data" / "acceptance-2026-v2" / "index" / "corpus_chunks.jsonl"
SAMPLE_SEC_EMBEDDINGS = REPO_ROOT / "data" / "acceptance-2026-v2" / "index" / "embedded_chunks.jsonl"
VN_PILOT_DIR = REPO_ROOT / ".local" / "vn-pilot"


def _test_dsn() -> str | None:
    return os.environ.get("FILINGSCOPE_TEST_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")


# ---------------------------------------------------------------------------
# Offline unit tests (always execute without PostgreSQL)
# ---------------------------------------------------------------------------


def test_postgres_statement_lookup_and_recovery_stay_in_scope(monkeypatch):
    pages = SimpleNamespace(statements={
        "A": ((5, PeriodKind.INSTANT), (2, PeriodKind.DURATION), (3, PeriodKind.INSTANT)),
        "B": ((0, PeriodKind.INSTANT),),
    })
    pg = PostgresHybridRetriever(None, pdf_pages=pages, allowed_documents=frozenset({"A"}))
    assert pg.statement_document_ids == {"A"}
    assert pg.get_document_chunks(("B",)) == []
    assert pg.get_document_chunks(()) == []
    assert pg.get_source_page("B", 0) is None
    calls = []

    def fetch(docs, *, pages=None):
        calls.append((docs, pages))
        return [
            {"document_id": "A", "chunk_id": cid, "page_number": page}
            for page, cid in [(3, "a"), (5, "b"), (5, "c")]
        ]

    monkeypatch.setattr(pg, "get_document_chunks", fetch)
    scoped = ScopedFilingRetriever(pg, FilingScope("Issuer", ("A", "B"), pinned_document="A"))
    hits = scoped.retrieve_statement_candidates(("B", "A"), PeriodKind.INSTANT, top_k=1)
    assert [hit["chunk_id"] for hit in hits] == ["b"]
    assert hits[0]["retrieval_method"] == "physical_statement_page"
    assert calls == [(("A",), [5, 3])]
    assert [chunk["chunk_id"] for chunk in scoped.chunks] == ["a", "b", "c"]
    assert len(scoped.chunks) == 3
    assert calls[1:] == [(("A",), None)]


def test_default_settings_use_postgres_primary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("METADATA_BACKEND", raising=False)
    monkeypatch.delenv("RETRIEVAL_BACKEND", raising=False)
    s = Settings(_env_file=None)
    assert s.metadata_backend == "postgres"
    assert s.retrieval_backend == "postgres"


def test_vector_literal_and_cosine_helpers() -> None:
    assert _vector_literal([1.0, -0.5, 0.25]) == "[1,-0.5,0.25]"
    assert _cosine_sim([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert _cosine_sim([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert _cosine_sim([], []) == 0.0


def test_load_sec_texts_and_embeddings_synthetic(tmp_path: Path) -> None:
    chunks_path = tmp_path / "corpus_chunks.jsonl"
    emb_path = tmp_path / "embedded_chunks.jsonl"
    manifest_path = tmp_path / "embedding_manifest.json"

    chunks_path.write_text(
        json.dumps({"chunk_id": "c1", "text": "Total revenue was $84 billion in FY2026."}) + "\n",
        encoding="utf-8",
    )
    emb_path.write_text(
        json.dumps({"chunk_id": "c1", "embedding": [0.1, 0.2, 0.3]}) + "\n",
        encoding="utf-8",
    )
    manifest_path.write_text(json.dumps({"embedding_revision": "rev-test"}), encoding="utf-8")

    texts, vectors, rev = load_sec_texts_and_embeddings(chunks_path)
    assert texts == {"c1": "Total revenue was $84 billion in FY2026."}
    assert vectors == {"c1": [0.1, 0.2, 0.3]}
    assert rev == "rev-test"


def test_init_postgres_backends_noop_when_local() -> None:
    from scripts.run_local_research import _init_postgres_backends

    store, ret = _init_postgres_backends(
        metadata_backend="local",
        retrieval_backend="local",
        dsn=None,
        graph=object(),
    )
    assert store is None
    assert ret is None


# ---------------------------------------------------------------------------
# Live PostgreSQL 17 + pgvector HNSW + GIN FTS integration tests
# ---------------------------------------------------------------------------


class _LookupEmbedder:
    """Deterministic test embedder mapping query strings to real 768-dim vectors."""

    def __init__(self, vectors_by_query: dict[str, list[float]]) -> None:
        self._map = vectors_by_query

    def embed_query(self, query: str) -> list[float]:
        return self._map[query]


class _MinimalGraph:
    def __init__(self, retriever: Any) -> None:
        self.retriever = retriever
        self.router = type("R", (), {"corpus_map": type("CM", (), {"documents": []})()})()
        self.sec_client = None


@pytest.mark.parametrize("mode", ["dense", "fts", "hybrid"])
def test_reranking_preserves_requested_results_beyond_the_model_window(monkeypatch, mode):
    class Reranker:
        def predict(self, pairs):
            assert len(pairs) == 12
            return list(range(len(pairs)))

    hits = [{"chunk_id": f"c{i:02d}", "text": f"chunk {i}", "retrieval_method": "stub"} for i in range(25)]
    retriever = PostgresHybridRetriever(
        store=object(), embedder=_LookupEmbedder({"revenue": [1.0]}), reranker=Reranker(),
    )
    monkeypatch.setattr(retriever, "_search_dense", lambda *args, **kwargs: hits)
    monkeypatch.setattr(retriever, "_search_fts", lambda *args, **kwargs: hits)
    results = retriever.retrieve("revenue", top_k=20, mode=mode)
    expected_order = [*reversed(range(12)), *range(12, 20)]
    assert [h["chunk_id"] for h in results] == [f"c{i:02d}" for i in expected_order]
    assert sum(h["retrieval_method"].endswith("+rerank") for h in results) == 12


@pytest.fixture()
def pg_store() -> Any:
    dsn = _test_dsn()
    if not dsn:
        pytest.skip("Set FILINGSCOPE_TEST_DATABASE_URL to run live PostgreSQL pgvector tests")
    store = PostgresMetadataStore(dsn)
    store.migrate()
    with store._conn() as db:
        db.execute("TRUNCATE TABLE chunk_metadata, filing_metadata RESTART IDENTITY CASCADE")
        db.commit()
    try:
        yield store
    finally:
        with store._conn() as db:
            db.execute("TRUNCATE TABLE chunk_metadata, filing_metadata RESTART IDENTITY CASCADE")
            db.commit()


def test_pgvector_migration_indexes_and_fts(pg_store: PostgresMetadataStore) -> None:
    assert pg_store.has_pgvector() is True
    with pg_store._pilot.connection() as db:
        indexes = {
            row["indexname"]
            for row in db.execute(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'chunk_metadata'"
            ).fetchall()
        }
    assert "idx_chunk_metadata_fts_gin" in indexes
    assert "idx_chunk_metadata_embedding_hnsw" in indexes


def test_pgvector_hybrid_retrieval_filters_and_cutoff(pg_store: PostgresMetadataStore) -> None:
    f_old = FilingMetadataRecord(
        filing_id="ACME_FY2023_10K",
        market="US_SEC",
        provider="sec_edgar",
        issuer_id="0000123456",
        issuer_name="Acme Corp",
        ticker="ACME",
        cik="0000123456",
        form_type="10-K",
        fiscal_period="FY2023",
        reporting_scope="consolidated",
        filing_version_id="ACME_FY2023_10K:v1",
        content_sha256="a" * 64,
        published_on="2024-02-20",
        pdf_pages=10,
    )
    f_new = FilingMetadataRecord(
        filing_id="ACME_FY2024_10K",
        market="US_SEC",
        provider="sec_edgar",
        issuer_id="0000123456",
        issuer_name="Acme Corp",
        ticker="ACME",
        cik="0000123456",
        form_type="10-K",
        fiscal_period="FY2024",
        reporting_scope="consolidated",
        filing_version_id="ACME_FY2024_10K:v1",
        content_sha256="b" * 64,
        published_on="2025-02-25",
        pdf_pages=12,
        metadata={"reporting_periods": ["2024"]},
    )
    f_vn = FilingMetadataRecord(
        filing_id="FPT_FY2024_AUDITED",
        market="VN_VAS",
        provider="vn_vas_pilot",
        issuer_id="FPT",
        issuer_name="FPT Corporation",
        ticker="FPT",
        form_type="BCTC_AUDITED",
        fiscal_period="FY2024",
        reporting_scope="parent",
        filing_version_id="FPT_FY2024_AUDITED:v1",
        content_sha256="c" * 64,
        published_on="2025-03-15",
        pdf_pages=40,
    )
    pg_store.upsert_filings([f_old, f_new, f_vn])

    v_old = [1.0] + [0.0] * 767
    v_new = [0.0, 1.0] + [0.0] * 766
    v_vn = [0.0, 0.0, 1.0] + [0.0] * 765

    c_old = ChunkMetadataRecord(
        chunk_id="ACME_FY2023_10K#p01",
        filing_id="ACME_FY2023_10K",
        market="US_SEC",
        issuer_id="0000123456",
        content_sha256="a" * 64,
        page_0based=1,
        page_1based=2,
        span_start=0,
        span_end=45,
        section="item_8",
        fiscal_period="FY2023",
        reporting_scope="consolidated",
    )
    c_new = ChunkMetadataRecord(
        chunk_id="ACME_FY2024_10K#p01",
        filing_id="ACME_FY2024_10K",
        market="US_SEC",
        issuer_id="0000123456",
        content_sha256="b" * 64,
        page_0based=1,
        page_1based=2,
        span_start=0,
        span_end=49,
        section="item_8",
        fiscal_period="FY2024",
        reporting_scope="consolidated",
    )
    c_vn = ChunkMetadataRecord(
        chunk_id="FPT_FY2024_AUDITED#p05",
        filing_id="FPT_FY2024_AUDITED",
        market="VN_VAS",
        issuer_id="FPT",
        content_sha256="c" * 64,
        page_0based=4,
        page_1based=5,
        section="income_statement",
        fiscal_period="FY2024",
        reporting_scope="parent",
    )
    upsert_stats = pg_store.upsert_chunks_with_text_and_embeddings(
        [c_old, c_new, c_vn],
        texts_by_chunk_id={
            "ACME_FY2023_10K#p01": "Acme FY2023 free cash flow was $500 million.",
            "ACME_FY2024_10K#p01": "Acme FY2024 free cash flow increased to $720 million.",
            "FPT_FY2024_AUDITED#p05": "FPT parent revenue in FY2024 reached VND 62,849 billion.",
        },
        embeddings_by_chunk_id={
            "ACME_FY2023_10K#p01": v_old,
            "ACME_FY2024_10K#p01": v_new,
            "FPT_FY2024_AUDITED#p05": v_vn,
        },
        embedding_model_revision="synthetic-768d",
    )
    assert upsert_stats["chunks_upserted"] == 3
    assert upsert_stats["pgvector_indexed_rows"] == 3

    embedder = _LookupEmbedder({
        "Acme free cash flow": [0.1, 0.99, 0.0] + [0.0] * 765,
        "FPT parent revenue": v_vn,
    })
    retriever = PostgresHybridRetriever(pg_store, embedder=embedder)

    # 1) Dense pgvector finds FY2024 first when no cutoff
    dense_hits = retriever.retrieve("Acme free cash flow", top_k=3, mode="dense")
    assert dense_hits[0]["chunk_id"] == "ACME_FY2024_10K#p01"
    assert dense_hits[0]["retrieval_method"] == "postgres_pgvector"
    assert dense_hits[0]["filing_date"] == "2025-02-25"
    assert dense_hits[0]["reporting_periods"] == ["2024"]
    assert retriever.get_page_chunks("ACME_FY2024_10K", 1)[0]["reporting_periods"] == ["2024"]
    assert retriever.retrieve("increased", mode="fts")[0]["reporting_periods"] == ["2024"]

    # 2) Point-in-time cutoff excludes FY2024 (published 2025-02-25) when cutoff is 2024-12-31
    pit_hits = retriever.retrieve(
        "Acme free cash flow", top_k=3, mode="hybrid", published_by="2024-12-31"
    )
    assert [h["chunk_id"] for h in pit_hits] == ["ACME_FY2023_10K#p01"]

    # 3) FTS GIN search + market & scope filter
    fts_hits = retriever.retrieve(
        "parent revenue", top_k=3, mode="fts", market="VN_VAS", reporting_scope="parent"
    )
    assert [h["chunk_id"] for h in fts_hits] == ["FPT_FY2024_AUDITED#p05"]
    assert fts_hits[0]["retrieval_method"] == "postgres_fts_gin"

    # 4) Page & metadata lookups
    assert "free cash flow" in (retriever.get_source_page("ACME_FY2024_10K", 1) or "")
    assert retriever.get_document_sha256("ACME_FY2024_10K") == "b" * 64
    meta = retriever.get_document_metadata("FPT_FY2024_AUDITED")
    assert meta is not None and meta["market"] == "VN_VAS" and meta["reporting_scope"] == "parent"


def test_init_postgres_backends_auto_bootstraps_empty_db(
    pg_store: PostgresMetadataStore, tmp_path: Path
) -> None:
    """Verify empty PostgreSQL auto-bootstraps metadata, FTS text, and 768-d pgvector rows."""
    from scripts.run_local_research import _init_postgres_backends

    idx_dir = tmp_path / "index"
    idx_dir.mkdir(parents=True)
    chunks_path = idx_dir / "corpus_chunks.jsonl"
    emb_path = idx_dir / "embedded_chunks.jsonl"

    rng = np.random.default_rng(42)
    rows = []
    emb_rows = []
    for i in range(6):
        cid = f"SYNTH_2025_10K#p{i:02d}"
        rows.append({
            "document_id": "SYNTH_2025_10K",
            "doc_name": "SYNTH_2025_10K",
            "company": "Synth Corp",
            "ticker": "SYNT",
            "cik": "0000999999",
            "doc_type": "10-K",
            "filing_date": "2026-02-15",
            "reporting_periods": [2025],
            "chunk_id": cid,
            "chunk_index": i,
            "page_number": i,
            "section": "item_8",
            "page_text_span": [0, 48],
            "pdf_sha256": "d" * 64,
            "text": f"Synth Corp FY2025 total revenue segment {i} was ${100 + i * 10} million.",
        })
        vec = rng.normal(size=768).astype(np.float32)
        vec = vec / (float(np.linalg.norm(vec)) or 1.0)
        emb_rows.append({"chunk_id": cid, "embedding": vec.tolist()})

    chunks_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    emb_path.write_text("\n".join(json.dumps(r) for r in emb_rows) + "\n", encoding="utf-8")

    assert pg_store.counts()["chunks_total"] == 0
    store, retriever = _init_postgres_backends(
        metadata_backend="postgres",
        retrieval_backend="postgres",
        dsn=pg_store.dsn,
        graph=_MinimalGraph(None),
        bundle_path=tmp_path,
        auto_backfill=True,
    )
    assert store is not None
    assert retriever is not None
    counts = store.counts()
    assert counts["filings_total"] == 1
    assert counts["chunks_total"] == 6

    # A non-empty database can still be incomplete after an interrupted import.
    with store._conn() as db:
        db.execute("DELETE FROM chunk_metadata WHERE chunk_id = %s", (rows[-1]["chunk_id"],))
    _init_postgres_backends(
        metadata_backend="postgres", retrieval_backend="postgres", dsn=pg_store.dsn,
        graph=_MinimalGraph(None), bundle_path=tmp_path,
    )
    assert store.counts() == counts

    # Verify pgvector HNSW parity against NumPy cosine & live HTTP API + rollback (always runs in CI)
    vecs = {r["chunk_id"]: r["embedding"] for r in emb_rows}
    cids = sorted(vecs.keys())
    mat = np.asarray([vecs[c] for c in cids], dtype=np.float32)
    q_map = {f"q_{i}": vecs[cids[i]] for i in (0, 2, 5)}

    def local_dense_fn(q: str, *, top_k: int = 3, document_ids=None) -> list[dict[str, Any]]:
        qv = np.asarray(q_map[q], dtype=np.float32)
        scores = mat @ qv
        order = np.argsort(-scores)[:top_k]
        return [{"chunk_id": cids[int(k)], "score": float(scores[int(k)])} for k in order]

    pg_ret_parity = PostgresHybridRetriever(store, embedder=_LookupEmbedder(q_map))
    parity = verify_postgres_retrieval_parity(
        local_dense_fn=local_dense_fn,
        pg_retriever=pg_ret_parity,
        queries=list(q_map.keys()),
        top_k=3,
    )
    assert parity["pgvector_enabled"] is True
    assert parity["passed"] is True
    assert parity["mean_dense_top_k_overlap"] >= 0.95

    from scripts.run_local_research import LocalResearchServer

    with LocalResearchServer(0, _MinimalGraph(retriever), metadata_store=store, postgres_retriever=retriever) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"{server.url}/api/workspace", timeout=5) as resp:
                ws = json.loads(resp.read().decode("utf-8"))
            assert ws["metadata_backend"] == "postgres"
            assert ws["retrieval_backend"] == "postgres"
            assert ws["postgres_pgvector"] is True

            req = urllib.request.Request(
                f"{server.url}/api/metadata/search",
                data=json.dumps({"query": "total revenue", "top_k": 3, "mode": "fts", "market": "US_SEC"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                search_resp = json.loads(resp.read().decode("utf-8"))
            assert search_resp["backend"] == "postgres"
            assert search_resp["count"] >= 1
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_real_sec_pgvector_parity_and_http_api(pg_store: PostgresMetadataStore) -> None:
    if not SAMPLE_SEC_CHUNKS.is_file() or not SAMPLE_SEC_EMBEDDINGS.is_file():
        pytest.skip("Acceptance SEC bundle chunks/embeddings not present")

    vn_dir = VN_PILOT_DIR if (VN_PILOT_DIR.is_dir() and (VN_PILOT_DIR / "registry.json").is_file()) else None
    local_store = LocalMetadataStore.from_local_paths(
        sec_chunks_paths=[SAMPLE_SEC_CHUNKS],
        vn_cache_dir=vn_dir,
    )
    sec_texts, sec_vecs, emb_rev = load_sec_texts_and_embeddings(SAMPLE_SEC_CHUNKS)

    filings = local_store.list_filings()
    chunks = local_store.list_chunks()
    pg_store.upsert_filings(filings)
    stats1 = pg_store.upsert_chunks_with_text_and_embeddings(
        chunks,
        texts_by_chunk_id=sec_texts,
        embeddings_by_chunk_id=sec_vecs,
        embedding_model_revision=emb_rev,
    )
    counts_first = pg_store.counts()

    # Idempotency check: re-upsert identical records
    pg_store.upsert_filings(filings)
    pg_store.upsert_chunks_with_text_and_embeddings(
        chunks,
        texts_by_chunk_id=sec_texts,
        embeddings_by_chunk_id=sec_vecs,
        embedding_model_revision=emb_rev,
    )
    assert pg_store.counts() == counts_first
    assert counts_first["filings_total"] == len(filings)
    assert counts_first["chunks_total"] == len(chunks)
    assert stats1["pgvector_indexed_rows"] == len(sec_vecs)

    # Exact parity check between local NumPy cosine and PostgreSQL pgvector HNSW using real 768-dim Nomic vectors
    chunk_ids = sorted(sec_vecs.keys())
    matrix = np.asarray([sec_vecs[cid] for cid in chunk_ids], dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms = np.where(norms == 0.0, 1.0, norms)
    normed = matrix / norms

    sample_indices = [0, 50, 150, 300, 450, len(chunk_ids) - 1]
    query_vectors: dict[str, list[float]] = {}
    queries: list[str] = []
    for idx in sample_indices:
        cid = chunk_ids[idx]
        q_label = f"real_sec_query_{idx}"
        queries.append(q_label)
        query_vectors[q_label] = sec_vecs[cid]

    def local_dense_fn(q: str, *, top_k: int = 5, document_ids=None) -> list[dict[str, Any]]:
        qv = np.asarray(query_vectors[q], dtype=np.float32)
        qn = float(np.linalg.norm(qv)) or 1.0
        scores = normed @ (qv / qn)
        order = np.argsort(-scores)[:top_k]
        return [{"chunk_id": chunk_ids[int(i)], "score": float(scores[int(i)])} for i in order]

    pg_retriever = PostgresHybridRetriever(pg_store, embedder=_LookupEmbedder(query_vectors))
    parity = verify_postgres_retrieval_parity(
        local_dense_fn=local_dense_fn,
        pg_retriever=pg_retriever,
        queries=queries,
        top_k=5,
    )
    assert parity["pgvector_enabled"] is True
    assert parity["passed"] is True
    assert parity["mean_dense_top_k_overlap"] >= 0.95

    # Live LocalResearchServer HTTP endpoints with Postgres backend + rollback to local
    from scripts.run_local_research import LocalResearchServer

    sec_only_filings = [f for f in filings if f.market == "US_SEC"]
    sec_only_chunks = [c for c in chunks if c.market == "US_SEC"]

    with LocalResearchServer(
        0,
        _MinimalGraph(pg_retriever),
        metadata_store=pg_store,
        postgres_retriever=pg_retriever,
    ) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"{server.url}/api/workspace", timeout=5) as resp:
                ws = json.loads(resp.read().decode("utf-8"))
            assert ws["metadata_backend"] == "postgres"
            assert ws["retrieval_backend"] == "postgres"
            assert ws["postgres_pgvector"] is True
            assert ws["metadata_counts"]["filings_total"] == len(filings)

            with urllib.request.urlopen(f"{server.url}/api/metadata/filings?market=US_SEC", timeout=5) as resp:
                filings_resp = json.loads(resp.read().decode("utf-8"))
            assert filings_resp["backend"] == "postgres"
            assert filings_resp["count"] == len(sec_only_filings)

            first_cid = sec_only_chunks[0].chunk_id
            q_url = f"{server.url}/api/metadata/citation?chunk_id={urllib.parse.quote(first_cid)}"
            with urllib.request.urlopen(q_url, timeout=5) as resp:
                cit_resp = json.loads(resp.read().decode("utf-8"))
            assert cit_resp["backend"] == "postgres"
            assert cit_resp["provenance"]["chunk_id"] == first_cid
            assert cit_resp["provenance"]["page_1based"] == sec_only_chunks[0].page_1based

            req = urllib.request.Request(
                f"{server.url}/api/metadata/search",
                data=json.dumps({"query": "revenue", "top_k": 5, "mode": "fts", "market": "US_SEC"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                search_resp = json.loads(resp.read().decode("utf-8"))
            assert search_resp["backend"] == "postgres"
            assert search_resp["pgvector_enabled"] is True
            assert search_resp["count"] >= 1
            assert search_resp["hits"][0]["retrieval_method"] == "postgres_fts_gin"
        finally:
            server.shutdown()
            thread.join(timeout=5)

    # Verify clean rollback to local (no metadata_store / postgres_retriever)
    with LocalResearchServer(0, _MinimalGraph(None)) as local_server:
        thread = threading.Thread(target=local_server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"{local_server.url}/api/workspace", timeout=5) as resp:
                ws_local = json.loads(resp.read().decode("utf-8"))
            assert ws_local["metadata_backend"] == "local"
            assert ws_local["retrieval_backend"] == "local"
        finally:
            local_server.shutdown()
            thread.join(timeout=5)


def test_graph_cannot_escape_its_database_document_scope(monkeypatch):
    retriever = PostgresHybridRetriever(store=object(), allowed_documents=frozenset({"archive-doc"}))
    calls = []
    monkeypatch.setattr(retriever, "_search_fts", lambda *a, **kw: calls.append(kw["document_ids"]) or [])
    for ids in (None, ["archive-doc", "other"], [], ["other"]):
        assert retriever.retrieve("assets", document_ids=ids, mode="fts") == []
    assert calls == [["archive-doc"], ["archive-doc"]]


def test_postgres_reuses_public_extraction_and_excludes_abstentions(pg_store, tmp_path):
    from src.ingestion.vn_table_extractor import compute_extraction_cache_key
    from src.storage.metadata_store import sync_vn_cache

    sha = "a" * 64
    key = compute_extraction_cache_key(sha)
    registry = {
        "events": [{"event_id": "e", "source_type": "hose_portal", "period_end": "2024-12-31"},
                   {"event_id": "u", "source_type": "user_upload"}],
        "versions": [{"source_id": "TEST", "issuer": "TEST", "content_sha256": sha, "event_id": "e"},
                     {"source_id": "PRIVATE", "issuer": "TEST", "event_id": "u"}],
    }
    doc = {"content_sha256": sha, "cache_key": key, "cells": [
        {"record_id": state, "raw_text": "revenue", "verification_status": state}
        for state in ("ABSTAIN", "VERIFIED")
    ]}
    (tmp_path / "registry.json").write_text(json.dumps(registry))
    (tmp_path / "extracted").mkdir()
    (tmp_path / "extracted" / (key + ".json")).write_text(json.dumps(doc))
    for _ in range(2):
        assert sync_vn_cache(pg_store, tmp_path) == {"filings": 1, "chunks": 2}
    assert pg_store.load_vn_extraction(key) == doc
    assert pg_store.get_filing("PRIVATE") is None
    hits = PostgresHybridRetriever(pg_store).retrieve("revenue", mode="fts", market="VN_VAS")
    assert [hit["chunk_id"] for hit in hits] == ["VERIFIED"]
