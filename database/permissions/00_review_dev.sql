\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
DO $$ BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR EXISTS(SELECT FROM ops.data_releases) OR EXISTS(SELECT FROM policy.youth_policies)
 THEN RAISE EXCEPTION 'Fresh development DB only'; END IF;
END $$;
CREATE SCHEMA eh_review AUTHORIZATION escapehome_admin;
REVOKE ALL ON SCHEMA eh_review FROM PUBLIC,eh_r3_api,eh_r3_worker,eh_r3_eraser,eh_v08_model,eh_v08_loader,eh_v08_identity,eh_v08_document,eh_v08_notifier;
CREATE TABLE eh_review.legal_contract_20261218(
 dataset text NOT NULL, run_id text NOT NULL, line_no integer NOT NULL CHECK(line_no>0),
 record_key text NOT NULL, body text NOT NULL CHECK (body IS JSON OBJECT),
 PRIMARY KEY(dataset,line_no), UNIQUE(dataset,record_key)
);
REVOKE ALL ON TABLE eh_review.legal_contract_20261218 FROM PUBLIC,eh_r3_api,eh_r3_worker,eh_r3_eraser,eh_v08_model,eh_v08_loader,eh_v08_identity,eh_v08_document,eh_v08_notifier;
ALTER TABLE eh_review.legal_contract_20261218 ENABLE ROW LEVEL SECURITY;
COMMENT ON TABLE eh_review.legal_contract_20261218 IS 'Offline review only. Not approved for serving, embeddings or automatic decisions.';
COMMIT;
