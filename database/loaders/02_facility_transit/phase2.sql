\set ON_ERROR_STOP on
\encoding UTF8
\pset pager off
BEGIN;
SET LOCAL lock_timeout='10s';
SET LOCAL search_path=pg_catalog,pg_temp;
DO $$
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_setting('server_version_num')::int/10000<>16 THEN RAISE EXCEPTION 'Wrong destination'; END IF;
 IF NOT pg_try_advisory_xact_lock(hashtext('eh_v08_facility14')) THEN RAISE EXCEPTION 'Another phase 2 session'; END IF;
END $$;
CREATE TEMP TABLE target ON COMMIT DROP AS SELECT release_id FROM ops.data_releases
 WHERE version_tag='RENT136-20261224-R1' AND manifest->>'transform'='rent136_v01';
DO $$
DECLARE r bigint;
BEGIN
 SELECT release_id INTO STRICT r FROM target;
 PERFORM 1 FROM ops.data_releases WHERE release_id=r AND NOT active AND verified_at IS NULL AND rent_approved_at IS NULL FOR UPDATE;
 IF NOT FOUND OR (SELECT count(*) FROM ops.release_dongs WHERE release_id=r)<>427
 OR (SELECT count(*) FROM ref.boundaries WHERE release_id=r)<>427
 OR (SELECT count(*) FROM core.rent_assignments WHERE release_id=r)<>433184 THEN RAISE EXCEPTION 'Unexpected rent136 state'; END IF;
END $$;
CREATE TEMP TABLE cat(src text PRIMARY KEY,code text UNIQUE NOT NULL,grp text NOT NULL) ON COMMIT DROP;
CREATE TEMP TABLE fac(k text PRIMARY KEY,n text NOT NULL,d text NOT NULL,src text NOT NULL,c text NOT NULL,x numeric(11,7) NOT NULL,y numeric(10,7) NOT NULL) ON COMMIT DROP;
CREATE TEMP TABLE tr(k text PRIMARY KEY,n text NOT NULL,d text NOT NULL,m text NOT NULL,x numeric(11,7) NOT NULL,y numeric(10,7) NOT NULL) ON COMMIT DROP;
\copy cat FROM 'catalog.csv' CSV
\copy fac FROM 'facilities.csv' CSV
\copy tr FROM 'stops.csv' CSV
DO $$
BEGIN
 IF (SELECT count(*) FROM cat)<>14 OR (SELECT count(DISTINCT grp) FROM cat)<>7
 OR EXISTS(SELECT FROM cat WHERE src IN ('SHOPPING','CULTURE','PET_SUPPLIES'))
 OR (SELECT count(*) FROM fac)<>226050 OR (SELECT count(DISTINCT c) FROM fac)<>14
 OR EXISTS(SELECT FROM fac f LEFT JOIN cat a ON a.src=f.src AND a.code=f.c WHERE a.src IS NULL OR btrim(n)='' OR btrim(k)='')
 OR (SELECT count(*) FROM tr)<>11356 OR (SELECT count(*) FROM tr WHERE m='BUS')<>11006
 OR (SELECT count(*) FROM tr WHERE m='SUBWAY')<>350 OR EXISTS(SELECT FROM tr WHERE btrim(k)='' OR btrim(n)='')
 OR EXISTS(SELECT d FROM fac UNION SELECT d FROM tr EXCEPT SELECT dong FROM ops.release_dongs JOIN target USING(release_id))
 THEN RAISE EXCEPTION 'Input validation failed'; END IF;
END $$;
CREATE TEMP TABLE meta ON COMMIT DROP AS SELECT 'EH14-20261230-R1'::text cv,
 jsonb_build_object('facility_catalog','EH14-20261230-R1','facility_transit_v01',
 jsonb_build_object('facility_sha256','4b2ab5d35d5cc9dde8b3e0ae8f2cd160a40fb7deaf354a77f62215272021f17d',
 'transit_sha256','b691cfb349918b2602523df7dda6bdf9ae024524cd5a7939c3c557d5529f2ccb',
 'facilities',226050,'stops',11356)) delta;
\if :do_load
SELECT NOT EXISTS(SELECT FROM core.facilities JOIN target USING(release_id))
 AND NOT EXISTS(SELECT FROM core.transit_stops JOIN target USING(release_id))
 AND NOT EXISTS(SELECT FROM ops.data_releases JOIN target USING(release_id) WHERE manifest ?| ARRAY['facility_catalog','facility_transit_v01'])
 AS fresh \gset
\if :fresh
LOCK TABLE ref.facility_catalog IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO ref.facility_catalog(catalog_version,code,group_code)
 SELECT cv,code,grp FROM cat CROSS JOIN meta
 WHERE NOT EXISTS(SELECT FROM ref.facility_catalog WHERE catalog_version=cv);
UPDATE ops.data_releases r SET manifest=manifest||delta FROM target t,meta WHERE r.release_id=t.release_id;
GRANT SELECT ON target,fac,tr,meta TO eh_v08_loader;
SET LOCAL ROLE eh_v08_loader;
INSERT INTO core.facilities(release_id,source_key,name,dong,source_code,catalog_version,code,lon,lat)
 SELECT release_id,k,n,d,src,cv,c,x,y FROM fac CROSS JOIN target CROSS JOIN meta;
INSERT INTO core.transit_stops(release_id,source_key,name,dong,stop_type,lon,lat)
 SELECT release_id,k,n,d,m,x,y FROM tr CROSS JOIN target;
RESET ROLE;
\else
\echo Existing rows or manifest detected. Comparing only.
\endif
\endif
DO $$
DECLARE r bigint; v text;
BEGIN
 SELECT release_id,cv INTO STRICT r,v FROM target CROSS JOIN meta;
 IF NOT EXISTS(SELECT FROM ops.data_releases,meta WHERE release_id=r AND manifest @> delta AND NOT active AND verified_at IS NULL AND rent_approved_at IS NULL)
 OR (SELECT count(*) FROM ref.facility_catalog WHERE catalog_version=v)<>14
 OR EXISTS(SELECT code,grp FROM cat EXCEPT SELECT code,group_code FROM ref.facility_catalog WHERE catalog_version=v)
 OR (SELECT count(*) FROM core.facilities WHERE release_id=r)<>226050
 OR EXISTS(SELECT FROM fac f LEFT JOIN core.facilities a ON a.release_id=r AND a.source_key=f.k
 WHERE (a.name,a.dong,a.source_code,a.catalog_version,a.code,a.lon,a.lat,a.address) IS DISTINCT FROM (f.n,f.d,f.src,v,f.c,f.x,f.y,NULL::text))
 OR (SELECT count(*) FROM core.transit_stops WHERE release_id=r)<>11356
 OR EXISTS(SELECT FROM tr t LEFT JOIN core.transit_stops a ON a.release_id=r AND a.source_key=t.k
 WHERE (a.name,a.dong,a.stop_type,a.lon,a.lat,a.address,a.line_name) IS DISTINCT FROM (t.n,t.d,t.m,t.x,t.y,NULL::text,NULL::text))
 THEN RAISE EXCEPTION 'Phase 2 mismatch. No changes committed.'; END IF;
END $$;
\if :do_load
COMMIT;
\echo PHASE2_COMMIT_OK
\else
ROLLBACK;
\echo PHASE2_VERIFY_OK catalog=14 facilities=226050 bus=11006 subway=350 inactive
\endif
