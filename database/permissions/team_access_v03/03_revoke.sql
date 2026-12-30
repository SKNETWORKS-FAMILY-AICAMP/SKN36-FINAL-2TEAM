\if :{?apply}
\else
\set apply false
\endif
\ir guard.sql
REVOKE eh_v08_shared_read_v03 FROM dev_frontend,dev_backend,dev_model,dev_infra;
ALTER DEFAULT PRIVILEGES FOR ROLE escapehome_admin IN SCHEMA ref,core,policy
 REVOKE SELECT ON TABLES FROM eh_v08_shared_read_v03;
REVOKE SELECT ON ALL TABLES IN SCHEMA ref,core,policy FROM eh_v08_shared_read_v03;
REVOKE SELECT ON ops.data_releases,ops.release_dongs FROM eh_v08_shared_read_v03;
REVOKE USAGE ON SCHEMA ref,core,policy,ops FROM eh_v08_shared_read_v03;
DROP ROLE eh_v08_shared_read_v03;
\if :apply
COMMIT;
\echo TEAM_V3_REVOKED
\else
ROLLBACK;
\echo TEAM_V3_REVOKE_DRY_OK
\endif
