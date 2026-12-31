-- Accept the V08 team ratio while preserving existing clients' confirmed presets.
CREATE OR REPLACE FUNCTION design.weight_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE p design.preference_inputs; nums numeric[];
BEGIN
 LOCK TABLE ref.facility_catalog IN SHARE MODE;
 SELECT i.* INTO STRICT p FROM design.preference_inputs i JOIN design.design_revisions r USING(design_id)
 JOIN design.design_results c ON c.calculation_id=r.calculation_id AND c.draft_version=i.draft_version
 WHERE i.input_id=NEW.input_id AND r.revision_id=NEW.revision_id AND i.review_state='CONFIRMED';
 nums[p.housing_cost_rank]:=NEW.housing_cost_weight;
 nums[p.commute_rank]:=NEW.commute_weight;
 nums[p.facility_rank]:=NEW.facility_weight;
 IF (nums[1],nums[2],nums[3]) NOT IN ((0.45,0.35,0.20),(0.50,0.30,0.20)) THEN
   RAISE EXCEPTION 'priority inversion or ratio' USING ERRCODE='23514';
 END IF;
 IF NEW.lifestyle_type<>p.final_lifestyle_type OR NEW.classifier_version<>p.model_version OR NOT EXISTS(
   SELECT FROM ref.lifestyle_presets f WHERE f.preset_version=NEW.preset_version AND f.lifestyle_type=NEW.lifestyle_type
   AND f.catalog_version=NEW.catalog_version AND f.rule_version=NEW.rule_version AND f.facility_weights=NEW.facility_weights
 ) THEN RAISE EXCEPTION 'facility mismatch' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
