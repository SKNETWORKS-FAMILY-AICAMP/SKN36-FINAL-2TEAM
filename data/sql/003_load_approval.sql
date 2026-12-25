BEGIN;

CREATE TABLE IF NOT EXISTS dev_ingest.load_approval (
    manifest_key TEXT NOT NULL,
    source_key TEXT NOT NULL,
    source_sha256 CHAR(64) NOT NULL
        CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    dataset_id TEXT NOT NULL,
    row_count BIGINT NOT NULL
        CHECK (row_count > 0),
    missing_dates DATE[] NOT NULL DEFAULT '{}',
    approval_scope TEXT NOT NULL DEFAULT 'DEV_ONLY'
        CHECK (approval_scope = 'DEV_ONLY'),
    approved_by TEXT NOT NULL DEFAULT CURRENT_USER,
    approved_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    review_note TEXT NOT NULL
        CHECK (length(trim(review_note)) > 0),
    revoked_at TIMESTAMPTZ,

    PRIMARY KEY (manifest_key, source_sha256)
);

REVOKE ALL ON dev_ingest.load_approval
FROM PUBLIC, etl_worker, escapehome_write;

GRANT SELECT ON dev_ingest.load_approval
TO etl_worker;

COMMIT;
