\set ON_ERROR_STOP on
\encoding UTF8
\pset pager off
BEGIN;
SET LOCAL lock_timeout='10s';
SET LOCAL search_path=pg_catalog,pg_temp;
DO $$
DECLARE r bigint;
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_setting('server_version_num')::int/10000<>16 THEN RAISE EXCEPTION 'Wrong DB'; END IF;
 IF NOT pg_try_advisory_xact_lock(hashtext('eh_v08_buildings')) THEN RAISE EXCEPTION 'Other building operation in progress'; END IF;
 SELECT release_id INTO STRICT r FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1'
 AND manifest->>'facility_catalog'='EH14-20261230-R1' AND NOT active AND verified_at IS NULL AND rent_approved_at IS NULL FOR UPDATE;
 IF (SELECT count(*) FROM core.facilities WHERE release_id=r)<>226050 OR (SELECT count(*) FROM core.transit_stops WHERE release_id=r)<>11356 THEN RAISE EXCEPTION 'Phase 2 mismatch'; END IF;
END $$;
LOCK TABLE core.buildings,core.building_parcels IN SHARE ROW EXCLUSIVE MODE;
LOCK TABLE ref.parcels IN SHARE MODE;
SET LOCAL ROLE eh_v08_loader;
CREATE TEMP TABLE b(k text PRIMARY KEY,n text,a text,y int,x numeric(11,7),lat numeric(10,7)) ON COMMIT DROP;
CREATE TEMP TABLE l(k text NOT NULL,p text NOT NULL,PRIMARY KEY(k,p)) ON COMMIT DROP;
\copy b FROM 'input/buildings.csv' CSV
\copy l FROM 'input/links.csv' CSV
ANALYZE b;
ANALYZE l;
DO $$
BEGIN
 IF (SELECT count(*) FROM ref.parcels)<>618968 OR
 (SELECT encode(sha256(convert_to(string_agg(pnu||','||legal_code,chr(10) ORDER BY pnu COLLATE "C"),'UTF8')),'hex') FROM ref.parcels)
 IS DISTINCT FROM 'dd2d491afe5d6b4ef59a0c7cb2af5ab15bf959ddf48b355cdd14b723eb6c465c'
 THEN RAISE EXCEPTION 'Parcel snapshot mismatch'; END IF;
 IF (SELECT count(*) FROM b)<>592679 OR (SELECT count(y) FROM b)<>305251 OR (SELECT count(x) FROM b)<>591033
 OR EXISTS(SELECT FROM b WHERE k !~ '^[0-9]{25}$' OR y NOT BETWEEN 1900 AND 2026 OR (x IS NULL)<>(lat IS NULL) OR x NOT BETWEEN 126 AND 128 OR lat NOT BETWEEN 37 AND 38)
 OR (SELECT count(*) FROM l)<>612427
 OR (SELECT count(*) FROM l JOIN b USING(k) JOIN ref.parcels ON pnu=l.p)<>612427
 THEN RAISE EXCEPTION 'Building input mismatch'; END IF;
END $$;
\if :write_phase
SELECT NOT EXISTS(SELECT FROM core.buildings) AND NOT EXISTS(SELECT FROM core.building_parcels) AS fresh \gset
\if :fresh
INSERT INTO core.buildings(source_key,name,road_address,built_year,coordinate_source,lon,lat)
 SELECT k,n,a,y,CASE WHEN x IS NOT NULL THEN 'JUSO_202610_BUILDING_CENTER' END,x,lat FROM b;
INSERT INTO core.building_parcels(building_id,parcel_id,is_main)
 SELECT t.building_id,p.parcel_id,false FROM l JOIN core.buildings t ON l.k=t.source_key JOIN ref.parcels p ON p.pnu=l.p;
\else
\echo Existing rows. Comparing only.
\endif
\endif
DO $$
BEGIN
 IF (SELECT count(*) FROM core.buildings)<>592679
 OR EXISTS(SELECT FROM b LEFT JOIN core.buildings t ON t.source_key=b.k WHERE t.source_key IS NULL OR
 (t.name,t.road_address,t.built_year,t.lon,t.lat,t.coordinate_source) IS DISTINCT FROM
 (b.n,b.a,b.y,b.x,b.lat,CASE WHEN b.x IS NOT NULL THEN 'JUSO_202610_BUILDING_CENTER' END))
 THEN RAISE EXCEPTION 'Stored building values differ'; END IF;
 IF (SELECT count(*) FROM core.building_parcels)<>612427 OR EXISTS(SELECT FROM core.building_parcels WHERE is_main)
 OR EXISTS(SELECT k,p FROM l EXCEPT SELECT t.source_key,p.pnu FROM core.building_parcels bp
 JOIN core.buildings t USING(building_id) JOIN ref.parcels p USING(parcel_id))
 THEN RAISE EXCEPTION 'Building-parcel pairs differ'; END IF;
END $$;
\if :write_phase
COMMIT;
\echo PHASE3_COMMIT_OK
\else
ROLLBACK;
\echo PHASE3_VERIFY_OK buildings=592679 links=612427 centers=591033 years=305251 inactive
\endif
