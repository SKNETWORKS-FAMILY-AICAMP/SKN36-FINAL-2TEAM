-- Reports are independent of the recommendation queue and follow the source revision lifetime.
CREATE TABLE ops.api_report_jobs (
    report_id uuid PRIMARY KEY,
    job_id uuid NOT NULL UNIQUE,
    user_id uuid NOT NULL REFERENCES auth.users(user_id),
    revision_id uuid NOT NULL REFERENCES design.design_revisions(revision_id) ON DELETE CASCADE,
    title text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status text NOT NULL DEFAULT 'QUEUED' CHECK(status IN ('QUEUED','SUCCEEDED','FAILED')),
    source_snapshot jsonb NOT NULL,
    content jsonb,
    error_code text
);
CREATE INDEX api_reports_owner ON ops.api_report_jobs(user_id,created_at,report_id);
CREATE INDEX api_report_queue ON ops.api_report_jobs(created_at) WHERE status='QUEUED';
ALTER TABLE ops.api_report_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY report_owner ON ops.api_report_jobs TO eh_r3_api
 USING (user_id=auth.actor() AND EXISTS(SELECT 1 FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'))
 WITH CHECK (user_id=auth.actor() AND EXISTS(
    SELECT 1 FROM design.design_revisions r JOIN design.designs d USING(design_id)
    WHERE r.revision_id=api_report_jobs.revision_id AND d.user_id=auth.actor()));
CREATE POLICY report_worker ON ops.api_report_jobs TO eh_r3_worker USING(true);
GRANT SELECT,INSERT ON ops.api_report_jobs TO eh_r3_api;
GRANT SELECT,UPDATE(status,content,error_code,finished_at) ON ops.api_report_jobs TO eh_r3_worker;
