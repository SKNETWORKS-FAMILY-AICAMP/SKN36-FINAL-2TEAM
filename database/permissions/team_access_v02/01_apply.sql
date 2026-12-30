\set ON_ERROR_STOP on
\pset pager off
\if :{?apply}
\else
\set apply false
\endif
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='45s';
SET LOCAL search_path=pg_catalog,pg_temp;
DO $$
DECLARE u text;
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR session_user<>'escapehome_admin'
 OR current_user<>session_user OR current_setting('server_version_num')::int/10000<>16
 OR NOT pg_try_advisory_xact_lock(hashtext('eh_team_v02')) THEN RAISE EXCEPTION 'Wrong target or busy'; END IF;
 IF NOT EXISTS(SELECT FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1' AND NOT active AND verified_at IS NULL)
 OR EXISTS(SELECT FROM policy.published) OR EXISTS(SELECT FROM rag.searchable)
 OR (SELECT count(*) FROM eh_review.legal_contract_20261218)<>46492
 THEN RAISE EXCEPTION 'Unexpected release'; END IF;
 FOREACH u IN ARRAY ARRAY['dev_backend','dev_model','dev_frontend'] LOOP
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname=u AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
 AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication)
 OR EXISTS(SELECT FROM pg_roles WHERE rolsuper AND pg_has_role(u,oid,'SET'))
 OR EXISTS(SELECT FROM pg_namespace WHERE nspname IN ('core','ref','auth','design','reco','contract','rag','chat','policy','life','ops','eh_review')
 AND has_schema_privilege(u,oid,'CREATE'))
 THEN RAISE EXCEPTION 'Check role %',u; END IF;
 END LOOP;
 IF EXISTS(SELECT FROM pg_roles WHERE rolname='eh_v08_front_read_v02')
 THEN RAISE EXCEPTION 'Role already exists. Verify only.'; END IF;
END $$;
\ir ../team_access_v01/check.sql
CREATE ROLE eh_v08_front_read_v02 NOLOGIN;
GRANT USAGE ON SCHEMA ref,core,policy TO eh_v08_front_read_v02;
GRANT SELECT ON ref.admin_dongs,ref.boundaries,ref.dong_links,ref.legal_dongs,
 ref.parcels,ref.facility_catalog,ref.housing_types,core.rent_transactions,core.rent_assignments,
 core.facilities,core.transit_stops,core.buildings,core.building_parcels,core.interest_rates,
 policy.youth_policies TO eh_v08_front_read_v02;
GRANT eh_v08_front_read_v02 TO dev_frontend WITH INHERIT TRUE,SET FALSE,ADMIN FALSE;
CREATE SCHEMA sandbox_backend;
CREATE SCHEMA sandbox_model;
CREATE SCHEMA dev_change;
REVOKE ALL ON SCHEMA sandbox_backend,sandbox_model,dev_change FROM PUBLIC;
GRANT USAGE,CREATE ON SCHEMA sandbox_backend TO dev_backend;
GRANT USAGE,CREATE ON SCHEMA sandbox_model TO dev_model;
GRANT USAGE ON SCHEMA dev_change TO dev_backend,dev_model,dev_infra;
CREATE TABLE dev_change.scope(
 login name NOT NULL, schema_name name NOT NULL, table_name name NOT NULL,
 PRIMARY KEY(schema_name,table_name));
INSERT INTO dev_change.scope
 SELECT v.login,v.ns,unnest(v.targets) FROM (VALUES
 ('dev_backend','design',ARRAY['designs','design_results','design_revisions','expense_items','preference_inputs']),
 ('dev_backend','chat',ARRAY['sessions','messages']),
 ('dev_backend','life',ARRAY['visits','visit_checks','notification_rules','notifications','policy_bookmarks']),
 ('dev_backend','contract',ARRAY['contracts','contract_clauses']),
 ('dev_model','reco',ARRAY['runs','items','candidates','points']),
 ('dev_model','design',ARRAY['preference_weights']),
 ('dev_model','rag',ARRAY['legal_chunks'])) AS v(login,ns,targets);
CREATE TABLE dev_change.history(
 change_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 actor name NOT NULL, target text NOT NULL, operation text NOT NULL,
 column_name text NOT NULL, old_type text, argument text, reason text NOT NULL, executed_sql text NOT NULL);
REVOKE ALL ON dev_change.scope,dev_change.history FROM PUBLIC;
GRANT SELECT ON dev_change.scope,dev_change.history TO dev_backend,dev_model,dev_infra;
\ir change_column.sql
\ir verify.sql
\if :apply
COMMIT;
\echo TEAM_V2_COMMIT_OK
\else
ROLLBACK;
\echo TEAM_V2_DRY_OK no_changes
\endif
