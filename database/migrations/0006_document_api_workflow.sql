-- V08 document processing metadata. No OCR text, document content or address data goes here.
CREATE TABLE contract.api_document_state (
    document_id uuid PRIMARY KEY,
    user_id uuid NOT NULL,
    consent_version text NOT NULL,
    phase text NOT NULL CHECK (phase IN ('CHECK','EXTRACT','IDLE')),
    findings jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(findings)='array'),
    verification_version text,
    approval_token text,
    field_version integer NOT NULL DEFAULT 0 CHECK (field_version>=0),
    fields jsonb,
    field_evidence jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(field_evidence)='array'),
    FOREIGN KEY(user_id,document_id) REFERENCES contract.contract_documents(user_id,document_id) ON DELETE CASCADE
);
ALTER TABLE contract.api_document_state ENABLE ROW LEVEL SECURITY;
CREATE POLICY api_owner ON contract.api_document_state TO eh_r3_api
 USING (user_id=auth.actor() AND EXISTS (
    SELECT 1 FROM contract.contract_documents d
    WHERE d.user_id=api_document_state.user_id AND d.document_id=api_document_state.document_id
 )) WITH CHECK (user_id=auth.actor() AND EXISTS (
    SELECT 1 FROM contract.contract_documents d
    WHERE d.user_id=api_document_state.user_id AND d.document_id=api_document_state.document_id
 ));
CREATE POLICY document_worker ON contract.api_document_state TO eh_v08_document USING (true);
GRANT SELECT,INSERT,UPDATE ON contract.api_document_state TO eh_r3_api;
GRANT SELECT,UPDATE ON contract.api_document_state TO eh_v08_document;
GRANT INSERT(document_id) ON contract.contract_documents TO eh_r3_api;

-- Accept an explicit decision for every allowed review location. Reject any unresolved native OCR review.
CREATE FUNCTION contract.approve_api_document(p_doc uuid,p_version int,p_findings uuid[],p_token text)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE d contract.contract_documents; s contract.api_document_state; expected uuid[];
BEGIN
 SELECT * INTO d FROM contract.contract_documents
 WHERE document_id=p_doc AND user_id=auth.actor() FOR UPDATE;
 IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM auth.users WHERE user_id=d.user_id AND status='ACTIVE')
 THEN RETURN false; END IF;
 SELECT * INTO s FROM contract.api_document_state WHERE document_id=p_doc;
 IF NOT FOUND OR s.phase<>'IDLE' OR s.verification_version IS NULL OR d.version<>p_version
  OR d.approved_at IS NOT NULL OR d.file_deleted_at IS NOT NULL OR d.error_code IS NOT NULL
  OR d.processing_state<>'CHECKED' OR clock_timestamp()>=least(d.expires_at,d.created_at+interval '1 hour',
     d.review_expires_at) OR nullif(p_token,'') IS NULL
 THEN RETURN false; END IF;
 SELECT coalesce(array_agg((f->>'finding_id')::uuid ORDER BY (f->>'finding_id')::uuid),'{}') INTO expected
 FROM jsonb_array_elements(s.findings) f WHERE f->>'kind' IN ('NAME','ADDRESS','SIGNATURE','STAMP');
 IF cardinality(expected)<>jsonb_array_length(s.findings)
 OR expected IS DISTINCT FROM ARRAY(SELECT id FROM unnest(p_findings) id ORDER BY id)
 THEN RETURN false; END IF;
 UPDATE contract.contract_documents SET mask_state='PASS', approved_at=clock_timestamp(), approved_version=version
 WHERE document_id=p_doc;
 UPDATE contract.api_document_state SET approval_token=p_token,
 findings=(SELECT coalesce(jsonb_agg(f||'{"verification_status":"NOT_PERSONAL_INFO"}'::jsonb),'[]')
   FROM jsonb_array_elements(s.findings) f) WHERE document_id=p_doc;
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION contract.approve_api_document(uuid,int,uuid[],text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION contract.approve_api_document(uuid,int,uuid[],text) TO eh_r3_api;
