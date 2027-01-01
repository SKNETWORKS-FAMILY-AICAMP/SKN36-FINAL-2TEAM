BEGIN;
CREATE TABLE chat.api_recommendation_workflows (
    session_id uuid PRIMARY KEY REFERENCES chat.sessions ON DELETE CASCADE,
    version integer NOT NULL CHECK (version>0),
    state jsonb NOT NULL CHECK (jsonb_typeof(state)='object')
);
ALTER TABLE chat.api_recommendation_workflows ENABLE ROW LEVEL SECURITY;
CREATE POLICY workflow_owner ON chat.api_recommendation_workflows TO eh_r3_api
    USING (session_id IN (SELECT session_id FROM chat.sessions WHERE kind='RECOMMEND'))
    WITH CHECK (session_id IN (SELECT session_id FROM chat.sessions WHERE kind='RECOMMEND'));
GRANT SELECT, INSERT, UPDATE ON chat.api_recommendation_workflows TO eh_r3_api;

CREATE TABLE design.api_workflow_weights (
    weight_id uuid PRIMARY KEY REFERENCES design.preference_weights ON DELETE CASCADE,
    session_id uuid REFERENCES chat.sessions ON DELETE SET NULL,
    workflow_version integer NOT NULL,
    context_version integer NOT NULL,
    release_id bigint NOT NULL REFERENCES ops.data_releases,
    evidence_seq integer NOT NULL,
    request_context jsonb NOT NULL CHECK (jsonb_typeof(request_context)='object')
);
ALTER TABLE design.api_workflow_weights ENABLE ROW LEVEL SECURITY;
CREATE POLICY workflow_weight_owner ON design.api_workflow_weights TO eh_r3_api
    USING (weight_id IN (SELECT weight_id FROM design.preference_weights))
    WITH CHECK (weight_id IN (SELECT weight_id FROM design.preference_weights)
      AND session_id IN (SELECT session_id FROM chat.sessions WHERE kind='RECOMMEND'));
GRANT SELECT, INSERT ON design.api_workflow_weights TO eh_r3_api;

CREATE OR REPLACE FUNCTION ops.work_input(p_job uuid,p_claim uuid) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('run',to_jsonb(r)-'user_id','revision',to_jsonb(v),'weights',to_jsonb(w))
        || CASE WHEN a.weight_id IS NULL THEN '{}'::jsonb
                ELSE jsonb_build_object('recommendation_workflow',a.request_context,
                     'low_cost_policy_version',(SELECT l.manifest->'recommendation_runtime'->>'low_cost_policy_version'
                                                FROM ops.data_releases l WHERE l.release_id=a.release_id),
                     'candidate_region_ids',(SELECT coalesce(jsonb_agg(p.dong ORDER BY p.dong),'[]'::jsonb)
                                             FROM reco.preview_dongs p WHERE p.release_id=a.release_id),
                     'workflow_current',coalesce(s.context_version=a.context_version AND f.version=a.workflow_version
                         AND r.release_id=a.release_id AND EXISTS (SELECT FROM ops.data_releases l
                             WHERE l.release_id=a.release_id AND l.active)
                         AND a.evidence_seq=(SELECT coalesce(max(seq),0) FROM chat.messages m
                                             WHERE m.session_id=a.session_id AND m.user_id=r.user_id),false)) END
 FROM ops.jobs j JOIN reco.runs r USING(run_id) JOIN auth.users u ON u.user_id=r.user_id
 JOIN design.preference_weights w ON w.weight_id=r.weight_id JOIN design.design_revisions v ON v.revision_id=r.revision_id
 LEFT JOIN design.api_workflow_weights a ON a.weight_id=w.weight_id
 LEFT JOIN chat.sessions s ON s.session_id=a.session_id AND s.user_id=r.user_id
 LEFT JOIN chat.api_recommendation_workflows f ON f.session_id=s.session_id
 WHERE u.status='ACTIVE' AND j.job_id=p_job AND j.status='RUNNING' AND j.claim_id=p_claim AND j.lease_expires_at>clock_timestamp()
$$;

CREATE FUNCTION ops.api_recommendation_workflow_current(p_job uuid,p_claim uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE work jsonb;
BEGIN
 PERFORM 1 FROM ops.jobs j JOIN reco.runs r USING(run_id)
 JOIN design.api_workflow_weights a USING(weight_id)
 JOIN chat.sessions s ON s.session_id=a.session_id AND s.user_id=r.user_id
 JOIN design.designs d ON d.design_id=r.design_id AND d.user_id=r.user_id
 JOIN design.design_revisions v ON v.revision_id=r.revision_id
 JOIN design.design_results c ON c.calculation_id=v.calculation_id AND c.draft_version=d.draft_version
 JOIN ops.data_releases l ON l.release_id=r.release_id AND l.active
 WHERE j.job_id=p_job AND j.claim_id=p_claim AND j.status='RUNNING'
 FOR SHARE OF s,d,l;
 IF NOT FOUND THEN RETURN false; END IF;
 work:=ops.work_input(p_job,p_claim);
 RETURN coalesce((work->>'workflow_current')::boolean,false);
END $$;
REVOKE EXECUTE ON FUNCTION ops.api_recommendation_workflow_current(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.api_recommendation_workflow_current(uuid,uuid) TO eh_r3_worker;
COMMIT;
