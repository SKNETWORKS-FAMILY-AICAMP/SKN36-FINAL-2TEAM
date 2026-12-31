BEGIN;

GRANT SELECT,INSERT,DELETE ON life.policy_bookmarks TO eh_r3_api;
GRANT SELECT,INSERT,DELETE ON life.visits TO eh_r3_api;
GRANT UPDATE(title,memo,scheduled_at,version) ON life.visits TO eh_r3_api;
GRANT SELECT,INSERT ON life.visit_checks TO eh_r3_api;
GRANT UPDATE(status,note,checked_at,version) ON life.visit_checks TO eh_r3_api;
GRANT SELECT ON policy.published, policy.conditions TO eh_r3_api;

ALTER TABLE ops.api_report_jobs
    ADD COLUMN parent_report_id uuid REFERENCES ops.api_report_jobs(report_id) ON DELETE CASCADE,
    ADD COLUMN version_no integer NOT NULL DEFAULT 1,
    ADD CHECK ((parent_report_id IS NULL AND version_no=1) OR
               (parent_report_id IS NOT NULL AND version_no>1 AND parent_report_id<>report_id)),
    ADD UNIQUE(parent_report_id,version_no);
CREATE UNIQUE INDEX api_report_pending_version ON ops.api_report_jobs(parent_report_id)
    WHERE parent_report_id IS NOT NULL AND status='QUEUED';

CREATE TABLE ops.api_report_pdfs (
    report_id uuid PRIMARY KEY REFERENCES ops.api_report_jobs(report_id) ON DELETE CASCADE,
    job_id uuid NOT NULL UNIQUE,
    status text NOT NULL DEFAULT 'QUEUED' CHECK(status IN ('QUEUED','SUCCEEDED','FAILED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    pdf bytea,
    error_code text,
    CHECK ((status='SUCCEEDED') = (pdf IS NOT NULL)),
    CHECK ((status<>'QUEUED') = (finished_at IS NOT NULL))
);
ALTER TABLE ops.api_report_pdfs ENABLE ROW LEVEL SECURITY;
CREATE POLICY report_pdf_owner ON ops.api_report_pdfs TO eh_r3_api USING
    (EXISTS(SELECT FROM ops.api_report_jobs r WHERE r.report_id=api_report_pdfs.report_id
            AND r.user_id=auth.actor() AND r.status='SUCCEEDED'));
CREATE POLICY report_pdf_worker ON ops.api_report_pdfs TO eh_r3_worker USING(true);
GRANT SELECT,INSERT(report_id,job_id) ON ops.api_report_pdfs TO eh_r3_api;
GRANT SELECT,UPDATE(status,finished_at,pdf,error_code) ON ops.api_report_pdfs TO eh_r3_worker;

COMMIT;
