\set ON_ERROR_STOP on
\pset pager off
BEGIN READ ONLY;
SET LOCAL search_path=pg_catalog;
\ir check.sql
ROLLBACK;
\echo TEAM_READ_VERIFY_OK
