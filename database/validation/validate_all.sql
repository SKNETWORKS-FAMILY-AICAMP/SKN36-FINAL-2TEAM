\set ON_ERROR_STOP on
\pset pager off
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout='120s';
SET LOCAL lock_timeout='5s';
SET LOCAL search_path=pg_catalog;
SELECT current_database() AS db,pg_size_pretty(pg_database_size(current_database())) AS db_size,
 (SELECT extversion FROM pg_extension WHERE extname='postgis') AS postgis,
 (SELECT extversion FROM pg_extension WHERE extname='vector') AS vector;
DO $$
DECLARE rid bigint; rec record; failed int:=0; checks int:=0;
BEGIN
 IF current_database()<>'escapehome_dev_v08' THEN RAISE EXCEPTION 'Wrong DB'; END IF;
 SELECT release_id INTO STRICT rid FROM ops.data_releases
 WHERE version_tag='RENT136-20261224-R1' AND manifest->>'facility_catalog'='EH14-20261230-R1'
 AND NOT active AND verified_at IS NULL AND rent_approved_at IS NULL;
 FOR rec IN SELECT * FROM (VALUES
 ('extensions',2,(SELECT count(*) FROM pg_extension WHERE extname IN ('postgis','vector'))),
 ('active_releases',0,(SELECT count(*) FROM ops.data_releases WHERE active)),
 ('dongs',427,(SELECT count(*) FROM ops.release_dongs WHERE release_id=rid)),
 ('boundaries',427,(SELECT count(*) FROM ref.boundaries WHERE release_id=rid)),
 ('transactions',633918,(SELECT count(*) FROM core.rent_transactions)),
 ('assignments',433184,(SELECT count(*) FROM core.rent_assignments WHERE release_id=rid)),
 ('parcels',618968,(SELECT count(*) FROM ref.parcels)),
 ('catalog',14,(SELECT count(*) FROM ref.facility_catalog)),
 ('facilities',226050,(SELECT count(*) FROM core.facilities WHERE release_id=rid)),
 ('stops',11356,(SELECT count(*) FROM core.transit_stops WHERE release_id=rid)),
 ('bus',11006,(SELECT count(*) FROM core.transit_stops WHERE release_id=rid AND stop_type='BUS')),
 ('subway',350,(SELECT count(*) FROM core.transit_stops WHERE release_id=rid AND stop_type='SUBWAY')),
 ('buildings',592679,(SELECT count(*) FROM core.buildings)),
 ('centers',591033,(SELECT count(*) FROM core.buildings WHERE lon IS NOT NULL AND lat IS NOT NULL)),
 ('years',305251,(SELECT count(built_year) FROM core.buildings)),
 ('links',612427,(SELECT count(*) FROM core.building_parcels)),
 ('rates',10090,(SELECT count(*) FROM core.interest_rates WHERE source='BOK_ECOS' AND rate_code='722Y001/0101000')),
 ('policies',26,(SELECT count(*) FROM policy.youth_policies)),
 ('policy_unknown',26,(SELECT count(*) FROM policy.youth_policies WHERE eligibility_status='UNKNOWN' AND published_at IS NULL)),
 ('published',0,(SELECT count(*) FROM policy.published)),
 ('archive',46492,(SELECT count(*) FROM eh_review.legal_contract_20261218)),
 ('datasets',17,(SELECT count(DISTINCT dataset) FROM eh_review.legal_contract_20261218)),
 ('archive_rls',1,(SELECT count(*) FROM pg_class WHERE oid='eh_review.legal_contract_20261218'::regclass AND relrowsecurity)),
 ('blocked_roles',8,(SELECT count(*) FROM pg_roles WHERE rolname IN ('eh_r3_api','eh_r3_worker','eh_r3_eraser','eh_v08_model','eh_v08_loader','eh_v08_identity','eh_v08_document','eh_v08_notifier')
 AND NOT has_schema_privilege(oid,'eh_review','USAGE') AND NOT has_any_column_privilege(oid,'eh_review.legal_contract_20261218','SELECT'))),
 ('legal_search',0,(SELECT count(*) FROM rag.searchable)),
 ('recommendations',0,(SELECT count(*) FROM core.recommendation_trades))
 ) AS v(metric,expected,observed) LOOP
 checks:=checks+1;
 IF rec.observed IS DISTINCT FROM rec.expected THEN
 failed:=failed+1;
 RAISE WARNING '% expected=% actual=%',rec.metric,rec.expected,rec.observed;
 END IF;
 END LOOP;
 IF failed>0 THEN RAISE EXCEPTION 'Mismatches: % of %',failed,checks; END IF;
 RAISE NOTICE 'Passed % checks', checks;
END $$;
ROLLBACK;
\echo PHASE1_5_CHECK_OK inactive unpublished
