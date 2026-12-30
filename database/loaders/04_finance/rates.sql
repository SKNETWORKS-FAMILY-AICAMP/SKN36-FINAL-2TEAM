\set ON_ERROR_STOP on
\encoding UTF8
\pset pager off
BEGIN;
SET LOCAL lock_timeout='10s';
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL DateStyle='ISO, YMD';
DO $$
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_setting('server_version_num')::int/10000<>16 THEN
   RAISE EXCEPTION 'Wrong DB or server version';
 END IF;
 IF NOT pg_try_advisory_xact_lock(hashtext('eh_v08_base_rate')) THEN RAISE EXCEPTION 'Another rates session'; END IF;
 PERFORM 1 FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1'
 AND NOT active AND verified_at IS NULL AND rent_approved_at IS NULL
 AND manifest->>'facility_catalog'='EH14-20261230-R1' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'Unexpected release state'; END IF;
END $$;
\if :load_rates
LOCK TABLE core.interest_rates IN SHARE ROW EXCLUSIVE MODE;
\endif
SET LOCAL ROLE eh_v08_loader;
CREATE TEMP TABLE rate_input(d date PRIMARY KEY,p numeric NOT NULL,v text NOT NULL) ON COMMIT DROP;
\copy rate_input FROM 'rates_candidate.csv' WITH (FORMAT csv, ENCODING 'UTF8')
DO $$
BEGIN
 IF (SELECT count(*) FROM rate_input)<>10090
 OR EXISTS(SELECT FROM rate_input WHERE d NOT BETWEEN DATE '1999-05-06' AND DATE '2026-12-20'
 OR d=DATE '2015-10-31' OR p IS DISTINCT FROM p::numeric(10,6))
 OR (SELECT encode(sha256(convert_to(string_agg(d::text||','||p::numeric(10,6)::text||','||v||chr(10),'' ORDER BY d),'UTF8')),'hex') FROM rate_input)
 IS DISTINCT FROM '5e1f79396e812895d9cbd7c7494fab03718dbd57d35caa39ee3000fef90b535b'
 THEN RAISE EXCEPTION 'Unexpected input: date, rate, unit or source version mismatch'; END IF;
END $$;
\if :load_rates
SELECT NOT EXISTS(SELECT FROM core.interest_rates) AS fresh \gset
\if :fresh
INSERT INTO core.interest_rates(source,rate_code,as_of,rate_pct,source_version)
 SELECT 'BOK_ECOS','722Y001/0101000',d,p,v FROM rate_input ORDER BY d;
\else
\echo Existing rates. Comparing only.
\endif
\endif
DO $$
BEGIN
 IF (SELECT count(*) FROM core.interest_rates)<>10090 OR EXISTS(
 SELECT d,p,v FROM rate_input EXCEPT
 SELECT as_of,rate_pct,source_version FROM core.interest_rates
 WHERE source='BOK_ECOS' AND rate_code='722Y001/0101000')
 THEN RAISE EXCEPTION 'Rate table differs from input; no changes committed'; END IF;
END $$;
SELECT count(*) AS rows_checked,min(as_of) AS first_date,max(as_of) AS last_date,
 max(rate_pct) FILTER(WHERE as_of=DATE '2026-12-20') AS last_rate_pct
 FROM core.interest_rates;
\if :load_rates
COMMIT;
\echo PHASE4A_COMMIT_OK
\else
ROLLBACK;
\echo PHASE4A_VERIFY_OK rates=10090
\endif
