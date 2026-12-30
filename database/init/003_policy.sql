\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path=pg_catalog,pg_temp;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF current_database()<>'escapehome_dev_v08' OR current_user<>'escapehome_admin'
 OR EXISTS(SELECT FROM ops.data_releases) OR EXISTS(SELECT FROM policy.youth_policies)
 THEN RAISE EXCEPTION 'Fresh v08 only'; END IF;
END $$;
ALTER TABLE policy.youth_policies
 DROP CONSTRAINT youth_policies_region_scope_check,
 ADD CONSTRAINT youth_policies_region_scope_check CHECK(region_scope IN ('NATION','SEOUL_COMMON','DISTRICT')),
 ADD COLUMN domain_type text,
 ADD COLUMN period_status text CHECK(period_status IN ('VALID','NOT_APPLICABLE','NOT_PROVIDED')),
 ADD COLUMN opens_at_kst time, ADD COLUMN closes_at_kst time,
 ADD COLUMN display_placement text CHECK(display_placement IN ('CARD','UNDER_PARENT','HELP_CARD')),
 ADD COLUMN parent_id uuid REFERENCES policy.youth_policies(policy_id),
 ADD COLUMN eligibility_status text DEFAULT 'UNKNOWN',
 ADD CHECK (parent_id IS DISTINCT FROM policy_id),
 ADD CHECK (display_placement<>'UNDER_PARENT' OR parent_id IS NOT NULL),
 ADD CHECK (region_scope<>'NATION' OR cardinality(region_codes)=0),
 ADD CHECK (period_status IS NULL OR (period_status='VALID' AND opens_on IS NOT NULL AND closes_on IS NOT NULL)
 OR (period_status<>'VALID' AND opens_on IS NULL AND closes_on IS NULL AND opens_at_kst IS NULL AND closes_at_kst IS NULL));
GRANT INSERT(domain_type,period_status,opens_at_kst,closes_at_kst,display_placement,parent_id)
 ON policy.youth_policies TO eh_v08_loader;
CREATE OR REPLACE VIEW policy.published AS SELECT * FROM policy.youth_policies WHERE published_at<=now();
COMMIT;
