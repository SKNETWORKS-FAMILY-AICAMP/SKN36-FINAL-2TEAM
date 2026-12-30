\encoding UTF8
-- 03 적재 확인. 조회만 한다. 02를 실행한 창이 아닌 새 연결에서 실행한다.
\set ON_ERROR_STOP on
\set QUIET on
\ir expected.sql
BEGIN READ ONLY;
SELECT set_config('eh.exp',:'expected',true) AS x, set_config('eh.tag',:'tag',true) AS y \gset
SELECT r.version_tag AS "판본",r.active AS "활성",r.verified_at IS NOT NULL AS "확정",(SELECT count(*) FROM core.rent_transactions) AS "거래",(SELECT count(*) FROM core.rent_assignments a WHERE a.release_id=r.release_id) AS "배정",(SELECT count(*) FROM ref.parcels) AS "필지",pg_size_pretty(pg_database_size(current_database())) AS "DB 크기" FROM ops.data_releases r;
DO $$ DECLARE e jsonb:=current_setting('eh.exp')::jsonb; a jsonb; r bigint; k record; bad text:=''; n bigint; BEGIN
 SELECT release_id INTO r FROM ops.data_releases WHERE version_tag=current_setting('eh.tag'); IF r IS NULL THEN RAISE EXCEPTION '적재된 판본이 없다'; END IF;
 SELECT jsonb_build_object('admin_dongs',(SELECT count(*) FROM ops.release_dongs WHERE release_id=r),'legal_dongs',(SELECT count(*) FROM ref.legal_dongs),'dong_links',(SELECT count(*) FROM ref.dong_links WHERE release_id=r),'boundaries',(SELECT count(*) FROM ref.boundaries WHERE release_id=r),'parcels',(SELECT count(*) FROM ref.parcels),
  'transactions',(SELECT count(*) FROM core.rent_transactions),'assignments',(SELECT count(*) FROM core.rent_assignments WHERE release_id=r),'confirmed',(SELECT count(*) FROM core.rent_assignments WHERE release_id=r AND quality='CONFIRMED'),'estimated',(SELECT count(*) FROM core.rent_assignments WHERE release_id=r AND quality='ESTIMATED'),'unverified',(SELECT count(*) FROM core.rent_assignments WHERE release_id=r AND quality='UNVERIFIED'),
  'parcel_linked',(SELECT count(parcel_id) FROM core.rent_assignments WHERE release_id=r),'new_trades',(SELECT count(*) FROM core.rent_transactions WHERE lease_kind='NEW'),'monthly',(SELECT count(*) FROM core.rent_transactions WHERE rent_type='MONTHLY_RENT'),'no_legal',(SELECT count(*) FROM core.rent_transactions WHERE legal_code IS NULL),
  'deposit_sum',(SELECT sum(deposit_won) FROM core.rent_transactions),'rent_sum',(SELECT sum(rent_won) FROM core.rent_transactions),'exclusive_sum',(SELECT sum(exclusive_area_m2) FROM core.rent_transactions),'gross_sum',(SELECT sum(gross_floor_area_m2) FROM core.rent_transactions),'first_day',(SELECT min(contract_date) FROM core.rent_transactions),'last_day',(SELECT max(contract_date) FROM core.rent_transactions)) INTO a;
 FOR k IN SELECT key,value FROM jsonb_each_text(e) LOOP IF (a->>k.key) IS DISTINCT FROM k.value AND NOT (k.key LIKE '%\_sum' AND (a->>k.key)::numeric=k.value::numeric) THEN bad:=bad||format(' %s 기대 %s 실제 %s;',k.key,k.value,a->>k.key); END IF; END LOOP;
 IF bad<>'' THEN RAISE EXCEPTION '저장된 자료가 기준과 다르다:%',bad; END IF;
 IF EXISTS(SELECT FROM pg_extension WHERE extname='postgis') THEN
  EXECUTE 'SELECT count(*) FROM ref.boundaries WHERE release_id=$1 AND (public.ST_IsEmpty(public.ST_GeomFromWKB(geom_wkb,srid)) OR NOT public.ST_IsValid(public.ST_GeomFromWKB(geom_wkb,srid)))' INTO n USING r;
  RAISE NOTICE '비었거나 모양이 잘못된 경계: %개',n;
 END IF;
 SELECT count(*) INTO n FROM core.recommendation_trades; RAISE NOTICE '추천 조회 %건 (확정 전이면 0이 정상)',n;
 RAISE NOTICE '적재 확인 통과: 20개 항목이 기준과 같다';
END $$;
ROLLBACK;
