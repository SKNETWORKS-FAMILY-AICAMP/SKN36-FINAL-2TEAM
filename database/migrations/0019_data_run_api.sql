BEGIN;

CREATE TABLE ops.api_data_operators (
    user_id uuid PRIMARY KEY REFERENCES auth.users(user_id) ON DELETE CASCADE
);
CREATE TABLE ops.api_data_inputs (
    dataset text NOT NULL,
    stage text NOT NULL CHECK(stage IN ('COLLECT','HANDLE','VALIDATE')),
    manifest_uri text NOT NULL CHECK(length(btrim(manifest_uri))>0),
    PRIMARY KEY(dataset,stage)
);
ALTER TABLE ops.data_runs ADD COLUMN requested_by uuid REFERENCES auth.users(user_id) ON DELETE SET NULL;

CREATE FUNCTION ops.api_is_data_operator() RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT EXISTS(SELECT FROM ops.api_data_operators a JOIN auth.users u USING(user_id)
                  WHERE a.user_id=auth.actor() AND u.status='ACTIVE')
$$;

CREATE VIEW ops.api_data_run_list WITH (security_barrier=true) AS
    SELECT data_run_id AS run_id,dataset,stage,status,retry_of,release_id,accepted_rows,rejected_rows,
           created_at,finished_at
    FROM ops.data_runs WHERE ops.api_is_data_operator();

CREATE FUNCTION ops.api_enqueue_data_run(p_dataset text,p_stage text,p_retry uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE source ops.data_runs; approved_uri text; queued uuid;
BEGIN
    IF NOT ops.api_is_data_operator() THEN
        RAISE EXCEPTION 'operator access required' USING ERRCODE='42501';
    END IF;
    IF p_retry IS NOT NULL THEN
        SELECT * INTO source FROM ops.data_runs WHERE data_run_id=p_retry FOR UPDATE;
        IF NOT FOUND THEN RAISE EXCEPTION 'unknown run' USING ERRCODE='P0002'; END IF;
        IF source.status<>'FAILED' OR source.stage IS NULL
           OR EXISTS(SELECT FROM ops.data_runs WHERE retry_of=p_retry) THEN
            RAISE EXCEPTION 'run cannot be retried' USING ERRCODE='55000';
        END IF;
        p_dataset:=source.dataset;
        p_stage:=source.stage;
    END IF;
    SELECT manifest_uri INTO approved_uri FROM ops.api_data_inputs WHERE dataset=p_dataset AND stage=p_stage;
    IF NOT FOUND THEN RAISE EXCEPTION 'unregistered dataset and stage' USING ERRCODE='22023'; END IF;
    IF p_retry IS NOT NULL THEN
        approved_uri:=source.manifest_uri;
    END IF;
    INSERT INTO ops.data_runs(dataset,stage,manifest_uri,retry_of,requested_by)
    VALUES (p_dataset,p_stage,approved_uri,p_retry,auth.actor()) RETURNING data_run_id INTO queued;
    RETURN queued;
END
$$;

REVOKE ALL ON FUNCTION ops.api_is_data_operator(), ops.api_enqueue_data_run(text,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.api_is_data_operator(), ops.api_enqueue_data_run(text,text,uuid) TO eh_r3_api;
GRANT SELECT ON ops.api_data_run_list TO eh_r3_api;

COMMIT;
