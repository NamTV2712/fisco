-- Only explicitly published chunks are searchable for a workspace generation.
CREATE TABLE IF NOT EXISTS filing_chunk_grants (
    workspace_id TEXT NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    generation TEXT NOT NULL CHECK (generation <> ''),
    chunk_id TEXT NOT NULL REFERENCES filing_chunks ON DELETE CASCADE,
    content_sha256 TEXT NOT NULL,
    PRIMARY KEY (workspace_id, generation, chunk_id)
);
CREATE INDEX IF NOT EXISTS idx_evidence_request
    ON evidence_ledgers(workspace_id, request_id);
