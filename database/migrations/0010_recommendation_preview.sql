-- Expose only candidate membership for the verified, active recommendation release.
CREATE VIEW reco.preview_dongs WITH (security_barrier=true) AS
SELECT r.release_id,m.dong,d.gu_code
FROM ops.data_releases r
JOIN ops.release_dongs m USING(release_id)
JOIN ref.admin_dongs d USING(dong)
WHERE r.active AND r.verified_at IS NOT NULL;

GRANT SELECT ON reco.preview_dongs TO eh_r3_api;
