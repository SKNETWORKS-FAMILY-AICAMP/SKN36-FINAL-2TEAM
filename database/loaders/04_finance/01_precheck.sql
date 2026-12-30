-- Read-only. Only rate_check is a readiness decision. Policy columns are inventory.
WITH checks AS (
 SELECT current_database() AS db_name,
        r.version_tag,r.active,r.verified_at IS NOT NULL AS verified,
        r.rent_approved_at IS NOT NULL AS rent_approved,
        r.manifest->>'facility_catalog' AS catalog,
        (SELECT count(*) FROM core.buildings) AS buildings,
        (SELECT count(*) FROM core.building_parcels) AS links,
        (SELECT count(*) FROM core.interest_rates) AS rates,
        (SELECT count(*) FROM policy.youth_policies) AS policies,
        (SELECT count(*) FROM policy.policy_eligibility) AS conditions,
        (SELECT count(*) FROM policy.published) AS published,
        pg_has_role(current_user,'eh_v08_loader','SET')
        AND has_table_privilege('eh_v08_loader','core.interest_rates','INSERT')
        AND has_table_privilege('eh_v08_loader','core.interest_rates','SELECT') AS rate_loader_ok,
        has_column_privilege('eh_v08_loader','policy.youth_policies','published_at','INSERT') AS can_publish_on_insert
 FROM (VALUES (1)) AS seed(n)
 LEFT JOIN ops.data_releases r ON r.version_tag='RENT136-20261224-R1'
)
SELECT CASE WHEN db_name='escapehome_dev_v08' AND version_tag IS NOT NULL
 AND NOT active AND NOT verified AND NOT rent_approved AND catalog='EH14-20261230-R1'
 AND buildings=592679 AND links=612427 AND rates=0 AND rate_loader_ok
 THEN 'PASS' ELSE 'CHECK' END AS rate_check, checks.*
FROM checks;
