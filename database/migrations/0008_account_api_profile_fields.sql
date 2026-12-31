-- Preserve existing public API values which have no corresponding V08 user column/code.
CREATE TABLE auth.api_profile_fields (
    user_id uuid PRIMARY KEY REFERENCES auth.users(user_id) ON DELETE CASCADE,
    household_size int CHECK (household_size>=1),
    age_code text CHECK (age_code IN ('UNDER_20','35_PLUS'))
);
ALTER TABLE auth.api_profile_fields ENABLE ROW LEVEL SECURITY;
CREATE POLICY identity_access ON auth.api_profile_fields TO eh_v08_identity
 USING (EXISTS (SELECT FROM auth.users u WHERE u.user_id=api_profile_fields.user_id AND u.status='ACTIVE'))
 WITH CHECK (EXISTS (SELECT FROM auth.users u WHERE u.user_id=api_profile_fields.user_id AND u.status='ACTIVE'));
GRANT SELECT,INSERT,UPDATE ON auth.api_profile_fields TO eh_v08_identity;
CREATE FUNCTION auth.clear_api_profile_fields() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 DELETE FROM auth.api_profile_fields WHERE user_id=NEW.user_id;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION auth.clear_api_profile_fields() FROM PUBLIC;
CREATE TRIGGER clear_api_profile_fields AFTER UPDATE OF status ON auth.users
FOR EACH ROW WHEN (NEW.status IN ('DELETING','DELETED') AND OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION auth.clear_api_profile_fields();
