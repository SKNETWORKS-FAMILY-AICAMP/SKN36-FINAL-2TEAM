-- Reuse the native registration checks and keep the existing contract ID.
CREATE OR REPLACE FUNCTION contract.consume_replacement_document(p_target uuid,p_doc uuid,p_version integer)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE u uuid:=auth.actor(); target_version int; analysis_offset int; incoming uuid;
BEGIN
 SELECT version INTO target_version FROM contract.contracts
 WHERE contract_id=p_target AND user_id=u FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'contract unavailable' USING ERRCODE='42501'; END IF;
 incoming:=contract.register_document(p_doc,p_version,false);
 UPDATE contract.contracts target
 SET management_won=source.management_won,payment_day=source.payment_day,address_cipher=source.address_cipher
 FROM contract.contracts source WHERE target.contract_id=p_target AND target.user_id=u
 AND source.contract_id=incoming AND source.user_id=u;
 SELECT coalesce(max(analysis_version),0) INTO analysis_offset
 FROM contract.contract_clauses WHERE contract_id=p_target AND user_id=u;
 INSERT INTO contract.contract_clauses(user_id,contract_id,contract_version,analysis_version,ordinal,
   safe_text,risk_level,explanation,evidence_ids,created_at,title,check_points,standard_difference,data_status)
 SELECT u,p_target,target_version,analysis_offset+c.analysis_version,c.ordinal,c.safe_text,c.risk_level,c.explanation,
   c.evidence_ids,c.created_at,c.title,c.check_points,c.standard_difference,c.data_status
 FROM contract.contract_clauses c WHERE c.contract_id=incoming AND c.user_id=u;
 DELETE FROM contract.contracts WHERE contract_id=incoming AND user_id=u;
END $$;
REVOKE ALL ON FUNCTION contract.consume_replacement_document(uuid,uuid,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION contract.consume_replacement_document(uuid,uuid,integer) TO eh_r3_api;
