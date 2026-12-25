BEGIN;

CREATE TABLE IF NOT EXISTS dev_ingest.load_history (
    run_id UUID PRIMARY KEY,
    dataset_id TEXT NOT NULL,
    source_key TEXT NOT NULL,
    source_sha256 CHAR(64) NOT NULL
        CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    copied BIGINT NOT NULL CHECK (copied > 0),
    changed BIGINT NOT NULL CHECK (changed >= 0),
    verified BIGINT NOT NULL,
    loaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CHECK (changed <= copied),
    CHECK (verified = copied)
);

CREATE INDEX IF NOT EXISTS idx_load_history_dataset
ON dev_ingest.load_history (dataset_id, loaded_at DESC);

CREATE INDEX IF NOT EXISTS idx_load_history_checksum
ON dev_ingest.load_history (dataset_id, source_sha256);

GRANT SELECT, INSERT
ON dev_ingest.load_history TO etl_worker;

GRANT SELECT
ON dev_ingest.load_history TO escapehome_write;

COMMIT;

