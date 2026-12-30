\set ON_ERROR_STOP on
\encoding UTF8
\pset pager off
BEGIN;
SET LOCAL lock_timeout='8s';
SET LOCAL statement_timeout='15min';
SET LOCAL search_path=pg_catalog,pg_temp;
DO $$
BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR current_setting('server_version_num')::int/10000<>16 OR current_setting('server_encoding')<>'UTF8'
 OR NOT pg_try_advisory_xact_lock(hashtext('eh_review_20261218_v01'))
 THEN RAISE EXCEPTION 'Unexpected target or concurrent run'; END IF;
 IF NOT EXISTS(SELECT FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1'
 AND NOT active AND verified_at IS NULL AND rent_approved_at IS NULL AND manifest->>'facility_catalog'='EH14-20261230-R1')
 OR (SELECT count(*) FROM policy.youth_policies WHERE published_at IS NULL AND eligibility_status='UNKNOWN')<>26
 OR EXISTS(SELECT FROM policy.published) OR EXISTS(SELECT FROM rag.sources) OR EXISTS(SELECT FROM rag.legal_chunks)
 OR EXISTS(SELECT FROM rag.searchable)
 THEN RAISE EXCEPTION 'Unexpected release, policy or legal state'; END IF;
 IF (SELECT count(*) FROM pg_roles WHERE rolname IN ('eh_r3_api','eh_r3_worker','eh_r3_eraser','eh_v08_model',
 'eh_v08_loader','eh_v08_identity','eh_v08_document','eh_v08_notifier') AND NOT rolsuper AND NOT rolbypassrls
 AND NOT pg_has_role(oid,current_user,'MEMBER'))<>8 THEN RAISE EXCEPTION 'Review role configuration'; END IF;
END $$;
LOCK TABLE eh_review.legal_contract_20261218 IN SHARE ROW EXCLUSIVE MODE;
SELECT NOT EXISTS(SELECT FROM eh_review.legal_contract_20261218) AS fresh \gset
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
 WHERE c.oid='eh_review.legal_contract_20261218'::regclass AND c.relkind='r'
 AND c.relowner=current_user::regrole AND n.nspowner=c.relowner AND c.relrowsecurity
 AND NOT EXISTS(SELECT FROM pg_policy WHERE polrelid=c.oid)
 AND NOT EXISTS(SELECT FROM aclexplode(c.relacl) WHERE grantee<>c.relowner)
 AND NOT EXISTS(SELECT FROM aclexplode(n.nspacl) WHERE grantee<>n.nspowner))
 OR EXISTS(SELECT FROM pg_roles WHERE rolname IN ('eh_r3_api','eh_r3_worker','eh_r3_eraser','eh_v08_model',
 'eh_v08_loader','eh_v08_identity','eh_v08_document','eh_v08_notifier') AND
 (has_schema_privilege(oid,'eh_review','USAGE,CREATE') OR
 has_table_privilege(oid,'eh_review.legal_contract_20261218','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 OR has_any_column_privilege(oid,'eh_review.legal_contract_20261218','SELECT,INSERT,UPDATE,REFERENCES')))
 THEN RAISE EXCEPTION 'Unexpected archive access'; END IF;
END $$;
\if :loading
\if :fresh
\copy eh_review.legal_contract_20261218(dataset,run_id,line_no,record_key,body) FROM 'snapshot.csv' WITH (FORMAT csv, ENCODING 'UTF8')
\endif
\endif
DO $$ DECLARE total bigint; actual text;
BEGIN
 SELECT count(*),encode(sha256(convert_to(string_agg(encode(sha256(convert_to(
 concat_ws(chr(9),dataset,run_id,line_no,record_key,body),'UTF8')),'hex'),'' ORDER BY dataset COLLATE "C",line_no),'UTF8')),'hex')
 INTO total,actual FROM eh_review.legal_contract_20261218;
 IF total<>46492 OR actual IS DISTINCT FROM '5ddc99f0545cc019f02eedcf3a36f58e85b5504e0cf0a333f502c085f96e135a'
 THEN RAISE EXCEPTION 'Archive mismatch: % rows, %',total,actual; END IF;
 IF EXISTS(SELECT FROM rag.searchable) OR EXISTS(SELECT FROM rag.legal_chunks) OR EXISTS(SELECT FROM rag.sources)
 OR EXISTS(SELECT FROM policy.published)
 THEN RAISE EXCEPTION 'Unexpected serving state'; END IF;
END $$;
SELECT count(*) AS archive_rows,count(DISTINCT dataset) AS datasets,
 count(*) FILTER(WHERE dataset='legal_rag_corpus') AS corpus,
 count(*) FILTER(WHERE dataset='contract_risk_rules') AS rules,
 (SELECT count(*) FROM rag.searchable) AS searchable FROM eh_review.legal_contract_20261218;
\if :loading
COMMIT;
\echo PHASE5_COMMIT_OK
\else
ROLLBACK;
\echo PHASE5_VERIFY_OK rows=46492 roles_blocked=8 searchable=0
\endif
