-- Preserve the API idempotency key while ops.my_retry owns retry state transitions.
CREATE TABLE ops.api_recommendation_retries (
    user_id uuid NOT NULL REFERENCES auth.users(user_id),
    original_job_id uuid NOT NULL REFERENCES ops.jobs(job_id) ON DELETE CASCADE,
    retry_job_id uuid NOT NULL REFERENCES ops.jobs(job_id) ON DELETE CASCADE,
    request_key text CHECK(length(request_key) BETWEEN 1 AND 128),
    PRIMARY KEY(user_id,original_job_id),
    UNIQUE(user_id,request_key)
);
ALTER TABLE ops.api_recommendation_retries ENABLE ROW LEVEL SECURITY;
CREATE POLICY retry_owner ON ops.api_recommendation_retries TO eh_r3_api
    USING (user_id=auth.actor())
    WITH CHECK (user_id=auth.actor() AND EXISTS(
        SELECT 1 FROM ops.jobs j JOIN reco.runs r USING(run_id)
        WHERE j.job_id=retry_job_id AND j.retry_of=original_job_id AND r.user_id=auth.actor()));
GRANT SELECT,INSERT ON ops.api_recommendation_retries TO eh_r3_api;
