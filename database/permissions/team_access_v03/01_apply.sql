\if :{?apply}
\else
\set apply false
\endif
\ir guard.sql
SELECT to_regrole('eh_v08_shared_read_v03') IS NULL AS fresh \gset
\if :fresh
CREATE ROLE eh_v08_shared_read_v03 NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT USAGE ON SCHEMA ref,core,policy,ops TO eh_v08_shared_read_v03;
GRANT SELECT ON policy.published,
 policy.conditions,
 core.active_trades,
 core.active_facilities,
 core.active_stops,
 core.active_boundaries,
 core.active_dong_links,
 core.recommendation_trades,
 ref.lifestyle_presets,
 ops.data_releases,
 ops.release_dongs TO eh_v08_shared_read_v03;
ALTER DEFAULT PRIVILEGES FOR ROLE escapehome_admin IN SCHEMA ref,core,policy
 GRANT SELECT ON TABLES TO eh_v08_shared_read_v03;
GRANT eh_v08_shared_read_v03 TO dev_frontend,dev_backend,dev_model,dev_infra WITH INHERIT TRUE, SET FALSE, ADMIN FALSE;
\else
\echo Existing v03 - verify only
\endif
\ir check.sql
\if :apply
COMMIT;
\echo TEAM_V3_COMMIT_OK
\else
ROLLBACK;
\echo TEAM_V3_DRY_OK no_changes
\endif
