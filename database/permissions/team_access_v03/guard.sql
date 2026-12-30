\set ON_ERROR_STOP on
\pset pager off
BEGIN;
SET LOCAL lock_timeout='4s';
SET LOCAL statement_timeout='45s';
SET LOCAL search_path=pg_catalog,pg_temp;
DO $$
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR session_user<>current_user OR current_setting('server_version_num')::int/10000<>16
 OR NOT pg_try_advisory_xact_lock(hashtext('eh_team_v03')) THEN
 RAISE EXCEPTION 'Wrong target or concurrent change'; END IF;
 IF NOT EXISTS (SELECT FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1')
 OR (SELECT count(*) FROM dev_change.scope)<>20 THEN RAISE EXCEPTION 'Check release and v02'; END IF;
END $$;
