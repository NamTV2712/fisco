-- Level 2: Full PostgreSQL hybrid retrieval (pgvector cosine + tsvector GIN FTS) on chunk_metadata.
-- Preserves PDFs on local disk / object storage via local_pdf_path + content_sha256.
-- Safe on both `pgvector/pgvector:pg17` (enables native vector(768) + HNSW) and plain `postgres:17-alpine`.

ALTER TABLE chunk_metadata ADD COLUMN IF NOT EXISTS chunk_text TEXT NOT NULL DEFAULT '';
ALTER TABLE chunk_metadata ADD COLUMN IF NOT EXISTS embedding_model_revision TEXT;
ALTER TABLE chunk_metadata ADD COLUMN IF NOT EXISTS embedding_dim INTEGER;
ALTER TABLE chunk_metadata ADD COLUMN IF NOT EXISTS embedding_json JSONB;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'chunk_metadata' AND column_name = 'search_tsv'
    ) THEN
        ALTER TABLE chunk_metadata
            ADD COLUMN search_tsv TSVECTOR GENERATED ALWAYS AS (
                to_tsvector(
                    'simple',
                    coalesce(section_path, '') || ' ' || coalesce(row_label, '') || ' ' || coalesce(chunk_text, '')
                )
            ) STORED;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_chunk_metadata_fts_gin
    ON chunk_metadata USING GIN (search_tsv);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        CREATE EXTENSION IF NOT EXISTS vector;
        IF NOT EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_name = 'chunk_metadata' AND column_name = 'embedding'
        ) THEN
            ALTER TABLE chunk_metadata ADD COLUMN embedding vector(768);
        END IF;
        CREATE INDEX IF NOT EXISTS idx_chunk_metadata_embedding_hnsw
            ON chunk_metadata USING hnsw (embedding vector_cosine_ops);
    END IF;
END $$;
