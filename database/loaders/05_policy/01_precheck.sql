\set ON_ERROR_STOP on
\pset pager off
BEGIN READ ONLY;
SET LOCAL statement_timeout='15s';
SELECT current_database() AS db_name,
 (SELECT count(*) FROM core.interest_rates) AS rates,
 (SELECT count(*) FROM policy.youth_policies) AS policies,
 (SELECT count(*) FROM policy.policy_eligibility) AS conditions,
 (SELECT count(*) FROM policy.published) AS published,
 (SELECT extversion FROM pg_extension WHERE extname='vector') AS vector_for_tomorrow;
DO $$ BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR current_setting('server_version_num')::int/10000<>16
 OR NOT EXISTS(SELECT FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1' AND NOT active
 AND verified_at IS NULL AND rent_approved_at IS NULL AND manifest->>'facility_catalog'='EH14-20261230-R1')
 OR (SELECT count(*) FROM core.interest_rates WHERE source='BOK_ECOS' AND rate_code='722Y001/0101000')<>10090
 OR (SELECT count(*) FROM policy.youth_policies) NOT IN (0,26)
 OR EXISTS(SELECT FROM policy.youth_policies WHERE published_at IS NOT NULL)
 OR EXISTS(SELECT FROM policy.policy_eligibility)
 OR NOT pg_has_role(current_user,'eh_v08_loader','SET')
 OR has_column_privilege('eh_v08_loader','policy.youth_policies','published_at','INSERT')
 OR has_column_privilege('eh_v08_loader','policy.youth_policies','published_at','UPDATE')
 THEN RAISE EXCEPTION 'Unexpected target, release, permissions or policy state'; END IF;
END $$;
ROLLBACK;
\echo PHASE4B_PRECHECK_OK
