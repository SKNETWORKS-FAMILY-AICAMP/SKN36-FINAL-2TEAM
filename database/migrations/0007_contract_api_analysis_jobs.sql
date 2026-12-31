-- API processing envelope for contract analysis. Stores reviewed public explanations and no OCR text.
CREATE TABLE contract.api_analysis_jobs (
    job_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    document_id uuid,
    contract_id uuid,
    source_version int NOT NULL,
    field_version int NOT NULL,
    analysis_version int NOT NULL,
    state text NOT NULL CHECK(state IN ('QUEUED','SUCCEEDED','FAILED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    review_input jsonb NOT NULL,
    result jsonb,
    CHECK(num_nonnulls(document_id,contract_id)=1),
    UNIQUE(document_id,analysis_version),
    UNIQUE(contract_id,analysis_version),
    FOREIGN KEY(user_id,document_id) REFERENCES contract.contract_documents(user_id,document_id) ON DELETE CASCADE,
    FOREIGN KEY(user_id,contract_id) REFERENCES contract.contracts(user_id,contract_id) ON DELETE CASCADE
);
CREATE INDEX api_analysis_queue ON contract.api_analysis_jobs(created_at) WHERE state='QUEUED';
ALTER TABLE contract.api_analysis_jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY analysis_owner ON contract.api_analysis_jobs TO eh_r3_api
 USING (user_id=auth.actor() AND (document_id IS NULL OR EXISTS (
   SELECT 1 FROM contract.contract_documents d WHERE d.document_id=api_analysis_jobs.document_id)))
 WITH CHECK (user_id=auth.actor() AND EXISTS (SELECT 1 FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE POLICY analysis_worker ON contract.api_analysis_jobs TO eh_v08_document USING (true);
GRANT SELECT,INSERT ON contract.api_analysis_jobs TO eh_r3_api;
GRANT SELECT,UPDATE(state,result) ON contract.api_analysis_jobs TO eh_v08_document;
