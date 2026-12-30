DO $$
DECLARE u text; bad text; n integer;
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 THEN RAISE EXCEPTION 'Unexpected target'; END IF;
 IF (SELECT count(*) FROM pg_auth_members m WHERE roleid='eh_v08_dev_read_v01'::regrole)<>3
 OR EXISTS(SELECT FROM pg_auth_members m WHERE roleid='eh_v08_dev_read_v01'::regrole AND
 (m.member::regrole::text NOT IN ('dev_backend','dev_model','dev_infra') OR NOT inherit_option OR set_option OR admin_option))
 THEN RAISE EXCEPTION 'Unexpected reader membership'; END IF;
 IF EXISTS(SELECT FROM pg_roles WHERE rolcanlogin AND NOT rolsuper AND rolname NOT IN ('dev_backend','dev_model','dev_infra')
 AND (pg_has_role(oid,'eh_v08_dev_read_v01','USAGE') OR pg_has_role(oid,'eh_v08_dev_read_v01','SET')))
 THEN RAISE EXCEPTION 'Unexpected indirect access to reader role'; END IF;
 FOREACH u IN ARRAY ARRAY['dev_backend','dev_model','dev_infra'] LOOP
 SELECT count(*) INTO n FROM pg_class c JOIN pg_namespace ns ON ns.oid=c.relnamespace
 WHERE c.oid IN ('ref.admin_dongs'::regclass,'ref.boundaries'::regclass,'ref.dong_links'::regclass,
 'ref.legal_dongs'::regclass,'ref.parcels'::regclass,'ref.facility_catalog'::regclass,'ref.housing_types'::regclass,
 'core.rent_transactions'::regclass,'core.rent_assignments'::regclass,'core.facilities'::regclass,
 'core.transit_stops'::regclass,'core.buildings'::regclass,'core.building_parcels'::regclass,
 'core.interest_rates'::regclass,'policy.youth_policies'::regclass)
 AND has_schema_privilege(u,ns.oid,'USAGE') AND has_table_privilege(u,c.oid,'SELECT');
 IF n<>15 THEN RAISE EXCEPTION 'Missing reads: % %',u,n; END IF;
 SELECT string_agg(c.oid::regclass::text,',') INTO bad
 FROM pg_class c JOIN pg_namespace ns ON ns.oid=c.relnamespace
 WHERE ns.nspname IN ('auth','contract','design','ops','reco','chat','life','eh_review','rag','ref','core','policy')
 AND c.relkind IN ('r','p','v','m','f')
 AND (has_any_column_privilege(u,c.oid,'INSERT,UPDATE') OR has_table_privilege(u,c.oid,'DELETE,TRUNCATE,TRIGGER')
 OR (ns.nspname NOT IN ('ref','core','policy') AND has_any_column_privilege(u,c.oid,'SELECT')));
 IF bad IS NOT NULL THEN RAISE EXCEPTION 'Review existing access: % %',u,bad; END IF;
 IF EXISTS(SELECT FROM pg_namespace WHERE nspname IN ('ref','core','policy') AND has_schema_privilege(u,oid,'CREATE'))
 OR EXISTS(SELECT FROM pg_roles WHERE (rolname LIKE 'eh_%' OR rolsuper) AND rolname<>'eh_v08_dev_read_v01'
 AND (pg_has_role(u,oid,'SET') OR pg_has_role(u,oid,'USAGE')))
 THEN RAISE EXCEPTION 'Review schema or role access: %',u; END IF;
 RAISE NOTICE '%: 15 readable tables, restricted table checks passed',u;
 END LOOP;
END $$;
SET LOCAL ROLE dev_backend;
\ir sample.sql
RESET ROLE;
SET LOCAL ROLE dev_model;
\ir sample.sql
RESET ROLE;
SET LOCAL ROLE dev_infra;
\ir sample.sql
RESET ROLE;
