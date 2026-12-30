\set ON_ERROR_STOP on
\encoding UTF8
\pset pager off
BEGIN;
SET LOCAL lock_timeout='8s';
SET LOCAL statement_timeout='45s';
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL DateStyle='ISO, YMD';
DO $$
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR current_setting('server_version_num')::int/10000<>16
 OR NOT pg_try_advisory_xact_lock(hashtext('policy_phase4b_v01'))
 THEN RAISE EXCEPTION 'Wrong target or concurrent load'; END IF;
 PERFORM FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1' AND NOT active
 AND verified_at IS NULL AND rent_approved_at IS NULL AND manifest->>'facility_catalog'='EH14-20261230-R1' FOR SHARE;
 IF NOT FOUND OR (SELECT count(*) FROM core.interest_rates WHERE source='BOK_ECOS' AND rate_code='722Y001/0101000')<>10090
 THEN RAISE EXCEPTION 'Unexpected release or rates'; END IF;
 IF NOT pg_has_role(current_user,'eh_v08_loader','SET') OR has_column_privilege('eh_v08_loader','policy.youth_policies','published_at','INSERT')
 OR has_column_privilege('eh_v08_loader','policy.youth_policies','published_at','UPDATE')
 THEN RAISE EXCEPTION 'Unexpected loader permissions'; END IF;
END $$;
\if :loading
LOCK TABLE policy.youth_policies,policy.policy_eligibility IN SHARE ROW EXCLUSIVE MODE;
\endif
SELECT NOT EXISTS(SELECT FROM policy.youth_policies) AS fresh \gset
DO $$ BEGIN
 IF EXISTS(SELECT FROM policy.policy_eligibility) OR EXISTS(SELECT FROM policy.published)
 OR EXISTS(SELECT FROM policy.youth_policies WHERE published_at IS NOT NULL)
 THEN RAISE EXCEPTION 'Existing conditions or published records; stop'; END IF;
END $$;
SET LOCAL ROLE eh_v08_loader;
CREATE TEMP TABLE raw_input(seq bigint GENERATED ALWAYS AS IDENTITY, line text NOT NULL) ON COMMIT DROP;
\copy raw_input(line) FROM 'policies.csv' WITH (FORMAT csv, ENCODING 'UTF8')
DO $$ BEGIN
 IF (SELECT count(*) FROM raw_input)<>26 OR
 (SELECT encode(sha256(convert_to(string_agg(line,chr(10) ORDER BY seq),'UTF8')),'hex') FROM raw_input)
 IS DISTINCT FROM 'cfa8c3ebaaf92653ca719851df91783d7a7f1859450dcc3e81c1bd8d4742b299'
 THEN RAISE EXCEPTION 'Policy file does not match verified snapshot'; END IF;
END $$;
CREATE TEMP TABLE incoming ON COMMIT DROP AS
 SELECT x.*,CASE WHEN region_scope='NATION' THEN '{}'::text[] ELSE ARRAY['11'] END AS region_codes
 FROM raw_input CROSS JOIN LATERAL jsonb_to_record(line::jsonb) AS x(
 policy_key text,version text,title text,summary text,category text,domain_type text,source_uri text,apply_url text,
 region_scope text,opens_on date,closes_on date,period_status text,opens_at_kst time,closes_at_kst time,
 display_placement text,parent_key text,eligibility_status text);
ALTER TABLE incoming ADD PRIMARY KEY(policy_key);
\if :loading
\if :fresh
DO $$ DECLARE child boolean;
BEGIN
 FOREACH child IN ARRAY ARRAY[false,true] LOOP
 INSERT INTO policy.youth_policies(policy_key,version,title,summary,category,domain_type,source_uri,apply_url,region_scope,
 opens_on,closes_on,period_status,opens_at_kst,closes_at_kst,display_placement,parent_id,region_codes)
 SELECT i.policy_key,i.version,i.title,i.summary,i.category,i.domain_type,i.source_uri,i.apply_url,i.region_scope,
 i.opens_on,i.closes_on,i.period_status,i.opens_at_kst,i.closes_at_kst,i.display_placement,p.policy_id,i.region_codes
 FROM incoming i LEFT JOIN policy.youth_policies p ON p.policy_key=i.parent_key
 WHERE (i.parent_key IS NOT NULL)=child;
 END LOOP;
END $$;
\endif
\endif
DO $$ BEGIN
 IF (SELECT count(*) FROM policy.youth_policies)<>26 OR EXISTS(
 SELECT * FROM incoming EXCEPT
 SELECT y.policy_key,y.version,y.title,y.summary,y.category,y.domain_type,y.source_uri,y.apply_url,y.region_scope,
 y.opens_on,y.closes_on,y.period_status,y.opens_at_kst,y.closes_at_kst,y.display_placement,p.policy_key,y.eligibility_status,y.region_codes
 FROM policy.youth_policies y LEFT JOIN policy.youth_policies p ON p.policy_id=y.parent_id
 WHERE y.published_at IS NULL AND y.required_docs IS NULL)
 THEN RAISE EXCEPTION 'Policy data differs; no overwrite'; END IF;
END $$;
RESET ROLE;
DO $$ BEGIN
 IF EXISTS(SELECT FROM policy.published) OR EXISTS(SELECT FROM policy.conditions) OR EXISTS(SELECT FROM policy.policy_eligibility)
 OR has_column_privilege('eh_v08_loader','policy.youth_policies','published_at','INSERT')
 OR NOT has_table_privilege('eh_v08_model','policy.published','SELECT')
 OR NOT has_table_privilege('eh_r3_api','policy.published','SELECT')
 THEN RAISE EXCEPTION 'Unexpected visibility or access'; END IF;
END $$;
SELECT count(*) AS policies,count(*) FILTER(WHERE category='SUPPORT') AS support,
 count(*) FILTER(WHERE category='LOAN') AS loans,count(*) FILTER(WHERE category='PUBLIC_RENTAL') AS rentals,
 count(DISTINCT domain_type) AS domains,count(parent_id) AS inherited,count(*) FILTER(WHERE eligibility_status='UNKNOWN') AS unknown,
 count(published_at) AS published FROM policy.youth_policies;
\if :loading
COMMIT;
\echo PHASE4B_COMMIT_OK
\else
ROLLBACK;
\echo PHASE4B_VERIFY_OK policies=26 published=0
\endif
