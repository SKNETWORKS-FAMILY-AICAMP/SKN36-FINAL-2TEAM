BEGIN;

CREATE SCHEMA IF NOT EXISTS dev_ingest
AUTHORIZATION escapehome_admin;

REVOKE ALL ON SCHEMA dev_ingest FROM PUBLIC;

CREATE TABLE IF NOT EXISTS dev_ingest.base_rate_history (
    base_date DATE PRIMARY KEY,
    base_rate NUMERIC(18,10) NOT NULL
        CHECK (base_rate BETWEEN 0 AND 1),
    loaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

REVOKE ALL ON dev_ingest.base_rate_history FROM PUBLIC;

GRANT USAGE ON SCHEMA dev_ingest
TO etl_worker, escapehome_write;

GRANT SELECT ON dev_ingest.base_rate_history
TO etl_worker, escapehome_write;

GRANT TEMP ON DATABASE escapehome_dev
TO etl_worker;

COMMIT;
