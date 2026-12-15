-- Phase 2: Opt-in PostgreSQL filing and chunk metadata tables.
-- Keeps PDFs, .npz vectors, and SQLite FTS5/BM25 indexes untouched on local disk.
-- Preserves stable IDs, market, issuer, period, reporting scope, filing version/hash,
-- publication cutoff (knowledge_as_of), and exact citation page/span/bbox provenance.

CREATE TABLE IF NOT EXISTS filing_metadata (
    filing_id TEXT PRIMARY KEY,
    market TEXT NOT NULL,
    provider TEXT NOT NULL,
    issuer_id TEXT NOT NULL,
    issuer_name TEXT NOT NULL,
    ticker TEXT,
    cik TEXT,
    form_type TEXT,
    fiscal_period TEXT,
    period_start TEXT,
    period_end TEXT,
    reporting_scope TEXT NOT NULL DEFAULT 'consolidated',
    filing_version_id TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    published_on TEXT,
    published_at_precision TEXT NOT NULL DEFAULT 'date',
    accounting_regime TEXT,
    assurance_status TEXT,
    currency TEXT,
    pdf_pages INTEGER,
    local_pdf_path TEXT,
    source_url TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_filing_metadata_scope
    ON filing_metadata (market, issuer_id, fiscal_period);
CREATE INDEX IF NOT EXISTS idx_filing_metadata_cutoff
    ON filing_metadata (market, published_on);
CREATE INDEX IF NOT EXISTS idx_filing_metadata_sha256
    ON filing_metadata (content_sha256);

CREATE TABLE IF NOT EXISTS chunk_metadata (
    chunk_id TEXT PRIMARY KEY,
    filing_id TEXT NOT NULL REFERENCES filing_metadata(filing_id) ON DELETE CASCADE,
    market TEXT NOT NULL,
    issuer_id TEXT NOT NULL,
    fiscal_period TEXT,
    reporting_scope TEXT NOT NULL DEFAULT 'consolidated',
    content_sha256 TEXT NOT NULL,
    source_kind TEXT NOT NULL DEFAULT 'chunk',
    section TEXT,
    section_path TEXT NOT NULL DEFAULT '',
    page_0based INTEGER,
    page_1based INTEGER,
    span_start INTEGER,
    span_end INTEGER,
    bbox_json JSONB,
    table_id TEXT,
    line_code TEXT,
    row_label TEXT,
    unit_label TEXT,
    citation_locator_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_chunk_metadata_filing_page
    ON chunk_metadata (filing_id, page_1based);
CREATE INDEX IF NOT EXISTS idx_chunk_metadata_scope
    ON chunk_metadata (market, issuer_id, fiscal_period);
CREATE INDEX IF NOT EXISTS idx_chunk_metadata_sha256
    ON chunk_metadata (content_sha256);
