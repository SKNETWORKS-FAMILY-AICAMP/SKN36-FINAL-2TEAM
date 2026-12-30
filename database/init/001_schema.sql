\set ON_ERROR_STOP on
-- EscapeHome v08 F2 deploy P3 | new database only | execute as a complete script
BEGIN;
SET LOCAL search_path = pg_catalog, pg_temp;
SET LOCAL lock_timeout = '5s';
DO $guard$
BEGIN
 IF current_database()::text COLLATE "C" = 'escapehome_dev' THEN
  RAISE EXCEPTION 'Protected source database escapehome_dev. No deployment.' USING ERRCODE='3D000';
 END IF;
 IF current_database()::text COLLATE "C" <> 'escapehome_dev_v08' THEN
  RAISE EXCEPTION 'Only escapehome_dev_v08 is allowed, connected to %',current_database() USING ERRCODE='3D000';
 END IF;
 IF current_setting('server_version_num')::int NOT BETWEEN 160000 AND 169999 OR current_setting('server_encoding')<>'UTF8' THEN
  RAISE EXCEPTION 'PostgreSQL 16 UTF8 required';
 END IF;
 IF pg_is_in_recovery() OR current_setting('transaction_read_only')='on' THEN RAISE EXCEPTION 'Writable primary required'; END IF;
 IF NOT pg_try_advisory_xact_lock(8062026,1229) THEN RAISE EXCEPTION 'Another deployment is running'; END IF;
END;
$guard$;

DO $preflight$
DECLARE clashes text;
BEGIN
 SELECT string_agg(rolname::text,', ' ORDER BY rolname) INTO clashes FROM pg_catalog.pg_roles
 WHERE rolname IN ('eh_r3_api','eh_r3_worker','eh_r3_eraser','eh_v08_model','eh_v08_loader','eh_v08_identity','eh_v08_document','eh_v08_notifier');
 IF clashes IS NOT NULL THEN
  RAISE EXCEPTION 'Existing cluster roles: %. No role can be reused or altered.',clashes USING ERRCODE='42710';
 END IF;
 IF EXISTS(SELECT FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname NOT IN ('public','information_schema'))
 OR EXISTS(SELECT FROM pg_extension WHERE extname<>'plpgsql')
 OR EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public')
 OR EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public')
 OR EXISTS(SELECT FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public')
 THEN RAISE EXCEPTION 'Empty database without application schemas or extensions required'; END IF;
 IF NOT EXISTS(SELECT FROM pg_namespace WHERE nspname='public') THEN RAISE EXCEPTION 'Missing public schema'; END IF;
END;
$preflight$;
-- All eight role names were checked. A concurrent conflict also aborts this transaction.
CREATE ROLE eh_r3_api NOLOGIN;
CREATE ROLE eh_r3_worker NOLOGIN;
CREATE ROLE eh_r3_eraser NOLOGIN;
CREATE ROLE eh_v08_model NOLOGIN;
CREATE ROLE eh_v08_loader NOLOGIN;
CREATE ROLE eh_v08_identity NOLOGIN;
CREATE ROLE eh_v08_document NOLOGIN;
CREATE ROLE eh_v08_notifier NOLOGIN;

-- B3 core
CREATE SCHEMA auth;
CREATE SCHEMA design;
CREATE SCHEMA ref;
CREATE SCHEMA ops;
CREATE SCHEMA reco;

CREATE TABLE auth.users (
 user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 nickname text CHECK(btrim(nickname)<>''),
 email text,

 status text NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','DELETING','DISABLED','DELETED')),
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(status<>'ACTIVE' OR nickname IS NOT NULL)
);
CREATE TABLE ref.admin_dongs (
 dong text PRIMARY KEY CHECK(dong ~ '^[0-9]{10}$'),
 name text NOT NULL,
 gu text NOT NULL
);
CREATE TABLE ops.data_releases (
 release_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 version_tag text UNIQUE NOT NULL,
 manifest jsonb NOT NULL CHECK(jsonb_typeof(manifest)='object' AND manifest <> '{}'::jsonb),
 verified_at timestamptz,
 active boolean NOT NULL DEFAULT false CHECK(NOT active OR verified_at IS NOT NULL)
);
CREATE UNIQUE INDEX one_active ON ops.data_releases(active) WHERE active;
CREATE TABLE ops.release_dongs (
 release_id bigint REFERENCES ops.data_releases,
 dong text REFERENCES ref.admin_dongs,
 PRIMARY KEY(release_id,dong)
);
CREATE TABLE ref.housing_types (
 code text PRIMARY KEY CHECK(btrim(code)<>'')
);
CREATE TABLE ref.facility_catalog (
 catalog_version text,
 code text,
 group_code text NOT NULL CHECK(group_code IN ('education','health','convenience','leisure','food','pet','vehicle')),
 PRIMARY KEY(catalog_version,code)
);
CREATE TABLE design.designs (
 design_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id uuid NOT NULL REFERENCES auth.users,
 draft_version integer NOT NULL DEFAULT 1 CHECK(draft_version>0),
 UNIQUE(user_id,design_id)
);
-- 017: historical calculation; null never means zero.
CREATE FUNCTION design.bump_only() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF NEW.draft_version<=OLD.draft_version OR (NEW.design_id,NEW.user_id) IS DISTINCT FROM (OLD.design_id,OLD.user_id)
 THEN RAISE EXCEPTION 'invalid draft change'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER bump BEFORE UPDATE ON design.designs FOR EACH ROW EXECUTE FUNCTION design.bump_only();
CREATE TABLE design.design_results (
 calculation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 design_id uuid NOT NULL REFERENCES design.designs,
 draft_version integer NOT NULL CHECK(draft_version>0),
 income_type text NOT NULL CHECK(btrim(income_type)<>''),
 calculated_deposit_limit_won bigint CHECK(calculated_deposit_limit_won>=0),
 initial_cost_won bigint CHECK(initial_cost_won>=0),
 before_savings_won bigint,
 after_savings_won bigint,
 shortfall_won bigint CHECK(shortfall_won>=0),
 monthly_income_won bigint NOT NULL CHECK(monthly_income_won>=0),
 savings_goal_won bigint CHECK(savings_goal_won>=0),
 assets_won bigint CHECK(assets_won>=0),
 emergency_reserve_won bigint CHECK(emergency_reserve_won>=0),
 expense_mode text NOT NULL CHECK(expense_mode IN ('UNKNOWN','TOTAL','ITEMS')),
 total_input_won bigint CHECK(total_input_won>=0),
 calculated_rent_limit_won bigint CHECK(calculated_rent_limit_won>=0),
 formula_version text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK((expense_mode='TOTAL')=(total_input_won IS NOT NULL)),
 CHECK(calculated_rent_limit_won IS NULL OR (expense_mode<>'UNKNOWN' AND savings_goal_won IS NOT NULL)),
 UNIQUE(design_id,calculation_id),
 UNIQUE(calculation_id,expense_mode)
);
CREATE TABLE design.expense_items (
 calculation_id uuid,
 expense_mode text NOT NULL DEFAULT 'ITEMS' CHECK(expense_mode='ITEMS'),
 category text,
 monthly_won bigint NOT NULL CHECK(monthly_won>=0),
 PRIMARY KEY(calculation_id,category),
 FOREIGN KEY(calculation_id,expense_mode) REFERENCES design.design_results(calculation_id,expense_mode)
);
CREATE TABLE design.design_revisions (
 revision_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 design_id uuid NOT NULL,
 calculation_id uuid NOT NULL UNIQUE,
 revision_no integer NOT NULL CHECK(revision_no>0),
 monthly_expenses_total_won bigint NOT NULL CHECK(monthly_expenses_total_won>=0),
 age_band text CHECK(age_band IN ('19-24','25-29','30-34','35-39','40+')),
 destination_name text NOT NULL CHECK(btrim(destination_name)<>''),
 preferred_dongs text[] NOT NULL DEFAULT ARRAY[]::text[],
 min_deposit_won bigint CHECK(min_deposit_won>=0),
 max_deposit_won bigint NOT NULL CHECK(max_deposit_won>=0),
 rent_limit_won bigint NOT NULL CHECK(rent_limit_won>=0),
 housing_types text[] NOT NULL CHECK(cardinality(housing_types)>0 AND array_position(housing_types,NULL) IS NULL),
 area_min_m2 numeric(9,2) CHECK(area_min_m2>0),
 area_max_m2 numeric(9,2) CHECK(area_max_m2>0),
 longitude numeric(10,7) NOT NULL CHECK(longitude BETWEEN -180 AND 180),
 latitude numeric(10,7) NOT NULL CHECK(latitude BETWEEN -90 AND 90),
 commute_limit_min integer NOT NULL CHECK(commute_limit_min>0),
 confirmed_at timestamptz NOT NULL DEFAULT now(),
 CHECK(min_deposit_won<=max_deposit_won),
 CHECK(area_min_m2<=area_max_m2),
 UNIQUE(design_id,revision_no), UNIQUE(design_id,revision_id),
 FOREIGN KEY(design_id,calculation_id) REFERENCES design.design_results(design_id,calculation_id)
);
CREATE FUNCTION design.confirm_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE c design.design_results; amount bigint;
BEGIN
 SELECT * INTO STRICT c FROM design.design_results WHERE calculation_id=NEW.calculation_id FOR UPDATE;
 PERFORM 1 FROM design.designs WHERE design_id=NEW.design_id AND draft_version=c.draft_version FOR UPDATE;
 IF NOT FOUND OR c.savings_goal_won IS NULL THEN RAISE EXCEPTION 'stale draft or missing savings'; END IF;
 IF EXISTS(SELECT FROM unnest(NEW.housing_types) x WHERE NOT EXISTS(SELECT FROM ref.housing_types h WHERE h.code=x))
 OR EXISTS(SELECT FROM unnest(NEW.preferred_dongs) x WHERE NOT EXISTS(SELECT FROM ref.admin_dongs h WHERE h.dong=x))
 THEN RAISE EXCEPTION 'unregistered housing or dong'; END IF;
 amount:=c.total_input_won;
 IF c.expense_mode='ITEMS' THEN SELECT sum(monthly_won) INTO amount FROM design.expense_items WHERE calculation_id=c.calculation_id; END IF;
 IF amount IS NULL OR amount<>NEW.monthly_expenses_total_won THEN RAISE EXCEPTION 'expense mismatch'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER confirm_guard BEFORE INSERT ON design.design_revisions FOR EACH ROW EXECUTE FUNCTION design.confirm_guard();
CREATE FUNCTION design.expense_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM 1 FROM design.design_results WHERE calculation_id=NEW.calculation_id FOR UPDATE;
 IF EXISTS(SELECT FROM design.design_revisions WHERE calculation_id=NEW.calculation_id) THEN RAISE EXCEPTION 'already confirmed'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER expense_guard BEFORE INSERT ON design.expense_items FOR EACH ROW EXECUTE FUNCTION design.expense_guard();

CREATE FUNCTION design.valid_distribution(v jsonb) RETURNS boolean LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog,pg_temp AS $$
 SELECT CASE WHEN jsonb_typeof(v)<>'object' THEN false ELSE
 (SELECT coalesce(bool_and(CASE WHEN jsonb_typeof(value)='number' THEN value::text::numeric BETWEEN 0 AND 1 ELSE false END)
 AND abs(sum(CASE WHEN jsonb_typeof(value)='number' THEN value::text::numeric END)-1)<=0.000002,false) FROM jsonb_each(v)) END
$$;
-- V1.5. This catalogue holds only active facilities for a particular version.
CREATE DOMAIN ref.lifestyle AS text CHECK(VALUE IN ('growth','health','convenience','leisure','food','pet','vehicle','balanced','home','rest'));
CREATE TABLE ref.lifestyle_presets (
 preset_version text NOT NULL CHECK(btrim(preset_version)<>''),
 lifestyle_type ref.lifestyle NOT NULL,
 catalog_version text NOT NULL,
 rule_version text NOT NULL,
 source_mode text NOT NULL CHECK(source_mode IN ('MOCK','LIVE')),
 group_weights jsonb NOT NULL CHECK(design.valid_distribution(group_weights)),
 facility_weights jsonb NOT NULL CHECK(design.valid_distribution(facility_weights)),
 approved_by text,
 approved_at timestamptz,
 CONSTRAINT live_approval CHECK(source_mode='MOCK' OR (nullif(btrim(approved_by),'') IS NOT NULL AND approved_at IS NOT NULL)),
 PRIMARY KEY(preset_version,lifestyle_type),
 CHECK(source_mode='MOCK' OR (preset_version||catalog_version||rule_version) !~* 'mock|demo|fixture')
);
-- Validate all ten rows together at COMMIT. A released version is append-closed.
CREATE FUNCTION ref.preset_check() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF (SELECT count(*) FROM ref.lifestyle_presets WHERE preset_version=NEW.preset_version
 AND (catalog_version,rule_version,source_mode)=(NEW.catalog_version,NEW.rule_version,NEW.source_mode))<>10
 THEN RAISE EXCEPTION 'ten consistent profiles required'; END IF;
 IF NOT NEW.group_weights ?& ARRAY['education','health','convenience','leisure','food','pet','vehicle']
 OR (SELECT count(*) FROM jsonb_each(NEW.group_weights))<>7
 OR (SELECT sum(value::numeric) FROM jsonb_each_text(NEW.group_weights))<>1
 OR (SELECT count(*) FROM ref.facility_catalog WHERE catalog_version=NEW.catalog_version) NOT IN (14,15)
 OR EXISTS(SELECT FROM (SELECT code FROM ref.facility_catalog WHERE catalog_version=NEW.catalog_version) c
 FULL JOIN jsonb_each(NEW.facility_weights) a ON a.key=c.code WHERE c.code IS NULL OR a.key IS NULL)
 OR EXISTS(SELECT FROM jsonb_each_text(NEW.group_weights) g WHERE g.value::numeric IS DISTINCT FROM
 (SELECT coalesce(sum((NEW.facility_weights->>c.code)::numeric),0) FROM ref.facility_catalog c
 WHERE c.catalog_version=NEW.catalog_version AND c.group_code=g.key))
 THEN RAISE EXCEPTION 'invalid preset distribution'; END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER preset_check AFTER INSERT ON ref.lifestyle_presets DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION ref.preset_check();
CREATE FUNCTION design.safe_signals(words text[],ids uuid[]) RETURNS boolean LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT cardinality(words) BETWEEN 1 AND 20 AND array_ndims(words)=1 AND cardinality(ids) BETWEEN 1 AND 50
 AND array_ndims(ids)=1 AND NOT EXISTS(SELECT FROM unnest(ids) z WHERE z IS NULL)
 AND NOT EXISTS(SELECT FROM unnest(words) w WHERE w IS NULL OR length(btrim(w)) NOT BETWEEN 1 AND 32
 OR w ~ '[[:cntrl:]@]' OR regexp_replace(w,'[^0-9]','','g') ~ '[0-9]{7}')
$$;
CREATE TABLE design.preference_inputs (
 CONSTRAINT text_contacts CHECK(concat_ws(' ',inferred_description,rationale,final_description) !~ '@' AND concat_ws(' ',inferred_description,rationale,final_description) !~ '[0-9][0-9 .-]{5,}[0-9]'),
 input_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 design_id uuid NOT NULL REFERENCES design.designs,
 draft_version integer NOT NULL CHECK(draft_version>0),
 housing_cost_rank smallint NOT NULL CHECK(housing_cost_rank BETWEEN 1 AND 3),
 commute_rank smallint NOT NULL CHECK(commute_rank BETWEEN 1 AND 3),
 facility_rank smallint NOT NULL CHECK(facility_rank BETWEEN 1 AND 3),
 first_ranks smallint[] NOT NULL,
 lifestyle_keywords text[] NOT NULL DEFAULT '{}',
 evidence_message_ids uuid[] NOT NULL DEFAULT '{}',
 input_confirmed_at timestamptz,
 review_state text NOT NULL DEFAULT 'DRAFT' CHECK(review_state IN ('DRAFT','READY','NEEDS_INPUT','ERROR','INFERRED','CONFIRMED')),
 inferred_lifestyle_type ref.lifestyle,
 model_version text CHECK(btrim(model_version)<>''),
 inferred_at timestamptz,
 inferred_description text CHECK(length(btrim(inferred_description)) BETWEEN 1 AND 500),
 rationale text CHECK(length(btrim(rationale)) BETWEEN 1 AND 500),
 final_lifestyle_type ref.lifestyle,
 final_description text CHECK(length(btrim(final_description)) BETWEEN 1 AND 500),
 reviewed_at timestamptz,
 user_overridden boolean GENERATED ALWAYS AS (final_lifestyle_type<>inferred_lifestyle_type) STORED,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 error_code text,
 missing_fields text[],
 CONSTRAINT reason_for_state CHECK (
   CASE review_state
    WHEN 'ERROR' THEN error_code IS NOT NULL AND error_code ~ '^[A-Z][A-Z0-9_]{1,47}$' AND missing_fields IS NULL
    WHEN 'NEEDS_INPUT' THEN error_code IS NULL AND missing_fields IS NOT NULL
      AND cardinality(missing_fields) BETWEEN 1 AND 2 AND array_ndims(missing_fields)=1
      AND array_position(missing_fields,NULL) IS NULL AND missing_fields <@ ARRAY['messages','lifestyle_keywords']::text[]
      AND (cardinality(missing_fields)=1 OR missing_fields @> ARRAY['messages','lifestyle_keywords']::text[])
    ELSE error_code IS NULL AND missing_fields IS NULL
   END),
 CHECK(housing_cost_rank<>commute_rank AND housing_cost_rank<>facility_rank AND commute_rank<>facility_rank),
 CHECK((cardinality(lifestyle_keywords)=0 AND cardinality(evidence_message_ids)=0 AND review_state='DRAFT')
 OR design.safe_signals(lifestyle_keywords,evidence_message_ids) IS TRUE),
 CHECK((review_state='DRAFT')=(input_confirmed_at IS NULL)),
 CHECK(num_nonnulls(inferred_lifestyle_type,model_version,inferred_at,inferred_description,rationale)=CASE WHEN review_state IN ('INFERRED','CONFIRMED') THEN 5 ELSE 0 END),
 CHECK(num_nonnulls(final_lifestyle_type,final_description,reviewed_at)=CASE WHEN review_state='CONFIRMED' THEN 3 ELSE 0 END),
 CHECK(final_lifestyle_type=inferred_lifestyle_type OR final_description<>inferred_description),
 UNIQUE(design_id,draft_version)
);
CREATE FUNCTION design.input_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM 1 FROM design.designs WHERE design_id=NEW.design_id AND draft_version=NEW.draft_version FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'stale preference draft'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.review_state<>'DRAFT' THEN RAISE EXCEPTION 'draft first'; END IF;
  NEW.first_ranks:=ARRAY[NEW.housing_cost_rank,NEW.commute_rank,NEW.facility_rank];
 ELSE
  IF OLD.review_state='CONFIRMED' OR (OLD.design_id,OLD.input_id,OLD.draft_version,OLD.first_ranks,OLD.created_at)
  IS DISTINCT FROM (NEW.design_id,NEW.input_id,NEW.draft_version,NEW.first_ranks,NEW.created_at) THEN RAISE EXCEPTION 'sealed preference input'; END IF;
  IF OLD.review_state<>'DRAFT' AND (OLD.housing_cost_rank,OLD.commute_rank,OLD.facility_rank,OLD.lifestyle_keywords,OLD.evidence_message_ids,OLD.input_confirmed_at)
  IS DISTINCT FROM (NEW.housing_cost_rank,NEW.commute_rank,NEW.facility_rank,NEW.lifestyle_keywords,NEW.evidence_message_ids,NEW.input_confirmed_at) THEN RAISE EXCEPTION 'confirmed input immutable'; END IF;
  IF OLD.review_state='INFERRED' AND (OLD.inferred_lifestyle_type,OLD.model_version,OLD.inferred_at,OLD.inferred_description,OLD.rationale)
  IS DISTINCT FROM (NEW.inferred_lifestyle_type,NEW.model_version,NEW.inferred_at,NEW.inferred_description,NEW.rationale) THEN RAISE EXCEPTION 'inference immutable'; END IF;
  IF OLD.review_state='DRAFT' AND NEW.review_state='READY' THEN NEW.input_confirmed_at:=clock_timestamp();
  ELSIF OLD.review_state='DRAFT' AND NEW.review_state='DRAFT' THEN NULL;
  ELSIF OLD.review_state='READY' AND NEW.review_state IN ('INFERRED','ERROR','NEEDS_INPUT') THEN
    IF NEW.review_state='INFERRED' THEN NEW.inferred_at:=clock_timestamp(); END IF;
  ELSIF OLD.review_state='ERROR' AND NEW.review_state='READY' THEN NULL;
  ELSIF OLD.review_state='INFERRED' AND NEW.review_state='CONFIRMED' THEN NEW.reviewed_at:=clock_timestamp();
  ELSE RAISE EXCEPTION 'invalid preference transition'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER input_guard BEFORE INSERT OR UPDATE ON design.preference_inputs FOR EACH ROW EXECUTE FUNCTION design.input_guard();
CREATE TABLE design.preference_weights (
 weight_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 revision_id uuid NOT NULL REFERENCES design.design_revisions,
 input_id uuid NOT NULL REFERENCES design.preference_inputs,
 version integer NOT NULL CHECK(version>0),
 housing_cost_weight numeric(7,6) NOT NULL CHECK(housing_cost_weight BETWEEN 0 AND 1),
 commute_weight numeric(7,6) NOT NULL CHECK(commute_weight BETWEEN 0 AND 1),
 facility_weight numeric(7,6) NOT NULL CHECK(facility_weight BETWEEN 0 AND 1),
 lifestyle_type ref.lifestyle NOT NULL,
 preset_version text NOT NULL,
 FOREIGN KEY(preset_version,lifestyle_type) REFERENCES ref.lifestyle_presets,
 classifier_version text NOT NULL,
 facility_weights jsonb,
 rule_version text NOT NULL,
 catalog_version text NOT NULL,
 CHECK(abs(housing_cost_weight+commute_weight+facility_weight-1)<=0.000002),
 CHECK((facility_weight=0 AND facility_weights IS NULL) OR
 (facility_weight>0 AND facility_weights IS NOT NULL AND design.valid_distribution(facility_weights))),
 UNIQUE(revision_id,version), UNIQUE(revision_id,weight_id)
);
CREATE FUNCTION design.weight_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE p design.preference_inputs; nums numeric[];
BEGIN
 LOCK TABLE ref.facility_catalog IN SHARE MODE;
 SELECT i.* INTO STRICT p FROM design.preference_inputs i JOIN design.design_revisions r USING(design_id)
 JOIN design.design_results c ON c.calculation_id=r.calculation_id AND c.draft_version=i.draft_version
 WHERE i.input_id=NEW.input_id AND r.revision_id=NEW.revision_id AND i.review_state='CONFIRMED';
 nums[p.housing_cost_rank]:=NEW.housing_cost_weight;
 nums[p.commute_rank]:=NEW.commute_weight;
 nums[p.facility_rank]:=NEW.facility_weight;
 IF nums[1]<>0.45 OR nums[2]<>0.35 OR nums[3]<>0.20 THEN RAISE EXCEPTION 'priority inversion or ratio'; END IF;
 IF NEW.lifestyle_type<>p.final_lifestyle_type OR NEW.classifier_version<>p.model_version OR NOT EXISTS(
 SELECT FROM ref.lifestyle_presets f WHERE f.preset_version=NEW.preset_version AND f.lifestyle_type=NEW.lifestyle_type
 AND f.catalog_version=NEW.catalog_version AND f.rule_version=NEW.rule_version AND f.facility_weights=NEW.facility_weights)
 THEN RAISE EXCEPTION 'facility mismatch'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER weight_guard BEFORE INSERT ON design.preference_weights FOR EACH ROW EXECUTE FUNCTION design.weight_guard();
CREATE TABLE reco.runs (
 CONSTRAINT live_versions CHECK(source_mode<>'LIVE' OR (score_version||' '||representative_method_version||' '||commute_method_version) !~* '(mock|fixture|demo)'),
 run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 user_id uuid NOT NULL,
 design_id uuid NOT NULL,
 revision_id uuid NOT NULL,
 weight_id uuid NOT NULL,
 release_id bigint NOT NULL REFERENCES ops.data_releases,
 idempotency_key text NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 128),
 model_version text NOT NULL,
 score_version text NOT NULL,
 representative_method_version text NOT NULL,
 commute_method_version text NOT NULL,
 commute_reference_time timestamptz NOT NULL,
 source_mode text NOT NULL CHECK(source_mode IN ('MOCK','LIVE')),
 market_state text NOT NULL DEFAULT 'NOT_RUN' CHECK(market_state IN ('NOT_RUN','NO_DATA','SHORT','SUFFICIENT')),
 monthly_rent_q2_won bigint CHECK(monthly_rent_q2_won>=0),
 market_sample_count integer CHECK(market_sample_count>=0),
 created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(market_state NOT IN ('NO_DATA','NOT_RUN') OR monthly_rent_q2_won IS NULL),
 CHECK(source_mode<>'LIVE' OR model_version !~* '(mock|fixture|demo)'),
 CHECK(market_state NOT IN ('SHORT','SUFFICIENT') OR (monthly_rent_q2_won IS NOT NULL AND coalesce(market_sample_count,0)>0)),
 UNIQUE(user_id,idempotency_key), UNIQUE(run_id,release_id),
 FOREIGN KEY(user_id,design_id) REFERENCES design.designs(user_id,design_id),
 FOREIGN KEY(design_id,revision_id) REFERENCES design.design_revisions(design_id,revision_id),
 FOREIGN KEY(revision_id,weight_id) REFERENCES design.preference_weights(revision_id,weight_id)
);
CREATE FUNCTION reco.run_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cap bigint;
BEGIN
 PERFORM 1 FROM auth.users WHERE user_id=NEW.user_id AND status='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive owner'; END IF;
 PERFORM 1 FROM ops.data_releases WHERE release_id=NEW.release_id AND active FOR SHARE;
 IF NOT FOUND OR NOT EXISTS(SELECT FROM ops.release_dongs WHERE release_id=NEW.release_id) THEN RAISE EXCEPTION 'inactive or empty release'; END IF;
 IF NOT EXISTS(SELECT FROM design.preference_weights w JOIN ref.lifestyle_presets f USING(preset_version,lifestyle_type)
 WHERE w.weight_id=NEW.weight_id AND f.source_mode=NEW.source_mode AND (NEW.source_mode='MOCK' OR w.classifier_version !~* 'mock|fixture|demo'))
 THEN RAISE EXCEPTION 'preset source mode mismatch' USING ERRCODE='23514'; END IF;
 IF NEW.source_mode='LIVE' AND NOT EXISTS(SELECT FROM ops.data_releases WHERE release_id=NEW.release_id AND manifest->>'source_mode'='LIVE')
 THEN RAISE EXCEPTION 'live release required' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM ops.data_releases l,design.preference_weights w WHERE l.release_id=NEW.release_id AND w.weight_id=NEW.weight_id AND l.manifest ? 'facility_catalog' AND l.manifest->>'facility_catalog' IS DISTINCT FROM w.catalog_version)
 THEN RAISE EXCEPTION 'catalog differs from release'; END IF;
 IF NEW.market_state IN ('SHORT','SUFFICIENT') THEN
 SELECT c.calculated_rent_limit_won INTO cap FROM design.design_revisions r JOIN design.design_results c USING(calculation_id) WHERE r.revision_id=NEW.revision_id;
 IF cap IS NULL OR (cap<NEW.monthly_rent_q2_won)<>(NEW.market_state='SHORT') THEN RAISE EXCEPTION 'invalid market comparison'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER run_guard BEFORE INSERT ON reco.runs FOR EACH ROW EXECUTE FUNCTION reco.run_guard();
CREATE TABLE ops.jobs (
 job_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 run_id uuid REFERENCES reco.runs,
 job_type text NOT NULL DEFAULT 'RECOMMEND' CHECK(job_type IN ('RECOMMEND','ACCOUNT_PURGE')),
 resource_id uuid,
 warning_code text,
 missing_reason text,
 attempt integer NOT NULL DEFAULT 1 CHECK(attempt BETWEEN 1 AND 3),
 retry_of uuid UNIQUE,
 status text NOT NULL DEFAULT 'QUEUED' CHECK(status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED','PARTIAL')),
 CHECK((job_type='RECOMMEND' AND run_id IS NOT NULL AND resource_id IS NULL) OR
 (job_type='ACCOUNT_PURGE' AND run_id IS NULL AND resource_id IS NOT NULL AND attempt=1 AND retry_of IS NULL AND status IN ('QUEUED','RUNNING','SUCCEEDED','CANCELLED'))),
 CHECK(status<>'PARTIAL' OR (coalesce(btrim(warning_code),'')<>'' AND coalesce(btrim(missing_reason),'')<>'')),
 stage text,
 progress integer CHECK(progress BETWEEN 0 AND 100),
 worker_id text,
 claim_id uuid,
 lease_expires_at timestamptz,
 error_code text,
 CHECK(status<>'FAILED' OR nullif(btrim(error_code),'') IS NOT NULL),
 created_at timestamptz NOT NULL DEFAULT now(),
 available_at timestamptz NOT NULL DEFAULT now(),
 started_at timestamptz,
 completed_at timestamptz,
 UNIQUE(run_id,attempt), UNIQUE(run_id,job_id),
 FOREIGN KEY(run_id,retry_of) REFERENCES ops.jobs(run_id,job_id),
 CHECK((attempt=1)=(retry_of IS NULL)),
 CHECK((status='RUNNING')=(claim_id IS NOT NULL) AND (status='RUNNING')=(lease_expires_at IS NOT NULL)),
 CHECK((status IN ('QUEUED','RUNNING'))=(completed_at IS NULL)),
 CHECK(status NOT IN ('SUCCEEDED','PARTIAL') OR progress IS NOT DISTINCT FROM 100)
);
CREATE UNIQUE INDEX purge_once ON ops.jobs(resource_id) WHERE job_type='ACCOUNT_PURGE' AND status IN ('QUEUED','RUNNING');
CREATE UNIQUE INDEX one_live_or_published ON ops.jobs(run_id) WHERE status IN ('RUNNING','QUEUED','SUCCEEDED','PARTIAL');
CREATE INDEX pick_job ON ops.jobs(available_at,job_id) WHERE status='QUEUED';
CREATE INDEX lost_job ON ops.jobs(lease_expires_at) WHERE status='RUNNING';
CREATE FUNCTION ops.check_retry() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF NEW.job_type='ACCOUNT_PURGE' AND NOT EXISTS(SELECT FROM auth.users WHERE user_id=NEW.resource_id AND status='DELETING') THEN RAISE EXCEPTION 'invalid purge target'; END IF;
 IF NEW.job_type='RECOMMEND' THEN
  PERFORM 1 FROM reco.runs r JOIN auth.users u USING(user_id) WHERE r.run_id=NEW.run_id AND u.status='ACTIVE' FOR SHARE OF u;
  IF NOT FOUND THEN RAISE EXCEPTION 'inactive owner'; END IF;
 END IF;
 IF NEW.status<>'QUEUED' OR (NEW.attempt>1 AND NOT EXISTS(
 SELECT FROM ops.jobs WHERE job_id=NEW.retry_of AND run_id=NEW.run_id AND status='FAILED' AND error_code IN ('LEASE_EXPIRED','TRANSIENT','RATE_LIMITED','TIMEOUT','UPSTREAM_TIMEOUT','TEMPORARY','INTERNAL_ERROR') AND attempt=NEW.attempt-1))
 THEN RAISE EXCEPTION 'invalid attempt'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER check_retry BEFORE INSERT ON ops.jobs FOR EACH ROW EXECUTE FUNCTION ops.check_retry();
CREATE FUNCTION reco.detail_guard() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE cv text; v jsonb:=NEW.details;
BEGIN
 IF NEW.evaluation_status<>'RANKED' THEN
  IF jsonb_typeof(v->'reason') IS DISTINCT FROM 'string' OR coalesce(btrim(v->>'reason'),'')='' THEN RAISE EXCEPTION 'missing reason'; END IF;
  RETURN NEW;
 END IF;
 SELECT p.catalog_version INTO STRICT cv FROM reco.runs r JOIN design.preference_weights p USING(weight_id) WHERE r.run_id=NEW.run_id;
 IF NOT (v ?& ARRAY['sample_count','sample_scope','facilities','contributions'])
 OR jsonb_typeof(v->'sample_count') IS DISTINCT FROM 'number' OR v->>'sample_count' !~ '^[0-9]+$'
 OR jsonb_typeof(v->'sample_scope') IS DISTINCT FROM 'string' OR btrim(v->>'sample_scope')=''
 OR jsonb_typeof(v->'facilities') IS DISTINCT FROM 'object'
 OR jsonb_typeof(v->'contributions') IS DISTINCT FROM 'object'
 OR NOT ((v->'contributions') ?& ARRAY['housing','commute','facility'])
 THEN RAISE EXCEPTION 'missing details'; END IF;
 IF EXISTS(SELECT FROM (SELECT code FROM ref.facility_catalog WHERE catalog_version=cv) f
 FULL JOIN jsonb_each(v->'facilities') e ON e.key=f.code WHERE e.key IS NULL OR f.code IS NULL
 OR jsonb_typeof(e.value)<>'object' OR NOT(e.value ?& ARRAY['count','score','status'])
 OR coalesce(e.value->>'status','') NOT IN ('OK','MISSING','INACTIVE','AVAILABLE','ESTIMATED','NO_FACILITY','MISSING_DATA')
 OR (e.value->>'status'='NO_FACILITY' AND (e.value->>'count' IS DISTINCT FROM '0' OR (e.value->>'score')::numeric IS DISTINCT FROM 0)) OR (e.value->>'status' IN ('OK','AVAILABLE','ESTIMATED','NO_FACILITY') AND ((e.value->'count'<>'null'::jsonb AND (jsonb_typeof(e.value->'count') IS DISTINCT FROM 'number'
 OR e.value->>'count' !~ '^[0-9]+$')) OR jsonb_typeof(e.value->'score') IS DISTINCT FROM 'number'
 OR (e.value->>'score')::numeric NOT BETWEEN 0 AND 100)))
 THEN RAISE EXCEPTION 'bad facility evidence'; END IF;
 IF EXISTS(SELECT FROM design.preference_weights pw JOIN reco.runs rr USING(weight_id)
 CROSS JOIN LATERAL (VALUES ('housing',pw.housing_cost_weight,NEW.housing_score),('commute',pw.commute_weight,NEW.commute_score),('facility',pw.facility_weight,NEW.facility_score)) e(k,wt,sc)
 WHERE rr.run_id=NEW.run_id AND (jsonb_typeof(v->'contributions'->e.k) IS DISTINCT FROM 'number'
 OR abs((v->'contributions'->>e.k)::numeric-e.wt*coalesce(e.sc,0))>0.0002)) THEN RAISE EXCEPTION 'contribution mismatch'; END IF;
 IF EXISTS(SELECT FROM reco.runs rr JOIN design.preference_weights pw USING(weight_id) CROSS JOIN LATERAL (
  SELECT bool_or(v->'facilities'->fw.key->>'status' IN ('MISSING','INACTIVE','MISSING_DATA')) miss,sum(fw.value::text::numeric*(v->'facilities'->fw.key->>'score')::numeric) s
  FROM jsonb_each(pw.facility_weights) fw WHERE fw.value<>'0'::jsonb) z
  WHERE rr.run_id=NEW.run_id AND pw.facility_weight>0 AND (z.miss OR abs(z.s-NEW.facility_score)>0.01)) THEN RAISE EXCEPTION 'facility score mismatch'; END IF;
 RETURN NEW;
END $$;
CREATE TABLE reco.candidates (
 item_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 job_id uuid NOT NULL,
 run_id uuid NOT NULL,
 release_id bigint NOT NULL,
 dong text NOT NULL,
 evaluation_status text NOT NULL CHECK(evaluation_status IN ('RANKED','OVER_LIMIT','UNKNOWN','UNSCORABLE')),
 total_rank integer CHECK(total_rank>0),
 total_score numeric(9,6) CHECK(total_score BETWEEN 0 AND 100),
 housing_score numeric(9,6) CHECK(housing_score BETWEEN 0 AND 100),
 commute_score numeric(9,6) CHECK(commute_score BETWEEN 0 AND 100),
 facility_score numeric(9,6) CHECK(facility_score BETWEEN 0 AND 100),
 avg_minutes numeric(9,3) CHECK(avg_minutes>=0),
 within_limits boolean,
 details jsonb NOT NULL CHECK(jsonb_typeof(details)='object'),
 CHECK((evaluation_status='RANKED')=(total_rank IS NOT NULL)),
 CHECK((evaluation_status='RANKED')=(total_score IS NOT NULL)),
 UNIQUE(job_id,dong), UNIQUE(job_id,total_rank), UNIQUE(job_id,item_id),
 FOREIGN KEY(run_id,job_id) REFERENCES ops.jobs(run_id,job_id),
 FOREIGN KEY(run_id,release_id) REFERENCES reco.runs(run_id,release_id),
 FOREIGN KEY(release_id,dong) REFERENCES ops.release_dongs(release_id,dong)
);
CREATE TRIGGER detail_check BEFORE INSERT ON reco.candidates FOR EACH ROW EXECUTE FUNCTION reco.detail_guard();
CREATE TABLE reco.items (
 job_id uuid NOT NULL,
 item_id uuid NOT NULL,
 region_scope text NOT NULL CHECK(region_scope IN ('SEOUL','SELECTED')),
 list_type text NOT NULL CHECK(list_type IN ('DEFAULT','WITHIN_LIMITS')),
 list_rank integer NOT NULL CHECK(list_rank BETWEEN 1 AND 3),
 PRIMARY KEY(job_id,region_scope,list_type,list_rank),
 UNIQUE(job_id,region_scope,list_type,item_id),
 FOREIGN KEY(job_id,item_id) REFERENCES reco.candidates(job_id,item_id)
);
CREATE TABLE reco.points (
 item_id uuid REFERENCES reco.candidates,
 point_no integer CHECK(point_no>0),
 longitude numeric(10,7) NOT NULL CHECK(longitude BETWEEN -180 AND 180),
 latitude numeric(10,7) NOT NULL CHECK(latitude BETWEEN -90 AND 90),
 point_weight numeric(7,6) NOT NULL CHECK(point_weight>0 AND point_weight<=1),
 station_name text,
 access_method text,
 calculation_status text NOT NULL CHECK(calculation_status IN ('OK','NO_ROUTE','UNKNOWN')),
 data_status text NOT NULL CHECK(data_status IN ('OK','FALLBACK','MISSING')),
 trade_count integer CHECK(trade_count>=0),
 commute_minutes numeric(9,3) CHECK(commute_minutes>=0),
 CHECK((calculation_status='OK')=(commute_minutes IS NOT NULL)),
 PRIMARY KEY(item_id,point_no)
);
-- One row = one membership. Never join all points into the list without aggregation.
CREATE VIEW reco.published WITH (security_invoker=true) AS
 SELECT r.user_id,j.job_id,r.run_id,r.source_mode,c.item_id,c.dong,d.name,d.gu,
 i.region_scope,i.list_type,i.list_rank,c.total_rank,c.total_score,c.housing_score,
 c.commute_score,c.facility_score,c.avg_minutes,c.within_limits,c.details,j.warning_code,j.missing_reason,
 (SELECT min(t.commute_minutes) FROM reco.points t WHERE t.item_id=c.item_id) AS min_minutes,
 (SELECT max(t.commute_minutes) FROM reco.points t WHERE t.item_id=c.item_id) AS max_minutes
 FROM reco.runs r JOIN auth.users u ON u.user_id=r.user_id
 JOIN ops.jobs j ON j.run_id=r.run_id JOIN reco.candidates c ON c.job_id=j.job_id
 JOIN ref.admin_dongs d ON d.dong=c.dong
 JOIN reco.items i ON i.job_id=c.job_id AND i.item_id=c.item_id
 WHERE j.status IN ('SUCCEEDED','PARTIAL') AND u.status='ACTIVE';

CREATE FUNCTION ops.claim(p_worker text) RETURNS SETOF ops.jobs LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 WITH pick AS (
 SELECT j.job_id FROM ops.jobs j JOIN reco.runs r USING(run_id) JOIN auth.users u USING(user_id)
 WHERE j.status='QUEUED' AND j.available_at<=clock_timestamp() AND u.status='ACTIVE' AND nullif(btrim(p_worker),'') IS NOT NULL
 ORDER BY j.available_at,j.job_id LIMIT 1 FOR UPDATE OF j SKIP LOCKED)
 UPDATE ops.jobs j SET status='RUNNING',worker_id=p_worker,claim_id=gen_random_uuid(),
 started_at=clock_timestamp(),lease_expires_at=clock_timestamp()+interval '60 seconds'
 FROM pick WHERE j.job_id=pick.job_id RETURNING j.*
$$;
CREATE FUNCTION ops.heartbeat(p_job uuid,p_claim uuid,p_progress integer DEFAULT NULL,p_stage text DEFAULT NULL) RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 WITH bumped AS (UPDATE ops.jobs j SET lease_expires_at=clock_timestamp()+interval '60 seconds',progress=coalesce(p_progress,j.progress),stage=coalesce(p_stage,j.stage)
 WHERE job_id=p_job AND status='RUNNING' AND claim_id=p_claim AND lease_expires_at>clock_timestamp()
 AND (p_progress IS NULL OR p_progress BETWEEN coalesce(j.progress,0) AND 99)
 AND EXISTS(SELECT FROM reco.runs r JOIN auth.users u USING(user_id) WHERE r.run_id=j.run_id AND u.status='ACTIVE') RETURNING 1) SELECT EXISTS(SELECT FROM bumped)
$$;
CREATE FUNCTION ops.reap() RETURNS SETOF uuid LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 WITH dead AS (SELECT job_id FROM ops.jobs WHERE job_type='RECOMMEND' AND status='RUNNING' AND lease_expires_at<=clock_timestamp()
 ORDER BY lease_expires_at LIMIT 50 FOR UPDATE SKIP LOCKED)
 UPDATE ops.jobs j SET status='FAILED',error_code='LEASE_EXPIRED',claim_id=NULL,lease_expires_at=NULL,
 completed_at=clock_timestamp() FROM dead WHERE j.job_id=dead.job_id RETURNING j.job_id
$$;
CREATE FUNCTION ops.retry(p_user uuid,p_job uuid) RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE j ops.jobs; new_id uuid;
BEGIN
 PERFORM 1 FROM auth.users WHERE user_id=p_user AND status='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive'; END IF;
 SELECT x.* INTO STRICT j FROM ops.jobs x JOIN reco.runs r USING(run_id)
 WHERE r.user_id=p_user AND x.job_id=p_job AND x.status='FAILED' AND x.attempt<3 FOR UPDATE OF x;
 SELECT job_id INTO new_id FROM ops.jobs WHERE retry_of=p_job;
 IF FOUND THEN RETURN new_id; END IF;
 IF NOT coalesce(j.error_code IN ('LEASE_EXPIRED','TRANSIENT','RATE_LIMITED','TIMEOUT','UPSTREAM_TIMEOUT','TEMPORARY','INTERNAL_ERROR'),false) THEN RAISE EXCEPTION 'permanent error'; END IF;
 INSERT INTO ops.jobs(run_id,attempt,retry_of,available_at) VALUES(j.run_id,j.attempt+1,j.job_id,clock_timestamp()+CASE WHEN j.attempt=1 THEN interval '30 seconds' ELSE interval '120 seconds' END) RETURNING job_id INTO new_id;
 RETURN new_id;
END $$;
-- Write all candidates, points, ranks and status in one statement.
CREATE FUNCTION reco.publish(p_job uuid,p_claim uuid,p_rows jsonb,p_partial boolean DEFAULT false,p_warning text DEFAULT NULL,p_reason text DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE j ops.jobs; r reco.runs; w design.preference_weights; lim integer;
BEGIN
 SELECT a.* INTO STRICT r FROM reco.runs a JOIN ops.jobs x USING(run_id) WHERE x.job_id=p_job;
 PERFORM 1 FROM auth.users WHERE user_id=r.user_id AND status='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive owner'; END IF;
 SELECT * INTO STRICT j FROM ops.jobs WHERE job_id=p_job FOR UPDATE;
 IF j.status<>'RUNNING' OR j.claim_id IS DISTINCT FROM p_claim OR j.lease_expires_at<=clock_timestamp()
 THEN RAISE EXCEPTION 'stale claim'; END IF;
 SELECT * INTO STRICT w FROM design.preference_weights WHERE weight_id=r.weight_id;
 SELECT commute_limit_min INTO STRICT lim FROM design.design_revisions WHERE revision_id=r.revision_id;
 IF p_partial IS NULL OR coalesce(jsonb_array_length(p_rows),0)=0 THEN RAISE EXCEPTION 'empty result'; END IF;
 IF EXISTS(SELECT FROM jsonb_array_elements(p_rows) x(v) WHERE
 (v - ARRAY['dong','evaluation_status','total_rank','total_score','housing_score','commute_score','facility_score','avg_minutes','within_limits','details','points','lists']::text[])<>'{}'::jsonb)
 THEN RAISE EXCEPTION 'unknown result key'; END IF;
 PERFORM set_config('eh.publishing',p_job::text,true);
 INSERT INTO reco.candidates(job_id,run_id,release_id,dong,evaluation_status,total_rank,total_score,
 housing_score,commute_score,facility_score,avg_minutes,within_limits,details)
 SELECT p_job,j.run_id,r.release_id,x.dong,x.evaluation_status,x.total_rank,x.total_score,
 x.housing_score,x.commute_score,x.facility_score,x.avg_minutes,x.within_limits,x.details
 FROM jsonb_to_recordset(p_rows) AS x(dong text,evaluation_status text,total_rank int,total_score numeric,
 housing_score numeric,commute_score numeric,facility_score numeric,avg_minutes numeric,within_limits boolean,details jsonb);
 IF NOT p_partial AND (SELECT count(*) FROM reco.candidates WHERE job_id=p_job) <>
 (SELECT count(*) FROM ops.release_dongs WHERE release_id=r.release_id) THEN RAISE EXCEPTION 'incomplete coverage'; END IF;
 IF EXISTS(SELECT FROM reco.candidates c WHERE c.job_id=p_job AND c.evaluation_status='RANKED' AND
 (c.avg_minutes IS NULL OR c.avg_minutes>lim OR (w.housing_cost_weight>0 AND c.housing_score IS NULL)
 OR (w.commute_weight>0 AND c.commute_score IS NULL) OR (w.facility_weight>0 AND c.facility_score IS NULL)))
 THEN RAISE EXCEPTION 'invalid scored candidate'; END IF;
 INSERT INTO reco.points(item_id,point_no,longitude,latitude,point_weight,trade_count,commute_minutes,station_name,access_method,calculation_status,data_status)
 SELECT c.item_id,t.point_no,t.longitude,t.latitude,t.point_weight,t.trade_count,t.commute_minutes,t.station_name,t.access_method,t.calculation_status,t.data_status
 FROM jsonb_array_elements(p_rows) AS a(v) JOIN reco.candidates c ON c.job_id=p_job AND c.dong=(a.v->>'dong')
 CROSS JOIN LATERAL jsonb_to_recordset(coalesce(nullif(a.v->'points','null'),'[]')) AS t(point_no integer,longitude numeric,latitude numeric,
 point_weight numeric,trade_count integer,commute_minutes numeric,station_name text,access_method text,calculation_status text,data_status text);
 IF EXISTS(SELECT FROM reco.candidates c LEFT JOIN reco.points t USING(item_id)
 WHERE c.job_id=p_job AND c.evaluation_status='RANKED' GROUP BY c.item_id
 HAVING abs(coalesce(sum(t.point_weight),0)-1)>0.00001) THEN RAISE EXCEPTION 'point weights'; END IF;
 INSERT INTO reco.items(job_id,item_id,region_scope,list_type,list_rank)
 SELECT p_job,c.item_id,l.region_scope,l.list_type,l.list_rank
 FROM jsonb_array_elements(p_rows) AS a(v) JOIN reco.candidates c ON c.job_id=p_job AND c.dong=(a.v->>'dong')
 CROSS JOIN LATERAL jsonb_to_recordset(coalesce(nullif(a.v->'lists','null'),'[]')) AS l(region_scope text,list_type text,list_rank integer);
 IF EXISTS(SELECT FROM reco.items i JOIN reco.candidates c USING(item_id)
 WHERE i.job_id=p_job AND (c.total_rank IS NULL OR (i.list_type='WITHIN_LIMITS' AND c.within_limits IS NOT TRUE)))
 OR EXISTS(SELECT FROM reco.candidates c WHERE c.job_id=p_job AND c.total_rank BETWEEN 1 AND 3
 AND NOT EXISTS(SELECT FROM reco.items i WHERE i.item_id=c.item_id AND i.region_scope='SEOUL'
 AND i.list_type='DEFAULT' AND i.list_rank=c.total_rank)) THEN RAISE EXCEPTION 'invalid list'; END IF;
 UPDATE ops.jobs SET warning_code=p_warning,missing_reason=p_reason,status=CASE WHEN p_partial THEN 'PARTIAL' ELSE 'SUCCEEDED' END,
 completed_at=clock_timestamp(),progress=100,lease_expires_at=NULL,claim_id=NULL
 WHERE job_id=p_job AND lease_expires_at>clock_timestamp();
 IF NOT FOUND THEN RAISE EXCEPTION 'lease expired while publishing'; END IF;
 PERFORM set_config('eh.publishing','',true);
END $$;
CREATE FUNCTION ops.fail(p_job uuid,p_claim uuid,p_code text) RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 WITH ended AS (UPDATE ops.jobs SET status='FAILED',completed_at=clock_timestamp(),
 claim_id=NULL,lease_expires_at=NULL,error_code=p_code
 WHERE job_id=p_job AND claim_id=p_claim AND status='RUNNING' AND lease_expires_at>clock_timestamp()
 AND nullif(btrim(p_code),'') IS NOT NULL RETURNING 1) SELECT EXISTS(SELECT FROM ended)
$$;
CREATE FUNCTION ops.release_guard() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_TABLE_NAME='release_dongs' THEN
  PERFORM 1 FROM ops.data_releases WHERE release_id=NEW.release_id AND verified_at IS NULL FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'release already sealed'; END IF;
 ELSIF OLD.verified_at IS NOT NULL AND (to_jsonb(NEW)-'active') IS DISTINCT FROM (to_jsonb(OLD)-'active') THEN
  RAISE EXCEPTION 'verified release immutable';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER seal_members BEFORE INSERT ON ops.release_dongs FOR EACH ROW EXECUTE FUNCTION ops.release_guard();
CREATE TRIGGER seal_manifest BEFORE UPDATE ON ops.data_releases FOR EACH ROW EXECUTE FUNCTION ops.release_guard();
-- Immutable except during the owner-scoped erasure transaction.
CREATE FUNCTION ops.purge_target() RETURNS uuid LANGUAGE sql VOLATILE SET search_path=pg_catalog,pg_temp AS $$
 SELECT j.resource_id FROM ops.jobs j JOIN auth.users u ON u.user_id=j.resource_id WHERE j.job_id=nullif(current_setting('eh.purging',true),'')::uuid AND j.job_type='ACCOUNT_PURGE' AND j.status='RUNNING' AND j.lease_expires_at>clock_timestamp() AND u.status='DELETING' $$;
CREATE FUNCTION ops.frozen() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE t uuid; o jsonb; ok boolean;
BEGIN
 IF TG_OP='DELETE' THEN
  t:=ops.purge_target(); o:=to_jsonb(OLD);
  IF t IS NOT NULL THEN
   ok:=CASE TG_TABLE_SCHEMA||'.'||TG_TABLE_NAME
    WHEN 'design.designs' THEN (o->>'user_id')::uuid=t
    WHEN 'reco.runs' THEN (o->>'user_id')::uuid=t
    WHEN 'reco.candidates' THEN EXISTS(SELECT FROM reco.runs WHERE run_id=(o->>'run_id')::uuid AND user_id=t)
    WHEN 'ops.jobs' THEN EXISTS(SELECT FROM reco.runs WHERE run_id=(o->>'run_id')::uuid AND user_id=t)
    WHEN 'reco.items' THEN EXISTS(SELECT FROM ops.jobs JOIN reco.runs USING(run_id) WHERE job_id=(o->>'job_id')::uuid AND user_id=t)
    WHEN 'reco.points' THEN EXISTS(SELECT FROM reco.candidates JOIN reco.runs USING(run_id) WHERE item_id=(o->>'item_id')::uuid AND user_id=t)
    WHEN 'design.preference_weights' THEN EXISTS(SELECT FROM design.design_revisions JOIN design.designs USING(design_id) WHERE revision_id=(o->>'revision_id')::uuid AND user_id=t)
    WHEN 'design.expense_items' THEN EXISTS(SELECT FROM design.design_results JOIN design.designs USING(design_id) WHERE calculation_id=(o->>'calculation_id')::uuid AND user_id=t)
    WHEN 'design.design_revisions' THEN EXISTS(SELECT FROM design.designs WHERE design_id=(o->>'design_id')::uuid AND user_id=t)
    WHEN 'design.design_results' THEN EXISTS(SELECT FROM design.designs WHERE design_id=(o->>'design_id')::uuid AND user_id=t)
    WHEN 'design.preference_inputs' THEN EXISTS(SELECT FROM design.designs WHERE design_id=(o->>'design_id')::uuid AND user_id=t) ELSE false END;
   IF ok THEN RETURN OLD; END IF;
  END IF;
 END IF;
 RAISE EXCEPTION 'immutable snapshot';
END $$;
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['design.design_results','design.expense_items','design.design_revisions',
 'design.preference_weights','reco.runs','reco.candidates','reco.items','reco.points','ops.release_dongs','ref.admin_dongs']
 LOOP EXECUTE format('CREATE TRIGGER frozen BEFORE UPDATE OR DELETE ON %s FOR EACH ROW EXECUTE FUNCTION ops.frozen()',t); END LOOP;
END $$;
CREATE FUNCTION reco.verify_result(p_job uuid) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE w design.preference_weights; lim int;
BEGIN
 SELECT p.* INTO STRICT w FROM ops.jobs j JOIN reco.runs r USING(run_id) JOIN design.preference_weights p USING(weight_id) WHERE j.job_id=p_job;
 SELECT d.commute_limit_min INTO STRICT lim FROM design.design_revisions d WHERE d.revision_id=w.revision_id;
 IF EXISTS(SELECT FROM (SELECT total_rank,row_number() OVER(ORDER BY total_score DESC,dong) n FROM reco.candidates WHERE job_id=p_job AND evaluation_status='RANKED') a WHERE total_rank<>n)
 THEN RAISE EXCEPTION 'rank mismatch' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates WHERE job_id=p_job AND evaluation_status='RANKED' AND abs(total_score-(CASE WHEN w.housing_cost_weight>0 THEN w.housing_cost_weight*housing_score ELSE 0 END
  +CASE WHEN w.commute_weight>0 THEN w.commute_weight*commute_score ELSE 0 END+CASE WHEN w.facility_weight>0 THEN w.facility_weight*facility_score ELSE 0 END))>0.0002)
 THEN RAISE EXCEPTION 'score mismatch' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates WHERE job_id=p_job AND evaluation_status='OVER_LIMIT' AND (avg_minutes IS NULL OR avg_minutes<=lim))
 THEN RAISE EXCEPTION 'over limit mismatch' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates WHERE job_id=p_job AND evaluation_status IN ('UNKNOWN','UNSCORABLE') AND avg_minutes<=lim AND (w.housing_cost_weight=0 OR housing_score IS NOT NULL)
  AND (w.commute_weight=0 OR commute_score IS NOT NULL) AND (w.facility_weight=0 OR facility_score IS NOT NULL)) THEN RAISE EXCEPTION 'scorable candidate hidden' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates c LEFT JOIN reco.points t USING(item_id) WHERE c.job_id=p_job AND c.evaluation_status IN ('RANKED','OVER_LIMIT') GROUP BY c.item_id,c.avg_minutes
  HAVING abs(coalesce(sum(t.point_weight),0)-1)>0.00001 OR coalesce(sum(t.point_weight) FILTER(WHERE t.commute_minutes IS NOT NULL),0)<0.8-0.00001
  OR abs(c.avg_minutes - sum(t.commute_minutes*t.point_weight)/nullif(sum(t.point_weight) FILTER (WHERE t.commute_minutes IS NOT NULL),0))>0.01
  OR c.avg_minutes NOT BETWEEN min(t.commute_minutes)-0.01 AND max(t.commute_minutes)+0.01)
 THEN RAISE EXCEPTION 'point evidence' USING ERRCODE='23514'; END IF;
 IF EXISTS(SELECT FROM reco.candidates c WHERE c.job_id=p_job AND c.evaluation_status='RANKED' AND
   (c.within_limits IS NULL OR (w.housing_cost_weight>0 AND c.housing_score IS NULL) OR (w.facility_weight>0 AND c.facility_score IS NULL)
   OR (w.commute_weight>0 AND c.commute_score IS NULL) OR c.avg_minutes IS NULL OR c.avg_minutes>lim)) THEN RAISE EXCEPTION 'invalid evidence'; END IF;
 -- 선택 지역을 저장하는 표가 없으므로 SELECTED는 아직 받지 않는다.
 IF EXISTS(WITH want AS (SELECT item_id,'DEFAULT' k,total_rank::bigint n FROM reco.candidates WHERE job_id=p_job AND total_rank<=3
   UNION ALL SELECT * FROM (SELECT item_id,'WITHIN_LIMITS',row_number() OVER(ORDER BY total_rank) n FROM reco.candidates WHERE job_id=p_job AND total_rank IS NOT NULL AND within_limits) a WHERE n<=3),
  got AS (SELECT item_id,list_type k,list_rank::bigint n,region_scope s FROM reco.items WHERE job_id=p_job)
  SELECT FROM want FULL JOIN got USING(item_id,k,n) WHERE want.item_id IS NULL OR got.item_id IS NULL OR s<>'SEOUL')
 THEN RAISE EXCEPTION 'list mismatch' USING ERRCODE='23514'; END IF;
END $$;
CREATE FUNCTION ops.job_guard() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE n bigint; m bigint;
BEGIN
 IF NEW.resource_id IS DISTINCT FROM OLD.resource_id THEN RAISE EXCEPTION 'target changed'; END IF;
 IF OLD.status='RUNNING' AND NEW.status='RUNNING' AND (OLD.claim_id,OLD.worker_id,OLD.started_at) IS DISTINCT FROM (NEW.claim_id,NEW.worker_id,NEW.started_at) THEN RAISE EXCEPTION 'claim immutable'; END IF;
 IF (NEW.job_id,NEW.run_id,NEW.job_type,NEW.attempt,NEW.retry_of,NEW.created_at) IS DISTINCT FROM (OLD.job_id,OLD.run_id,OLD.job_type,OLD.attempt,OLD.retry_of,OLD.created_at)
 OR OLD.status NOT IN('QUEUED','RUNNING')
 OR (OLD.status='QUEUED' AND NEW.status NOT IN('QUEUED','RUNNING','FAILED','CANCELLED'))
 OR (OLD.status='RUNNING' AND NEW.status='QUEUED') THEN RAISE EXCEPTION 'invalid job transition' USING ERRCODE='23514'; END IF;
 IF NEW.job_type='ACCOUNT_PURGE' THEN
  IF NEW.status='SUCCEEDED' AND (OLD.status<>'RUNNING' OR OLD.lease_expires_at<=clock_timestamp() OR
    NOT EXISTS(SELECT FROM auth.users WHERE user_id=NEW.resource_id AND status='DELETED')) THEN RAISE EXCEPTION 'member not purged'; END IF;
 ELSIF NEW.status IN('SUCCEEDED','PARTIAL') THEN
  IF OLD.lease_expires_at<=clock_timestamp() OR current_setting('eh.publishing',true) IS DISTINCT FROM OLD.job_id::text THEN RAISE EXCEPTION 'publication required'; END IF;
  PERFORM reco.verify_result(OLD.job_id);
  SELECT count(*) INTO n FROM reco.candidates WHERE job_id=NEW.job_id;
  SELECT count(*) INTO m FROM reco.runs r JOIN ops.release_dongs d USING(release_id) WHERE r.run_id=NEW.run_id;
  IF n=0 OR (NEW.status='SUCCEEDED' AND n<>m) THEN RAISE EXCEPTION 'no published result' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER job_guard BEFORE UPDATE ON ops.jobs FOR EACH ROW EXECUTE FUNCTION ops.job_guard();
CREATE FUNCTION reco.writing() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE j uuid;
BEGIN
 IF TG_TABLE_NAME='points' THEN SELECT job_id INTO j FROM reco.candidates WHERE item_id=NEW.item_id; ELSE j:=NEW.job_id; END IF;
 IF current_setting('eh.publishing',true) IS DISTINCT FROM j::text OR NOT EXISTS(SELECT FROM ops.jobs WHERE job_id=j AND status='RUNNING' AND lease_expires_at>clock_timestamp()) THEN RAISE EXCEPTION 'job not running' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION reco.must_publish() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN IF NOT EXISTS(SELECT FROM ops.jobs WHERE job_id=NEW.job_id AND status IN('SUCCEEDED','PARTIAL')) THEN RAISE EXCEPTION 'unpublished candidate' USING ERRCODE='23514'; END IF; RETURN NULL; END $$;
CREATE TRIGGER writing BEFORE INSERT ON reco.candidates FOR EACH ROW EXECUTE FUNCTION reco.writing();
CREATE TRIGGER writing BEFORE INSERT ON reco.points FOR EACH ROW EXECUTE FUNCTION reco.writing();
CREATE TRIGGER writing BEFORE INSERT ON reco.items FOR EACH ROW EXECUTE FUNCTION reco.writing();
CREATE CONSTRAINT TRIGGER must_publish AFTER INSERT ON reco.candidates DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reco.must_publish();
DO $$ DECLARE t text; BEGIN FOREACH t IN ARRAY ARRAY['auth.users','ref.lifestyle_presets','ref.housing_types','ref.facility_catalog','ref.admin_dongs','ops.data_releases','ops.release_dongs','design.designs','design.preference_inputs','design.design_results','design.expense_items','design.design_revisions','design.preference_weights','reco.runs','reco.candidates','reco.items','reco.points','ops.jobs']
 LOOP EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION ops.frozen()',t); END LOOP; END $$;

-- Serialize switches and keep nonempty release membership.
CREATE FUNCTION ops.ensure_release() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF NEW.verified_at IS NOT NULL AND NOT EXISTS(SELECT FROM ops.release_dongs WHERE release_id=NEW.release_id) THEN RAISE EXCEPTION 'empty release'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER ensure_release BEFORE INSERT OR UPDATE ON ops.data_releases FOR EACH ROW EXECUTE FUNCTION ops.ensure_release();
CREATE FUNCTION ops.activate(p_id bigint) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 LOCK TABLE ops.data_releases IN SHARE ROW EXCLUSIVE MODE;
 PERFORM 1 FROM ops.data_releases WHERE release_id=p_id AND verified_at IS NOT NULL FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'not verified'; END IF;
 UPDATE ops.data_releases SET active=false WHERE active AND release_id<>p_id;
 UPDATE ops.data_releases SET active=true WHERE release_id=p_id;
END $$;
CREATE VIEW ops.retry_candidates WITH (security_invoker=true) AS
 SELECT j.job_id,r.user_id FROM ops.jobs j JOIN reco.runs r USING(run_id) JOIN auth.users u USING(user_id)
 WHERE j.status='FAILED' AND j.attempt<3 AND u.status='ACTIVE'
 AND j.error_code IN ('LEASE_EXPIRED','TRANSIENT','RATE_LIMITED','TIMEOUT','UPSTREAM_TIMEOUT','TEMPORARY','INTERNAL_ERROR')
 AND NOT EXISTS(SELECT FROM ops.jobs next_job WHERE next_job.retry_of=j.job_id);
-- Reauthentication is an upstream prerequisite. No irreversible erasure is performed here.
CREATE FUNCTION auth.request_purge(p_user uuid) RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE id uuid;
BEGIN
 PERFORM 1 FROM auth.users WHERE user_id=p_user AND status IN ('ACTIVE','DISABLED','DELETING') FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'no eligible user'; END IF;
 UPDATE auth.users SET status='DELETING' WHERE user_id=p_user;
 UPDATE ops.jobs j SET status='CANCELLED',completed_at=clock_timestamp(),claim_id=NULL,lease_expires_at=NULL
 FROM reco.runs r WHERE r.run_id=j.run_id AND r.user_id=p_user AND j.status IN ('QUEUED','RUNNING');
 SELECT job_id INTO id FROM ops.jobs WHERE resource_id=p_user AND job_type='ACCOUNT_PURGE' AND status='QUEUED';
 IF NOT FOUND THEN INSERT INTO ops.jobs(job_type,resource_id) VALUES('ACCOUNT_PURGE',p_user) RETURNING job_id INTO id; END IF;
 RETURN id;
END $$;
CREATE FUNCTION auth.status_guard() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_OP='INSERT' THEN IF NEW.status='DELETED' THEN RAISE EXCEPTION 'purge proof required'; END IF; RETURN NEW; END IF;
 IF NEW.user_id<>OLD.user_id OR OLD.status='DELETED' OR (OLD.status='DELETING' AND NEW.status NOT IN('DELETING','DELETED')) THEN RAISE EXCEPTION 'purge proof required'; END IF;
 IF NEW.status='DELETED' AND (OLD.status<>'DELETING' OR ops.purge_target() IS DISTINCT FROM NEW.user_id OR NEW.nickname IS NOT NULL OR NEW.email IS NOT NULL
  OR EXISTS(SELECT FROM design.designs WHERE user_id=NEW.user_id) OR EXISTS(SELECT FROM reco.runs WHERE user_id=NEW.user_id)) THEN RAISE EXCEPTION 'purge proof required'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER status_guard BEFORE INSERT OR UPDATE ON auth.users FOR EACH ROW EXECUTE FUNCTION auth.status_guard();
CREATE TRIGGER immutable_input BEFORE DELETE ON design.preference_inputs FOR EACH ROW EXECUTE FUNCTION ops.frozen();
CREATE TRIGGER immutable_job BEFORE DELETE ON ops.jobs FOR EACH ROW EXECUTE FUNCTION ops.frozen();
CREATE TRIGGER frozen_catalog BEFORE UPDATE OR DELETE ON ref.facility_catalog FOR EACH ROW EXECUTE FUNCTION ops.frozen();
CREATE FUNCTION ref.catalog_guard() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF EXISTS(SELECT FROM ref.lifestyle_presets WHERE catalog_version=NEW.catalog_version)
 OR EXISTS(SELECT FROM design.preference_weights WHERE catalog_version=NEW.catalog_version)
 THEN RAISE EXCEPTION 'catalog in use'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER catalog_guard BEFORE INSERT ON ref.facility_catalog FOR EACH ROW EXECUTE FUNCTION ref.catalog_guard();
CREATE INDEX candidate_release ON reco.candidates(release_id,dong);
CREATE INDEX run_owner_time ON reco.runs(user_id,created_at DESC);
CREATE INDEX item_lookup ON reco.items(item_id);
CREATE INDEX input_revision ON design.preference_weights(input_id);
CREATE INDEX user_designs ON design.designs(user_id);
-- Dedicated login binding takes priority. Shared API login requires a transaction-local app.user_id.
CREATE TABLE auth.actor_bindings (
 db_login name PRIMARY KEY,
 user_id uuid NOT NULL REFERENCES auth.users
);
CREATE FUNCTION auth.actor() RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce((SELECT user_id FROM auth.actor_bindings WHERE db_login=session_user),
  (SELECT nullif(current_setting('app.user_id',true),'')::uuid FROM pg_roles r WHERE r.rolname='eh_r3_api' AND pg_has_role(session_user,r.oid,'MEMBER')))
$$;
CREATE FUNCTION design.lock_owner() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE d uuid; u uuid; v jsonb:=to_jsonb(NEW);
BEGIN
 IF TG_TABLE_NAME='designs' THEN u:=NEW.user_id;
 ELSE
  d:=coalesce((v->>'design_id')::uuid,(SELECT design_id FROM design.design_results WHERE calculation_id=(v->>'calculation_id')::uuid),(SELECT design_id FROM design.design_revisions WHERE revision_id=(v->>'revision_id')::uuid));
  SELECT user_id INTO u FROM design.designs WHERE design_id=d;
 END IF;
 IF auth.actor() IS NOT NULL AND auth.actor()<>u THEN RAISE EXCEPTION 'not owner' USING ERRCODE='42501'; END IF;
 PERFORM 1 FROM auth.users WHERE user_id=u AND status='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive owner'; END IF;
 IF d IS NOT NULL THEN PERFORM 1 FROM design.designs WHERE design_id=d FOR UPDATE; END IF;
 RETURN NEW;
END $$;
DO $$ DECLARE t text; BEGIN FOREACH t IN ARRAY ARRAY['designs','design_results','expense_items','preference_inputs','design_revisions','preference_weights']
 LOOP EXECUTE format('CREATE TRIGGER a_owner BEFORE INSERT ON design.%I FOR EACH ROW EXECUTE FUNCTION design.lock_owner()',t); END LOOP; END $$;
CREATE FUNCTION auth.purge_required() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN IF NEW.status='DELETING' AND EXISTS(SELECT FROM auth.users WHERE user_id=NEW.user_id AND status='DELETING') AND NOT EXISTS(SELECT FROM ops.jobs WHERE job_type='ACCOUNT_PURGE' AND resource_id=NEW.user_id AND status<>'CANCELLED') THEN RAISE EXCEPTION 'purge job required'; END IF; RETURN NULL; END $$;
CREATE CONSTRAINT TRIGGER purge_required AFTER INSERT OR UPDATE OF status ON auth.users DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION auth.purge_required();


CREATE TRIGGER frozen BEFORE UPDATE OR DELETE ON ref.housing_types FOR EACH ROW EXECUTE FUNCTION ops.frozen();
CREATE TRIGGER frozen BEFORE UPDATE OR DELETE ON ref.lifestyle_presets FOR EACH ROW EXECUTE FUNCTION ops.frozen();
CREATE TRIGGER frozen_delete BEFORE DELETE ON design.designs FOR EACH ROW EXECUTE FUNCTION ops.frozen();
CREATE FUNCTION ref.lock_catalog() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN LOCK TABLE ref.facility_catalog IN SHARE MODE; RETURN NEW; END $$;
CREATE TRIGGER lock_catalog BEFORE INSERT ON ref.lifestyle_presets FOR EACH ROW EXECUTE FUNCTION ref.lock_catalog();

CREATE TRIGGER a_owner_update BEFORE UPDATE ON design.designs FOR EACH ROW EXECUTE FUNCTION design.lock_owner();
CREATE TRIGGER a_owner_update BEFORE UPDATE ON design.preference_inputs FOR EACH ROW EXECUTE FUNCTION design.lock_owner();
CREATE FUNCTION auth.my_purge() RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN RETURN auth.request_purge(auth.actor()); END $$;
CREATE FUNCTION ops.my_retry(p_job uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN RETURN ops.retry(auth.actor(),p_job); END $$;
CREATE FUNCTION ops.enqueue(p_run uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE k uuid;
BEGIN
 IF NOT EXISTS(SELECT FROM reco.runs WHERE run_id=p_run AND user_id=auth.actor()) THEN RAISE EXCEPTION 'not owner' USING ERRCODE='42501'; END IF;
 INSERT INTO ops.jobs(run_id) VALUES(p_run) ON CONFLICT DO NOTHING RETURNING job_id INTO k;
 IF k IS NULL THEN SELECT job_id INTO STRICT k FROM ops.jobs WHERE run_id=p_run ORDER BY attempt DESC LIMIT 1; END IF;
 RETURN k;
END $$;
CREATE FUNCTION ops.work_input(p_job uuid,p_claim uuid) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('run',to_jsonb(r)-'user_id','revision',to_jsonb(v),'weights',to_jsonb(w))
 FROM ops.jobs j JOIN reco.runs r USING(run_id) JOIN auth.users u ON u.user_id=r.user_id
 JOIN design.preference_weights w ON w.weight_id=r.weight_id JOIN design.design_revisions v ON v.revision_id=r.revision_id
 WHERE u.status='ACTIVE' AND j.job_id=p_job AND j.status='RUNNING' AND j.claim_id=p_claim AND j.lease_expires_at>clock_timestamp()
$$;
-- One queued purge per transaction. Any failed step rolls the claim back to QUEUED.
CREATE FUNCTION auth.erase_one(p_job uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE u uuid;
BEGIN
 SELECT resource_id INTO STRICT u FROM ops.jobs WHERE job_id=p_job AND job_type='ACCOUNT_PURGE' AND status='QUEUED';
 PERFORM 1 FROM design.designs WHERE user_id=u ORDER BY design_id FOR UPDATE;
 PERFORM 1 FROM design.preference_inputs i JOIN design.designs d USING(design_id) WHERE d.user_id=u ORDER BY i.input_id FOR UPDATE OF i;
 PERFORM 1 FROM auth.users WHERE user_id=u AND status='DELETING' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'not deleting'; END IF;
 UPDATE ops.jobs SET status='RUNNING',worker_id='erase',claim_id=gen_random_uuid(),started_at=clock_timestamp(),
 lease_expires_at=clock_timestamp()+interval '5 minutes' WHERE job_id=p_job AND status='QUEUED';
 IF NOT FOUND THEN RAISE EXCEPTION 'lost purge'; END IF;
 DELETE FROM auth.actor_bindings WHERE user_id=u;
 PERFORM set_config('eh.purging',p_job::text,true);
 DELETE FROM reco.items i USING ops.jobs j,reco.runs r WHERE i.job_id=j.job_id AND j.run_id=r.run_id AND r.user_id=u;
 DELETE FROM reco.points p USING reco.candidates c,reco.runs r WHERE p.item_id=c.item_id AND c.run_id=r.run_id AND r.user_id=u;
 DELETE FROM reco.candidates c USING reco.runs r WHERE c.run_id=r.run_id AND r.user_id=u;
 DELETE FROM ops.jobs j USING reco.runs r WHERE j.run_id=r.run_id AND r.user_id=u;
 DELETE FROM reco.runs WHERE user_id=u;
 DELETE FROM design.preference_weights w USING design.design_revisions v,design.designs d WHERE w.revision_id=v.revision_id AND v.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.design_revisions v USING design.designs d WHERE v.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.expense_items e USING design.design_results k,design.designs d WHERE e.calculation_id=k.calculation_id AND k.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.design_results k USING design.designs d WHERE k.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.preference_inputs i USING design.designs d WHERE i.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.designs WHERE user_id=u;
 UPDATE auth.users SET status='DELETED',nickname=NULL,email=NULL WHERE user_id=u;
 UPDATE ops.jobs SET status='SUCCEEDED',progress=100,completed_at=clock_timestamp(),claim_id=NULL,lease_expires_at=NULL,error_code=NULL WHERE job_id=p_job;

 PERFORM set_config('eh.purging','',true);
 RETURN p_job;
END $$;
CREATE FUNCTION auth.erase_next() RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE k uuid; code text;
BEGIN
 LOOP
  SELECT job_id INTO k FROM ops.jobs WHERE job_type='ACCOUNT_PURGE' AND status='QUEUED' AND available_at<=clock_timestamp() ORDER BY available_at,job_id LIMIT 1 FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN RETURN NULL; END IF;
  BEGIN
   RETURN auth.erase_one(k);
  EXCEPTION WHEN OTHERS THEN
   code:='PURGE_'||SQLSTATE;
   UPDATE ops.jobs SET error_code=code,available_at=clock_timestamp()+interval '10 minutes' WHERE job_id=k;
   RAISE WARNING 'purge deferred: % %',k,code;
  END;
 END LOOP;
END $$;
CREATE VIEW ops.purge_alerts WITH (security_invoker=true) AS SELECT job_id,resource_id AS user_id,error_code,created_at,available_at FROM ops.jobs WHERE job_type='ACCOUNT_PURGE' AND status='QUEUED' AND error_code IS NOT NULL;

ALTER TABLE auth.users ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON auth.users USING (user_id=auth.actor()) WITH CHECK (user_id=auth.actor());
ALTER TABLE design.designs ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON design.designs USING (user_id=auth.actor() AND EXISTS(SELECT FROM auth.users WHERE status='ACTIVE')) WITH CHECK (user_id=auth.actor() AND EXISTS(SELECT FROM auth.users WHERE status='ACTIVE'));
ALTER TABLE design.design_results ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON design.design_results USING (design_id IN (SELECT design_id FROM design.designs)) WITH CHECK (design_id IN (SELECT design_id FROM design.designs));
ALTER TABLE design.expense_items ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON design.expense_items USING (calculation_id IN (SELECT calculation_id FROM design.design_results)) WITH CHECK (calculation_id IN (SELECT calculation_id FROM design.design_results));
ALTER TABLE design.design_revisions ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON design.design_revisions USING (design_id IN (SELECT design_id FROM design.designs)) WITH CHECK (design_id IN (SELECT design_id FROM design.designs));
ALTER TABLE design.preference_inputs ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON design.preference_inputs USING (design_id IN (SELECT design_id FROM design.designs)) WITH CHECK (design_id IN (SELECT design_id FROM design.designs));
ALTER TABLE design.preference_weights ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON design.preference_weights USING (revision_id IN (SELECT revision_id FROM design.design_revisions) AND input_id IN (SELECT input_id FROM design.preference_inputs)) WITH CHECK (revision_id IN (SELECT revision_id FROM design.design_revisions) AND input_id IN (SELECT input_id FROM design.preference_inputs));
ALTER TABLE reco.runs ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON reco.runs USING (user_id=auth.actor() AND EXISTS(SELECT FROM auth.users WHERE status='ACTIVE')) WITH CHECK (user_id=auth.actor() AND EXISTS(SELECT FROM auth.users WHERE status='ACTIVE'));
ALTER TABLE ops.jobs ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON ops.jobs USING (run_id IN (SELECT run_id FROM reco.runs)) WITH CHECK (run_id IN (SELECT run_id FROM reco.runs));
ALTER TABLE reco.candidates ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON reco.candidates USING (run_id IN (SELECT run_id FROM reco.runs)) WITH CHECK (run_id IN (SELECT run_id FROM reco.runs));
ALTER TABLE reco.items ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON reco.items USING (job_id IN (SELECT job_id FROM ops.jobs)) WITH CHECK (job_id IN (SELECT job_id FROM ops.jobs));
ALTER TABLE reco.points ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON reco.points USING (item_id IN (SELECT item_id FROM reco.candidates)) WITH CHECK (item_id IN (SELECT item_id FROM reco.candidates));
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA auth,ref,ops,design,reco FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA auth,design,ref,ops,reco FROM PUBLIC;
DO $$ BEGIN
 IF (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
 WHERE n.nspname IN ('auth','ops','reco','ref','design') AND c.relkind='r')<>19
 OR (SELECT count(*) FROM pg_attribute a JOIN pg_class c ON a.attrelid=c.oid JOIN pg_namespace n ON c.relnamespace=n.oid
 WHERE n.nspname IN ('auth','ops','reco','ref','design') AND c.relkind='r' AND a.attnum>0 AND NOT a.attisdropped)<>175
 THEN RAISE EXCEPTION 'unexpected R4 inventory'; END IF;
END $$;

-- B3 grants
GRANT USAGE ON SCHEMA auth,design,ops,reco,ref TO eh_r3_api;
GRANT USAGE ON SCHEMA ops,reco TO eh_r3_worker;
GRANT USAGE ON SCHEMA auth TO eh_r3_eraser;
GRANT SELECT ON auth.users,design.designs,design.design_results,design.design_revisions,design.expense_items,
 design.preference_inputs,design.preference_weights,ref.facility_catalog,ref.housing_types,ref.lifestyle_presets,ref.admin_dongs,
 ops.data_releases,ops.retry_candidates,reco.runs,reco.items,reco.points,reco.candidates,reco.published TO eh_r3_api;
GRANT SELECT(job_id,run_id,job_type,attempt,retry_of,status,warning_code,missing_reason,stage,progress,error_code,available_at,created_at,started_at,completed_at) ON ops.jobs TO eh_r3_api;
GRANT INSERT ON design.designs,design.design_results,design.design_revisions,design.expense_items,design.preference_inputs,design.preference_weights,reco.runs TO eh_r3_api;
GRANT UPDATE(draft_version) ON design.designs TO eh_r3_api;
GRANT UPDATE ON design.preference_inputs TO eh_r3_api;
GRANT EXECUTE ON FUNCTION auth.actor(),auth.my_purge(),ops.my_retry(uuid),ops.enqueue(uuid),
 design.valid_distribution(jsonb),design.safe_signals(text[],uuid[]) TO eh_r3_api;
GRANT EXECUTE ON FUNCTION ops.claim(text),ops.heartbeat(uuid,uuid,integer,text),ops.fail(uuid,uuid,text),ops.reap(),
 ops.work_input(uuid,uuid),reco.publish(uuid,uuid,jsonb,boolean,text,text) TO eh_r3_worker;
GRANT EXECUTE ON FUNCTION auth.erase_next() TO eh_r3_eraser;

-- B3 full schema
-- ① 설명 속 날짜·금액은 통과, 전화번호·주민등록번호 모양과 @만 거절
ALTER TABLE design.preference_inputs DROP CONSTRAINT text_contacts;
ALTER TABLE design.preference_inputs ADD CONSTRAINT text_contacts CHECK(
 concat_ws(' ',inferred_description,rationale,final_description) !~ '@'
 AND concat_ws(' ',inferred_description,rationale,final_description) !~ '(^|[^0-9])(\+?82[ .-]?)?0?1[016789][ .-]?[0-9]{3,4}[ .-]?[0-9]{4}([^0-9]|$)'
 AND concat_ws(' ',inferred_description,rationale,final_description) !~ '(^|[^0-9])0[2-7][0-9]?[ .-]?[0-9]{3,4}[ .-]?[0-9]{4}([^0-9]|$)'
 AND concat_ws(' ',inferred_description,rationale,final_description) !~ '(^|[^0-9])[0-9]{6}[ -]?[1-8][0-9]{6}([^0-9]|$)');
-- ② LIVE 릴리스에는 시설 목록 판본 표시를 필수로
CREATE FUNCTION reco.live_catalog() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN IF NEW.source_mode='LIVE' AND NOT EXISTS(SELECT FROM ops.data_releases WHERE release_id=NEW.release_id AND manifest ? 'facility_catalog')
 THEN RAISE EXCEPTION 'live catalog required' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
REVOKE ALL ON FUNCTION reco.live_catalog() FROM PUBLIC;
CREATE TRIGGER live_catalog BEFORE INSERT ON reco.runs FOR EACH ROW EXECUTE FUNCTION reco.live_catalog();

CREATE SCHEMA chat;
CREATE SCHEMA core;
CREATE SCHEMA contract;
CREATE SCHEMA policy;
CREATE SCHEMA life;
CREATE SCHEMA rag;
ALTER TABLE auth.users ADD COLUMN password_hash text;
ALTER TABLE auth.users ADD COLUMN birth_year smallint CHECK(birth_year BETWEEN 1900 AND 2100);
ALTER TABLE auth.users ADD COLUMN phone_cipher bytea;
ALTER TABLE auth.users ADD CHECK(status<>'DELETED' OR (password_hash IS NULL AND birth_year IS NULL AND phone_cipher IS NULL));
CREATE UNIQUE INDEX users_email_ci ON auth.users(lower(btrim(email))) WHERE email IS NOT NULL;
ALTER TABLE ref.admin_dongs ADD COLUMN gu_code text CHECK(gu_code ~ '^[0-9]{5}$');
ALTER TABLE design.designs ADD COLUMN title text;
ALTER TABLE design.designs ADD COLUMN income_type text;
ALTER TABLE design.designs ADD COLUMN monthly_income_won bigint CHECK(monthly_income_won>=0);
ALTER TABLE design.designs ADD COLUMN savings_goal_won bigint CHECK(savings_goal_won>=0);
ALTER TABLE design.designs ADD COLUMN assets_won bigint CHECK(assets_won>=0);
ALTER TABLE design.designs ADD COLUMN emergency_reserve_won bigint CHECK(emergency_reserve_won>=0);
ALTER TABLE design.designs ADD COLUMN expense_total_won bigint CHECK(expense_total_won>=0);
ALTER TABLE design.designs ADD COLUMN expense_codes text[];
ALTER TABLE design.designs ADD COLUMN expense_amounts bigint[];
ALTER TABLE design.designs ADD COLUMN destination_name text;
ALTER TABLE design.designs ADD COLUMN destination_lon numeric CHECK(destination_lon BETWEEN -180 AND 180);
ALTER TABLE design.designs ADD COLUMN destination_lat numeric CHECK(destination_lat BETWEEN -90 AND 90);
ALTER TABLE design.designs ADD COLUMN max_commute_minutes integer CHECK(max_commute_minutes>0);
ALTER TABLE design.designs ADD COLUMN gu_codes text[];
ALTER TABLE design.designs ADD COLUMN dong_codes text[];
ALTER TABLE design.designs ADD COLUMN housing_codes text[];
ALTER TABLE design.designs ADD COLUMN rent_limit_won bigint CHECK(rent_limit_won>=0);
ALTER TABLE design.designs ADD COLUMN max_deposit_won bigint CHECK(max_deposit_won>=0);
ALTER TABLE design.designs ADD COLUMN min_deposit_won bigint CHECK(min_deposit_won>=0);
ALTER TABLE design.designs ADD COLUMN area_min_m2 numeric CHECK(area_min_m2>0);
ALTER TABLE design.designs ADD COLUMN area_max_m2 numeric CHECK(area_max_m2>0);
ALTER TABLE design.designs ADD COLUMN age_band text;
ALTER TABLE design.designs ADD COLUMN guest_imported_at timestamptz;
ALTER TABLE design.designs ADD CHECK((destination_lon IS NULL)=(destination_lat IS NULL));
ALTER TABLE design.designs ADD CHECK(min_deposit_won<=max_deposit_won AND area_min_m2<=area_max_m2);
ALTER TABLE design.designs ADD CHECK((expense_codes IS NULL)=(expense_amounts IS NULL) AND (expense_codes IS NULL OR (expense_total_won IS NULL AND cardinality(expense_codes)>0 AND cardinality(expense_codes)=cardinality(expense_amounts) AND 0<=ALL(expense_amounts) AND array_position(expense_amounts,NULL) IS NULL AND array_position(expense_codes,NULL) IS NULL)));
ALTER TABLE design.design_revisions ADD COLUMN selected_gu_codes text[];
ALTER TABLE design.design_revisions ADD COLUMN selected_dong_codes text[];
ALTER TABLE reco.runs ADD COLUMN pinned_at timestamptz;
ALTER TABLE reco.runs ADD UNIQUE(user_id,run_id);
CREATE TABLE auth.refresh_sessions (
  session_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  token_hash text UNIQUE NOT NULL,
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  revoked_at timestamptz,
  rotated_from uuid UNIQUE,
  UNIQUE(user_id,session_id),
  FOREIGN KEY(user_id,rotated_from) REFERENCES auth.refresh_sessions(user_id,session_id),
  CHECK(expires_at>issued_at AND rotated_from<>session_id)
);
CREATE TABLE auth.social_accounts (
  social_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  provider text NOT NULL,
  provider_subject text NOT NULL,
  linked_at timestamptz NOT NULL DEFAULT now(),
  unlink_requested_at timestamptz,
  unlinked_at timestamptz,
  UNIQUE(provider,provider_subject),
  UNIQUE(user_id,provider)
);
CREATE TABLE auth.user_consents (
  consent_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  purpose text NOT NULL,
  policy_version text NOT NULL,
  granted_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz,
  UNIQUE(user_id,consent_id),
  CHECK(revoked_at>=granted_at)
);
CREATE UNIQUE INDEX one_consent ON auth.user_consents(user_id,purpose) WHERE revoked_at IS NULL;
CREATE TABLE auth.policy_profiles (
  user_id uuid NOT NULL REFERENCES auth.users(user_id) PRIMARY KEY,
  consent_id uuid NOT NULL,
  applicant_homeless_scope text,
  spouse_homeless_scope text,
  householder_status text,
  marital_status text,
  applicant_income_band text,
  couple_income_band text,
  confirmed_at timestamptz NOT NULL DEFAULT now(),
  reconfirm_at timestamptz NOT NULL,
  CHECK(reconfirm_at>confirmed_at),
  FOREIGN KEY(user_id,consent_id) REFERENCES auth.user_consents(user_id,consent_id)
);
CREATE TABLE auth.auth_challenges (
  challenge_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid REFERENCES auth.users,
  purpose text NOT NULL CHECK(purpose IN ('SIGNUP','KAKAO','DELETE')),
  state_hash text UNIQUE NOT NULL,
  provider_subject text,
  redirect_uri text,
  pending_cipher bytea,
  issued_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  consumed_at timestamptz,
  CHECK(expires_at>issued_at AND (purpose<>'DELETE' OR user_id IS NOT NULL) AND (consumed_at IS NULL OR consumed_at BETWEEN issued_at AND expires_at))
);
CREATE TABLE chat.sessions (
  session_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  design_id uuid,
  kind text NOT NULL CHECK(kind IN ('RECOMMEND','ASSIST')),
  step text NOT NULL,
  context_version integer NOT NULL DEFAULT 1 CHECK(context_version>0),
  title text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(user_id,session_id),
  FOREIGN KEY(user_id,design_id) REFERENCES design.designs(user_id,design_id)
);
CREATE TABLE chat.messages (
  message_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  session_id uuid NOT NULL,
  seq integer NOT NULL CHECK(seq>0),
  speaker text NOT NULL CHECK(speaker IN ('USER','ASSISTANT','SYSTEM')),
  safe_text text NOT NULL,
  client_key text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(session_id,seq),
  UNIQUE(session_id,client_key),
  FOREIGN KEY(user_id,session_id) REFERENCES chat.sessions(user_id,session_id) ON DELETE CASCADE
);
CREATE TABLE ref.boundaries (
  release_id bigint NOT NULL REFERENCES ops.data_releases(release_id),
  dong text NOT NULL,
  geom_wkb bytea NOT NULL CHECK(octet_length(geom_wkb)>0),
  srid integer NOT NULL DEFAULT 4326 CHECK(srid=4326),
  PRIMARY KEY(release_id,dong),
  FOREIGN KEY(release_id,dong) REFERENCES ops.release_dongs(release_id,dong)
);
CREATE TABLE ref.legal_dongs (
  legal_code text PRIMARY KEY CHECK(legal_code ~ '^[0-9]{10}$'),
  name text NOT NULL,
  gu_code text NOT NULL
);
CREATE TABLE ref.dong_links (
  release_id bigint NOT NULL REFERENCES ops.data_releases(release_id),
  dong text NOT NULL,
  legal_code text REFERENCES ref.legal_dongs,
  PRIMARY KEY(release_id,dong,legal_code),
  FOREIGN KEY(release_id,dong) REFERENCES ops.release_dongs(release_id,dong)
);
CREATE TABLE ref.parcels (
  parcel_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  pnu text NOT NULL UNIQUE,
  legal_code text NOT NULL REFERENCES ref.legal_dongs,
  quality text,
  UNIQUE(parcel_id,legal_code),
  lon numeric(11,7) CHECK(lon BETWEEN -180 AND 180),
  lat numeric(10,7) CHECK(lat BETWEEN -90 AND 90),
  CHECK((lon IS NULL)=(lat IS NULL))
);
CREATE TABLE core.buildings (
  building_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_key text UNIQUE NOT NULL,
  name text,
  road_address text,
  built_year integer,
  coordinate_source text,
  lon numeric(11,7) CHECK(lon BETWEEN -180 AND 180),
  lat numeric(10,7) CHECK(lat BETWEEN -90 AND 90),
  CHECK((lon IS NULL)=(lat IS NULL))
);
CREATE TABLE core.building_parcels (
  building_id uuid REFERENCES core.buildings,
  parcel_id uuid REFERENCES ref.parcels,
  is_main boolean NOT NULL DEFAULT false,
  PRIMARY KEY(building_id,parcel_id)
);
CREATE UNIQUE INDEX main_parcel ON core.building_parcels(building_id) WHERE is_main;
CREATE TABLE core.facilities (
  release_id bigint NOT NULL REFERENCES ops.data_releases(release_id),
  source_key text NOT NULL,
  name text NOT NULL,
  dong text,
  address text,
  PRIMARY KEY(release_id,source_key),
  FOREIGN KEY(release_id,dong) REFERENCES ops.release_dongs(release_id,dong),
  source_code text NOT NULL,
  catalog_version text,
  code text,
  FOREIGN KEY(catalog_version,code) REFERENCES ref.facility_catalog(catalog_version,code) MATCH FULL,
  lon numeric(11,7) CHECK(lon BETWEEN -180 AND 180),
  lat numeric(10,7) CHECK(lat BETWEEN -90 AND 90),
  CHECK((lon IS NULL)=(lat IS NULL))
);
CREATE TABLE core.transit_stops (
  release_id bigint NOT NULL REFERENCES ops.data_releases(release_id),
  source_key text NOT NULL,
  name text NOT NULL,
  dong text,
  address text,
  PRIMARY KEY(release_id,source_key),
  FOREIGN KEY(release_id,dong) REFERENCES ops.release_dongs(release_id,dong),
  stop_type text NOT NULL,
  line_name text,
  lon numeric(11,7) CHECK(lon BETWEEN -180 AND 180),
  lat numeric(10,7) CHECK(lat BETWEEN -90 AND 90),
  CHECK((lon IS NULL)=(lat IS NULL))
);
-- B2: approval fields are owner-managed and sealed by ops.release_guard.
ALTER TABLE ops.data_releases
 ADD COLUMN rent_reference_date date,
 ADD COLUMN rent_policy_ref text CHECK(btrim(rent_policy_ref)<>''),
 ADD COLUMN rent_approved_at timestamptz,
 ADD COLUMN include_estimated boolean NOT NULL DEFAULT false,
 ADD COLUMN include_unconfirmed boolean NOT NULL DEFAULT false,
 ADD CONSTRAINT rent_scope CHECK (
   (rent_approved_at IS NULL AND rent_policy_ref IS NULL AND NOT include_estimated AND NOT include_unconfirmed)
   OR (rent_approved_at IS NOT NULL AND rent_reference_date IS NOT NULL AND rent_policy_ref IS NOT NULL));
CREATE TABLE core.rent_transactions (
  trade_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_key text NOT NULL CHECK(btrim(source_key)<>''),
  source_version text NOT NULL CHECK(btrim(source_version)<>''),
  legal_code text REFERENCES ref.legal_dongs,
  sigungu_code text NOT NULL CHECK(sigungu_code ~ '^[0-9]{5}$'),
  legal_dong_name text NOT NULL CHECK(btrim(legal_dong_name)<>''),
  legal_match_status text NOT NULL CHECK(legal_match_status IN ('MATCHED','TIME_MISMATCH','MULTIPLE_CANDIDATES','UNMATCHED')),
  housing_code text NOT NULL REFERENCES ref.housing_types,
  contract_date date NOT NULL,
  lease_kind text NOT NULL CHECK(lease_kind IN ('NEW','RENEW','UNKNOWN')),
  rent_type text NOT NULL CHECK(rent_type IN ('JEONSE','MONTHLY_RENT')),
  deposit_won bigint CHECK(deposit_won>=0) NOT NULL,
  rent_won bigint CHECK(rent_won>=0) NOT NULL,
  exclusive_area_m2 numeric CHECK(exclusive_area_m2>0 AND exclusive_area_m2<'Infinity'::numeric),
  gross_floor_area_m2 numeric CHECK(gross_floor_area_m2>0 AND gross_floor_area_m2<'Infinity'::numeric),
  floor_no integer,
  cancellation_status text NOT NULL DEFAULT 'UNKNOWN' CHECK(cancellation_status IN ('UNKNOWN','NOT_CANCELLED','CANCELLED')),
  cancelled_at date,
  UNIQUE(source_key,source_version),
  CHECK((legal_code IS NOT NULL)=(legal_match_status='MATCHED')),
  CHECK(left(legal_code,5)=sigungu_code),
  CHECK((rent_type='JEONSE')=(rent_won=0)),
  CHECK(num_nonnulls(exclusive_area_m2,gross_floor_area_m2)=1),
  CHECK(cancelled_at IS NULL OR (cancellation_status='CANCELLED' AND cancelled_at>=contract_date))
);
CREATE TABLE core.rent_assignments (
  release_id bigint NOT NULL REFERENCES ops.data_releases(release_id),
  trade_id uuid NOT NULL REFERENCES core.rent_transactions(trade_id),
  legal_code text NOT NULL REFERENCES ref.legal_dongs(legal_code),
  dong text,
  parcel_id uuid,
  method text NOT NULL CHECK(btrim(method)<>''),
  quality text NOT NULL CHECK(quality IN ('CONFIRMED','ESTIMATED','UNVERIFIED')),
  PRIMARY KEY(release_id,trade_id),
  CHECK((quality='UNVERIFIED')=(dong IS NULL)),
  FOREIGN KEY(parcel_id,legal_code) REFERENCES ref.parcels(parcel_id,legal_code),
  FOREIGN KEY(release_id,dong,legal_code) REFERENCES ref.dong_links(release_id,dong,legal_code)
);
-- Reject changes to a referenced observation. Corrections are new source versions.
CREATE OR REPLACE FUNCTION core.check_rent_link() RETURNS trigger LANGUAGE plpgsql
 SET search_path=pg_catalog,pg_temp AS $rent$
DECLARE t core.rent_transactions;
BEGIN
 IF TG_TABLE_NAME='rent_transactions' THEN
  RAISE EXCEPTION 'append a corrected source version' USING ERRCODE='23514';
 END IF;
 SELECT * INTO t FROM core.rent_transactions WHERE trade_id=NEW.trade_id;
 IF NOT FOUND THEN RAISE EXCEPTION 'missing trade' USING ERRCODE='23503'; END IF;
 IF t.lease_kind<>'NEW' OR t.cancellation_status='CANCELLED'
    OR left(NEW.legal_code,5)<>t.sigungu_code
    OR (t.legal_code IS NOT NULL AND t.legal_code<>NEW.legal_code)
    OR NOT EXISTS(SELECT FROM ref.legal_dongs l WHERE l.legal_code=NEW.legal_code AND l.gu_code=t.sigungu_code
      AND (t.legal_code IS NOT NULL OR l.name=t.legal_dong_name))
 THEN RAISE EXCEPTION 'invalid current geography or ineligible trade' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $rent$;
CREATE TRIGGER rent_append_only BEFORE UPDATE ON core.rent_transactions FOR EACH ROW EXECUTE FUNCTION core.check_rent_link();
CREATE TRIGGER rent_link BEFORE INSERT OR UPDATE ON core.rent_assignments FOR EACH ROW EXECUTE FUNCTION core.check_rent_link();
REVOKE ALL ON FUNCTION core.check_rent_link() FROM PUBLIC;
CREATE OR REPLACE FUNCTION core.check_rent_seal() RETURNS trigger LANGUAGE plpgsql
 SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $seal$
BEGIN
 IF OLD.verified_at IS NULL AND NEW.verified_at IS NOT NULL THEN
  IF current_setting('transaction_isolation')<>'read committed'
  THEN RAISE EXCEPTION 'seal requires read committed' USING ERRCODE='25001'; END IF;
  IF NEW.rent_reference_date IS NULL AND EXISTS(SELECT FROM core.rent_assignments WHERE release_id=NEW.release_id)
  THEN RAISE EXCEPTION 'missing rent reference date' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT t.source_key FROM core.rent_assignments a JOIN core.rent_transactions t USING(trade_id)
    WHERE a.release_id=NEW.release_id GROUP BY t.source_key HAVING count(*)>1)
  THEN RAISE EXCEPTION 'duplicate trade across versions' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT FROM core.rent_assignments a JOIN core.rent_transactions t USING(trade_id)
    WHERE a.release_id=NEW.release_id
    GROUP BY date_trunc('month',t.contract_date::timestamp),t.sigungu_code,t.housing_code
    HAVING min(t.source_version)<>max(t.source_version))
  THEN RAISE EXCEPTION 'mixed source versions in one contract month' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $seal$;
REVOKE ALL ON FUNCTION core.check_rent_seal() FROM PUBLIC;
CREATE TRIGGER rent_seal BEFORE UPDATE OF verified_at ON ops.data_releases FOR EACH ROW EXECUTE FUNCTION core.check_rent_seal();
CREATE TABLE core.interest_rates (
  source text,
  rate_code text,
  as_of date,
  rate_pct numeric(10,6) NOT NULL,
  source_version text,
  PRIMARY KEY(source,rate_code,as_of,source_version)
);
CREATE TABLE ops.data_runs (
  data_run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  release_id bigint REFERENCES ops.data_releases,
  dataset text NOT NULL,
  manifest_uri text NOT NULL,
  checksum text,
  retry_of uuid REFERENCES ops.data_runs,
  status text NOT NULL DEFAULT 'QUEUED' CHECK(status IN ('QUEUED','RUNNING','FAILED','VERIFIED')),
  accepted_rows bigint CHECK(accepted_rows>=0),
  rejected_rows bigint CHECK(rejected_rows>=0),
  error_code text,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  CHECK(retry_of<>data_run_id AND (status IN ('VERIFIED','FAILED'))=(finished_at IS NOT NULL) AND (status<>'VERIFIED' OR (accepted_rows IS NOT NULL AND rejected_rows IS NOT NULL AND checksum IS NOT NULL)))
);
ALTER TABLE design.design_results ADD COLUMN market_state text NOT NULL DEFAULT 'NOT_RUN' CHECK(market_state IN ('NOT_RUN','NO_DATA','SHORT','SUFFICIENT'));
ALTER TABLE design.design_results ADD COLUMN monthly_rent_q2_won bigint CHECK(monthly_rent_q2_won>=0);
ALTER TABLE design.design_results ADD COLUMN market_sample_count integer CHECK(market_sample_count>=0);
ALTER TABLE design.design_results ADD COLUMN market_release_id bigint REFERENCES ops.data_releases;
ALTER TABLE design.design_results ADD COLUMN precheck_method text;
ALTER TABLE design.design_results ADD CHECK(CASE WHEN market_state IN ('SHORT','SUFFICIENT') THEN monthly_rent_q2_won IS NOT NULL AND coalesce(market_sample_count,0)>0 AND market_release_id IS NOT NULL ELSE monthly_rent_q2_won IS NULL END);
CREATE TABLE contract.contract_documents (
  document_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  version integer NOT NULL DEFAULT 1 CHECK(version>0),
  object_key text UNIQUE,
  file_digest text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  mask_state text NOT NULL DEFAULT 'PENDING' CHECK(mask_state IN ('PENDING','FAIL','PASS')),
  approved_version integer,
  approved_at timestamptz,
  confirmed_at timestamptz,
  processing_id uuid UNIQUE NOT NULL DEFAULT gen_random_uuid(),
  processing_state text NOT NULL DEFAULT 'UPLOADED' CHECK(processing_state IN ('UPLOADED','OCR','CHECKED','EXTRACTED','FAILED')),
  error_code text,
  UNIQUE(user_id,document_id),
  CHECK(expires_at>created_at AND (approved_at IS NULL)=(approved_version IS NULL) AND (approved_at IS NULL OR (mask_state='PASS' AND approved_version=version AND approved_at<expires_at)) AND (confirmed_at IS NULL OR approved_at IS NOT NULL) AND (processing_state<>'EXTRACTED' OR approved_at IS NOT NULL)),
  deposit_won bigint CHECK(deposit_won>=0),
  rent_won bigint CHECK(rent_won>=0),
  management_won bigint CHECK(management_won>=0),
  start_date date,
  end_date date,
  payment_day smallint CHECK(payment_day BETWEEN 1 AND 31),
  address_cipher bytea,
  file_deleted_at timestamptz,
  CHECK((object_key IS NULL)=(file_deleted_at IS NOT NULL)),
  CHECK(object_key IS NULL OR btrim(object_key)<>''),
  CHECK(file_deleted_at IS NULL OR file_deleted_at>=created_at),
  CHECK(expires_at<=created_at+interval '24 hours'),
  CHECK(start_date<=end_date)
);
CREATE TABLE contract.ocr_pages (
  document_id uuid,
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  page_no integer CHECK(page_no>0),
  ocr_cipher bytea NOT NULL,
  corrected_cipher bytea,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(document_id,page_no),
  UNIQUE(user_id,document_id,page_no),
  FOREIGN KEY(user_id,document_id) REFERENCES contract.contract_documents(user_id,document_id) ON DELETE CASCADE
);
CREATE TABLE contract.masking_reviews (
  review_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id uuid NOT NULL,
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  version integer NOT NULL,
  page_no integer NOT NULL,
  kind text NOT NULL,
  bbox numeric[] NOT NULL CHECK(cardinality(bbox)=4 AND array_position(bbox,NULL) IS NULL AND 0<=ALL(bbox) AND 1>=ALL(bbox)),
  false_positive boolean,
  reviewed_at timestamptz,
  FOREIGN KEY(user_id,document_id,page_no) REFERENCES contract.ocr_pages(user_id,document_id,page_no) ON DELETE CASCADE
);
CREATE TABLE contract.contracts (
  contract_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  document_id uuid,
  item_id uuid REFERENCES reco.candidates(item_id),
  notification_opt_in boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(user_id,contract_id),
  FOREIGN KEY(user_id,document_id) REFERENCES contract.contract_documents(user_id,document_id) ON DELETE SET NULL (document_id),
  deposit_won bigint CHECK(deposit_won>=0),
  rent_won bigint CHECK(rent_won>=0),
  management_won bigint CHECK(management_won>=0),
  start_date date,
  end_date date,
  payment_day smallint CHECK(payment_day BETWEEN 1 AND 31),
  address_cipher bytea,
  CHECK(start_date<=end_date)
);
CREATE TABLE rag.sources (
  source_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind text NOT NULL,
  title text NOT NULL,
  uri text NOT NULL,
  edition text NOT NULL,
  digest text NOT NULL,
  effective_on date,
  valid_until date,
  approved_at timestamptz,
  UNIQUE(uri,edition),
  CHECK(valid_until>=effective_on)
);
CREATE TABLE rag.legal_chunks (
  chunk_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source_id uuid NOT NULL REFERENCES rag.sources,
  ordinal integer NOT NULL CHECK(ordinal>0),
  locator text NOT NULL,
  body text NOT NULL,
  embedding real[],
  model_version text,
  dimensions integer,
  UNIQUE(source_id,ordinal),
  CHECK((embedding IS NULL AND dimensions IS NULL AND model_version IS NULL) OR (embedding IS NOT NULL AND model_version IS NOT NULL AND dimensions IS NOT NULL AND dimensions>0 AND array_ndims(embedding)=1 AND cardinality(embedding)=dimensions AND array_position(embedding,NULL) IS NULL))
);
CREATE TABLE contract.contract_clauses (
  clause_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  document_id uuid,
  document_version integer,
  contract_id uuid,
  analysis_version integer NOT NULL CHECK(analysis_version>0),
  ordinal integer NOT NULL CHECK(ordinal>0),
  safe_text text NOT NULL,
  risk_level text,
  explanation text,
  evidence_ids uuid[] NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK(num_nonnulls(document_id,contract_id)=1 AND (document_id IS NULL)=(document_version IS NULL)),
  UNIQUE NULLS NOT DISTINCT(document_id,contract_id,analysis_version,ordinal),
  FOREIGN KEY(user_id,document_id) REFERENCES contract.contract_documents(user_id,document_id) ON DELETE CASCADE,
  FOREIGN KEY(user_id,contract_id) REFERENCES contract.contracts(user_id,contract_id) ON DELETE CASCADE
);
CREATE TABLE policy.youth_policies (
  policy_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  policy_key text NOT NULL,
  version text NOT NULL,
  title text NOT NULL,
  summary text NOT NULL,
  region_codes text[] NOT NULL DEFAULT '{}',
  opens_on date,
  closes_on date,
  apply_url text,
  required_docs text[],
  source_uri text NOT NULL,
  published_at timestamptz,
  UNIQUE(policy_key,version),
  CHECK(opens_on<=closes_on)
);
CREATE TABLE policy.policy_eligibility (
  condition_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  policy_id uuid NOT NULL REFERENCES policy.youth_policies,
  field_code text NOT NULL,
  operator text NOT NULL CHECK(operator IN ('EQ','IN','LTE','GTE','BETWEEN','MANUAL')),
  operands text[] NOT NULL,
  description text NOT NULL,
  locator text
);
CREATE TABLE life.policy_bookmarks (
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  policy_id uuid REFERENCES policy.youth_policies,
  saved_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(user_id,policy_id)
);
CREATE TABLE life.visits (
  visit_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  item_id uuid REFERENCES reco.candidates(item_id),
  title text NOT NULL,
  address_cipher bytea,
  scheduled_at timestamptz,
  template_version text NOT NULL,
  memo text,
  UNIQUE(user_id,visit_id)
);
CREATE TABLE life.visit_checks (
  visit_id uuid,
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  code text,
  label text NOT NULL,
  status text,
  note text,
  checked_at timestamptz,
  PRIMARY KEY(visit_id,code),
  FOREIGN KEY(user_id,visit_id) REFERENCES life.visits(user_id,visit_id) ON DELETE CASCADE
);
CREATE TABLE life.notification_rules (
  rule_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  kind text NOT NULL,
  contract_id uuid,
  policy_id uuid REFERENCES policy.youth_policies,
  dong text REFERENCES ref.admin_dongs,
  title text NOT NULL,
  next_at timestamptz,
  repeat_rule text CHECK(repeat_rule IN ('ONCE','MONTHLY')),
  day_of_month integer CHECK(day_of_month BETWEEN 1 AND 31),
  version integer NOT NULL DEFAULT 1,
  event_id uuid,
  lead_days integer NOT NULL DEFAULT 0 CHECK(lead_days>=0),
  enabled boolean NOT NULL DEFAULT true,
  UNIQUE(user_id,rule_id),
  CHECK(num_nonnulls(contract_id,policy_id,dong)<=1),
  FOREIGN KEY(user_id,contract_id) REFERENCES contract.contracts(user_id,contract_id) ON DELETE CASCADE
);
CREATE TABLE life.notifications (
  notification_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  rule_id uuid,
  kind text NOT NULL,
  title text NOT NULL,
  body text,
  due_at timestamptz NOT NULL,
  sent_at timestamptz,
  read_at timestamptz,
  paid_at timestamptz,
  CHECK(paid_at IS NULL OR kind='RENT_DUE'),
  UNIQUE(rule_id,due_at),
  FOREIGN KEY(user_id,rule_id) REFERENCES life.notification_rules(user_id,rule_id) ON DELETE SET NULL (rule_id)
);
CREATE TABLE life.push_devices (
  device_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(user_id),
  platform text NOT NULL,
  token_hash text UNIQUE NOT NULL,
  token_cipher bytea NOT NULL,
  registered_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz
);

CREATE INDEX rent_filter ON core.rent_transactions(housing_code,contract_date,exclusive_area_m2) WHERE lease_kind='NEW' AND rent_won>0 AND cancellation_status<>'CANCELLED';
CREATE INDEX assignment_by_dong ON core.rent_assignments(release_id,dong,trade_id);
CREATE INDEX facility_area ON core.facilities(release_id,dong,code);
CREATE INDEX transit_area ON core.transit_stops(release_id,dong);
CREATE INDEX runs_recent ON reco.runs(user_id,created_at DESC);
CREATE INDEX doc_expiry ON contract.contract_documents(expires_at);
CREATE INDEX due_rules ON life.notification_rules(next_at) WHERE enabled;
CREATE INDEX unread ON life.notifications(user_id,due_at DESC) WHERE read_at IS NULL;
CREATE INDEX policy_deadline ON policy.youth_policies(closes_on);
CREATE INDEX auth_expiry ON auth.auth_challenges(expires_at);
CREATE INDEX chat_recent ON chat.sessions(user_id,updated_at DESC);
CREATE INDEX queue_runs ON ops.data_runs(created_at) WHERE status='QUEUED';
CREATE FUNCTION auth.active_write() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE free text[]:=ARRAY['revoked_at','unlink_requested_at','unlinked_at','document_id','contract_id','rule_id','enabled'];
BEGIN
 IF TG_OP='UPDATE' AND OLD.user_id IS DISTINCT FROM NEW.user_id THEN RAISE EXCEPTION 'owner change forbidden'; END IF;
 IF NEW.user_id IS NULL THEN RETURN NEW; END IF;
 IF TG_TABLE_SCHEMA='contract' AND TG_TABLE_NAME='contract_documents' AND TG_OP='UPDATE' THEN
  IF OLD.file_deleted_at IS NULL AND NEW.file_deleted_at IS NOT NULL AND NEW.object_key IS NULL
     AND (to_jsonb(NEW)-ARRAY['file_deleted_at','object_key'])=(to_jsonb(OLD)-ARRAY['file_deleted_at','object_key'])
  THEN RETURN NEW; END IF;
 END IF;
 PERFORM 1 FROM auth.users WHERE user_id=NEW.user_id AND status='ACTIVE' FOR SHARE;
 IF FOUND THEN RETURN NEW; END IF;
 IF TG_OP='UPDATE' AND (to_jsonb(NEW)-free)=(to_jsonb(OLD)-free)
  AND (to_jsonb(NEW)->>'document_id' IS NULL OR to_jsonb(NEW)->'document_id'=to_jsonb(OLD)->'document_id')
  AND (to_jsonb(NEW)->>'contract_id' IS NULL OR to_jsonb(NEW)->'contract_id'=to_jsonb(OLD)->'contract_id')
  AND (to_jsonb(NEW)->>'rule_id' IS NULL OR to_jsonb(NEW)->'rule_id'=to_jsonb(OLD)->'rule_id')
  AND (to_jsonb(OLD)->>'revoked_at' IS NULL OR to_jsonb(NEW)->>'revoked_at' IS NOT NULL)
  AND (to_jsonb(OLD)->>'unlinked_at' IS NULL OR to_jsonb(NEW)->>'unlinked_at' IS NOT NULL)
  AND (to_jsonb(NEW)->>'enabled' IS DISTINCT FROM 'true' OR to_jsonb(OLD)->>'enabled'='true')
 THEN RETURN NEW; END IF;
 RAISE EXCEPTION 'inactive owner' USING ERRCODE='23514';
END $$;

CREATE INDEX ON auth.refresh_sessions(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON auth.refresh_sessions FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE auth.refresh_sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON auth.refresh_sessions USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON auth.social_accounts(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON auth.social_accounts FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE auth.social_accounts ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON auth.social_accounts USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON auth.user_consents(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON auth.user_consents FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE auth.user_consents ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON auth.user_consents USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON auth.policy_profiles(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON auth.policy_profiles FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE auth.policy_profiles ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON auth.policy_profiles USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON auth.auth_challenges(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON auth.auth_challenges FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE auth.auth_challenges ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON auth.auth_challenges USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON chat.sessions(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON chat.sessions FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE chat.sessions ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON chat.sessions USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON chat.messages(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON chat.messages FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE chat.messages ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON chat.messages USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON contract.contract_documents(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON contract.contract_documents FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE contract.contract_documents ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON contract.contract_documents USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON contract.ocr_pages(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON contract.ocr_pages FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE contract.ocr_pages ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON contract.ocr_pages USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON contract.masking_reviews(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON contract.masking_reviews FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE contract.masking_reviews ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON contract.masking_reviews USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON contract.contracts(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON contract.contracts FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE contract.contracts ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON contract.contracts USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON contract.contract_clauses(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON contract.contract_clauses FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE contract.contract_clauses ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON contract.contract_clauses USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON life.policy_bookmarks(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON life.policy_bookmarks FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE life.policy_bookmarks ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON life.policy_bookmarks USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON life.visits(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON life.visits FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE life.visits ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON life.visits USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON life.visit_checks(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON life.visit_checks FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE life.visit_checks ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON life.visit_checks USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON life.notification_rules(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON life.notification_rules FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE life.notification_rules ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON life.notification_rules USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON life.notifications(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON life.notifications FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE life.notifications ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON life.notifications USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));
CREATE INDEX ON life.push_devices(user_id);
CREATE TRIGGER active_write BEFORE INSERT OR UPDATE ON life.push_devices FOR EACH ROW EXECUTE FUNCTION auth.active_write();
ALTER TABLE life.push_devices ENABLE ROW LEVEL SECURITY;
CREATE POLICY self_only ON life.push_devices USING(user_id=auth.actor() AND EXISTS(SELECT FROM auth.users u WHERE u.user_id=auth.actor() AND u.status='ACTIVE'));

CREATE FUNCTION design.draft_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF cardinality(NEW.expense_codes)<>(SELECT count(DISTINCT x) FROM unnest(NEW.expense_codes) x)
 OR EXISTS(SELECT FROM unnest(NEW.dong_codes) x WHERE NOT EXISTS(SELECT FROM ref.admin_dongs WHERE dong=x))
 OR EXISTS(SELECT FROM unnest(NEW.gu_codes) x WHERE NOT EXISTS(SELECT FROM ref.admin_dongs WHERE gu_code=x))
 OR EXISTS(SELECT FROM unnest(NEW.housing_codes) x WHERE NOT EXISTS(SELECT FROM ref.housing_types WHERE code=x))
 THEN RAISE EXCEPTION 'invalid draft codes' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER validate_draft BEFORE INSERT OR UPDATE ON design.designs FOR EACH ROW EXECUTE FUNCTION design.draft_guard();
CREATE FUNCTION reco.pin_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.pinned_at IS NOT NULL THEN RAISE EXCEPTION 'not published'; END IF;
  RETURN NEW;
 END IF;
 IF (to_jsonb(NEW)-'pinned_at') IS DISTINCT FROM (to_jsonb(OLD)-'pinned_at') THEN RAISE EXCEPTION 'immutable snapshot'; END IF;
 PERFORM 1 FROM auth.users WHERE user_id=NEW.user_id AND status='ACTIVE' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive'; END IF;
 IF NEW.pinned_at IS NOT NULL AND (NOT EXISTS(SELECT FROM ops.jobs WHERE run_id=NEW.run_id AND status IN ('SUCCEEDED','PARTIAL')) OR
 (SELECT count(*) FROM reco.runs WHERE user_id=NEW.user_id AND pinned_at IS NOT NULL AND run_id<>NEW.run_id)>=5)
 THEN RAISE EXCEPTION 'pin not allowed' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER frozen ON reco.runs;
CREATE TRIGGER frozen BEFORE DELETE ON reco.runs FOR EACH ROW EXECUTE FUNCTION ops.frozen();
CREATE TRIGGER pin_check BEFORE INSERT OR UPDATE ON reco.runs FOR EACH ROW EXECUTE FUNCTION reco.pin_guard();
CREATE FUNCTION reco.set_pin(p_run uuid,p_pin boolean) RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE u uuid:=auth.actor();
BEGIN
 PERFORM 1 FROM auth.users WHERE user_id=u AND status='ACTIVE' FOR UPDATE;
 IF NOT FOUND OR p_pin IS NULL THEN RAISE EXCEPTION 'access denied'; END IF;
 UPDATE reco.runs SET pinned_at=CASE WHEN p_pin THEN coalesce(pinned_at,clock_timestamp()) END WHERE run_id=p_run AND user_id=u;
 IF NOT FOUND THEN RAISE EXCEPTION 'no run'; END IF;
END $$;
CREATE FUNCTION auth.profile_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM 1 FROM auth.user_consents WHERE user_id=NEW.user_id AND consent_id=NEW.consent_id AND purpose='POLICY' AND revoked_at IS NULL FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'policy consent required' USING ERRCODE='23514'; END IF; RETURN NEW;
END $$;
CREATE TRIGGER consent_check BEFORE INSERT OR UPDATE ON auth.policy_profiles FOR EACH ROW EXECUTE FUNCTION auth.profile_guard();
CREATE FUNCTION auth.revoke_profile() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF OLD.revoked_at IS NOT NULL OR (OLD.purpose,OLD.policy_version,OLD.granted_at,OLD.consent_id) IS DISTINCT FROM (NEW.purpose,NEW.policy_version,NEW.granted_at,NEW.consent_id) THEN RAISE EXCEPTION 'immutable consent'; END IF;
 IF NEW.revoked_at IS NOT NULL THEN DELETE FROM auth.policy_profiles WHERE consent_id=NEW.consent_id; END IF; RETURN NEW;
END $$;
CREATE TRIGGER revoke_profile AFTER UPDATE ON auth.user_consents FOR EACH ROW EXECUTE FUNCTION auth.revoke_profile();
CREATE FUNCTION contract.check_link() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF NEW.item_id IS NOT NULL AND NOT EXISTS(SELECT FROM reco.candidates c JOIN reco.runs r USING(run_id)
 JOIN ops.jobs j ON j.job_id=c.job_id WHERE r.user_id=NEW.user_id AND c.item_id=NEW.item_id AND j.status IN ('SUCCEEDED','PARTIAL'))
 THEN RAISE EXCEPTION 'foreign recommendation' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER visit_item BEFORE INSERT OR UPDATE ON life.visits FOR EACH ROW EXECUTE FUNCTION contract.check_link();
CREATE TRIGGER contract_item BEFORE INSERT OR UPDATE ON contract.contracts FOR EACH ROW EXECUTE FUNCTION contract.check_link();
CREATE OR REPLACE FUNCTION contract.verify_document()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'pg_catalog', 'pg_temp'
AS $function$
DECLARE d contract.contract_documents;
BEGIN
 IF NEW.document_id IS NOT NULL THEN
 SELECT * INTO d FROM contract.contract_documents WHERE document_id=NEW.document_id AND user_id=NEW.user_id AND approved_at IS NOT NULL AND
 ((file_deleted_at IS NULL AND expires_at>clock_timestamp()) OR processing_state='EXTRACTED') FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'approval required' USING ERRCODE='23514'; END IF;
 IF TG_TABLE_NAME='contracts' THEN
  IF d.confirmed_at IS NULL THEN RAISE EXCEPTION 'unconfirmed fields' USING ERRCODE='23514'; END IF;
 ELSIF NEW.document_version<>d.version THEN RAISE EXCEPTION 'stale version' USING ERRCODE='23514'; END IF;
 END IF;
 IF TG_TABLE_NAME='contract_clauses' THEN
 IF EXISTS(SELECT FROM unnest(NEW.evidence_ids) x WHERE NOT EXISTS(SELECT FROM rag.legal_chunks c JOIN rag.sources s USING(source_id) WHERE c.chunk_id=x AND s.approved_at IS NOT NULL))
 -- 등록 이관: 같은 회원의 임시 문서에 이미 저장된 분석을 그대로 옮길 때는 다시 검사하지 않는다.
 AND NOT (NEW.document_id IS NULL AND EXISTS(SELECT FROM contract.contract_clauses o WHERE o.user_id=NEW.user_id AND o.document_id IS NOT NULL
  AND o.analysis_version=NEW.analysis_version AND o.ordinal=NEW.ordinal AND o.safe_text=NEW.safe_text AND o.evidence_ids=NEW.evidence_ids)) THEN RAISE EXCEPTION 'bad citation' USING ERRCODE='23514'; END IF;
 END IF;
 RETURN NEW;
END $function$;
CREATE TRIGGER doc_link BEFORE INSERT OR UPDATE OF document_id ON contract.contracts FOR EACH ROW EXECUTE FUNCTION contract.verify_document();
CREATE TRIGGER clause_link BEFORE INSERT OR UPDATE ON contract.contract_clauses FOR EACH ROW EXECUTE FUNCTION contract.verify_document();
CREATE FUNCTION contract.on_edit() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE v integer;
BEGIN
 UPDATE contract.contract_documents SET version=version+1,mask_state='PENDING',approved_at=NULL,approved_version=NULL,confirmed_at=NULL,processing_state='OCR',lease_type=NULL,field_evidence=NULL,deposit_won=NULL,rent_won=NULL,management_won=NULL,start_date=NULL,end_date=NULL,payment_day=NULL,address_cipher=NULL
 WHERE document_id=NEW.document_id AND user_id=NEW.user_id AND file_deleted_at IS NULL AND processing_state NOT IN ('EXTRACTED','FAILED')
 AND least(expires_at,created_at+interval '1 hour',review_expires_at)>clock_timestamp()
 AND NOT EXISTS(SELECT FROM contract.masking_reviews m WHERE m.document_id=NEW.document_id AND m.kind NOT IN ('NAME','ADDRESS','SIGNATURE','SEAL'))
 RETURNING version INTO v;
 IF NOT FOUND THEN RAISE EXCEPTION 'document unavailable'; END IF;
 DELETE FROM contract.masking_reviews WHERE document_id=NEW.document_id AND page_no=NEW.page_no;
 UPDATE contract.masking_reviews SET version=v WHERE document_id=NEW.document_id;
 DELETE FROM contract.contract_clauses WHERE document_id=NEW.document_id;
 RETURN NEW;
END $$;
CREATE TRIGGER invalidate AFTER INSERT OR UPDATE OF corrected_cipher,ocr_cipher ON contract.ocr_pages FOR EACH ROW EXECUTE FUNCTION contract.on_edit();
CREATE FUNCTION contract.approval_check() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_OP='INSERT' THEN
  IF NEW.file_deleted_at IS NOT NULL OR NEW.created_at>clock_timestamp() THEN RAISE EXCEPTION 'invalid receipt' USING ERRCODE='23514'; END IF;
  NEW.expires_at:=least(NEW.expires_at,NEW.created_at+interval '24 hours');
 ELSE
  IF OLD.file_deleted_at IS NULL AND NEW.file_deleted_at IS NOT NULL AND NEW.object_key IS NULL AND
   (to_jsonb(NEW)-ARRAY['file_deleted_at','object_key'])=(to_jsonb(OLD)-ARRAY['file_deleted_at','object_key']) THEN RETURN NEW; END IF;
  IF (NEW.file_deleted_at,NEW.created_at) IS DISTINCT FROM (OLD.file_deleted_at,OLD.created_at)
   OR NEW.expires_at>OLD.expires_at THEN RAISE EXCEPTION 'immutable file lifetime' USING ERRCODE='23514'; END IF;
  IF OLD.file_deleted_at IS NULL AND NEW.error_code='USER_DELETE' AND
     NEW.processing_state=(CASE WHEN OLD.processing_state='EXTRACTED' THEN 'EXTRACTED' ELSE 'FAILED' END)
     AND (to_jsonb(NEW)-ARRAY['processing_state','error_code'])=(to_jsonb(OLD)-ARRAY['processing_state','error_code'])
  THEN RETURN NEW; END IF;
  IF OLD.error_code='USER_DELETE' THEN RAISE EXCEPTION 'pending deletion' USING ERRCODE='23514'; END IF;
  IF OLD.file_deleted_at IS NOT NULL THEN
   IF OLD.processing_state<>'EXTRACTED' OR (to_jsonb(NEW)-ARRAY['confirmed_at','lease_type','deposit_won','rent_won','management_won','start_date','end_date','payment_day','address_cipher'])
    IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['confirmed_at','lease_type','deposit_won','rent_won','management_won','start_date','end_date','payment_day','address_cipher'])
    THEN RAISE EXCEPTION 'file already removed' USING ERRCODE='23514'; END IF;
   RETURN NEW;
  END IF;
  IF OLD.processing_state IN ('FAILED','EXTRACTED') AND NEW.processing_state<>OLD.processing_state THEN RAISE EXCEPTION 'terminal file state' USING ERRCODE='23514'; END IF;
  IF OLD.approved_at IS NULL AND NEW.approved_at IS NOT NULL AND (OLD.processing_state='FAILED' OR
    clock_timestamp()>=least(OLD.created_at+interval '1 hour',OLD.review_expires_at,OLD.expires_at))
   THEN RAISE EXCEPTION 'approval window closed' USING ERRCODE='23514'; END IF;
 END IF;
 IF TG_OP='UPDATE' AND (NEW.file_digest,NEW.object_key) IS DISTINCT FROM (OLD.file_digest,OLD.object_key) THEN RAISE EXCEPTION 'new file requires new document'; END IF;
 IF NEW.approved_at IS NOT NULL AND (NEW.expires_at<=clock_timestamp() OR EXISTS(SELECT FROM contract.masking_reviews WHERE document_id=NEW.document_id AND false_positive IS NOT TRUE)
  OR (TG_OP='UPDATE' AND OLD.approved_at IS NULL AND NEW.review_expires_at<=clock_timestamp())) THEN RAISE EXCEPTION 'unresolved masking' USING ERRCODE='23514'; END IF;
 IF NEW.approved_at IS NULL AND num_nonnulls(NEW.lease_type,NEW.field_evidence,NEW.deposit_won,NEW.rent_won,NEW.management_won,NEW.start_date,NEW.end_date,NEW.payment_day,NEW.address_cipher)>0 THEN RAISE EXCEPTION 'unapproved fields' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER approval_check BEFORE INSERT OR UPDATE ON contract.contract_documents FOR EACH ROW EXECUTE FUNCTION contract.approval_check();
CREATE FUNCTION ops.check_batch() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN
  PERFORM 1 FROM ops.data_releases WHERE release_id=OLD.release_id AND verified_at IS NULL FOR SHARE;
  IF NOT FOUND THEN RAISE EXCEPTION 'sealed batch' USING ERRCODE='23514'; END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 PERFORM 1 FROM ops.data_releases WHERE release_id=NEW.release_id AND verified_at IS NULL FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'sealed batch' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;

CREATE TRIGGER batch_guard BEFORE INSERT OR UPDATE OR DELETE ON ref.boundaries FOR EACH ROW EXECUTE FUNCTION ops.check_batch();
CREATE TRIGGER batch_guard BEFORE INSERT OR UPDATE OR DELETE ON ref.dong_links FOR EACH ROW EXECUTE FUNCTION ops.check_batch();
CREATE TRIGGER batch_guard BEFORE INSERT OR UPDATE OR DELETE ON core.facilities FOR EACH ROW EXECUTE FUNCTION ops.check_batch();
CREATE TRIGGER batch_guard BEFORE INSERT OR UPDATE OR DELETE ON core.rent_assignments FOR EACH ROW EXECUTE FUNCTION ops.check_batch();
CREATE TRIGGER batch_guard BEFORE INSERT OR UPDATE OR DELETE ON core.transit_stops FOR EACH ROW EXECUTE FUNCTION ops.check_batch();
CREATE OR REPLACE FUNCTION auth.erase_one(p_job uuid) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE u uuid;
BEGIN
 SELECT resource_id INTO STRICT u FROM ops.jobs WHERE job_id=p_job AND job_type='ACCOUNT_PURGE' AND status='QUEUED';
 PERFORM 1 FROM design.designs WHERE user_id=u ORDER BY design_id FOR UPDATE;
 PERFORM 1 FROM design.preference_inputs i JOIN design.designs d USING(design_id) WHERE d.user_id=u ORDER BY i.input_id FOR UPDATE OF i;
 PERFORM 1 FROM contract.contract_documents WHERE user_id=u ORDER BY document_id FOR UPDATE;
 PERFORM 1 FROM contract.ocr_pages WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM contract.masking_reviews WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM contract.contract_clauses WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM contract.contracts WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM life.push_devices WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM life.notifications WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM life.notification_rules WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM life.visit_checks WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM life.visits WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM life.policy_bookmarks WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM chat.messages WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM chat.sessions WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM auth.auth_challenges WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM auth.policy_profiles WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM auth.user_consents WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM auth.social_accounts WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM auth.refresh_sessions WHERE user_id=u FOR UPDATE;
 PERFORM 1 FROM auth.users WHERE user_id=u AND status='DELETING' FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'not deleting'; END IF;
 UPDATE ops.jobs SET status='RUNNING',worker_id='erase',claim_id=gen_random_uuid(),started_at=clock_timestamp(),
 lease_expires_at=clock_timestamp()+interval '5 minutes' WHERE job_id=p_job AND status='QUEUED';
 IF NOT FOUND THEN RAISE EXCEPTION 'lost purge'; END IF;
 IF EXISTS(SELECT FROM contract.contract_documents WHERE user_id=u AND file_deleted_at IS NULL) OR EXISTS(SELECT FROM auth.social_accounts WHERE user_id=u AND unlinked_at IS NULL)
 THEN RAISE EXCEPTION 'external cleanup pending' USING ERRCODE='55006'; END IF;
 DELETE FROM auth.actor_bindings WHERE user_id=u;
 PERFORM set_config('eh.purging',p_job::text,true);
 DELETE FROM life.push_devices WHERE user_id=u;
 DELETE FROM life.notifications WHERE user_id=u;
 DELETE FROM life.notification_rules WHERE user_id=u;
 DELETE FROM life.visit_checks WHERE user_id=u;
 DELETE FROM life.visits WHERE user_id=u;
 DELETE FROM life.policy_bookmarks WHERE user_id=u;
 DELETE FROM contract.contract_clauses WHERE user_id=u;
 DELETE FROM contract.contracts WHERE user_id=u;
 DELETE FROM contract.masking_reviews WHERE user_id=u;
 DELETE FROM contract.ocr_pages WHERE user_id=u;
 DELETE FROM contract.contract_documents WHERE user_id=u;
 DELETE FROM chat.messages WHERE user_id=u;
 DELETE FROM chat.sessions WHERE user_id=u;
 DELETE FROM auth.auth_challenges WHERE user_id=u;
 DELETE FROM auth.policy_profiles WHERE user_id=u;
 DELETE FROM auth.user_consents WHERE user_id=u;
 DELETE FROM auth.social_accounts WHERE user_id=u;
 DELETE FROM auth.refresh_sessions WHERE user_id=u;
 DELETE FROM reco.items i USING ops.jobs j,reco.runs r WHERE i.job_id=j.job_id AND j.run_id=r.run_id AND r.user_id=u;
 DELETE FROM reco.points p USING reco.candidates c,reco.runs r WHERE p.item_id=c.item_id AND c.run_id=r.run_id AND r.user_id=u;
 DELETE FROM reco.candidates c USING reco.runs r WHERE c.run_id=r.run_id AND r.user_id=u;
 DELETE FROM ops.jobs j USING reco.runs r WHERE j.run_id=r.run_id AND r.user_id=u;
 DELETE FROM reco.runs WHERE user_id=u;
 DELETE FROM design.preference_weights w USING design.design_revisions v,design.designs d WHERE w.revision_id=v.revision_id AND v.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.design_revisions v USING design.designs d WHERE v.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.expense_items e USING design.design_results k,design.designs d WHERE e.calculation_id=k.calculation_id AND k.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.design_results k USING design.designs d WHERE k.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.preference_inputs i USING design.designs d WHERE i.design_id=d.design_id AND d.user_id=u;
 DELETE FROM design.designs WHERE user_id=u;
 UPDATE auth.users SET status='DELETED',nickname=NULL,email=NULL,password_hash=NULL,birth_year=NULL,phone_cipher=NULL,age_band=NULL,employment_type=NULL WHERE user_id=u;
 UPDATE ops.jobs SET status='SUCCEEDED',progress=100,completed_at=clock_timestamp(),claim_id=NULL,lease_expires_at=NULL,error_code=NULL WHERE job_id=p_job;

 PERFORM set_config('eh.purging','',true);
 RETURN p_job;
END $$;

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA contract,chat,life,core,policy,rag FROM PUBLIC;
REVOKE ALL ON FUNCTION auth.active_write(),auth.profile_guard(),auth.revoke_profile(),design.draft_guard(),ops.check_batch(),reco.pin_guard(),reco.set_pin(uuid,boolean),auth.erase_one(uuid) FROM PUBLIC;
REVOKE SELECT ON auth.users FROM eh_r3_api;
GRANT SELECT(user_id,nickname,status,email,created_at,birth_year) ON auth.users TO eh_r3_api;
GRANT EXECUTE ON FUNCTION reco.set_pin(uuid,boolean) TO eh_r3_api;
GRANT USAGE ON SCHEMA contract,life,policy,core,chat TO eh_r3_api;
GRANT SELECT ON ALL TABLES IN SCHEMA policy,core TO eh_r3_api;
GRANT SELECT ON ref.boundaries,ref.legal_dongs,ref.dong_links,ref.parcels TO eh_r3_api;
GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA chat,life TO eh_r3_api;
GRANT SELECT,INSERT,UPDATE,DELETE ON auth.policy_profiles,contract.contracts TO eh_r3_api;
GRANT SELECT,INSERT,UPDATE(revoked_at) ON auth.user_consents TO eh_r3_api;
GRANT SELECT ON ALL TABLES IN SCHEMA contract TO eh_r3_api;
GRANT INSERT(user_id,object_key,file_digest,expires_at),DELETE ON contract.contract_documents TO eh_r3_api;
GRANT UPDATE(approved_at,approved_version,confirmed_at) ON contract.contract_documents TO eh_r3_api;
GRANT UPDATE(corrected_cipher) ON contract.ocr_pages TO eh_r3_api;
GRANT UPDATE(false_positive,reviewed_at) ON contract.masking_reviews TO eh_r3_api;
CREATE FUNCTION contract.review_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM 1 FROM contract.contract_documents WHERE document_id=NEW.document_id AND user_id=NEW.user_id AND approved_at IS NULL AND version=NEW.version AND file_deleted_at IS NULL AND processing_state<>'FAILED'
 AND least(expires_at,created_at+interval '1 hour',review_expires_at)>clock_timestamp() FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'stale or approved document' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER review_check BEFORE INSERT OR UPDATE ON contract.masking_reviews FOR EACH ROW EXECUTE FUNCTION contract.review_guard();
REVOKE ALL ON FUNCTION contract.review_guard() FROM PUBLIC;
CREATE FUNCTION auth.consume_challenge(p_hash text,p_purpose text,p_user uuid) RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 UPDATE auth.auth_challenges SET consumed_at=clock_timestamp(),pending_cipher=NULL
 WHERE state_hash=p_hash AND purpose=p_purpose AND user_id IS NOT DISTINCT FROM p_user
 AND consumed_at IS NULL AND expires_at>clock_timestamp() RETURNING challenge_id
$$;
REVOKE ALL ON FUNCTION auth.consume_challenge(text,text,uuid) FROM PUBLIC;
GRANT USAGE ON SCHEMA auth TO eh_v08_identity;
GRANT EXECUTE ON FUNCTION auth.consume_challenge(text,text,uuid) TO eh_v08_identity;
GRANT SELECT,INSERT ON auth.users TO eh_v08_identity;
GRANT UPDATE(nickname,email,password_hash,phone_cipher,birth_year) ON auth.users TO eh_v08_identity;
GRANT SELECT,INSERT,UPDATE,DELETE ON auth.refresh_sessions,auth.social_accounts TO eh_v08_identity;
GRANT SELECT,INSERT,DELETE ON auth.auth_challenges TO eh_v08_identity;
CREATE POLICY identity_flow ON auth.users TO eh_v08_identity USING(true);
GRANT USAGE ON SCHEMA ops,core,ref,policy,rag TO eh_v08_loader;
GRANT SELECT,INSERT ON ALL TABLES IN SCHEMA core,policy,rag TO eh_v08_loader;
GRANT SELECT,INSERT ON ref.admin_dongs,ref.legal_dongs,ref.dong_links,ref.parcels,ref.boundaries,ref.housing_types,ops.release_dongs TO eh_v08_loader;
GRANT SELECT,INSERT(version_tag,manifest) ON ops.data_releases TO eh_v08_loader;
GRANT SELECT,INSERT,UPDATE ON ops.data_runs TO eh_v08_loader;
GRANT USAGE ON SCHEMA core,rag,policy TO eh_v08_model;
CREATE VIEW core.active_trades WITH (security_barrier=true) AS
 SELECT a.release_id,a.dong,t.trade_id,t.housing_code,t.contract_date,t.lease_kind,t.deposit_won,t.rent_won,
 t.exclusive_area_m2 AS area_m2,p.lon,p.lat,t.exclusive_area_m2,t.gross_floor_area_m2,
 t.rent_type,t.cancellation_status,a.quality,a.method,a.legal_code AS current_legal_code,
 t.legal_code AS contract_legal_code,d.rent_reference_date
 FROM core.rent_assignments a JOIN core.rent_transactions t USING(trade_id)
 JOIN ops.data_releases d USING(release_id)
 LEFT JOIN ref.parcels p ON p.parcel_id=a.parcel_id
 WHERE d.active AND d.verified_at IS NOT NULL AND d.rent_approved_at IS NOT NULL
 AND t.lease_kind='NEW' AND a.dong IS NOT NULL
 AND (a.quality='CONFIRMED' OR (a.quality='ESTIMATED' AND d.include_estimated))
 AND (t.cancellation_status='NOT_CANCELLED' OR (t.cancellation_status='UNKNOWN' AND d.include_unconfirmed));
-- ADR-51: the default recommendation population is deliberately narrower than the reference market.
CREATE VIEW core.recommendation_trades WITH (security_barrier=true) AS
 SELECT * FROM core.active_trades WHERE quality='CONFIRMED';
GRANT SELECT ON core.recommendation_trades TO eh_v08_model;
CREATE VIEW core.active_facilities AS SELECT f.release_id,f.dong,f.code,f.lon,f.lat FROM core.facilities f JOIN ops.data_releases d USING(release_id) WHERE d.active AND f.catalog_version=d.manifest->>'facility_catalog' AND f.code IS NOT NULL;
CREATE VIEW core.active_stops AS SELECT f.release_id,f.dong,f.name,f.line_name,f.lon,f.lat FROM core.transit_stops f JOIN ops.data_releases d USING(release_id) WHERE d.active;
CREATE VIEW rag.searchable AS SELECT c.*,s.uri,s.title FROM rag.legal_chunks c JOIN rag.sources s USING(source_id) WHERE s.approved_at IS NOT NULL;
CREATE VIEW policy.published AS SELECT * FROM policy.youth_policies WHERE published_at<=now();
CREATE VIEW policy.conditions AS SELECT c.* FROM policy.policy_eligibility c JOIN policy.published p USING(policy_id);
GRANT SELECT ON core.active_trades,core.active_facilities,core.active_stops,rag.searchable,policy.published,policy.conditions TO eh_v08_model;
GRANT USAGE ON SCHEMA contract,auth TO eh_v08_document;
GRANT SELECT(user_id,status) ON auth.users TO eh_v08_document;
GRANT EXECUTE ON FUNCTION auth.actor() TO eh_v08_identity;
GRANT EXECUTE ON FUNCTION auth.actor() TO eh_v08_document;
GRANT SELECT,UPDATE(mask_state,processing_state,error_code,deposit_won,rent_won,management_won,start_date,end_date,payment_day,address_cipher) ON contract.contract_documents TO eh_v08_document;
GRANT SELECT,INSERT ON contract.ocr_pages,contract.masking_reviews,contract.contract_clauses TO eh_v08_document;

CREATE POLICY identity_flow ON auth.refresh_sessions TO eh_v08_identity USING(true);
CREATE POLICY identity_flow ON auth.social_accounts TO eh_v08_identity USING(true);
CREATE POLICY identity_flow ON auth.auth_challenges TO eh_v08_identity USING(true);
CREATE POLICY doc_flow ON contract.contract_documents TO eh_v08_document USING(true);
CREATE POLICY doc_flow ON contract.ocr_pages TO eh_v08_document USING(true);
CREATE POLICY doc_flow ON contract.masking_reviews TO eh_v08_document USING(true);
CREATE POLICY doc_flow ON contract.contract_clauses TO eh_v08_document USING(true);
CREATE POLICY only_document_analysis ON contract.contract_clauses AS RESTRICTIVE FOR INSERT TO eh_v08_document
 WITH CHECK(document_id IS NOT NULL AND contract_id IS NULL);
GRANT UPDATE(title,income_type,monthly_income_won,savings_goal_won,assets_won,emergency_reserve_won,expense_total_won,expense_codes,expense_amounts,destination_name,destination_lon,destination_lat,max_commute_minutes,gu_codes,dong_codes,housing_codes,rent_limit_won,max_deposit_won,min_deposit_won,area_min_m2,area_max_m2,age_band,guest_imported_at) ON design.designs TO eh_r3_api;

-- F2 · D14 sql/10_f1_fix.sql · 같은 트랜잭션에서 적용
-- ① 적재 역할: 판본을 잠그는 트리거를 소유자 권한으로
ALTER FUNCTION ops.release_guard() SECURITY DEFINER;
ALTER TABLE ops.data_runs ADD COLUMN stage text CHECK(stage IN ('COLLECT','HANDLE','VALIDATE'));
CREATE UNIQUE INDEX one_active_run ON ops.data_runs(dataset,stage) NULLS NOT DISTINCT WHERE status IN ('QUEUED','RUNNING');
CREATE FUNCTION ops.run_final() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN IF OLD.status IN ('VERIFIED','FAILED') THEN RAISE EXCEPTION 'finished data run' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
CREATE TRIGGER run_final BEFORE UPDATE ON ops.data_runs FOR EACH ROW EXECUTE FUNCTION ops.run_final();
-- 승인·공개 시각은 적재자가 쓰지 못한다
REVOKE INSERT ON rag.sources,policy.youth_policies FROM eh_v08_loader;
GRANT INSERT(kind,title,uri,edition,digest,effective_on,valid_until) ON rag.sources TO eh_v08_loader;

-- ② 인증: 가입과 동의를 한 트랜잭션에서. 회원 상태 트리거가 ops를 읽으므로 소유자 권한으로 실행
ALTER FUNCTION auth.status_guard() SECURITY DEFINER;
GRANT SELECT,INSERT ON auth.user_consents TO eh_v08_identity;
CREATE POLICY identity_flow ON auth.user_consents TO eh_v08_identity USING(true);
ALTER TABLE auth.users ADD COLUMN age_band text CHECK(age_band IN ('19-24','25-29','30-34','35-39','40+')), ADD COLUMN employment_type text;
ALTER TABLE auth.users ADD CHECK(status<>'DELETED' OR (age_band IS NULL AND employment_type IS NULL));
GRANT SELECT(age_band,employment_type) ON auth.users TO eh_r3_api;
GRANT UPDATE(age_band,employment_type) ON auth.users TO eh_v08_identity;

-- ③ 탈퇴·정지 회원: 권한을 없애는 변경만 허용
-- auth.active_write 본문에 반영
-- 외부 정리(파일·카카오)가 끝나기 전에는 파기하지 않고 미룬다. 회원 표의 행을 회원 잠금보다 먼저 잠가 교착을 없앤다.
-- ADR-47 잠금·파기 조건은 위 auth.erase_one 본문에 직접 통합.
-- ④ 계약 문서
GRANT DELETE ON contract.contract_documents TO eh_v08_document;               -- 파일을 지운 뒤 행 삭제(번호 검출·만료·탈퇴)
CREATE POLICY doc_flow ON contract.contracts FOR SELECT TO eh_v08_document USING(true);
ALTER TABLE contract.contract_documents ADD COLUMN lease_type text CHECK(lease_type IN ('MONTHLY','JEONSE')), ADD COLUMN review_expires_at timestamptz, ADD COLUMN field_evidence jsonb, ADD COLUMN item_id uuid;
ALTER TABLE contract.contracts ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK(version>0), ADD COLUMN lease_type text CHECK(lease_type IN ('MONTHLY','JEONSE')), ADD COLUMN dong text REFERENCES ref.admin_dongs;
ALTER TABLE contract.contract_clauses ADD COLUMN contract_version integer, ADD COLUMN title text, ADD COLUMN check_points text[] NOT NULL DEFAULT '{}', ADD COLUMN standard_difference text, ADD COLUMN data_status text;
GRANT SELECT(contract_id,user_id,version,lease_type,deposit_won,rent_won,management_won,start_date,end_date,payment_day) ON contract.contracts TO eh_v08_document;
GRANT UPDATE(lease_type,review_expires_at,field_evidence) ON contract.contract_documents TO eh_v08_document;
GRANT UPDATE(lease_type,deposit_won,rent_won,management_won,start_date,end_date,payment_day) ON contract.contract_documents TO eh_r3_api;
GRANT INSERT(item_id) ON contract.contract_documents TO eh_r3_api;
GRANT INSERT(user_id,contract_id,contract_version,analysis_version,ordinal,safe_text) ON contract.contract_clauses TO eh_r3_api;
REVOKE SELECT ON contract.ocr_pages FROM eh_r3_api;
GRANT SELECT(document_id,user_id,page_no,updated_at) ON contract.ocr_pages TO eh_r3_api;
CREATE TRIGGER document_item BEFORE INSERT ON contract.contract_documents FOR EACH ROW EXECUTE FUNCTION contract.check_link();
-- 번호류는 오탐 예외를 허용하지 않는다. 이름·주소·서명·도장만 가능(코드명은 팀 확인)
ALTER TABLE contract.masking_reviews ADD CONSTRAINT number_never_false CHECK(false_positive IS NOT TRUE OR kind IN ('NAME','ADDRESS','SIGNATURE','SEAL'));
-- 쪽이 추가·교정되면 그 쪽 검출만 지우고 나머지 미해결 검출은 새 버전으로 옮긴다
-- contract.on_edit 본문에 반영
-- contract.approval_check 본문에 반영

-- ⑤ 대화
ALTER TABLE chat.sessions ADD COLUMN contract_id uuid, ADD COLUMN field_states jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(field_states)='object'), ADD COLUMN question_key text;
ALTER TABLE chat.sessions ADD FOREIGN KEY(user_id,contract_id) REFERENCES contract.contracts(user_id,contract_id) ON DELETE SET NULL(contract_id);
ALTER TABLE chat.messages ADD COLUMN citation_ids uuid[] NOT NULL DEFAULT '{}';

-- ⑥ 방문
ALTER TABLE life.visits ADD COLUMN version integer NOT NULL DEFAULT 1, ADD COLUMN admin_dong_id text REFERENCES ref.admin_dongs, ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE life.visit_checks ADD COLUMN check_id uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE, ADD COLUMN category text, ADD COLUMN stage text CHECK(stage IN ('BEFORE','DURING','AFTER')), ADD COLUMN version integer NOT NULL DEFAULT 1;
ALTER TABLE life.visit_checks ADD CHECK(status IN ('CONFIRMED','NEEDS_REVIEW','UNCONFIRMED'));

-- ⑦ 알림
ALTER TABLE life.notification_rules ADD COLUMN threshold_pct numeric CHECK(threshold_pct>0), ADD COLUMN housing_codes text[];
ALTER TABLE life.notification_rules ADD CHECK(kind IN ('RENT_DUE','CONTRACT_RENEWAL','POLICY_DEADLINE','DOCUMENT_DUE','VISIT','MOVING','PRICE_WATCH','CONTRACT_EXPIRY','CUSTOM'));
ALTER TABLE life.notification_rules ADD CHECK(repeat_rule IS DISTINCT FROM 'MONTHLY' OR day_of_month IS NOT NULL), ADD CHECK((kind='PRICE_WATCH')=(threshold_pct IS NOT NULL));
ALTER TABLE life.notifications ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
CREATE FUNCTION life.cancel_unsent() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN DELETE FROM life.notifications WHERE rule_id=OLD.rule_id AND sent_at IS NULL; RETURN OLD; END $$;
CREATE TRIGGER cancel_unsent BEFORE DELETE ON life.notification_rules FOR EACH ROW EXECUTE FUNCTION life.cancel_unsent();
-- 같은 기기를 다른 회원이 쓰면 이전 연결을 지우고 새로 잇는다
CREATE FUNCTION life.register_device(p_platform text,p_hash text,p_cipher bytea) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE u uuid:=auth.actor(); id uuid;
BEGIN
 IF u IS NULL THEN RAISE EXCEPTION 'access denied' USING ERRCODE='42501'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(p_hash,0));
 DELETE FROM life.push_devices WHERE token_hash=p_hash AND user_id<>u;
 INSERT INTO life.push_devices(user_id,platform,token_hash,token_cipher) VALUES(u,p_platform,p_hash,p_cipher)
 ON CONFLICT(token_hash) DO UPDATE SET platform=excluded.platform,token_cipher=excluded.token_cipher,revoked_at=NULL RETURNING device_id INTO id;
 RETURN id;
END $$;
-- 예약 시각이 된 알림을 만들고 보내는 역할
GRANT USAGE ON SCHEMA life,auth TO eh_v08_notifier; GRANT EXECUTE ON FUNCTION auth.actor() TO eh_v08_notifier;
GRANT SELECT(user_id,status) ON auth.users TO eh_v08_notifier;
CREATE POLICY notify_flow ON auth.users FOR SELECT TO eh_v08_notifier USING(true);
GRANT SELECT,UPDATE(next_at,enabled) ON life.notification_rules TO eh_v08_notifier;
GRANT SELECT(notification_id,user_id,rule_id,kind,title,body,due_at,sent_at),INSERT(user_id,rule_id,kind,title,body,due_at),UPDATE(sent_at) ON life.notifications TO eh_v08_notifier;
GRANT SELECT(device_id,user_id,platform,token_cipher,revoked_at),UPDATE(revoked_at) ON life.push_devices TO eh_v08_notifier;
CREATE POLICY notify_flow ON life.notification_rules TO eh_v08_notifier USING(true);
CREATE POLICY notify_flow ON life.notifications TO eh_v08_notifier USING(true);
CREATE POLICY notify_flow ON life.push_devices TO eh_v08_notifier USING(true);

-- ⑧ 정책
ALTER TABLE policy.youth_policies ADD COLUMN category text, ADD COLUMN region_scope text CHECK(region_scope IN ('SEOUL_COMMON','DISTRICT'));
ALTER TABLE policy.policy_eligibility ADD COLUMN group_no integer NOT NULL DEFAULT 1 CHECK(group_no>0), ADD COLUMN question_prompt text, ADD COLUMN answer_type text, ADD COLUMN options jsonb;
COMMENT ON COLUMN policy.policy_eligibility.group_no IS '팀 확인 필요 · 같은 번호끼리는 모두 만족(AND), 번호가 다르면 하나만 만족(OR)';
GRANT INSERT(policy_key,version,title,summary,region_codes,opens_on,closes_on,apply_url,required_docs,source_uri,category,region_scope) ON policy.youth_policies TO eh_v08_loader;
CREATE OR REPLACE VIEW policy.published AS SELECT * FROM policy.youth_policies WHERE published_at<=now();
CREATE OR REPLACE VIEW policy.conditions AS SELECT c.* FROM policy.policy_eligibility c JOIN policy.published p USING(policy_id);
REVOKE SELECT ON policy.youth_policies,policy.policy_eligibility FROM eh_r3_api;
GRANT SELECT ON policy.published,policy.conditions TO eh_r3_api;

-- ⑨ 모델이 읽는 자료(개인정보 없음)
CREATE VIEW core.active_boundaries AS SELECT b.* FROM ref.boundaries b JOIN ops.data_releases d USING(release_id) WHERE d.active;
CREATE VIEW core.active_dong_links AS SELECT l.release_id,l.dong,l.legal_code,g.name AS legal_name FROM ref.dong_links l JOIN ops.data_releases d USING(release_id) JOIN ref.legal_dongs g USING(legal_code) WHERE d.active;
GRANT USAGE ON SCHEMA ref TO eh_v08_model;
GRANT SELECT ON core.active_boundaries,core.active_dong_links TO eh_v08_model,eh_r3_api;
GRANT SELECT ON core.interest_rates,ref.lifestyle_presets,ref.facility_catalog,ref.admin_dongs,ref.housing_types TO eh_v08_model;

-- ⑩ 설계 목록 정렬용 시각
ALTER TABLE design.designs ADD COLUMN created_at timestamptz NOT NULL DEFAULT now(), ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
CREATE FUNCTION design.touch() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN NEW.updated_at:=clock_timestamp(); RETURN NEW; END $$;
CREATE TRIGGER touch BEFORE UPDATE ON design.designs FOR EACH ROW EXECUTE FUNCTION design.touch();
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA ops,life,design,contract,auth FROM PUBLIC;
GRANT EXECUTE ON FUNCTION life.register_device(text,text,bytea) TO eh_r3_api;

COMMENT ON COLUMN auth.users.age_band IS '팀 확인 필요 · 회원 연령대 코드 제안';
COMMENT ON COLUMN contract.masking_reviews.kind IS '팀 확인 필요 · 이름/주소/서명/도장만 오탐 허용, 그 외 기본 거절';
-- 탈퇴 접수 이후 API가 회원 기본 정보도 조회하지 못하도록 제한
CREATE POLICY api_active_only ON auth.users AS RESTRICTIVE FOR SELECT TO eh_r3_api USING(status='ACTIVE');
-- 미해제 연결을 행 삭제로 숨기지 않는다. 해제 완료 후 최종 파기는 소유자 함수가 수행한다.
REVOKE DELETE ON auth.social_accounts FROM eh_v08_identity;
-- 활성 회원은 기존 문서 삭제 API를 유지한다. 탈퇴 접수 후에는 문서 역할로만 정리한다.

-- ADR-48. Database acknowledgement only. External storage must be deleted first.
CREATE FUNCTION contract.confirm_file_deleted(p_doc uuid,p_expected_key text) RETURNS timestamptz
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE d contract.contract_documents; done_at timestamptz;
BEGIN
 SELECT * INTO STRICT d FROM contract.contract_documents WHERE document_id=p_doc FOR UPDATE;
 IF d.file_deleted_at IS NOT NULL THEN RETURN d.file_deleted_at; END IF;
 IF p_expected_key IS NULL OR p_expected_key IS DISTINCT FROM d.object_key THEN RAISE EXCEPTION 'object mismatch' USING ERRCODE='23514'; END IF;
 IF d.approved_at IS NULL AND d.processing_state<>'FAILED'
  AND EXISTS(SELECT FROM contract.masking_reviews WHERE document_id=p_doc AND kind NOT IN ('NAME','ADDRESS','SIGNATURE','SEAL'))
  AND EXISTS(SELECT FROM auth.users WHERE user_id=d.user_id AND status='ACTIVE') THEN
  UPDATE contract.contract_documents SET processing_state='FAILED',error_code='NUMBER_DETECTED' WHERE document_id=p_doc;
 END IF;
 DELETE FROM contract.ocr_pages WHERE document_id=p_doc;
 UPDATE contract.contract_documents SET object_key=NULL,file_deleted_at=clock_timestamp() WHERE document_id=p_doc RETURNING file_deleted_at INTO STRICT done_at;
 RETURN done_at;
END $$;
CREATE FUNCTION contract.require_file_cleanup() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF OLD.file_deleted_at IS NULL THEN RAISE EXCEPTION 'confirm file removal first' USING ERRCODE='23514'; END IF;
 RETURN OLD;
END $$;
CREATE TRIGGER keep_file_key BEFORE DELETE ON contract.contract_documents FOR EACH ROW EXECUTE FUNCTION contract.require_file_cleanup();
CREATE VIEW contract.file_cleanup_queue WITH (security_barrier=true) AS
 SELECT d.document_id,d.object_key,d.user_id,
 CASE WHEN u.status='DELETING' THEN 'WITHDRAWAL'
      WHEN d.error_code='USER_DELETE' THEN 'USER_DELETE'
      WHEN num.detected THEN 'NUMBER'
      WHEN d.processing_state='FAILED' THEN 'READ_FAILURE'
      WHEN d.processing_state='EXTRACTED' THEN 'EXTRACTED'
      WHEN d.approved_at IS NULL THEN 'UNCONFIRMED' ELSE 'TTL' END AS reason,
 CASE WHEN u.status='DELETING' OR num.detected OR d.processing_state IN ('FAILED','EXTRACTED')
      THEN d.created_at
      WHEN d.approved_at IS NULL THEN least(d.expires_at,d.review_expires_at,d.created_at+interval '1 hour')
      ELSE least(d.expires_at,d.created_at+interval '24 hours') END AS due_at
 FROM contract.contract_documents d JOIN auth.users u USING(user_id)
 CROSS JOIN LATERAL (SELECT EXISTS(SELECT FROM contract.masking_reviews m WHERE m.document_id=d.document_id
 AND m.kind NOT IN ('NAME','ADDRESS','SIGNATURE','SEAL')) AS detected) num
 WHERE d.file_deleted_at IS NULL;
REVOKE ALL ON FUNCTION contract.confirm_file_deleted(uuid,text),contract.require_file_cleanup() FROM PUBLIC;
REVOKE ALL ON contract.file_cleanup_queue FROM PUBLIC;
GRANT SELECT ON contract.file_cleanup_queue TO eh_v08_document;
GRANT EXECUTE ON FUNCTION contract.confirm_file_deleted(uuid,text) TO eh_v08_document;
CREATE INDEX pending_files ON contract.contract_documents(expires_at) WHERE file_deleted_at IS NULL;
COMMENT ON COLUMN contract.contract_documents.file_deleted_at IS '외부 파일 부재 확인 후 OCR·위치 정리가 기록된 시각. 문서 행 삭제와 구분';

-- D16 API-075
CREATE FUNCTION contract.request_file_delete(p_doc uuid) RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE d contract.contract_documents;
BEGIN
 SELECT * INTO d FROM contract.contract_documents WHERE document_id=p_doc AND user_id=auth.actor() FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'no document' USING ERRCODE='42501'; END IF;
 PERFORM 1 FROM auth.users WHERE user_id=d.user_id AND status='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive' USING ERRCODE='42501'; END IF;
 IF d.file_deleted_at IS NULL AND d.error_code IS DISTINCT FROM 'USER_DELETE' THEN
  UPDATE contract.contract_documents SET error_code='USER_DELETE',
   processing_state=CASE WHEN processing_state='EXTRACTED' THEN processing_state ELSE 'FAILED' END
   WHERE document_id=p_doc;
 END IF;
 RETURN d.file_deleted_at IS NOT NULL;   -- true면 바로 행을 지워도 된다
END $$;
REVOKE ALL ON FUNCTION contract.request_file_delete(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION contract.request_file_delete(uuid) TO eh_r3_api;

-- ADR-48: registered data and temporary documents have different lifetimes.
CREATE FUNCTION contract.register_document(p_doc uuid,p_version integer,p_notify boolean DEFAULT false)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE u uuid:=auth.actor(); d contract.contract_documents; cid uuid; expected bigint; copied bigint;
BEGIN
 SELECT * INTO d FROM contract.contract_documents WHERE document_id=p_doc AND user_id=u FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'document unavailable' USING ERRCODE='42501'; END IF;
 PERFORM 1 FROM auth.users WHERE user_id=u AND status='ACTIVE' FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'inactive' USING ERRCODE='42501'; END IF;
 IF d.version IS DISTINCT FROM p_version OR d.approved_version IS DISTINCT FROM d.version
 OR d.approved_at IS NULL OR d.confirmed_at IS NULL OR d.processing_state<>'EXTRACTED'
 OR d.file_deleted_at IS NULL OR d.object_key IS NOT NULL OR d.error_code='USER_DELETE'
 OR clock_timestamp()>=d.created_at+interval '24 hours' THEN
  RAISE EXCEPTION 'not registerable' USING ERRCODE='23514';
 END IF;
 PERFORM 1 FROM contract.contract_clauses WHERE document_id=p_doc ORDER BY clause_id FOR UPDATE;
 SELECT count(*) INTO expected FROM contract.contract_clauses WHERE document_id=p_doc;
 INSERT INTO contract.contracts(user_id,item_id,notification_opt_in,lease_type,deposit_won,rent_won,
  management_won,start_date,end_date,payment_day,address_cipher)
 VALUES(u,d.item_id,coalesce(p_notify,false),d.lease_type,d.deposit_won,d.rent_won,
  d.management_won,d.start_date,d.end_date,d.payment_day,d.address_cipher)
 RETURNING contract_id INTO cid;
 INSERT INTO contract.contract_clauses(user_id,contract_id,contract_version,analysis_version,ordinal,
  safe_text,risk_level,explanation,evidence_ids,created_at,title,check_points,standard_difference,data_status)
 SELECT u,cid,1,c.analysis_version,c.ordinal,c.safe_text,c.risk_level,c.explanation,c.evidence_ids,
  c.created_at,c.title,c.check_points,c.standard_difference,c.data_status
 FROM contract.contract_clauses c WHERE c.document_id=p_doc AND c.user_id=u AND c.document_version=d.version;
 GET DIAGNOSTICS copied=ROW_COUNT;
 IF copied<>expected THEN RAISE EXCEPTION 'clause version mismatch' USING ERRCODE='23514'; END IF;
 DELETE FROM contract.contract_documents WHERE document_id=p_doc AND user_id=u;
 IF NOT FOUND THEN RAISE EXCEPTION 'document removal failed'; END IF;
 RETURN cid;
END $$;
REVOKE ALL ON FUNCTION contract.register_document(uuid,integer,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION contract.register_document(uuid,integer,boolean) TO eh_r3_api;
-- Keep manual entry. Disallow API writes linking temporary files directly.
CREATE POLICY register_insert ON contract.contracts AS RESTRICTIVE FOR INSERT TO eh_r3_api WITH CHECK(document_id IS NULL);
CREATE POLICY register_update ON contract.contracts AS RESTRICTIVE FOR UPDATE TO eh_r3_api USING(true) WITH CHECK(document_id IS NULL);
CREATE POLICY temporary_lifetime ON contract.contract_documents AS RESTRICTIVE FOR SELECT TO eh_r3_api
 USING(created_at+interval '24 hours'>clock_timestamp() AND error_code IS DISTINCT FROM 'USER_DELETE');
CREATE POLICY temporary_clauses ON contract.contract_clauses AS RESTRICTIVE FOR SELECT TO eh_r3_api
 USING(document_id IS NULL OR EXISTS(SELECT FROM contract.contract_documents d WHERE d.document_id=contract_clauses.document_id));
CREATE POLICY temporary_ocr ON contract.ocr_pages AS RESTRICTIVE FOR SELECT TO eh_r3_api
 USING(EXISTS(SELECT FROM contract.contract_documents d WHERE d.document_id=ocr_pages.document_id));
CREATE POLICY temporary_reviews ON contract.masking_reviews AS RESTRICTIVE FOR SELECT TO eh_r3_api
 USING(EXISTS(SELECT FROM contract.contract_documents d WHERE d.document_id=masking_reviews.document_id));
CREATE INDEX document_expiry ON contract.contract_documents(created_at,document_id) WHERE file_deleted_at IS NOT NULL;
CREATE FUNCTION contract.expire_documents(p_limit integer DEFAULT 100)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE n integer;
BEGIN
 IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 1000 THEN RAISE EXCEPTION 'batch size' USING ERRCODE='22023'; END IF;
 WITH due AS (
  SELECT d.document_id FROM contract.contract_documents d
  WHERE d.file_deleted_at IS NOT NULL AND (d.error_code='USER_DELETE' OR d.created_at<=statement_timestamp()-interval '24 hours')
  ORDER BY d.created_at,d.document_id LIMIT p_limit FOR UPDATE SKIP LOCKED
 )
 DELETE FROM contract.contract_documents d USING due WHERE d.document_id=due.document_id;
 GET DIAGNOSTICS n=ROW_COUNT;
 RETURN n;
END $$;
REVOKE ALL ON FUNCTION contract.expire_documents(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION contract.expire_documents(integer) TO eh_v08_document;

-- Verify before commit
DO $$ DECLARE n int; BEGIN
 IF (SELECT count(*) FROM pg_class c JOIN pg_namespace s ON c.relnamespace=s.oid WHERE s.nspname IN ('auth','ref','ops','design','reco','core','chat','life','contract','policy','rag') AND c.relkind IN ('r','p'))<>53 THEN RAISE EXCEPTION 'expected 53 tables'; END IF;
 IF (SELECT count(*) FROM pg_constraint c JOIN pg_namespace s ON c.connamespace=s.oid WHERE s.nspname IN ('auth','ref','ops','design','reco','core','chat','life','contract','policy','rag') AND contype='f')<>85 THEN RAISE EXCEPTION 'expected 85 FKs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='auth.users'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['user_id','nickname','email','status','created_at','password_hash','birth_year','phone_cipher','age_band','employment_type'] THEN RAISE EXCEPTION 'column mismatch auth.users'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.admin_dongs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['dong','name','gu','gu_code'] THEN RAISE EXCEPTION 'column mismatch ref.admin_dongs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ops.data_releases'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['release_id','version_tag','manifest','verified_at','active','rent_reference_date','rent_policy_ref','rent_approved_at','include_estimated','include_unconfirmed'] THEN RAISE EXCEPTION 'column mismatch ops.data_releases'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ops.release_dongs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['release_id','dong'] THEN RAISE EXCEPTION 'column mismatch ops.release_dongs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.housing_types'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['code'] THEN RAISE EXCEPTION 'column mismatch ref.housing_types'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.facility_catalog'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['catalog_version','code','group_code'] THEN RAISE EXCEPTION 'column mismatch ref.facility_catalog'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='design.designs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['design_id','user_id','draft_version','title','income_type','monthly_income_won','savings_goal_won','assets_won','emergency_reserve_won','expense_total_won','expense_codes','expense_amounts','destination_name','destination_lon','destination_lat','max_commute_minutes','gu_codes','dong_codes','housing_codes','rent_limit_won','max_deposit_won','min_deposit_won','area_min_m2','area_max_m2','age_band','guest_imported_at','created_at','updated_at'] THEN RAISE EXCEPTION 'column mismatch design.designs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='design.design_results'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['calculation_id','design_id','draft_version','income_type','calculated_deposit_limit_won','initial_cost_won','before_savings_won','after_savings_won','shortfall_won','monthly_income_won','savings_goal_won','assets_won','emergency_reserve_won','expense_mode','total_input_won','calculated_rent_limit_won','formula_version','created_at','market_state','monthly_rent_q2_won','market_sample_count','market_release_id','precheck_method'] THEN RAISE EXCEPTION 'column mismatch design.design_results'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='design.expense_items'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['calculation_id','expense_mode','category','monthly_won'] THEN RAISE EXCEPTION 'column mismatch design.expense_items'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='design.design_revisions'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['revision_id','design_id','calculation_id','revision_no','monthly_expenses_total_won','age_band','destination_name','preferred_dongs','min_deposit_won','max_deposit_won','rent_limit_won','housing_types','area_min_m2','area_max_m2','longitude','latitude','commute_limit_min','confirmed_at','selected_gu_codes','selected_dong_codes'] THEN RAISE EXCEPTION 'column mismatch design.design_revisions'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.lifestyle_presets'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['preset_version','lifestyle_type','catalog_version','rule_version','source_mode','group_weights','facility_weights','approved_by','approved_at'] THEN RAISE EXCEPTION 'column mismatch ref.lifestyle_presets'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='design.preference_inputs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['input_id','design_id','draft_version','housing_cost_rank','commute_rank','facility_rank','first_ranks','lifestyle_keywords','evidence_message_ids','input_confirmed_at','review_state','inferred_lifestyle_type','model_version','inferred_at','inferred_description','rationale','final_lifestyle_type','final_description','reviewed_at','user_overridden','created_at','error_code','missing_fields'] THEN RAISE EXCEPTION 'column mismatch design.preference_inputs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='design.preference_weights'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['weight_id','revision_id','input_id','version','housing_cost_weight','commute_weight','facility_weight','lifestyle_type','preset_version','classifier_version','facility_weights','rule_version','catalog_version'] THEN RAISE EXCEPTION 'column mismatch design.preference_weights'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='reco.runs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['run_id','user_id','design_id','revision_id','weight_id','release_id','idempotency_key','model_version','score_version','representative_method_version','commute_method_version','commute_reference_time','source_mode','market_state','monthly_rent_q2_won','market_sample_count','created_at','pinned_at'] THEN RAISE EXCEPTION 'column mismatch reco.runs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ops.jobs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['job_id','run_id','job_type','resource_id','warning_code','missing_reason','attempt','retry_of','status','stage','progress','worker_id','claim_id','lease_expires_at','error_code','created_at','available_at','started_at','completed_at'] THEN RAISE EXCEPTION 'column mismatch ops.jobs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='reco.candidates'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['item_id','job_id','run_id','release_id','dong','evaluation_status','total_rank','total_score','housing_score','commute_score','facility_score','avg_minutes','within_limits','details'] THEN RAISE EXCEPTION 'column mismatch reco.candidates'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='reco.items'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['job_id','item_id','region_scope','list_type','list_rank'] THEN RAISE EXCEPTION 'column mismatch reco.items'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='reco.points'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['item_id','point_no','longitude','latitude','point_weight','station_name','access_method','calculation_status','data_status','trade_count','commute_minutes'] THEN RAISE EXCEPTION 'column mismatch reco.points'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='auth.actor_bindings'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['db_login','user_id'] THEN RAISE EXCEPTION 'column mismatch auth.actor_bindings'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='auth.refresh_sessions'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['session_id','user_id','token_hash','issued_at','expires_at','revoked_at','rotated_from'] THEN RAISE EXCEPTION 'column mismatch auth.refresh_sessions'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='auth.social_accounts'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['social_id','user_id','provider','provider_subject','linked_at','unlink_requested_at','unlinked_at'] THEN RAISE EXCEPTION 'column mismatch auth.social_accounts'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='auth.user_consents'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['consent_id','user_id','purpose','policy_version','granted_at','revoked_at'] THEN RAISE EXCEPTION 'column mismatch auth.user_consents'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='auth.policy_profiles'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['user_id','consent_id','applicant_homeless_scope','spouse_homeless_scope','householder_status','marital_status','applicant_income_band','couple_income_band','confirmed_at','reconfirm_at'] THEN RAISE EXCEPTION 'column mismatch auth.policy_profiles'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='auth.auth_challenges'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['challenge_id','user_id','purpose','state_hash','provider_subject','redirect_uri','pending_cipher','issued_at','expires_at','consumed_at'] THEN RAISE EXCEPTION 'column mismatch auth.auth_challenges'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='chat.sessions'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['session_id','user_id','design_id','kind','step','context_version','title','created_at','updated_at','contract_id','field_states','question_key'] THEN RAISE EXCEPTION 'column mismatch chat.sessions'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='chat.messages'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['message_id','user_id','session_id','seq','speaker','safe_text','client_key','created_at','citation_ids'] THEN RAISE EXCEPTION 'column mismatch chat.messages'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.boundaries'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['release_id','dong','geom_wkb','srid'] THEN RAISE EXCEPTION 'column mismatch ref.boundaries'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.dong_links'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['release_id','dong','legal_code'] THEN RAISE EXCEPTION 'column mismatch ref.dong_links'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.legal_dongs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['legal_code','name','gu_code'] THEN RAISE EXCEPTION 'column mismatch ref.legal_dongs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ref.parcels'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['parcel_id','pnu','legal_code','quality','lon','lat'] THEN RAISE EXCEPTION 'column mismatch ref.parcels'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='core.building_parcels'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['building_id','parcel_id','is_main'] THEN RAISE EXCEPTION 'column mismatch core.building_parcels'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='core.buildings'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['building_id','source_key','name','road_address','built_year','coordinate_source','lon','lat'] THEN RAISE EXCEPTION 'column mismatch core.buildings'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='core.facilities'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['release_id','source_key','name','dong','address','source_code','catalog_version','code','lon','lat'] THEN RAISE EXCEPTION 'column mismatch core.facilities'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='core.rent_assignments'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['release_id','trade_id','legal_code','dong','parcel_id','method','quality'] THEN RAISE EXCEPTION 'column mismatch core.rent_assignments'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='core.rent_transactions'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['trade_id','source_key','source_version','legal_code','sigungu_code','legal_dong_name','legal_match_status','housing_code','contract_date','lease_kind','rent_type','deposit_won','rent_won','exclusive_area_m2','gross_floor_area_m2','floor_no','cancellation_status','cancelled_at'] THEN RAISE EXCEPTION 'column mismatch core.rent_transactions'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='core.transit_stops'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['release_id','source_key','name','dong','address','stop_type','line_name','lon','lat'] THEN RAISE EXCEPTION 'column mismatch core.transit_stops'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='core.interest_rates'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['source','rate_code','as_of','rate_pct','source_version'] THEN RAISE EXCEPTION 'column mismatch core.interest_rates'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='ops.data_runs'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['data_run_id','release_id','dataset','manifest_uri','checksum','retry_of','status','accepted_rows','rejected_rows','error_code','created_at','finished_at','stage'] THEN RAISE EXCEPTION 'column mismatch ops.data_runs'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='contract.contract_documents'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['document_id','user_id','version','object_key','file_digest','created_at','expires_at','mask_state','approved_version','approved_at','confirmed_at','processing_id','processing_state','error_code','deposit_won','rent_won','management_won','start_date','end_date','payment_day','address_cipher','file_deleted_at','lease_type','review_expires_at','field_evidence','item_id'] THEN RAISE EXCEPTION 'column mismatch contract.contract_documents'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='contract.ocr_pages'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['document_id','user_id','page_no','ocr_cipher','corrected_cipher','updated_at'] THEN RAISE EXCEPTION 'column mismatch contract.ocr_pages'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='contract.masking_reviews'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['review_id','document_id','user_id','version','page_no','kind','bbox','false_positive','reviewed_at'] THEN RAISE EXCEPTION 'column mismatch contract.masking_reviews'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='contract.contracts'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['contract_id','user_id','document_id','item_id','notification_opt_in','created_at','deposit_won','rent_won','management_won','start_date','end_date','payment_day','address_cipher','version','lease_type','dong'] THEN RAISE EXCEPTION 'column mismatch contract.contracts'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='contract.contract_clauses'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['clause_id','user_id','document_id','document_version','contract_id','analysis_version','ordinal','safe_text','risk_level','explanation','evidence_ids','created_at','contract_version','title','check_points','standard_difference','data_status'] THEN RAISE EXCEPTION 'column mismatch contract.contract_clauses'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='rag.sources'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['source_id','kind','title','uri','edition','digest','effective_on','valid_until','approved_at'] THEN RAISE EXCEPTION 'column mismatch rag.sources'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='rag.legal_chunks'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['chunk_id','source_id','ordinal','locator','body','embedding','model_version','dimensions'] THEN RAISE EXCEPTION 'column mismatch rag.legal_chunks'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='policy.youth_policies'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['policy_id','policy_key','version','title','summary','region_codes','opens_on','closes_on','apply_url','required_docs','source_uri','published_at','category','region_scope'] THEN RAISE EXCEPTION 'column mismatch policy.youth_policies'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='policy.policy_eligibility'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['condition_id','policy_id','field_code','operator','operands','description','locator','group_no','question_prompt','answer_type','options'] THEN RAISE EXCEPTION 'column mismatch policy.policy_eligibility'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='life.policy_bookmarks'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['user_id','policy_id','saved_at'] THEN RAISE EXCEPTION 'column mismatch life.policy_bookmarks'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='life.visits'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['visit_id','user_id','item_id','title','address_cipher','scheduled_at','template_version','memo','version','admin_dong_id','created_at'] THEN RAISE EXCEPTION 'column mismatch life.visits'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='life.visit_checks'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['visit_id','user_id','code','label','status','note','checked_at','check_id','category','stage','version'] THEN RAISE EXCEPTION 'column mismatch life.visit_checks'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='life.notification_rules'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['rule_id','user_id','kind','contract_id','policy_id','dong','title','next_at','repeat_rule','day_of_month','version','event_id','lead_days','enabled','threshold_pct','housing_codes'] THEN RAISE EXCEPTION 'column mismatch life.notification_rules'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='life.notifications'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['notification_id','user_id','rule_id','kind','title','body','due_at','sent_at','read_at','paid_at','created_at'] THEN RAISE EXCEPTION 'column mismatch life.notifications'; END IF;
 IF (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute WHERE attrelid='life.push_devices'::regclass AND attnum>0 AND NOT attisdropped) IS DISTINCT FROM ARRAY['device_id','user_id','platform','token_hash','token_cipher','registered_at','revoked_at'] THEN RAISE EXCEPTION 'column mismatch life.push_devices'; END IF;
 IF has_column_privilege('eh_r3_api','auth.users','password_hash','SELECT') OR has_table_privilege('eh_v08_model','auth.users','SELECT') OR has_table_privilege('eh_v08_model','core.facilities','INSERT') OR NOT has_table_privilege('eh_v08_model','core.active_facilities','SELECT') THEN RAISE EXCEPTION 'role mismatch'; END IF;
 IF to_regrole('eh_v08_notifier') IS NULL OR NOT has_column_privilege('eh_v08_notifier','life.notifications','sent_at','UPDATE')
 OR has_column_privilege('eh_r3_api','contract.ocr_pages','ocr_cipher','SELECT')
 OR has_column_privilege('eh_v08_loader','policy.youth_policies','published_at','INSERT')
 OR NOT has_table_privilege('eh_v08_model','core.active_boundaries','SELECT')
 OR NOT has_table_privilege('eh_v08_document','contract.contract_documents','DELETE')
 THEN RAISE EXCEPTION 'F2 role mismatch'; END IF;
 IF EXISTS (SELECT FROM pg_constraint c JOIN pg_namespace s ON c.connamespace=s.oid
 CROSS JOIN LATERAL unnest(c.conkey) AS k(attnum) JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.attnum
 WHERE c.contype='p' AND s.nspname IN ('auth','ref','ops','design','reco','core','chat','life','contract','policy','rag') AND NOT a.attnotnull)
 THEN RAISE EXCEPTION 'nullable primary key'; END IF;
 IF has_function_privilege('eh_r3_api','contract.confirm_file_deleted(uuid,text)','EXECUTE')
 OR NOT has_function_privilege('eh_v08_document','contract.confirm_file_deleted(uuid,text)','EXECUTE')
 OR has_table_privilege('eh_r3_api','contract.file_cleanup_queue','SELECT') THEN RAISE EXCEPTION 'file cleanup grants'; END IF;
 IF NOT has_function_privilege('eh_r3_api','contract.register_document(uuid,integer,boolean)','EXECUTE')
 OR NOT has_function_privilege('eh_r3_api','contract.request_file_delete(uuid)','EXECUTE')
 OR NOT has_function_privilege('eh_v08_document','contract.expire_documents(integer)','EXECUTE')
 OR has_function_privilege('eh_r3_api','contract.expire_documents(integer)','EXECUTE')
 OR has_function_privilege('eh_v08_model','contract.register_document(uuid,integer,boolean)','EXECUTE')
 THEN RAISE EXCEPTION 'delivery role mismatch'; END IF;
 IF has_column_privilege('eh_v08_loader','ops.data_releases','rent_approved_at','INSERT')
 OR has_column_privilege('eh_v08_loader','ops.data_releases','include_unconfirmed','UPDATE')
 OR has_table_privilege('eh_v08_model','core.rent_transactions','SELECT')
 OR NOT has_table_privilege('eh_v08_model','core.active_trades','SELECT')
 OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='core.rent_assignments'::regclass AND tgname='rent_link' AND tgenabled='O')
 OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='core.rent_transactions'::regclass AND tgname='rent_append_only' AND tgenabled='O')
 THEN RAISE EXCEPTION 'B2 rent grant or guard mismatch'; END IF;
 IF NOT has_table_privilege('eh_v08_model','core.recommendation_trades','SELECT')
 OR has_table_privilege('eh_v08_model','core.recommendation_trades','INSERT')
 OR NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid='ops.data_releases'::regclass AND tgname='rent_seal' AND tgenabled='O')
 OR strpos(pg_get_functiondef('core.check_rent_seal()'::regprocedure),'mixed source versions in one contract month')=0
 OR strpos(pg_get_functiondef('core.check_rent_seal()'::regprocedure),'seal requires read committed')=0
 OR strpos(pg_get_functiondef('core.check_rent_link()'::regprocedure),'l.name=t.legal_dong_name')=0
 THEN RAISE EXCEPTION 'B3 deployment mismatch'; END IF;
 RAISE NOTICE '53 tables / 544 columns / 85 foreign keys';
END $$;

DO $empty$
DECLARE tbl record; populated boolean;
BEGIN
 FOR tbl IN SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
 WHERE n.nspname IN ('auth','ref','ops','design','reco','core','chat','life','contract','policy','rag') AND c.relkind IN ('r','p')
 LOOP
  EXECUTE format('SELECT EXISTS(SELECT 1 FROM %I.%I)',tbl.nspname,tbl.relname) INTO populated;
  IF populated THEN RAISE EXCEPTION 'Unexpected seed rows in %.%',tbl.nspname,tbl.relname; END IF;
 END LOOP;
END;
$empty$;
COMMIT;
