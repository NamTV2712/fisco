"""Phase 2 tests: opt-in PostgreSQL filing & chunk metadata backend, backfill, idempotency, parity, and rollback."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from src.storage.metadata_store import (
    ChunkMetadataRecord,
    FilingMetadataRecord,
    LocalMetadataStore,
    PostgresMetadataStore,
    backfill_metadata_to_postgres,
    build_metadata_store,
    verify_metadata_parity,
)


def _synthetic_sec_and_vn_fixture(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    """Create local SEC chunks, VN registry + extracted cells, plus untouched PDF / .npz / FTS5 sentinel files."""
    sec_dir = tmp_path / "sec"
    sec_dir.mkdir()
    sec_jsonl = sec_dir / "corpus_chunks.jsonl"
    sec_rows = [
        {
            "document_id": "ACME_2025_10K",
            "doc_name": "ACME_2025_10K",
            "company": "Acme Corp",
            "ticker": "ACME",
            "cik": "0001234567",
            "doc_type": "10-K",
            "accession_number": "0001234567-26-000010",
            "filing_date": "2026-02-15",
            "reporting_periods": [2025],
            "chunk_id": "sec_acme_p0051_c001",
            "chunk_index": 1,
            "page_number": 51,
            "section": "Consolidated Statement of Cash Flows",
            "page_text_span": [120, 215],
            "pdf_sha256": "a" * 64,
            "source_url": "https://www.sec.gov/Archives/edgar/data/1234567/acme-20251231.htm",
            "token_count": 42,
            "text": "Operating cash flow 3,676.2",
        },
        {
            "document_id": "ACME_2024_10K",
            "doc_name": "ACME_2024_10K",
            "company": "Acme Corp",
            "ticker": "ACME",
            "cik": "0001234567",
            "doc_type": "10-K",
            "accession_number": "0001234567-25-000009",
            "filing_date": "2025-02-18",
            "reporting_periods": [2024],
            "chunk_id": "sec_acme_2024_p0049_c000",
            "chunk_index": 0,
            "page_number": 49,
            "section": "Consolidated Balance Sheet",
            "page_text_span": [10, 95],
            "pdf_sha256": "b" * 64,
            "source_url": "https://www.sec.gov/Archives/edgar/data/1234567/acme-20241231.htm",
            "token_count": 38,
            "text": "Total assets 12,500",
        },
    ]
    sec_jsonl.write_text("\n".join(json.dumps(r) for r in sec_rows) + "\n", encoding="utf-8")

    vn_dir = tmp_path / "vn_cache"
    (vn_dir / "extracted").mkdir(parents=True)
    (vn_dir / "raw").mkdir(parents=True)
    (vn_dir / "fts").mkdir(parents=True)
    (vn_dir / "vectors").mkdir(parents=True)

    # Sentinel local binary artifacts that MUST remain completely untouched
    sentinel_pdf = vn_dir / "raw" / f"{'c' * 64}.pdf"
    sentinel_pdf.write_bytes(b"%PDF-1.4\n%sentinel\n")
    sentinel_npz = vn_dir / "vectors" / "dense.npz"
    sentinel_npz.write_bytes(b"NPZ_SENTINEL_BYTES")
    sentinel_fts = vn_dir / "fts" / "narrative.sqlite"
    sentinel_fts.write_bytes(b"SQLITE_FTS_SENTINEL")

    vn_sha = "c" * 64
    registry = {
        "schema": "fisco-vn-registry-v1",
        "events": [
            {
                "event_id": "VN_EVT:FPT_FY2024_ANNUAL",
                "entity_id": "VN:FPT",
                "issuer": "FPT",
                "venue_at_period_end": "HOSE",
                "announcement_url": "https://fpt.com/vi/bctn-2024",
                "filename": "FPT_FY2024_ANNUAL.pdf",
                "document_kind": "annual_report",
                "scope": "consolidated",
                "period_start": "2024-01-01",
                "period_end": "2024-12-31",
                "published_on_vn": "2025-04-02",
                "published_at_precision": "date",
                "source_type": "official_ir",
            }
        ],
        "versions": [
            {
                "version_id": "VN_DOC:FPT_FY2024_ANNUAL",
                "event_id": "VN_EVT:FPT_FY2024_ANNUAL",
                "source_id": "FPT_FY2024_ANNUAL",
                "issuer": "FPT",
                "pdf_url": "https://fpt.com/bctn-2024.pdf",
                "content_sha256": vn_sha,
                "byte_count": 1024,
                "pdf_pages": 213,
                "accounting_regime": "VAS-TT200",
                "assurance_status": "audited",
                "local_path": str(sentinel_pdf),
            }
        ],
    }
    (vn_dir / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
    extracted = {
        "schema": "fisco-vn-extracted-doc-v1",
        "content_sha256": vn_sha,
        "cells": [
            {
                "record_id": "vn_cell:cccccccccccc:p148:B01:270:2024-12-31",
                "content_sha256": vn_sha,
                "page_index0": 147,
                "page_1based": 148,
                "bbox": [1411.25, 349.29, 1575.32, 362.77],
                "statement_kind": "B01",
                "table_row": 0,
                "table_col": 0,
                "line_code": "270",
                "row_label": "TONG TAI SAN",
                "raw_text": "71.999.995.678.620",
                "decimal_value": "71999995678620",
                "unit_multiplier": "1",
                "unit_label": "VND",
                "period_kind": "instant",
                "period_label": "FY2024",
                "scope": "consolidated",
                "period_end": "2024-12-31",
                "extraction_method": "native_pdf_text",
                "verification_status": "VERIFIED",
                "confidence": 1.0,
            }
        ],
    }
    (vn_dir / "extracted" / "fpt_2024.json").write_text(json.dumps(extracted), encoding="utf-8")
    return sec_jsonl, vn_dir, sentinel_pdf, sentinel_npz


def test_local_metadata_store_and_reversible_switch_defaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("METADATA_BACKEND", raising=False)
    monkeypatch.delenv("METADATA_POSTGRES_DSN", raising=False)
    monkeypatch.delenv("FILINGSCOPE_DATABASE_URL", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)

    sec_jsonl, vn_dir, _, _ = _synthetic_sec_and_vn_fixture(tmp_path)

    # Primary default is postgres; missing DSN fails closed with an actionable message
    with pytest.raises(ValueError, match="METADATA_BACKEND=postgres"):
        build_metadata_store(sec_chunks_paths=(sec_jsonl,), vn_cache_dir=vn_dir)

    # Explicit local fallback works completely offline
    store = build_metadata_store(backend="local", sec_chunks_paths=(sec_jsonl,), vn_cache_dir=vn_dir)
    assert isinstance(store, LocalMetadataStore)
    assert store.counts() == {
        "filings_total": 3,
        "chunks_total": 3,
        "filings_by_market": {"US_SEC": 2, "VN_VAS": 1},
        "chunks_by_market": {"US_SEC": 2, "VN_VAS": 1},
    }
    # Point-in-time cutoff check
    assert [f.filing_id for f in store.list_filings(published_by="2025-03-01")] == ["ACME_2024_10K"]
    assert [f.filing_id for f in store.list_filings(published_by="2025-05-01")] == ["ACME_2024_10K", "FPT_FY2024_ANNUAL"]

    # Explicit env switch to local also works
    monkeypatch.setenv("METADATA_BACKEND", "local")
    env_local = build_metadata_store(sec_chunks_paths=(sec_jsonl,), vn_cache_dir=vn_dir)
    assert isinstance(env_local, LocalMetadataStore)


def test_postgres_metadata_backfill_idempotency_parity_and_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = os.getenv("FILINGSCOPE_TEST_DATABASE_URL", "").strip()
    if not dsn:
        pytest.skip("Set FILINGSCOPE_TEST_DATABASE_URL to run isolated PostgreSQL 17 metadata verification.")

    sec_jsonl, vn_dir, sentinel_pdf, sentinel_npz = _synthetic_sec_and_vn_fixture(tmp_path)
    pdf_before = hashlib.sha256(sentinel_pdf.read_bytes()).hexdigest()
    npz_before = hashlib.sha256(sentinel_npz.read_bytes()).hexdigest()

    local_store = LocalMetadataStore.from_local_paths(sec_chunks_paths=(sec_jsonl,), vn_cache_dir=vn_dir)
    pg_store = build_metadata_store(backend="postgres", dsn=dsn)
    assert isinstance(pg_store, PostgresMetadataStore)
    pg_store.migrate()
    with pg_store._conn() as db:
        db.execute("TRUNCATE TABLE chunk_metadata, filing_metadata RESTART IDENTITY CASCADE")
        db.commit()

    # 1. Initial backfill
    run1 = backfill_metadata_to_postgres(local_store, pg_store, ensure_migrated=False)
    assert run1["filings_upserted"] == 3
    assert run1["chunks_upserted"] == 3
    assert run1["postgres_counts"] == local_store.counts()

    # 2. Second backfill proves strict idempotency (zero duplicate rows)
    run2 = backfill_metadata_to_postgres(local_store, pg_store, ensure_migrated=False)
    assert run2["postgres_counts"] == run1["postgres_counts"]

    # 3. Full lookup, cutoff, and SEC+VN citation provenance parity
    parity = verify_metadata_parity(
        local_store,
        pg_store,
        sample_chunk_ids=("sec_acme_p0051_c001", "vn_cell:cccccccccccc:p148:B01:270:2024-12-31"),
        cutoff_dates=("2025-03-01", "2025-05-01", "2026-03-01"),
    )
    assert parity["passed"] is True, parity
    assert parity["counts_match"] is True
    assert parity["filings_digest_match"] is True
    assert parity["lookup_mismatches"] == []
    assert parity["citation_mismatches"] == []

    # 4. Exercise PostgreSQL read path directly via env switch, then roll back to local
    monkeypatch.setenv("METADATA_BACKEND", "postgres")
    monkeypatch.setenv("METADATA_POSTGRES_DSN", dsn)
    pg_via_env = build_metadata_store(sec_chunks_paths=(sec_jsonl,), vn_cache_dir=vn_dir)
    assert isinstance(pg_via_env, PostgresMetadataStore)
    sec_prov_pg = pg_via_env.get_citation_provenance("sec_acme_p0051_c001")
    vn_prov_pg = pg_via_env.get_citation_provenance("vn_cell:cccccccccccc:p148:B01:270:2024-12-31")
    assert sec_prov_pg is not None and sec_prov_pg.page_1based == 52 and sec_prov_pg.span_start == 120
    assert vn_prov_pg is not None and vn_prov_pg.page_1based == 148 and vn_prov_pg.bbox == (1411.25, 349.29, 1575.32, 362.77)

    monkeypatch.setenv("METADATA_BACKEND", "local")
    rolled_back = build_metadata_store(sec_chunks_paths=(sec_jsonl,), vn_cache_dir=vn_dir)
    assert isinstance(rolled_back, LocalMetadataStore)
    assert rolled_back.get_citation_provenance("sec_acme_p0051_c001") == sec_prov_pg
    assert rolled_back.get_citation_provenance("vn_cell:cccccccccccc:p148:B01:270:2024-12-31") == vn_prov_pg

    # 5. Local PDFs and .npz vectors remain completely unmodified
    assert hashlib.sha256(sentinel_pdf.read_bytes()).hexdigest() == pdf_before
    assert hashlib.sha256(sentinel_npz.read_bytes()).hexdigest() == npz_before
