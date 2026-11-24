-- FilingScope M9 Enterprise PostgreSQL 17 Schema
-- Separates private workspace state (watchlists, drafts, approvals, audit logs, jobs)
-- from public content-addressed SEC EDGAR blobs stored on the shared volume.

CREATE TABLE IF NOT EXISTS workspaces (
    workspace_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    hosted_models_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    updated_by TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS watchlists (
    watchlist_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    ciks JSONB NOT NULL,
    poll_interval_seconds INTEGER NOT NULL DEFAULT 900,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS filing_events (
    accession TEXT PRIMARY KEY,
    cik TEXT NOT NULL,
    ticker TEXT NOT NULL,
    form TEXT NOT NULL,
    items JSONB NOT NULL DEFAULT '[]'::jsonb,
    filing_date DATE NOT NULL,
    report_date DATE NOT NULL,
    reporting_period_key TEXT NOT NULL,
    event_role TEXT NOT NULL,
    superseded_by_accession TEXT,
    official_url TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    acceptance_time TIMESTAMPTZ NOT NULL,
    first_observed_at TIMESTAMPTZ NOT NULL,
    ingestion_completed_at TIMESTAMPTZ,
    published_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_filing_events_cik_period ON filing_events(cik, reporting_period_key);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    trigger_type TEXT NOT NULL,
    cik TEXT NOT NULL,
    metric_id TEXT,
    period TEXT,
    previous_value TEXT,
    current_value TEXT,
    source_accession TEXT NOT NULL,
    content_sha256 TEXT,
    reason TEXT NOT NULL,
    linked_revision_of TEXT REFERENCES alerts(alert_id),
    visible BOOLEAN NOT NULL DEFAULT TRUE,
    delivery_count INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS briefs (
    brief_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    knowledge_as_of DATE NOT NULL,
    pinned_grid_fingerprint TEXT NOT NULL,
    approved_revision_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS brief_revisions (
    revision_id TEXT PRIMARY KEY,
    brief_id TEXT NOT NULL REFERENCES briefs(brief_id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    status TEXT NOT NULL,
    edited_by TEXT NOT NULL,
    edited_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sentences_json JSONB NOT NULL,
    recheck_json JSONB NOT NULL,
    evidence_fingerprint TEXT NOT NULL,
    approved_by TEXT,
    approved_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE CASCADE,
    job_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    worker_id TEXT,
    lease_expires_at TIMESTAMPTZ,
    result_json JSONB,
    error_text TEXT,
    trace_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (workspace_id, idempotency_key)
);

-- Worker claim query pattern:
-- SELECT job_id FROM jobs WHERE status = 'QUEUED' ORDER BY created_at ASC FOR UPDATE SKIP LOCKED LIMIT 1;

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGSERIAL PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    actor_email TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    target_id TEXT,
    trace_id TEXT,
    details_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
