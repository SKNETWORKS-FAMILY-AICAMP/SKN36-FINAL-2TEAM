\encoding UTF8
-- 02 rent136 적재. 한 번에 모두 저장되거나 모두 취소된다. 검증 확정과 활성화는 하지 않는다.
\set ON_ERROR_STOP on
\set QUIET on
\ir expected.sql
BEGIN ISOLATION LEVEL READ COMMITTED;
SET LOCAL statement_timeout=0; SET LOCAL lock_timeout='10s'; SET LOCAL idle_in_transaction_session_timeout=0; SET LOCAL TimeZone='Asia/Seoul';
DO $$ BEGIN
 IF current_database()<>'escapehome_dev_v08' AND current_database() NOT LIKE 'ehv08test%' THEN RAISE EXCEPTION '다른 DB에 접속했다: %',current_database(); END IF;
 IF to_regclass('core.recommendation_trades') IS NULL THEN RAISE EXCEPTION 'P3 설치본이 아니다'; END IF;
 IF NOT pg_try_advisory_xact_lock(hashtext('eh_v08_rent_load')) THEN RAISE EXCEPTION '다른 적재가 실행 중이다'; END IF;
END $$;
SET LOCAL ROLE eh_v08_loader;
SELECT EXISTS(SELECT FROM ops.data_releases WHERE version_tag=:'tag') AS done \gset
\if :done
 \echo '이미 적재된 판본이다. 아무것도 바꾸지 않고 끝낸다. 03_verify.sql로 확인한다.'
 ROLLBACK;
 \quit
\endif
DO $$ BEGIN IF EXISTS(SELECT FROM ref.admin_dongs) OR EXISTS(SELECT FROM ref.parcels) OR EXISTS(SELECT FROM core.rent_transactions) OR EXISTS(SELECT FROM ops.data_releases) THEN RAISE EXCEPTION '빈 상태가 아니다. 다른 자료가 있다'; END IF; END $$;
CREATE TEMP TABLE adm(dong text,name text,gu text,gu_code text) ON COMMIT DROP;
CREATE TEMP TABLE leg(legal text,name text,gu_code text) ON COMMIT DROP;
CREATE TEMP TABLE lnk(dong text,legal text) ON COMMIT DROP;
CREATE TEMP TABLE bnd(dong text,wkb text) ON COMMIT DROP;
CREATE TEMP TABLE par(pnu text,legal text) ON COMMIT DROP;
CREATE TEMP TABLE trd(k text,v text,legal text,gu text,dname text,mstat text,housing text,d date,kind text,rt text,dep bigint,rent bigint,ex numeric,gross numeric,fl int,cs text) ON COMMIT DROP;
CREATE TEMP TABLE asg(k text,legal text,dong text,pnu text,method text,quality text) ON COMMIT DROP;
\echo '1/4 파일 읽기'
\copy adm from 'admin_dongs.csv' csv encoding 'UTF8'
\copy leg from 'legal_dongs.csv' csv encoding 'UTF8'
\copy lnk from 'dong_links.csv' csv encoding 'UTF8'
\copy bnd from 'boundaries.csv' csv encoding 'UTF8'
\copy par from 'parcels.csv' csv encoding 'UTF8'
\copy trd from 'transactions.csv' csv encoding 'UTF8'
\copy asg from 'assignments.csv' csv encoding 'UTF8'
ANALYZE adm; ANALYZE leg; ANALYZE lnk; ANALYZE par; ANALYZE trd; ANALYZE asg;
\echo '2/4 저장 전 검사'
SELECT set_config('eh.exp',:'expected',true) AS x \gset
DO $$ DECLARE e jsonb:=current_setting('eh.exp')::jsonb; a jsonb; r record; bad text:=''; n bigint; BEGIN
 SELECT jsonb_build_object('admin_dongs',(SELECT count(*) FROM adm),'legal_dongs',(SELECT count(*) FROM leg),'dong_links',(SELECT count(*) FROM lnk),'boundaries',(SELECT count(*) FROM bnd),'parcels',(SELECT count(*) FROM par),
  'transactions',(SELECT count(*) FROM trd),'assignments',(SELECT count(*) FROM asg),'confirmed',(SELECT count(*) FROM asg WHERE quality='CONFIRMED'),'estimated',(SELECT count(*) FROM asg WHERE quality='ESTIMATED'),'unverified',(SELECT count(*) FROM asg WHERE quality='UNVERIFIED'),
  'parcel_linked',(SELECT count(pnu) FROM asg),'new_trades',(SELECT count(*) FROM trd WHERE kind='NEW'),'monthly',(SELECT count(*) FROM trd WHERE rt='MONTHLY_RENT'),'no_legal',(SELECT count(*) FROM trd WHERE legal IS NULL),
  'deposit_sum',(SELECT sum(dep) FROM trd),'rent_sum',(SELECT sum(rent) FROM trd),'exclusive_sum',(SELECT sum(ex) FROM trd),'gross_sum',(SELECT sum(gross) FROM trd),'first_day',(SELECT min(d) FROM trd),'last_day',(SELECT max(d) FROM trd)) INTO a;
 FOR r IN SELECT key,value FROM jsonb_each_text(e) LOOP IF (a->>r.key) IS DISTINCT FROM r.value AND NOT (r.key LIKE '%\_sum' AND (a->>r.key)::numeric=r.value::numeric) THEN bad:=bad||format(' %s 기대 %s 실제 %s;',r.key,r.value,a->>r.key); END IF; END LOOP;
 IF bad<>'' THEN RAISE EXCEPTION '입력 파일이 기준과 다르다:%',bad; END IF;
 SELECT count(*)-count(DISTINCT k) INTO n FROM trd; IF n<>0 THEN RAISE EXCEPTION '거래 키 중복 %',n; END IF;
 SELECT count(*)-count(DISTINCT k) INTO n FROM asg; IF n<>0 THEN RAISE EXCEPTION '배정 키 중복 %',n; END IF;
 SELECT count(*) INTO n FROM asg s FULL JOIN (SELECT k FROM trd WHERE kind='NEW') t USING(k) WHERE s.legal IS NULL OR t.k IS NULL; IF n<>0 THEN RAISE EXCEPTION '신규 거래와 배정의 키가 다르다 %',n; END IF;
 SELECT count(*) INTO n FROM asg s LEFT JOIN par p USING(pnu) WHERE s.pnu IS NOT NULL AND p.legal IS DISTINCT FROM s.legal; IF n<>0 THEN RAISE EXCEPTION '배정 필지가 없거나 법정동이 다르다 %',n; END IF;
 SELECT count(*) INTO n FROM asg s LEFT JOIN lnk l ON l.dong=s.dong AND l.legal=s.legal WHERE s.dong IS NOT NULL AND l.dong IS NULL; IF n<>0 THEN RAISE EXCEPTION '행정동-법정동 관계에 없는 배정 %',n; END IF;
 SELECT count(*) INTO n FROM par p LEFT JOIN leg l USING(legal) WHERE l.legal IS NULL OR p.pnu !~ '^[0-9]{19}$' OR left(p.pnu,10)<>p.legal; IF n<>0 THEN RAISE EXCEPTION '필지 번호 오류 %',n; END IF;
 SELECT count(*) INTO n FROM adm a FULL JOIN bnd b USING(dong) WHERE a.name IS NULL OR b.wkb IS NULL; IF n<>0 THEN RAISE EXCEPTION '행정동과 경계가 다르다 %',n; END IF;
 SELECT count(*) INTO n FROM (SELECT FROM trd GROUP BY date_trunc('month',d::timestamp),gu,housing HAVING count(DISTINCT v)>1) z; IF n<>0 THEN RAISE EXCEPTION '한 달에 원천 파일이 둘 이상이다 %',n; END IF;
END $$;
\echo '3/4 저장'
INSERT INTO ref.admin_dongs(dong,name,gu,gu_code) SELECT dong,name,gu,gu_code FROM adm;
INSERT INTO ref.legal_dongs(legal_code,name,gu_code) SELECT legal,name,gu_code FROM leg;
INSERT INTO ref.housing_types(code) SELECT DISTINCT housing FROM trd;
INSERT INTO ops.data_releases(version_tag,manifest) VALUES(:'tag',:'manifest'::jsonb) RETURNING release_id AS rid \gset
INSERT INTO ops.release_dongs(release_id,dong) SELECT :rid,dong FROM adm;
INSERT INTO ref.dong_links(release_id,dong,legal_code) SELECT :rid,dong,legal FROM lnk;
INSERT INTO ref.boundaries(release_id,dong,geom_wkb) SELECT :rid,dong,decode(wkb,'hex') FROM bnd;
INSERT INTO ref.parcels(pnu,legal_code) SELECT pnu,legal FROM par;
INSERT INTO core.rent_transactions(source_key,source_version,legal_code,sigungu_code,legal_dong_name,legal_match_status,housing_code,contract_date,lease_kind,rent_type,deposit_won,rent_won,exclusive_area_m2,gross_floor_area_m2,floor_no,cancellation_status) SELECT k,v,legal,gu,dname,mstat,housing,d,kind,rt,dep,rent,ex,gross,fl,cs FROM trd;
INSERT INTO core.rent_assignments(release_id,trade_id,legal_code,dong,parcel_id,method,quality)
 SELECT :rid,t.trade_id,s.legal,s.dong,p.parcel_id,s.method,s.quality FROM asg s JOIN trd x USING(k) JOIN core.rent_transactions t ON t.source_key=x.k AND t.source_version=x.v LEFT JOIN ref.parcels p ON p.pnu=s.pnu;
\echo '4/4 저장한 내용 대조'
SELECT set_config('eh.rid',:'rid',true) AS x \gset
DO $$ DECLARE n bigint; r bigint:=current_setting('eh.rid')::bigint; BEGIN
 SELECT count(*) INTO n FROM (SELECT k,v,legal,gu,dname,mstat,housing,d,kind,rt,dep,rent,ex,gross,fl,cs FROM trd EXCEPT SELECT source_key,source_version,legal_code,sigungu_code,legal_dong_name,legal_match_status,housing_code,contract_date,lease_kind,rent_type,deposit_won,rent_won,exclusive_area_m2,gross_floor_area_m2,floor_no,cancellation_status FROM core.rent_transactions) z;
 IF n<>0 OR (SELECT count(*) FROM core.rent_transactions)<>(SELECT count(*) FROM trd) THEN RAISE EXCEPTION '저장한 거래가 입력과 다르다 %',n; END IF;
 SELECT count(*) INTO n FROM (SELECT k,legal,dong,pnu,method,quality FROM asg EXCEPT SELECT t.source_key,a.legal_code,a.dong,p.pnu,a.method,a.quality FROM core.rent_assignments a JOIN core.rent_transactions t USING(trade_id) LEFT JOIN ref.parcels p USING(parcel_id) WHERE a.release_id=r) z;
 IF n<>0 OR (SELECT count(*) FROM core.rent_assignments WHERE release_id=r)<>(SELECT count(*) FROM asg) THEN RAISE EXCEPTION '저장한 배정이 입력과 다르다 %',n; END IF;
 IF (SELECT count(*) FROM ref.parcels)<>(SELECT count(*) FROM par) OR (SELECT count(*) FROM ref.boundaries WHERE release_id=r)<>(SELECT count(*) FROM adm) THEN RAISE EXCEPTION '필지나 경계 건수가 다르다'; END IF;
 IF EXISTS(SELECT FROM ops.data_releases WHERE active OR verified_at IS NOT NULL OR rent_approved_at IS NOT NULL) THEN RAISE EXCEPTION '확정된 판본이 있다'; END IF;
END $$;
COMMIT;
\echo '저장 완료. 통계를 갱신한다.'
RESET ROLE;
ANALYZE ref.admin_dongs; ANALYZE ref.legal_dongs; ANALYZE ref.dong_links; ANALYZE ref.boundaries; ANALYZE ref.parcels; ANALYZE core.rent_transactions; ANALYZE core.rent_assignments; ANALYZE ops.data_releases; ANALYZE ops.release_dongs;
\echo '끝. 새 연결에서 03_verify.sql을 실행한다.'
