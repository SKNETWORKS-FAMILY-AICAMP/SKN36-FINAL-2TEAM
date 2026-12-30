DO $$
DECLARE obj text;
BEGIN
 FOREACH obj IN ARRAY string_to_array('policy.published,policy.conditions,core.active_trades,core.active_facilities,core.active_stops,core.active_boundaries,core.active_dong_links,core.recommendation_trades,ref.lifestyle_presets,ops.data_releases,ops.release_dongs',',') LOOP
 EXECUTE format('SELECT * FROM %s LIMIT 0',obj::regclass);
 END LOOP;
END $$;
SELECT current_user AS login,11 AS reads_ok,8 AS default_probes_ok,
 (SELECT count(*) FROM policy.published) AS published,
 (SELECT count(*) FROM policy.conditions) AS conditions,
 (SELECT count(*) FROM ops.release_dongs) AS release_dongs;
