-- #200 Preserve public lease enum and non-analysis special terms from the existing contract API.
-- Existing contract and analysis rows are unchanged.
ALTER TABLE contract.contracts
    ADD COLUMN api_lease_type text CHECK (api_lease_type IN ('MONTHLY','MONTHLY_RENT','SEMI_JEONSE','JEONSE')),
    ADD COLUMN api_clause_fields jsonb CHECK (jsonb_typeof(api_clause_fields) = 'array'),
    ADD COLUMN api_clause_text_cipher bytea;
