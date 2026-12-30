# 백엔드 모델 대조

dev fb0a383의 backend/app/modules 아래 models.py 6개와 contracts/management_models.py에서 SQLAlchemy 선언 25개를 찾았다. 아래는 이름 비교다. 후보는 업무 검토용이며 자동 치환하면 안 된다. 동일한 이름도 자료형·단위·필수값·권한은 따로 검증한다. SQL 원문·동적 쿼리 전수조사와 API 실행은 남아 있다.

|모듈|기존|검토 대상|테이블명|
|---|---|---|---|
|account|account.users|auth.users|다름|
|account|account.user_profiles|auth.users|다름|
|account|account.user_consents|auth.user_consents|다름|
|account|account.auth_sessions|auth.refresh_sessions|다름|
|account|account.push_devices|life.push_devices|다름|
|account|account.deletion_authorizations|auth.auth_challenges|다름|
|account|account.account_deletions|직접 대응 없음|다름|
|account|account.kakao_accounts|auth.social_accounts|다름|
|account|account.kakao_flows|auth.auth_challenges|다름|
|account|account.kakao_signups|auth.auth_challenges|다름|
|chats|contract.chat_sessions|chat.sessions|다름|
|chats|contract.chat_turns|chat.messages|다름|
|contracts|contract.contract_documents|contract.contract_documents|동일|
|contracts|contract.lease_contracts|contract.contracts|다름|
|contracts|contract.clause_analysis_jobs|직접 대응 없음|다름|
|contracts|contract.contract_reminders|life.notification_rules|다름|
|designs|design.designs|design.designs|동일|
|designs|design.design_revisions|design.design_revisions|동일|
|designs|design.design_calculations|design.design_results|다름|
|designs|design.lifestyle_question_sets|직접 대응 없음|다름|
|designs|design.lifestyle_profiles|ref.lifestyle_presets|다름|
|designs|design.preference_weights|design.preference_weights|동일|
|recommendations|ops.jobs|ops.jobs|동일|
|reports|ops.reports|직접 대응 없음|다름|
|reports|ops.report_jobs|직접 대응 없음|다름|

## #188 계약 관리 연동 전 확인

기존 0017은 두 0016을 병합했다. v08에서 그대로 실행하지 않는다. 아래 3개는 기능별 검토 대상이며 후속 변경이 필요할 수 있다.

- lease_contracts의 owner_id와 fields JSON을 contracts의 user_id 및 개별 계약 열로 매핑한다. 문서 만료 후 계약 보존도 시험한다.
- clause_analysis_jobs의 작업 선점·버전·재시도와 분석 결과 저장을 분리한다. contract.contract_clauses는 결과 표다. ops.jobs가 계약 분석을 지원하는지 확인하기 전에는 재사용하지 않는다.
- contract_reminders의 due_on과 알림 동의·예정 시각을 대조한다. life.notification_rules가 계약을 참조할 수 있는지 확인한다. 기존 #188 통합 시험은 v08에서 다시 실행한다.

## 처리 기준

회원 탈퇴는 auth.my_purge와 후속 처리 절차, 소셜 가입은 인증 흐름 전체를 확인한다. 생활유형 프리셋은 기준 데이터여서 개인 응답을 저장하지 않는다. reports·report_jobs와 질문 세트는 저장 필요성을 정하고 별도 변경안을 낸다. 기존 표를 자동 생성하지 않는다.

## account.users → auth.users

- 기존 모델에만 있는 이름 · disabled_at
- 대상 표에만 있는 이름 · age_band, birth_year, employment_type, password_hash, phone_cipher, status

## account.user_profiles → auth.users

- 기존 모델에만 있는 이름 · household_size, updated_at
- 대상 표에만 있는 이름 · birth_year, email, nickname, password_hash, phone_cipher, status

## account.user_consents → auth.user_consents

- 기존 모델에만 있는 이름 · agreed_at, consent_type, withdrawn_at
- 대상 표에만 있는 이름 · granted_at, purpose, revoked_at

## account.auth_sessions → auth.refresh_sessions

- 기존 모델에만 있는 이름 · family_id, refresh_hash, rotated_at
- 대상 표에만 있는 이름 · issued_at, rotated_from, token_hash

## account.push_devices → life.push_devices

- 기존 모델에만 있는 이름 · created_at, enabled, last_seen_at, push_token
- 대상 표에만 있는 이름 · registered_at, revoked_at, token_cipher, token_hash

## account.deletion_authorizations → auth.auth_challenges

- 기존 모델에만 있는 이름 · session_id, token_hash
- 대상 표에만 있는 이름 · challenge_id, consumed_at, issued_at, pending_cipher, provider_subject, purpose, redirect_uri, state_hash

## account.kakao_accounts → auth.social_accounts

- 기존 모델에만 있는 이름 · kakao_id
- 대상 표에만 있는 이름 · linked_at, provider, provider_subject, social_id, unlink_requested_at, unlinked_at

## account.kakao_flows → auth.auth_challenges

- 기존 모델에만 있는 이름 · nonce, proof_hash, session_id, started_at
- 대상 표에만 있는 이름 · challenge_id, consumed_at, issued_at, pending_cipher, provider_subject, purpose

## account.kakao_signups → auth.auth_challenges

- 기존 모델에만 있는 이름 · kakao_id, nickname, proof_hash, token_hash
- 대상 표에만 있는 이름 · challenge_id, consumed_at, issued_at, pending_cipher, provider_subject, purpose, redirect_uri, state_hash, user_id

## contract.chat_sessions → chat.sessions

- 기존 모델에만 있는 이름 · chat_id, chat_type, context_entries, last_turn
- 대상 표에만 있는 이름 · contract_id, created_at, field_states, kind, question_key, session_id, step

## contract.chat_turns → chat.messages

- 기존 모델에만 있는 이름 · assistant_content, assistant_message_id, assistant_metadata, chat_id, client_message_id, input_digest, needs_clarification, turn_no, user_content, user_message_id
- 대상 표에만 있는 이름 · citation_ids, client_key, message_id, safe_text, seq, session_id, speaker, user_id

## contract.contract_documents → contract.contract_documents

- 기존 모델에만 있는 이름 · approval_token, check_version, confirmed, consent_version, delete_retry_at, delete_target, document_version, evidence, field_version, fields, file_delete_at, findings, owner_id, received_at, status, verification_status, verification_version, work_id, work_until
- 대상 표에만 있는 이름 · address_cipher, approved_at, approved_version, confirmed_at, created_at, deposit_won, end_date, error_code, expires_at, field_evidence, file_digest, lease_type, management_won, mask_state, object_key, payment_day, processing_id, processing_state, rent_won, start_date, user_id, version

## design.designs → design.designs

- 기존 모델에만 있는 이름 · active_revision_id, assets, calculation_stale, expenses, housing, location, monthly_income, profile, status, version
- 대상 표에만 있는 이름 · age_band, area_max_m2, area_min_m2, assets_won, destination_lat, destination_lon, destination_name, dong_codes, draft_version, expense_amounts, expense_codes, expense_total_won, gu_codes, guest_imported_at, housing_codes, max_commute_minutes, max_deposit_won, min_deposit_won, monthly_income_won, rent_limit_won

## design.design_revisions → design.design_revisions

- 기존 모델에만 있는 이름 · calculation, created_at, data_version, draft_version, formula_version, input
- 대상 표에만 있는 이름 · age_band, area_max_m2, area_min_m2, commute_limit_min, confirmed_at, destination_name, housing_types, latitude, longitude, max_deposit_won, min_deposit_won, monthly_expenses_total_won, preferred_dongs, rent_limit_won, selected_dong_codes, selected_gu_codes

## design.design_calculations → design.design_results

- 기존 모델에만 있는 이름 · calculated_at, calculation, data_version, input
- 대상 표에만 있는 이름 · after_savings_won, assets_won, before_savings_won, calculated_deposit_limit_won, calculated_rent_limit_won, created_at, emergency_reserve_won, expense_mode, income_type, initial_cost_won, market_release_id, market_sample_count, market_state, monthly_income_won, monthly_rent_q2_won, precheck_method, savings_goal_won, shortfall_won, total_input_won

## design.lifestyle_profiles → ref.lifestyle_presets

- 기존 모델에만 있는 이름 · model_version, profile_id, question_set_id, suggestion
- 대상 표에만 있는 이름 · approved_at, approved_by, catalog_version, facility_weights, group_weights, lifestyle_type, preset_version, rule_version, source_mode

## design.preference_weights → design.preference_weights

- 기존 모델에만 있는 이름 · created_at, lifestyle_profile_id, weights
- 대상 표에만 있는 이름 · catalog_version, classifier_version, commute_weight, facility_weight, facility_weights, housing_cost_weight, input_id, lifestyle_type, preset_version, rule_version

## ops.jobs → ops.jobs

- 기존 모델에만 있는 이름 · finished_at, idempotency_key, result, revision_id, snapshot, user_id, weight_id
- 대상 표에만 있는 이름 · attempt, available_at, completed_at, job_type, lease_expires_at, missing_reason, progress, resource_id, run_id, stage, warning_code, worker_id
