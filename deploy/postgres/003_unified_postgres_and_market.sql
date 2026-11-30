-- Unified PostgreSQL 17 schema: market-independent metadata, persisted Evidence Ledgers,
-- PostgreSQL FTS (GIN) + optional pgvector embeddings, MD&A embedding cache, scenarios, and forecasts.

ALTER TABLE watchlists ADD COLUMN IF NOT EXISTS market TEXT NOT NULL DEFAULT 'US_SEC';
ALTER TABLE watchlists ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'sec_edgar';

ALTER TABLE filing_events ADD COLUMN IF NOT EXISTS market TEXT NOT NULL DEFAULT 'US_SEC';
ALTER TABLE filing_events ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'sec_edgar';
ALTER TABLE filing_events ADD COLUMN IF NOT EXISTS filing_id TEXT;

ALTER TABLE pilot_grid_snapshots ADD COLUMN IF NOT EXISTS market TEXT NOT NULL DEFAULT 'US_SEC';
ALTER TABLE pilot_grid_snapshots ADD COLUMN IF NOT EXISTS provider TEXT NOT NULL DEFAULT 'sec_edgar';

ALTER TABLE brief_revisions ADD COLUMN IF NOT EXISTS rendered_brief_digest TEXT;

CREATE TABLE IF NOT EXISTS evidence_ledgers (
    ledger_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    market TEXT NOT NULL DEFAULT 'US_SEC',
    provider TEXT NOT NULL DEFAULT 'sec_edgar',
    evidence_fingerprint TEXT NOT NULL,
    rendered_digest TEXT,
    knowledge_as_of TEXT NOT NULL,
    snapshot_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_evidence_ledgers_workspace_fp
    ON evidence_ledgers (workspace_id, evidence_fingerprint);

CREATE TABLE IF NOT EXISTS filing_chunks (
    chunk_id TEXT PRIMARY KEY,
    market TEXT NOT NULL DEFAULT 'US_SEC',
    provider TEXT NOT NULL DEFAULT 'sec_edgar',
    issuer_id TEXT NOT NULL,
    filing_id TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    section_path TEXT NOT NULL DEFAULT '',
    page_number INTEGER,
    chunk_text TEXT NOT NULL,
    search_tsv TSVECTOR GENERATED ALWAYS AS (
        to_tsvector('simple', coalesce(section_path, '') || ' ' || coalesce(chunk_text, ''))
    ) STORED,
    embedding_model_revision TEXT,
    embedding_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_filing_chunks_fts_gin ON filing_chunks USING GIN (search_tsv);
CREATE INDEX IF NOT EXISTS idx_filing_chunks_scope ON filing_chunks (market, issuer_id, filing_id);

-- Optionally attach pgvector exact cosine column when the vector extension is installed on the host.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        CREATE EXTENSION IF NOT EXISTS vector;
        ALTER TABLE filing_chunks ADD COLUMN IF NOT EXISTS embedding vector(768);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS mda_embedding_cache (
    filing_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    model_revision TEXT NOT NULL,
    embedding_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (filing_id, unit_id, content_sha256, parser_version, model_revision)
);

CREATE TABLE IF NOT EXISTS scenario_runs (
    scenario_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    market TEXT NOT NULL DEFAULT 'US_SEC',
    issuer TEXT NOT NULL,
    base_period TEXT NOT NULL,
    scenario_fingerprint TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_scenario_runs_workspace
    ON scenario_runs (workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS forecast_runs (
    forecast_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    market TEXT NOT NULL DEFAULT 'US_SEC',
    issuer TEXT NOT NULL,
    target_quarter TEXT NOT NULL,
    publication_cutoff TEXT NOT NULL,
    model_version TEXT NOT NULL,
    forecast_fingerprint TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_forecast_runs_workspace
    ON forecast_runs (workspace_id, issuer, publication_cutoff DESC);
