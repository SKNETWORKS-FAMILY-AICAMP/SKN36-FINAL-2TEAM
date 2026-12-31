-- An explicit manual API weight has no inferred preference input.
-- Keep model-confirmed weights on the existing trigger path.
ALTER TABLE design.preference_weights ALTER COLUMN input_id DROP NOT NULL;
DROP TRIGGER weight_guard ON design.preference_weights;
CREATE TRIGGER weight_guard BEFORE INSERT ON design.preference_weights
FOR EACH ROW WHEN (NEW.input_id IS NOT NULL) EXECUTE FUNCTION design.weight_guard();

CREATE FUNCTION design.manual_weight_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE saved jsonb;
BEGIN
 SELECT a.weights INTO saved
 FROM design.api_preference_weights a
 JOIN design.design_revisions r ON r.revision_id=a.revision_id
 JOIN design.designs d USING(design_id)
 JOIN design.design_results c ON c.calculation_id=r.calculation_id AND c.draft_version=d.draft_version
 WHERE a.weight_id=NEW.weight_id AND a.revision_id=NEW.revision_id
   AND a.lifestyle_profile_id IS NULL;
 IF saved IS NULL OR NEW.lifestyle_type<>'balanced' OR NEW.classifier_version<>'manual-v1'
    OR NEW.housing_cost_weight IS DISTINCT FROM (saved->>'housing_cost_weight')::numeric
    OR NEW.commute_weight IS DISTINCT FROM (saved->>'commute_weight')::numeric
    OR NEW.facility_weight IS DISTINCT FROM (saved->>'facility_weight')::numeric
    OR NEW.facility_weights IS DISTINCT FROM NULLIF(saved->'facility_weights','null'::jsonb)
    OR NOT EXISTS (
      SELECT FROM ref.lifestyle_presets p
      WHERE p.preset_version=NEW.preset_version AND p.lifestyle_type=NEW.lifestyle_type
        AND p.rule_version=NEW.rule_version AND p.catalog_version=NEW.catalog_version
    )
    OR EXISTS (
      SELECT FROM jsonb_object_keys(coalesce(NEW.facility_weights,'{}'::jsonb)) AS f(code)
      WHERE NOT EXISTS (
        SELECT FROM ref.facility_catalog c WHERE c.catalog_version=NEW.catalog_version AND c.code=f.code
      )
    )
 THEN RAISE EXCEPTION 'invalid manual preference weight' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER manual_weight_guard BEFORE INSERT ON design.preference_weights
FOR EACH ROW WHEN (NEW.input_id IS NULL) EXECUTE FUNCTION design.manual_weight_guard();

DROP POLICY self_only ON design.preference_weights;
CREATE POLICY self_only ON design.preference_weights
USING (
 revision_id IN (SELECT revision_id FROM design.design_revisions)
 AND (input_id IS NULL OR input_id IN (SELECT input_id FROM design.preference_inputs))
)
WITH CHECK (
 revision_id IN (SELECT revision_id FROM design.design_revisions)
 AND (input_id IS NULL OR input_id IN (SELECT input_id FROM design.preference_inputs))
);
GRANT SELECT ON ref.lifestyle_presets,ref.facility_catalog TO eh_r3_api;
