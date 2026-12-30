\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR NOT pg_try_advisory_xact_lock(hashtext('eh_v08_dev_read_v01'))
 THEN RAISE EXCEPTION 'Unexpected target or concurrent change'; END IF;
END $$;
REVOKE eh_v08_dev_read_v01 FROM dev_backend,dev_model,dev_infra;
DO $$ BEGIN
 IF EXISTS(SELECT FROM pg_roles WHERE rolname IN ('dev_backend','dev_model','dev_infra')
 AND pg_has_role(oid,'eh_v08_dev_read_v01','MEMBER')) THEN RAISE EXCEPTION 'Indirect role access remains'; END IF;
END $$;
COMMIT;
\echo TEAM_READ_REVOKED
