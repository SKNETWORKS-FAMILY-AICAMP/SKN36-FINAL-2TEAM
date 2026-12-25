BEGIN;

REVOKE CREATE ON SCHEMA dev_ingest
FROM PUBLIC, etl_worker, escapehome_write;

REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
ON TABLE
    dev_ingest.base_rate_history,
    dev_ingest.load_history,
    dev_ingest.load_approval
FROM PUBLIC, etl_worker, escapehome_write;

GRANT USAGE ON SCHEMA dev_ingest
TO etl_worker, escapehome_write;

GRANT SELECT ON
    dev_ingest.base_rate_history,
    dev_ingest.load_history
TO etl_worker, escapehome_write;

REVOKE ALL ON dev_ingest.load_approval
FROM PUBLIC, escapehome_write;

GRANT SELECT ON dev_ingest.load_approval
TO etl_worker;

GRANT TEMP ON DATABASE escapehome_dev
TO etl_worker;

COMMIT;
