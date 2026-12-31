-- Import exact historical API values from approved sources through a migration role.
-- The member API can only read records associated with rows visible under existing RLS.
CREATE TABLE design.api_revision_archive (
    revision_id uuid PRIMARY KEY REFERENCES design.design_revisions ON DELETE CASCADE,
    snapshot jsonb NOT NULL CHECK(
        jsonb_typeof(snapshot)='object'
        AND snapshot ?& ARRAY['input','calculation','data_version']
        AND jsonb_typeof(snapshot->'input')='object'
        AND jsonb_typeof(snapshot->'calculation')='object'
        AND jsonb_typeof(snapshot->'data_version')='string'
        AND btrim(snapshot->>'data_version')<>''
    )
);
ALTER TABLE design.api_revision_archive ENABLE ROW LEVEL SECURITY;
CREATE POLICY revision_archive_owner ON design.api_revision_archive FOR SELECT TO eh_r3_api
    USING (revision_id IN (SELECT revision_id FROM design.design_revisions));
GRANT SELECT ON design.api_revision_archive TO eh_r3_api;

CREATE TABLE reco.api_item_sample_archive (
    item_id uuid PRIMARY KEY REFERENCES reco.candidates ON DELETE CASCADE,
    housing_type_counts jsonb NOT NULL CHECK(jsonb_typeof(housing_type_counts)='object'),
    area_excluded_count integer NOT NULL CHECK(area_excluded_count>=0)
);
CREATE TABLE reco.api_point_sample_archive (
    item_id uuid NOT NULL,
    point_no integer NOT NULL,
    trade_count integer NOT NULL CHECK(trade_count>=0),
    PRIMARY KEY(item_id,point_no),
    FOREIGN KEY(item_id,point_no) REFERENCES reco.points ON DELETE CASCADE
);
ALTER TABLE reco.api_item_sample_archive ENABLE ROW LEVEL SECURITY;
ALTER TABLE reco.api_point_sample_archive ENABLE ROW LEVEL SECURITY;
CREATE POLICY item_sample_owner ON reco.api_item_sample_archive FOR SELECT TO eh_r3_api
    USING (item_id IN (SELECT item_id FROM reco.published));
CREATE POLICY point_sample_owner ON reco.api_point_sample_archive FOR SELECT TO eh_r3_api
    USING (item_id IN (SELECT item_id FROM reco.published));
GRANT SELECT ON reco.api_item_sample_archive,reco.api_point_sample_archive TO eh_r3_api;

ALTER TABLE ops.api_worker_heartbeat DROP CONSTRAINT api_worker_heartbeat_service_check;
ALTER TABLE ops.api_worker_heartbeat ADD CONSTRAINT api_worker_heartbeat_service_check
    CHECK(service IN ('recommendation','document','analysis','identity_unlink','eraser','report','notifier'));

CREATE FUNCTION ops.api_worker_pulse(p_service text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE required_role text;
BEGIN
 required_role:=CASE p_service
    WHEN 'recommendation' THEN 'eh_r3_worker'
    WHEN 'report' THEN 'eh_r3_worker'
    WHEN 'document' THEN 'eh_v08_document'
    WHEN 'analysis' THEN 'eh_v08_document'
    WHEN 'identity_unlink' THEN 'eh_v08_identity'
    WHEN 'eraser' THEN 'eh_r3_eraser'
    WHEN 'notifier' THEN 'eh_v08_notifier'
 END;
 IF required_role IS NULL OR NOT pg_has_role(session_user,required_role,'MEMBER')
    OR EXISTS(SELECT FROM pg_catalog.pg_roles WHERE rolname=session_user AND (rolsuper OR rolbypassrls))
 THEN RAISE EXCEPTION 'worker role unavailable' USING ERRCODE='42501'; END IF;
 INSERT INTO ops.api_worker_heartbeat(service,seen_at) VALUES (p_service,clock_timestamp())
 ON CONFLICT (service) DO UPDATE SET seen_at=excluded.seen_at;
END $$;
REVOKE ALL ON FUNCTION ops.api_worker_pulse(text) FROM PUBLIC;
REVOKE INSERT,UPDATE ON ops.api_worker_heartbeat FROM eh_r3_worker;
GRANT USAGE ON SCHEMA ops TO eh_v08_document,eh_v08_identity,eh_r3_eraser,eh_v08_notifier;
GRANT EXECUTE ON FUNCTION ops.api_worker_pulse(text)
    TO eh_r3_worker,eh_v08_document,eh_v08_identity,eh_r3_eraser,eh_v08_notifier;
