-- Read-only check. PASS covers destination readiness, not source approval.
WITH parcel_check AS (
 SELECT count(*) AS parcels,
 encode(sha256(convert_to(string_agg(pnu||','||legal_code,chr(10) ORDER BY pnu COLLATE "C"),'UTF8')),'hex')
 = 'dd2d491afe5d6b4ef59a0c7cb2af5ab15bf959ddf48b355cdd14b723eb6c465c' AS parcel_keys_match
 FROM ref.parcels
), checks AS (
 SELECT current_database() AS db_name,r.version_tag,r.active,r.verified_at IS NOT NULL AS verified,
 r.rent_approved_at IS NOT NULL AS rent_approved, r.manifest->>'facility_catalog' AS catalog,
 p.parcels,p.parcel_keys_match,
 (SELECT count(*) FROM core.facilities f WHERE f.release_id=r.release_id) AS facilities,
 (SELECT count(*) FROM core.transit_stops t WHERE t.release_id=r.release_id) AS stops,
 (SELECT count(*) FROM core.buildings) AS buildings,
 (SELECT count(*) FROM core.building_parcels) AS links,
 pg_has_role(current_user,'eh_v08_loader','SET')
 AND has_table_privilege('eh_v08_loader','core.buildings','INSERT')
 AND has_table_privilege('eh_v08_loader','core.buildings','SELECT')
 AND has_table_privilege('eh_v08_loader','core.building_parcels','INSERT')
 AND has_table_privilege('eh_v08_loader','core.building_parcels','SELECT')
 AND has_table_privilege('eh_v08_loader','ref.parcels','SELECT') AS loader_ok
 FROM parcel_check p LEFT JOIN ops.data_releases r ON r.version_tag='RENT136-20261224-R1'
)
SELECT CASE WHEN db_name='escapehome_dev_v08' AND version_tag IS NOT NULL
 AND NOT active AND NOT verified AND NOT rent_approved AND catalog='EH14-20261230-R1'
 AND parcels=618968 AND parcel_keys_match AND facilities=226050 AND stops=11356
 AND buildings=0 AND links=0 AND loader_ok THEN 'PASS' ELSE 'CHECK' END AS server_check,checks.*
FROM checks;
