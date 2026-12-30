DO $$
DECLARE u text; sandbox text; can_ddl boolean; t record;
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR (SELECT count(*) FROM dev_change.scope)<>20 THEN RAISE EXCEPTION 'Wrong target/scope'; END IF;
 FOR t IN SELECT * FROM dev_change.scope LOOP
 IF NOT EXISTS(SELECT FROM pg_class WHERE oid=format('%I.%I',t.schema_name,t.table_name)::regclass
 AND relowner=current_user::regrole AND relkind='r') THEN RAISE EXCEPTION 'Table mismatch'; END IF;
 END LOOP;
 FOREACH u IN ARRAY ARRAY['dev_backend','dev_model','dev_infra','dev_frontend','dev_owner','etl_worker'] LOOP
 can_ddl:=u IN ('dev_backend','dev_model');
 IF has_function_privilege(u,'dev_change.change_column(text,text,text,text,text)','EXECUTE')<>can_ddl
 OR has_schema_privilege(u,'sandbox_backend','CREATE')<>(u='dev_backend')
 OR has_schema_privilege(u,'sandbox_model','CREATE')<>(u='dev_model')
 OR has_schema_privilege(u,'dev_change','CREATE')
 OR EXISTS(SELECT FROM pg_class WHERE relnamespace='dev_change'::regnamespace AND relkind='r'
 AND (has_any_column_privilege(u,oid,'INSERT,UPDATE') OR has_table_privilege(u,oid,'DELETE,TRUNCATE')))
 THEN RAISE EXCEPTION 'Invalid team access for %',u; END IF;
 IF u IN ('dev_backend','dev_model','dev_frontend','dev_infra') AND EXISTS(
 SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname IN ('auth','contract','design','ops','reco','chat','life','eh_review','rag','ref','core','policy')
 AND c.relkind IN ('r','p','v','m','f')
 AND (has_any_column_privilege(u,c.oid,'INSERT,UPDATE') OR has_table_privilege(u,c.oid,'DELETE,TRUNCATE,TRIGGER')
 OR (n.nspname NOT IN ('ref','core','policy') AND has_any_column_privilege(u,c.oid,'SELECT'))))
 THEN RAISE EXCEPTION 'Unexpected existing access for %',u; END IF;
 END LOOP;
 IF (SELECT count(*) FROM pg_class WHERE relkind='r' AND relnamespace IN ('ref'::regnamespace,'core'::regnamespace,'policy'::regnamespace)
 AND has_table_privilege('dev_frontend',oid,'SELECT'))<>15 THEN RAISE EXCEPTION 'Front access mismatch'; END IF;
END $$;
SET LOCAL ROLE dev_frontend;
\ir ../team_access_v01/sample.sql
RESET ROLE;
SELECT login,count(*) AS ddl_targets FROM dev_change.scope GROUP BY login ORDER BY login;
