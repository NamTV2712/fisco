CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id TEXT NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('viewer', 'analyst', 'reviewer', 'administrator')),
    PRIMARY KEY (workspace_id, issuer, subject)
);

CREATE TABLE IF NOT EXISTS pilot_sessions (
    token_hash TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    email TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY (workspace_id, issuer, subject) REFERENCES workspace_members ON DELETE CASCADE
);

ALTER TABLE watchlists ADD COLUMN IF NOT EXISTS payload_json JSONB NOT NULL DEFAULT '{}';
ALTER TABLE filing_events ALTER COLUMN acceptance_time DROP NOT NULL;
ALTER TABLE filing_events ADD COLUMN IF NOT EXISTS payload_json JSONB NOT NULL DEFAULT '{}';
ALTER TABLE alerts ALTER COLUMN cik DROP NOT NULL;
ALTER TABLE alerts ALTER COLUMN source_accession DROP NOT NULL;
ALTER TABLE alerts ADD COLUMN IF NOT EXISTS payload_json JSONB NOT NULL DEFAULT '{}';
ALTER TABLE briefs ADD COLUMN IF NOT EXISTS payload_json JSONB NOT NULL DEFAULT '{}';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS available_at TIMESTAMPTZ NOT NULL DEFAULT NOW();
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS lease_token TEXT;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS request_sha256 TEXT;
CREATE INDEX IF NOT EXISTS pilot_jobs_available ON jobs (available_at, created_at)
    WHERE status = 'QUEUED';

CREATE TABLE IF NOT EXISTS pilot_poll_cursors (
    workspace_id TEXT NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    cik TEXT NOT NULL,
    polled_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (workspace_id, cik)
);

CREATE TABLE IF NOT EXISTS pilot_grid_snapshots (
    workspace_id TEXT NOT NULL REFERENCES workspaces ON DELETE CASCADE,
    request_key TEXT NOT NULL,
    source_version TEXT NOT NULL,
    result JSONB NOT NULL,
    PRIMARY KEY (workspace_id, request_key, source_version)
);

CREATE TABLE IF NOT EXISTS pilot_edgar_rate (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    next_at TIMESTAMPTZ NOT NULL
);
INSERT INTO pilot_edgar_rate VALUES (1, '-infinity') ON CONFLICT DO NOTHING;
