-- Keep the verified extractor payload as well as the searchable row index.
CREATE TABLE IF NOT EXISTS vn_extraction_cache (
    cache_key text PRIMARY KEY,
    content_sha256 text NOT NULL,
    payload jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (payload->>'cache_key' = cache_key AND payload->>'content_sha256' = content_sha256)
);
