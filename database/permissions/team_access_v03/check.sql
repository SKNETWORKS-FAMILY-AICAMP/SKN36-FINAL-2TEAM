DO $$
DECLARE u text; bad text; r oid:='eh_v08_shared_read_v03'::regrole;
BEGIN
 IF EXISTS(SELECT FROM pg_roles WHERE oid=r AND (rolcanlogin OR rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication))
 OR EXISTS(SELECT FROM pg_auth_members WHERE member=r OR (roleid=r AND
 (member::regrole::text NOT IN ('dev_frontend','dev_backend','dev_model','dev_infra') OR NOT inherit_option OR set_option OR admin_option)))
 OR (SELECT count(*) FROM pg_auth_members WHERE roleid=r)<>4
 OR EXISTS(SELECT FROM pg_roles WHERE rolcanlogin AND NOT rolsuper AND rolname NOT IN ('dev_frontend','dev_backend','dev_model','dev_infra')
 AND (pg_has_role(oid,r,'USAGE') OR pg_has_role(oid,r,'SET'))) THEN RAISE EXCEPTION 'Unexpected role membership'; END IF;
 FOREACH u IN ARRAY ARRAY['dev_frontend','dev_backend','dev_model','dev_infra'] LOOP
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname=u AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
 AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND pg_has_role(oid,r,'USAGE'))
 OR EXISTS(SELECT FROM pg_roles WHERE rolsuper AND pg_has_role(u,oid,'SET'))
 OR EXISTS(SELECT FROM pg_namespace WHERE nspname IN ('core','ref','policy','ops','auth','design','chat','life','rag','eh_review','contract','reco','dev_change')
 AND has_schema_privilege(u,oid,'CREATE'))
 OR has_function_privilege(u,'dev_change.change_column(text,text,text,text,text)','EXECUTE')<>(u IN ('dev_backend','dev_model'))
 OR has_schema_privilege(u,'sandbox_backend','CREATE')<>(u='dev_backend')
 OR has_schema_privilege(u,'sandbox_model','CREATE')<>(u='dev_model')
 THEN RAISE EXCEPTION 'Unexpected privileges for %',u; END IF;
 SELECT string_agg(c.oid::regclass::text,',') INTO bad FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname IN ('core','ref','policy','ops','auth','design','chat','life','rag','eh_review','contract','reco','dev_change')
 AND c.relkind IN ('r','p','v','m','f')
 AND (has_any_column_privilege(u,c.oid,'INSERT,UPDATE,REFERENCES') OR has_table_privilege(u,c.oid,'DELETE,TRUNCATE,TRIGGER')
 OR (has_any_column_privilege(u,c.oid,'SELECT') AND NOT (
 n.nspname IN ('core','ref') OR (n.nspname='policy' AND c.relname<>'policy_eligibility')
 OR (n.nspname='ops' AND c.relname IN ('data_releases','release_dongs'))
 OR (n.nspname='dev_change' AND u<>'dev_frontend' AND c.relname IN ('scope','history')))));
 IF bad IS NOT NULL THEN RAISE EXCEPTION 'Review % access to %',u,bad; END IF;
 IF EXISTS(SELECT FROM unnest(string_to_array('ref.admin_dongs,ref.boundaries,ref.dong_links,ref.legal_dongs,ref.parcels,ref.facility_catalog,ref.housing_types,core.rent_transactions,core.rent_assignments,core.facilities,core.transit_stops,core.buildings,core.building_parcels,core.interest_rates,policy.youth_policies,policy.published,policy.conditions,core.active_trades,core.active_facilities,core.active_stops,core.active_boundaries,core.active_dong_links,core.recommendation_trades,ref.lifestyle_presets,ops.data_releases,ops.release_dongs',',')) AS a(obj)
 WHERE NOT has_schema_privilege(u,split_part(obj,'.',1),'USAGE') OR NOT has_table_privilege(u,obj,'SELECT'))
 THEN RAISE EXCEPTION 'Missing target privileges for %',u; END IF;
 END LOOP;
END $$;
SAVEPOINT default_probe;
DO $$
DECLARE ns text; u text; kind text; obj text; allowed boolean;
BEGIN
 FOREACH ns IN ARRAY ARRAY['core','ref','policy','ops'] LOOP
 FOREACH kind IN ARRAY ARRAY['TABLE','VIEW'] LOOP
 obj:=format('%I.v03_test_%s_%s',ns,lower(kind),pg_backend_pid());
 EXECUTE format('CREATE %s %s AS SELECT 1 AS id',kind,obj);
 FOREACH u IN ARRAY ARRAY['dev_frontend','dev_backend','dev_model','dev_infra'] LOOP
 allowed:=ns<>'ops';
 IF has_table_privilege(u,obj,'SELECT')<>allowed OR has_table_privilege(u,obj,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
 THEN RAISE EXCEPTION 'Default privileges failed for % on %',u,obj; END IF;
 END LOOP;
 END LOOP;
 END LOOP;
END $$;
ROLLBACK TO default_probe;
RELEASE SAVEPOINT default_probe;
SET LOCAL ROLE dev_frontend;
\ir sample.sql
RESET ROLE;
SET LOCAL ROLE dev_backend;
\ir sample.sql
RESET ROLE;
SET LOCAL ROLE dev_model;
\ir sample.sql
RESET ROLE;
SET LOCAL ROLE dev_infra;
\ir sample.sql
RESET ROLE;
