-- FiSco 004: Revision-addressable on-demand comparisons & atomic result+ledger storage.

CREATE TABLE IF NOT EXISTS comparisons (
    comparison_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    market TEXT NOT NULL DEFAULT 'US_SEC',
    title TEXT NOT NULL,
    knowledge_as_of TEXT NOT NULL,
    requested_issuers_json JSONB NOT NULL,
    kpis_json JSONB NOT NULL,
    latest_revision_id TEXT,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS idx_comparisons_workspace
    ON comparisons (workspace_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS comparison_revisions (
    revision_id TEXT PRIMARY KEY,
    comparison_id TEXT NOT NULL REFERENCES comparisons(comparison_id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    status TEXT NOT NULL,
    knowledge_as_of TEXT NOT NULL,
    evidence_fingerprint TEXT NOT NULL,
    ledger_id TEXT NOT NULL REFERENCES evidence_ledgers(ledger_id) ON DELETE CASCADE,
    resolved_count INTEGER NOT NULL DEFAULT 0,
    total_requested INTEGER NOT NULL DEFAULT 0,
    issuer_statuses_json JSONB NOT NULL,
    result_json JSONB NOT NULL,
    chart_spec_json JSONB NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (comparison_id, revision_number)
);

CREATE INDEX IF NOT EXISTS idx_comparison_revisions_lookup
    ON comparison_revisions (workspace_id, comparison_id, revision_number DESC);
