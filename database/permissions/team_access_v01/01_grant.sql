\set ON_ERROR_STOP on
\pset pager off
\if :{?apply}
\else
\set apply false
\endif
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='45s';
SET LOCAL search_path=pg_catalog;
DO $$
DECLARE u text;
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR current_setting('server_version_num')::int/10000<>16
 OR NOT pg_try_advisory_xact_lock(hashtext('eh_v08_dev_read_v01'))
 THEN RAISE EXCEPTION 'Wrong target or concurrent change'; END IF;
 IF NOT EXISTS (SELECT FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1'
 AND NOT active AND verified_at IS NULL AND manifest->>'facility_catalog'='EH14-20261230-R1')
 OR (SELECT count(*) FROM policy.youth_policies WHERE published_at IS NULL)<>26
 OR (SELECT count(*) FROM eh_review.legal_contract_20261218)<>46492
 THEN RAISE EXCEPTION 'Unexpected release'; END IF;
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='eh_v08_dev_read_v01') THEN
 RAISE EXCEPTION 'Reader role exists. Run 02_verify.sql only.'; END IF;
 FOREACH u IN ARRAY ARRAY['dev_backend','dev_model','dev_infra'] LOOP
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname=u AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
 AND NOT rolcreaterole AND NOT rolreplication AND NOT rolcreatedb AND has_database_privilege(oid,current_database(),'CONNECT'))
 THEN RAISE EXCEPTION 'Review login: %',u; END IF;
 END LOOP;
END $$;
CREATE ROLE eh_v08_dev_read_v01 NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT USAGE ON SCHEMA ref,core,policy TO eh_v08_dev_read_v01;
GRANT SELECT ON ref.admin_dongs,ref.boundaries,ref.dong_links,ref.legal_dongs,
 ref.parcels,ref.facility_catalog,ref.housing_types,
 core.rent_transactions,core.rent_assignments,core.facilities,core.transit_stops,
 core.buildings,core.building_parcels,core.interest_rates,policy.youth_policies
 TO eh_v08_dev_read_v01;
GRANT eh_v08_dev_read_v01 TO dev_backend,dev_model,dev_infra WITH INHERIT TRUE, SET FALSE, ADMIN FALSE;
\ir check.sql
\if :apply
COMMIT;
\echo TEAM_READ_COMMIT_OK
\else
ROLLBACK;
\echo TEAM_READ_DRY_RUN_OK no_changes
\endif
