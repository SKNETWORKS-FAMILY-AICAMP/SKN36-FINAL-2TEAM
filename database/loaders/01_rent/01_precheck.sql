\encoding UTF8
-- 01 사전 확인. 조회만 한다. 실패하면 적재하지 않는다.
\set ON_ERROR_STOP on
\set QUIET on
BEGIN READ ONLY;
SELECT current_database() AS "DB",current_user AS "계정",inet_server_addr() AS "서버",inet_server_port() AS "포트",current_setting('server_version') AS "버전",pg_size_pretty(pg_database_size(current_database())) AS "DB 크기";
DO $$ DECLARE n bigint; BEGIN
 IF current_database()<>'escapehome_dev_v08' AND current_database() NOT LIKE 'ehv08test%' THEN RAISE EXCEPTION '다른 DB에 접속했다: %',current_database(); END IF;
 IF current_setting('server_version_num')::int/10000<>16 THEN RAISE EXCEPTION 'PostgreSQL 16이 아니다'; END IF;
 IF NOT pg_has_role(current_user,'eh_v08_loader','MEMBER') THEN RAISE EXCEPTION '이 계정은 적재 역할을 쓸 수 없다'; END IF;
 IF to_regclass('core.recommendation_trades') IS NULL THEN RAISE EXCEPTION 'P3 설치본이 아니다'; END IF;
 SELECT (SELECT count(*) FROM ops.data_releases)+(SELECT count(*) FROM ref.admin_dongs)+(SELECT count(*) FROM ref.legal_dongs)+(SELECT count(*) FROM ref.parcels)+(SELECT count(*) FROM core.rent_transactions)+(SELECT count(*) FROM core.rent_assignments) INTO n;
 IF n<>0 THEN RAISE EXCEPTION '이미 자료가 % 행 있다. 적재하지 말고 확인한다',n; END IF;
 RAISE NOTICE '사전 확인 통과: 적재할 수 있다';
END $$;
ROLLBACK;
