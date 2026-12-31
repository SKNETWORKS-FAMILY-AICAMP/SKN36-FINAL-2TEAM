-- Keep the API's question IDs and editable weights tied to immutable V08 revisions.
CREATE TABLE design.api_question_sets (
    question_set_id uuid PRIMARY KEY,
    revision_id uuid NOT NULL REFERENCES design.design_revisions ON DELETE CASCADE,
    question_version text NOT NULL,
    selection_key text NOT NULL,
    UNIQUE(revision_id,question_version,selection_key)
);
CREATE TABLE design.api_lifestyle_profiles (
    profile_id uuid PRIMARY KEY,
    question_set_id uuid NOT NULL REFERENCES design.api_question_sets ON DELETE CASCADE,
    lifestyle_type text NOT NULL,
    model_version text NOT NULL
);
CREATE TABLE design.api_preference_weights (
    weight_id uuid PRIMARY KEY,
    revision_id uuid NOT NULL REFERENCES design.design_revisions ON DELETE CASCADE,
    lifestyle_profile_id uuid REFERENCES design.api_lifestyle_profiles ON DELETE CASCADE,
    weights jsonb NOT NULL CHECK(jsonb_typeof(weights)='object'),
    version integer NOT NULL CHECK(version>0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(revision_id,version)
);
ALTER TABLE design.api_question_sets ENABLE ROW LEVEL SECURITY;
ALTER TABLE design.api_lifestyle_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE design.api_preference_weights ENABLE ROW LEVEL SECURITY;
CREATE POLICY question_owner ON design.api_question_sets TO eh_r3_api
    USING (revision_id IN (SELECT revision_id FROM design.design_revisions));
CREATE POLICY profile_owner ON design.api_lifestyle_profiles TO eh_r3_api
    USING (question_set_id IN (SELECT question_set_id FROM design.api_question_sets));
CREATE POLICY weight_owner ON design.api_preference_weights TO eh_r3_api
    USING (revision_id IN (SELECT revision_id FROM design.design_revisions))
    WITH CHECK (revision_id IN (SELECT revision_id FROM design.design_revisions)
        AND (lifestyle_profile_id IS NULL OR EXISTS(
            SELECT 1 FROM design.api_lifestyle_profiles p JOIN design.api_question_sets q USING(question_set_id)
            WHERE p.profile_id=api_preference_weights.lifestyle_profile_id AND q.revision_id=api_preference_weights.revision_id)));
GRANT SELECT,INSERT ON design.api_question_sets,design.api_lifestyle_profiles,design.api_preference_weights TO eh_r3_api;
