-- Read-only inventory for phase 2. PASS covers server prerequisites only.
WITH target AS (
 SELECT * FROM ops.data_releases WHERE version_tag='RENT136-20261224-R1'
), checks AS (
 SELECT current_database() AS db_name, r.version_tag,
        r.active, r.verified_at IS NOT NULL AS verified,
        r.rent_approved_at IS NOT NULL AS rent_approved,
        (SELECT extversion FROM pg_extension WHERE extname='postgis') AS postgis,
        (SELECT count(*) FROM ops.release_dongs WHERE release_id=r.release_id) AS dongs,
        (SELECT count(*) FROM ref.boundaries WHERE release_id=r.release_id) AS boundaries,
        (SELECT count(*) FROM core.rent_assignments WHERE release_id=r.release_id) AS assignments,
        (SELECT count(*) FROM core.facilities WHERE release_id=r.release_id) AS facilities,
        (SELECT count(*) FROM core.transit_stops WHERE release_id=r.release_id) AS stops,
        (SELECT count(*) FROM ref.facility_catalog) AS catalog_rows,
        pg_has_role(current_user,'eh_v08_loader','SET')
        AND has_table_privilege('eh_v08_loader','core.facilities','INSERT')
        AND has_table_privilege('eh_v08_loader','core.transit_stops','INSERT') AS loader_ok,
        has_table_privilege(current_user,'ref.facility_catalog','INSERT') AS session_catalog_insert,
        has_table_privilege('eh_v08_loader','ref.facility_catalog','INSERT') AS loader_catalog_insert
 FROM (VALUES (1)) AS seed(n) LEFT JOIN target r ON true
)
SELECT CASE WHEN db_name='escapehome_dev_v08' AND version_tag IS NOT NULL
 AND NOT active AND NOT verified AND NOT rent_approved AND postgis IS NOT NULL
 AND dongs=427 AND boundaries=427 AND assignments=433184
 AND facilities=0 AND stops=0 AND loader_ok
 THEN 'PASS' ELSE 'CHECK' END AS server_check, checks.*
FROM checks;
