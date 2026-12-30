\set ON_ERROR_STOP on
BEGIN READ ONLY;
SET LOCAL search_path=pg_catalog,pg_temp;
\ir verify.sql
ROLLBACK;
\echo TEAM_V2_VERIFY_OK
