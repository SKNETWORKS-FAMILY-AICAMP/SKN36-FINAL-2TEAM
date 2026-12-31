-- Run with psql only against the isolated V08 integration database.
-- Apply v08_reference_fixture.sql and run test_v08_report_workflow with no active release first.
\set ON_ERROR_STOP on
BEGIN;

INSERT INTO ops.data_releases(version_tag,manifest,rent_reference_date,rent_policy_ref,rent_approved_at)
VALUES ('v08-api-200-approved',
 jsonb_build_object('source_mode','MOCK','rent_coverage',jsonb_build_object(
 'complete',true,'period_start',timezone('Asia/Seoul',now())::date-400,
 'period_end',timezone('Asia/Seoul',now())::date),
 'recommendation_runtime',jsonb_build_object('model_version','v08-api-200-mock','score_version','v08-api-200-mock',
 'representative_method_version','v08-api-200-mock','commute_method_version','v08-api-200-mock')),
 timezone('Asia/Seoul',now())::date,'synthetic test approval',now()) RETURNING release_id \gset

INSERT INTO ops.release_dongs(release_id,dong) VALUES (:release_id,'1111051500');
INSERT INTO ref.legal_dongs(legal_code,name,gu_code) VALUES ('1111010100','합성동','11110');
INSERT INTO ref.dong_links(release_id,dong,legal_code) VALUES (:release_id,'1111051500','1111010100');
WITH rows AS (
 INSERT INTO core.rent_transactions(source_key,source_version,legal_code,sigungu_code,legal_dong_name,legal_match_status,
  housing_code,contract_date,lease_kind,rent_type,deposit_won,rent_won,exclusive_area_m2,cancellation_status)
 SELECT 'v08-api-200-approved-'||n,'1','1111010100','11110','합성동','MATCHED','APARTMENT',
  timezone('Asia/Seoul',now())::date-7,'NEW','MONTHLY_RENT',5000000,400000,25,'NOT_CANCELLED'
 FROM generate_series(1,35) n RETURNING trade_id
)
INSERT INTO core.rent_assignments(release_id,trade_id,legal_code,dong,method,quality)
SELECT :release_id,trade_id,'1111010100','1111051500','synthetic','CONFIRMED' FROM rows;
UPDATE ops.data_releases SET verified_at=now() WHERE release_id=:release_id;
SELECT ops.activate(:release_id);

INSERT INTO ref.facility_catalog(catalog_version,code,group_code)
SELECT 'v08-api-200-mock', code, 'health'
FROM unnest(ARRAY['study_cafe','bookstore','academy','hospital','pharmacy','fitness','mart','laundry',
 'convenience_store','entertainment','restaurant','cafe','animal_hospital','gas_station']) code;
INSERT INTO ref.lifestyle_presets(preset_version,lifestyle_type,catalog_version,rule_version,source_mode,group_weights,facility_weights)
SELECT 'v08-api-200-mock', kind::ref.lifestyle, 'v08-api-200-mock', 'v08-api-200-mock', 'MOCK',
 '{"education":0,"health":1,"convenience":0,"leisure":0,"food":0,"pet":0,"vehicle":0}', weights
FROM unnest(ARRAY['growth','health','convenience','leisure','food','pet','vehicle','balanced','home','rest']) kind
CROSS JOIN (SELECT jsonb_object_agg(code,CASE WHEN code='hospital' THEN 1 ELSE 0 END) AS weights
 FROM ref.facility_catalog WHERE catalog_version='v08-api-200-mock') preset;
SELECT job.user_id,job.revision_id,d.design_id,d.draft_version,s.provider_subject
FROM ops.api_report_jobs job JOIN design.design_revisions v USING(revision_id)
JOIN design.designs d USING(design_id) JOIN auth.social_accounts s ON s.user_id=job.user_id
WHERE job.status='SUCCEEDED' AND job.title='합성 보고서'
ORDER BY job.created_at DESC LIMIT 1 \gset
INSERT INTO design.preference_inputs(design_id,draft_version,housing_cost_rank,commute_rank,facility_rank)
VALUES (:'design_id',:draft_version,1,2,3) RETURNING input_id \gset
UPDATE design.preference_inputs SET review_state='READY',lifestyle_keywords=ARRAY['공원'],evidence_message_ids=ARRAY[gen_random_uuid()]
WHERE input_id=:'input_id';
UPDATE design.preference_inputs SET review_state='INFERRED',inferred_lifestyle_type='health',
 model_version='v08-api-200-mock',inferred_description='공원 선호',rationale='합성 결과'
WHERE input_id=:'input_id';
UPDATE design.preference_inputs SET review_state='CONFIRMED',final_lifestyle_type='health', final_description='공원 선호'
WHERE input_id=:'input_id';
INSERT INTO design.preference_weights(revision_id,input_id,version,housing_cost_weight,commute_weight,facility_weight,
 lifestyle_type,preset_version,classifier_version,facility_weights,rule_version,catalog_version)
SELECT :'revision_id',:'input_id',1,0.45,0.35,0.20,lifestyle_type,preset_version,'v08-api-200-mock',facility_weights,rule_version,catalog_version
FROM ref.lifestyle_presets WHERE preset_version='v08-api-200-mock' AND lifestyle_type='health' RETURNING weight_id \gset
INSERT INTO reco.runs(user_id,design_id,revision_id,weight_id,release_id,idempotency_key,model_version,score_version,
 representative_method_version,commute_method_version,commute_reference_time,source_mode)
SELECT :'user_id',:'design_id',:'revision_id',:'weight_id',release_id,'v08-api-200-approved','v08-api-200-mock','v08-api-200-mock',
 'v08-api-200-mock','v08-api-200-mock',now(),'MOCK' FROM ops.data_releases WHERE release_id=:release_id
RETURNING run_id \gset
INSERT INTO ops.jobs(run_id) VALUES (:'run_id') RETURNING job_id AS published_job \gset
SELECT claim_id FROM ops.claim('v08-synthetic') WHERE job_id=:'published_job' \gset
SELECT reco.publish(:'published_job',:'claim_id',jsonb_build_array(jsonb_build_object(
 'dong','1111051500','evaluation_status','RANKED','total_rank',1,'total_score',50,
 'housing_score',50,'commute_score',50,'facility_score',50,'avg_minutes',20,'within_limits',true,
 'details',jsonb_build_object('sample_count',30,'sample_scope','ADMIN_DONG',
 'routes_by_point','{"1":[{"route_no":1,"duration_minutes":20,"segments":[{"mode":"WALK","duration_minutes":20,"coordinates":[{"longitude":126.98,"latitude":37.55}]}]}]}'::jsonb,
 'facilities',(SELECT jsonb_object_agg(code,jsonb_build_object('count',1,'score',50,'status','OK'))
  FROM ref.facility_catalog WHERE catalog_version='v08-api-200-mock'),
 'contributions',jsonb_build_object('housing',22.5,'commute',17.5,'facility',10)),
 'lists','[{"region_scope":"SEOUL","list_type":"DEFAULT","list_rank":1},{"region_scope":"SEOUL","list_type":"WITHIN_LIMITS","list_rank":1}]'::jsonb,
 'points','[{"point_no":1,"longitude":126.98,"latitude":37.55,"point_weight":1,"access_method":"WALK","commute_minutes":20,"station_name":"합성역","calculation_status":"OK","data_status":"OK"}]'::jsonb
)));

INSERT INTO reco.api_item_sample_archive(item_id,housing_type_counts,area_excluded_count)
SELECT item_id,'{"APARTMENT":30}',0 FROM reco.candidates WHERE job_id=:'published_job';
INSERT INTO reco.api_point_sample_archive(item_id,point_no,trade_count)
SELECT item_id,1,30 FROM reco.candidates WHERE job_id=:'published_job';

INSERT INTO design.design_results(design_id,draft_version,income_type,monthly_income_won,savings_goal_won,
 expense_mode,total_input_won,assets_won,emergency_reserve_won,calculated_deposit_limit_won,calculated_rent_limit_won,
 initial_cost_won,before_savings_won,after_savings_won,shortfall_won,formula_version)
SELECT c.design_id,c.draft_version,c.income_type,c.monthly_income_won,c.savings_goal_won,
 c.expense_mode,c.total_input_won,c.assets_won,c.emergency_reserve_won,c.calculated_deposit_limit_won,c.calculated_rent_limit_won,
 c.initial_cost_won,c.before_savings_won,c.after_savings_won,c.shortfall_won,c.formula_version
FROM design.design_results c JOIN design.design_revisions v USING(calculation_id) WHERE v.revision_id=:'revision_id'
RETURNING calculation_id AS archived_calc \gset
INSERT INTO design.design_revisions(design_id,calculation_id,revision_no,monthly_expenses_total_won,age_band,
 destination_name,preferred_dongs,min_deposit_won,max_deposit_won,rent_limit_won,housing_types,area_min_m2,area_max_m2,
 longitude,latitude,commute_limit_min,selected_gu_codes,selected_dong_codes,budget_overrun_confirmed)
SELECT design_id,:'archived_calc',revision_no+1,monthly_expenses_total_won,age_band,
 destination_name,preferred_dongs,min_deposit_won,max_deposit_won,rent_limit_won,housing_types,area_min_m2,area_max_m2,
 longitude,latitude,commute_limit_min,selected_gu_codes,selected_dong_codes,NULL
FROM design.design_revisions WHERE revision_id=:'revision_id' RETURNING revision_id AS archived_revision \gset
INSERT INTO design.api_revision_archive(revision_id,snapshot)
SELECT :'archived_revision',jsonb_set(c.api_snapshot,'{input,budget_overrun_confirmed}',to_jsonb(v.budget_overrun_confirmed))
FROM design.design_results c JOIN design.design_revisions v USING(calculation_id)
WHERE v.revision_id=:'revision_id';
INSERT INTO design.preference_weights(revision_id,input_id,version,housing_cost_weight,commute_weight,facility_weight,
 lifestyle_type,preset_version,classifier_version,facility_weights,rule_version,catalog_version)
SELECT :'archived_revision',input_id,version,housing_cost_weight,commute_weight,facility_weight,
 lifestyle_type,preset_version,classifier_version,facility_weights,rule_version,catalog_version
FROM design.preference_weights WHERE weight_id=:'weight_id';

INSERT INTO reco.runs(user_id,design_id,revision_id,weight_id,release_id,idempotency_key,model_version,score_version,
 representative_method_version,commute_method_version,commute_reference_time,source_mode)
SELECT user_id,design_id,revision_id,weight_id,release_id,'v08-api-200-failed',model_version,score_version,
 representative_method_version,commute_method_version,commute_reference_time,source_mode
FROM reco.runs WHERE run_id=:'run_id' RETURNING run_id AS failed_run \gset
INSERT INTO ops.jobs(run_id) VALUES (:'failed_run') RETURNING job_id AS failed_job \gset
SELECT claim_id FROM ops.claim('v08-synthetic') WHERE job_id=:'failed_job' \gset
SELECT ops.fail(:'failed_job',:'claim_id','TIMEOUT');

INSERT INTO chat.sessions(user_id,design_id,kind,step,title)
VALUES (:'user_id',NULL,'ASSIST','START','V08 이전 대화 검증') RETURNING session_id AS legacy_chat \gset
INSERT INTO rag.sources(kind,uri,title,edition,digest,effective_on,approved_at)
VALUES ('LAW','https://example.test/v08-approved','V08 승인 근거','test','synthetic-approved',CURRENT_DATE,now())
RETURNING source_id AS approved_source \gset
INSERT INTO rag.sources(kind,uri,title,edition,digest,effective_on)
VALUES ('LAW','https://example.test/v08-private','V08 미승인 근거','test','synthetic-private',CURRENT_DATE)
RETURNING source_id AS private_source \gset
INSERT INTO rag.legal_chunks(source_id,ordinal,locator,body)
VALUES (:'approved_source',1,'제1조','합성 본문') RETURNING chunk_id AS approved_chunk \gset
INSERT INTO rag.legal_chunks(source_id,ordinal,locator,body)
VALUES (:'private_source',1,'제1조','비공개 본문') RETURNING chunk_id AS private_chunk \gset
INSERT INTO chat.messages(user_id,session_id,seq,speaker,safe_text,citation_ids)
VALUES (:'user_id',:'legacy_chat',1,'ASSISTANT','합성 이전 답변',ARRAY[:'approved_chunk'::uuid,:'private_chunk'::uuid]);

INSERT INTO ops.api_worker_heartbeat(service,seen_at) VALUES ('recommendation',now()-interval '3 minutes');
COMMIT;
SELECT :'provider_subject' AS test_subject, :'published_job' AS test_job,
       :'revision_id' AS test_revision, :'failed_job' AS test_failed_job;
