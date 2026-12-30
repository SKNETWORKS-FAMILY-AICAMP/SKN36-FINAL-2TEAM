# v08 업무 테이블 사전

2026-12-30 공용 5차 백업의 구조만 추출했다. 53표 · 551열 · FK 86개. 의미는 B3와 정책 4B 기준이다. 비공개 보관 1표와 개발 권한 2표는 업무 API에서 제외한다. PK·고유 제약 및 FK는 각 표 아래에 있다. 세부 CHECK와 트리거는 [기본 SQL](../init/001_schema.sql)과 [정책 변경](../init/003_policy.sql)을 본다.

|테이블|열|용도|
|---|---:|---|
|[auth.users](#authusers)|10|회원 식별·탈퇴 상태. 비밀번호 해시와 일반 프로필 추가, 카카오 전용 계정 예외|
|[ref.admin_dongs](#refadmin_dongs)|4|행정동과 구. 구 코드 추가, 명칭만으로 조인 금지|
|[ops.data_releases](#opsdata_releases)|10|검증한 배포 단위. 활성 전환과 이전 판본 복귀|
|[ops.release_dongs](#opsrelease_dongs)|2|배포별 평가 대상 동. 누락·중복 검사|
|[ref.housing_types](#refhousing_types)|1|주택 유형 허용 코드|
|[ref.facility_catalog](#reffacility_catalog)|3|판본별 점수 대상 시설 코드와 7분류|
|[design.designs](#designdesigns)|28|회원별 초안. 계산 전 소득·목적지·구/동 선택과 수정 버전 확장|
|[design.design_results](#designdesign_results)|23|계산 입력 및 결과. 실제 0과 미입력, 시장 비교 전후와 Q2 구분|
|[design.expense_items](#designexpense_items)|4|항목별 지출. 합계 입력과 동시 합산 금지, 초안 항목 소유 방식 추가|
|[design.design_revisions](#designdesign_revisions)|20|확정 조건. 계산 상한과 희망값 분리, 선택 원본과 당시 펼친 동 목록 보존|
|[ref.lifestyle_presets](#reflifestyle_presets)|9|유형 10개별 7분류 고정 비율. MOCK과 승인 판본 분리|
|[design.preference_inputs](#designpreference_inputs)|23|순위·확인 키워드·근거 ID·최초 AI 유형·사용자 변경 분리|
|[design.preference_weights](#designpreference_weights)|13|확정 유형과 실제 적용 비율·규칙 버전|
|[reco.runs](#recoruns)|18|판본·조건·멱등키 고정. 최근/고정 표시용 변경 가능 속성 별도 처리|
|[ops.jobs](#opsjobs)|19|한 시도별 상태·진행·실패·재시도 및 파기. 현재 선점도 담당|
|[reco.candidates](#recocandidates)|14|한 작업과 한 동당 item_id 하나. 제외·결측도 보존|
|[reco.items](#recoitems)|5|같은 후보의 서울/선택 × 기본/조건 내 순위|
|[reco.points](#recopoints)|11|후보별 가변 대표점. 통근과 시설 평가 공용|
|[auth.actor_bindings](#authactor_bindings)|2|전용 DB 로그인 매핑 보조. 공유 로그인에서도 R4 함수가 참조|
|[auth.refresh_sessions](#authrefresh_sessions)|7|세션별 갱신 토큰 해시·회전·철회|
|[auth.social_accounts](#authsocial_accounts)|7|제공자와 외부 주체 식별자 유일성·연동 해제|
|[auth.user_consents](#authuser_consents)|6|정책 버전·목적별 동의 및 철회 이력|
|[auth.policy_profiles](#authpolicy_profiles)|10|정책용 추가정보와 동의 연결, 별도 파기|
|[auth.auth_challenges](#authauth_challenges)|10|가입 대기·카카오 state·탈퇴 재인증. 목적별 만료와 단회 소비|
|[chat.sessions](#chatsessions)|12|회원별 대화와 현재 단계·버전·설계 참조|
|[chat.messages](#chatmessages)|9|세션별 발화 순번·근거 식별자. 저장 허용 내용만|
|[ref.boundaries](#refboundaries)|4|판본별 행정동 경계 도형과 공간 인덱스|
|[ref.dong_links](#refdong_links)|3|판본별 법정동과 행정동 다대다 대응|
|[ref.legal_dongs](#reflegal_dongs)|3|법정동 코드·명칭, 법정동별 시세|
|[ref.parcels](#refparcels)|6|필지 키·좌표·품질 상태|
|[core.building_parcels](#corebuilding_parcels)|3|다필지 건물과 필지의 연결|
|[core.buildings](#corebuildings)|8|건물 식별과 위치, 장소 검색|
|[core.facilities](#corefacilities)|10|원천 분류와 점포 위치. 추천 제외 코드도 유지|
|[core.rent_assignments](#corerent_assignments)|7||
|[core.rent_transactions](#corerent_transactions)|18||
|[core.transit_stops](#coretransit_stops)|9|역/정류장·호선·좌표|
|[core.interest_rates](#coreinterest_rates)|5|출처·금리 종류·기준일별 값과 단위|
|[ops.data_runs](#opsdata_runs)|13|수집·가공·검증 실행 이력과 재실행 계보, 배포 연결|
|[contract.contract_documents](#contractcontract_documents)|26|가림 파일 임시 위치와 독립적인 승인·추출 결과. object_key는 file_deleted_at이 기록될 때만 NULL이며 삭제 시각은 접수 이후다. expires_at은 접수 후 최대 24시간이다. 미확인은 1시간, 번호·읽기 실패·추출 완료는 즉시 정리한다.|
|[contract.ocr_pages](#contractocr_pages)|6|페이지별 OCR 교정본·좌표, 파일과 함께 만료|
|[contract.masking_reviews](#contractmasking_reviews)|9|검출 위치별 오탐 확인. 동일 판본 검사와 사용자 승인 분리|
|[contract.contracts](#contractcontracts)|16|직접 입력 또는 승인 필드로 등록한 계약. 문서 만료와 독립|
|[contract.contract_clauses](#contractcontract_clauses)|17|분석판별 비식별 특약·위험도·근거 참조, 계약 또는 문서 소유|
|[rag.sources](#ragsources)|9|출처 문서 판본별 URL·종류·시행일·해시|
|[rag.legal_chunks](#raglegal_chunks)|8|문서 조각별 본문·위치·임베딩·모델 버전|
|[policy.youth_policies](#policyyouth_policies)|21|정책별 판본·기간·신청 방법과 적용 지역 코드|
|[policy.policy_eligibility](#policypolicy_eligibility)|11|정책 판본별 조건 ID·비교 규칙·근거|
|[life.policy_bookmarks](#lifepolicy_bookmarks)|3|회원별 관심 정책, 중복 저장 금지|
|[life.visits](#lifevisits)|11|방문별 일정·추천 후보 연결과 장소 요약|
|[life.visit_checks](#lifevisit_checks)|11|방문별 항목 문구와 상태. 초기 NULL|
|[life.notification_rules](#lifenotification_rules)|16|반복 규칙·대상·동의·다음 예정 시각|
|[life.notifications](#lifenotifications)|11|회차별 알림과 읽음·월세 납입 확인 시각|
|[life.push_devices](#lifepush_devices)|7|회원별 여러 수신 기기와 해지·토큰 교체|

## auth.users

회원 식별·탈퇴 상태. 비밀번호 해시와 일반 프로필 추가, 카카오 전용 계정 예외

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|user_id|소유회원키|`uuid DEFAULT gen_random_uuid()`|아니요|
|nickname|표시닉네임|`text`|예|
|email|이메일(선택)|`text`|예|
|status|회원상태|`text DEFAULT 'ACTIVE'::text`|아니요|
|created_at|접수시각|`timestamp with time zone DEFAULT now()`|아니요|
|password_hash|비밀번호해시|`text`|예|
|birth_year|출생연도|`smallint`|예|
|phone_cipher|연락처암호문|`bytea`|예|
|age_band|회원 연령대(팀 확인 필요)|`text`|예|
|employment_type|직업유형|`text`|예|

- `PRIMARY KEY (user_id)`

## ref.admin_dongs

행정동과 구. 구 코드 추가, 명칭만으로 조인 금지

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|dong|행정동코드|`text`|아니요|
|name|동명|`text`|아니요|
|gu|구명|`text`|아니요|
|gu_code|구코드|`text`|예|

- `PRIMARY KEY (dong)`

## ops.data_releases

검증한 배포 단위. 활성 전환과 이전 판본 복귀

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|release_id|판본키|`bigint`|아니요|
|version_tag|버전명|`text`|아니요|
|manifest|원천목록|`jsonb`|아니요|
|verified_at|검증시각|`timestamp with time zone`|예|
|active|활성여부|`boolean DEFAULT false`|아니요|
|rent_reference_date|행정구역 기준일|`date`|예|
|rent_policy_ref|승인 근거 식별자|`text`|예|
|rent_approved_at|거래 조회 승인 시각|`timestamp with time zone`|예|
|include_estimated|추정 배정 허용|`boolean DEFAULT false`|아니요|
|include_unconfirmed|취소 미확인 허용|`boolean DEFAULT false`|아니요|

- `PRIMARY KEY (release_id)`
- `UNIQUE (version_tag)`

## ops.release_dongs

배포별 평가 대상 동. 누락·중복 검사

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|release_id|판본키|`bigint`|아니요|
|dong|행정동코드|`text`|아니요|

- `PRIMARY KEY (release_id, dong)`
- `FOREIGN KEY (dong) REFERENCES ref.admin_dongs(dong)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`

## ref.housing_types

주택 유형 허용 코드

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|code|주택유형코드|`text`|아니요|

- `PRIMARY KEY (code)`

## ref.facility_catalog

판본별 점수 대상 시설 코드와 7분류

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|catalog_version|시설카탈로그버전|`text`|아니요|
|code|시설코드|`text`|아니요|
|group_code|시설그룹코드|`text`|아니요|

- `PRIMARY KEY (catalog_version, code)`

## design.designs

회원별 초안. 계산 전 소득·목적지·구/동 선택과 수정 버전 확장

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|design_id|설계키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|소유회원키|`uuid`|아니요|
|draft_version|편집버전|`integer DEFAULT 1`|아니요|
|title|설계이름|`text`|예|
|income_type|소득유형|`text`|예|
|monthly_income_won|실수령액|`bigint`|예|
|savings_goal_won|저축|`bigint`|예|
|assets_won|자산|`bigint`|예|
|emergency_reserve_won|비상금|`bigint`|예|
|expense_total_won|합계입력|`bigint`|예|
|expense_codes|항목코드|`text[]`|예|
|expense_amounts|항목별원|`bigint[]`|예|
|destination_name|목적지|`text`|예|
|destination_lon|경도|`numeric`|예|
|destination_lat|위도|`numeric`|예|
|max_commute_minutes|한도분|`integer`|예|
|gu_codes|선택구|`text[]`|예|
|dong_codes|선택동|`text[]`|예|
|housing_codes|주택유형|`text[]`|예|
|rent_limit_won|희망월세|`bigint`|예|
|max_deposit_won|최대보증금|`bigint`|예|
|min_deposit_won|최소보증금|`bigint`|예|
|area_min_m2|최소면적|`numeric`|예|
|area_max_m2|최대면적|`numeric`|예|
|age_band|연령구간|`text`|예|
|guest_imported_at|동의이관시각|`timestamp with time zone`|예|
|created_at|설계생성시각|`timestamp with time zone DEFAULT now()`|아니요|
|updated_at|설계수정시각|`timestamp with time zone DEFAULT now()`|아니요|

- `PRIMARY KEY (design_id)`
- `UNIQUE (user_id, design_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## design.design_results

계산 입력 및 결과. 실제 0과 미입력, 시장 비교 전후와 Q2 구분

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|calculation_id|계산키|`uuid DEFAULT gen_random_uuid()`|아니요|
|design_id|설계키|`uuid`|아니요|
|draft_version|편집버전|`integer`|아니요|
|income_type|소득유형|`text`|아니요|
|calculated_deposit_limit_won|계산보증금상한|`bigint`|예|
|initial_cost_won|초기비용|`bigint`|예|
|before_savings_won|저축전잔액|`bigint`|예|
|after_savings_won|저축후잔액|`bigint`|예|
|shortfall_won|부족액|`bigint`|예|
|monthly_income_won|월실수령액|`bigint`|아니요|
|savings_goal_won|월저축목표|`bigint`|예|
|assets_won|보유자산|`bigint`|예|
|emergency_reserve_won|비상금|`bigint`|예|
|expense_mode|항목모드|`text`|아니요|
|total_input_won|직접입력한월합계|`bigint`|예|
|calculated_rent_limit_won|계산월세상한|`bigint`|예|
|formula_version|산식버전|`text`|아니요|
|created_at|접수시각|`timestamp with time zone DEFAULT now()`|아니요|
|market_state|시장비교|`text DEFAULT 'NOT_RUN'::text`|아니요|
|monthly_rent_q2_won|중앙월세|`bigint`|예|
|market_sample_count|표본수|`integer`|예|
|market_release_id|시장배포|`bigint`|예|
|precheck_method|사전통근버전|`text`|예|

- `UNIQUE (calculation_id, expense_mode)`
- `UNIQUE (design_id, calculation_id)`
- `PRIMARY KEY (calculation_id)`
- `FOREIGN KEY (design_id) REFERENCES design.designs(design_id)`
- `FOREIGN KEY (market_release_id) REFERENCES ops.data_releases(release_id)`

## design.expense_items

항목별 지출. 합계 입력과 동시 합산 금지, 초안 항목 소유 방식 추가

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|calculation_id|계산키|`uuid`|아니요|
|expense_mode|항목모드|`text DEFAULT 'ITEMS'::text`|아니요|
|category|지출분류|`text`|아니요|
|monthly_won|월지출액|`bigint`|아니요|

- `PRIMARY KEY (calculation_id, category)`
- `FOREIGN KEY (calculation_id, expense_mode) REFERENCES design.design_results(calculation_id, expense_mode)`

## design.design_revisions

확정 조건. 계산 상한과 희망값 분리, 선택 원본과 당시 펼친 동 목록 보존

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|revision_id|확정키|`uuid DEFAULT gen_random_uuid()`|아니요|
|design_id|설계키|`uuid`|아니요|
|calculation_id|계산키|`uuid`|아니요|
|revision_no|설계별확정순번|`integer`|아니요|
|monthly_expenses_total_won|확정생활비합계|`bigint`|아니요|
|age_band|연령대|`text`|예|
|destination_name|목적지표시명|`text`|아니요|
|preferred_dongs|선호행정동목록|`text[] DEFAULT ARRAY[]::text[]`|아니요|
|min_deposit_won|최소보증금|`bigint`|예|
|max_deposit_won|보증금상한|`bigint`|아니요|
|rent_limit_won|최종희망월세상한|`bigint`|아니요|
|housing_types|주택유형목록|`text[]`|아니요|
|area_min_m2|최소면적|`numeric(9,2)`|예|
|area_max_m2|최대면적|`numeric(9,2)`|예|
|longitude|경도|`numeric(10,7)`|아니요|
|latitude|위도|`numeric(10,7)`|아니요|
|commute_limit_min|최대통근분|`integer`|아니요|
|confirmed_at|확정시각|`timestamp with time zone DEFAULT now()`|아니요|
|selected_gu_codes|원선택구|`text[]`|예|
|selected_dong_codes|원선택동|`text[]`|예|

- `UNIQUE (calculation_id)`
- `UNIQUE (design_id, revision_id)`
- `UNIQUE (design_id, revision_no)`
- `PRIMARY KEY (revision_id)`
- `FOREIGN KEY (design_id, calculation_id) REFERENCES design.design_results(design_id, calculation_id)`

## ref.lifestyle_presets

유형 10개별 7분류 고정 비율. MOCK과 승인 판본 분리

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|preset_version|고정표 버전|`text`|아니요|
|lifestyle_type|생활유형 코드|`ref.lifestyle`|아니요|
|catalog_version|시설카탈로그버전|`text`|아니요|
|rule_version|계산규칙버전|`text`|아니요|
|source_mode|MOCK 또는 LIVE|`text`|아니요|
|group_weights|7분류별 비율|`jsonb`|아니요|
|facility_weights|활성 시설별 비율|`jsonb`|아니요|
|approved_by|LIVE 발행 승인자 식별 코드|`text`|예|
|approved_at|LIVE 승인 시각|`timestamp with time zone`|예|

- `PRIMARY KEY (preset_version, lifestyle_type)`

## design.preference_inputs

순위·확인 키워드·근거 ID·최초 AI 유형·사용자 변경 분리

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|input_id|순위·선호입력키|`uuid DEFAULT gen_random_uuid()`|아니요|
|design_id|설계키|`uuid`|아니요|
|draft_version|편집버전|`integer`|아니요|
|housing_cost_rank|주거비순위|`smallint`|아니요|
|commute_rank|통근순위|`smallint`|아니요|
|facility_rank|생활인프라순위|`smallint`|아니요|
|first_ranks|주거비·통근·생활인프라 순 초기 순위|`smallint[]`|아니요|
|lifestyle_keywords|확인한 생활 키워드|`text[] DEFAULT '{}'::text[]`|아니요|
|evidence_message_ids|근거 발화 UUID|`uuid[] DEFAULT '{}'::uuid[]`|아니요|
|input_confirmed_at|입력 확인 시각|`timestamp with time zone`|예|
|review_state|V1.5 진행 상태|`text DEFAULT 'DRAFT'::text`|아니요|
|inferred_lifestyle_type|최초 분류 코드|`ref.lifestyle`|예|
|model_version|모델버전|`text`|예|
|inferred_at|분류 기록 시각|`timestamp with time zone`|예|
|inferred_description|최초 설명|`text`|예|
|rationale|발화에 근거한 설명 요지|`text`|예|
|final_lifestyle_type|사용자 확정 코드|`ref.lifestyle`|예|
|final_description|확정 유형 설명|`text`|예|
|reviewed_at|유형 확인 시각|`timestamp with time zone`|예|
|user_overridden|유형 변경 여부, 확정 전 NULL|`boolean GENERATED ALWAYS AS (((final_lifestyle_type)::text <> (inferred_lifestyle_type)::text)) STORED`|예|
|created_at|접수시각|`timestamp with time zone DEFAULT clock_timestamp()`|아니요|
|error_code|모델 오류 코드|`text`|예|
|missing_fields|추가 질문이 필요한 입력 키|`text[]`|예|

- `UNIQUE (design_id, draft_version)`
- `PRIMARY KEY (input_id)`
- `FOREIGN KEY (design_id) REFERENCES design.designs(design_id)`

## design.preference_weights

확정 유형과 실제 적용 비율·규칙 버전

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|weight_id|비중키|`uuid DEFAULT gen_random_uuid()`|아니요|
|revision_id|확정키|`uuid`|아니요|
|input_id|순위·선호입력키|`uuid`|아니요|
|version|확정본별비중순번|`integer`|아니요|
|housing_cost_weight|주거비비중|`numeric(7,6)`|아니요|
|commute_weight|통근비중|`numeric(7,6)`|아니요|
|facility_weight|생활인프라비중|`numeric(7,6)`|아니요|
|lifestyle_type|생활유형 코드|`ref.lifestyle`|아니요|
|preset_version|고정표 버전|`text`|아니요|
|classifier_version|분류 모델 판본|`text`|아니요|
|facility_weights|활성 시설별 비율|`jsonb`|예|
|rule_version|계산규칙버전|`text`|아니요|
|catalog_version|시설카탈로그버전|`text`|아니요|

- `PRIMARY KEY (weight_id)`
- `UNIQUE (revision_id, version)`
- `UNIQUE (revision_id, weight_id)`
- `FOREIGN KEY (input_id) REFERENCES design.preference_inputs(input_id)`
- `FOREIGN KEY (preset_version, lifestyle_type) REFERENCES ref.lifestyle_presets(preset_version, lifestyle_type)`
- `FOREIGN KEY (revision_id) REFERENCES design.design_revisions(revision_id)`

## reco.runs

판본·조건·멱등키 고정. 최근/고정 표시용 변경 가능 속성 별도 처리

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|run_id|실행키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|소유회원키|`uuid`|아니요|
|design_id|설계키|`uuid`|아니요|
|revision_id|확정키|`uuid`|아니요|
|weight_id|비중키|`uuid`|아니요|
|release_id|판본키|`bigint`|아니요|
|idempotency_key|요청중복방지키|`text`|아니요|
|model_version|모델버전|`text`|아니요|
|score_version|점수산식버전|`text`|아니요|
|representative_method_version|대표점방법버전|`text`|아니요|
|commute_method_version|통근방법버전|`text`|아니요|
|commute_reference_time|통근기준시각|`timestamp with time zone`|아니요|
|source_mode|MOCK 또는 LIVE|`text`|아니요|
|market_state|시장비교상태|`text DEFAULT 'NOT_RUN'::text`|아니요|
|monthly_rent_q2_won|월세중앙값|`bigint`|예|
|market_sample_count|비교표본수|`integer`|예|
|created_at|접수시각|`timestamp with time zone DEFAULT now()`|아니요|
|pinned_at|고정시각|`timestamp with time zone`|예|

- `PRIMARY KEY (run_id)`
- `UNIQUE (run_id, release_id)`
- `UNIQUE (user_id, idempotency_key)`
- `UNIQUE (user_id, run_id)`
- `FOREIGN KEY (design_id, revision_id) REFERENCES design.design_revisions(design_id, revision_id)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`
- `FOREIGN KEY (revision_id, weight_id) REFERENCES design.preference_weights(revision_id, weight_id)`
- `FOREIGN KEY (user_id, design_id) REFERENCES design.designs(user_id, design_id)`

## ops.jobs

한 시도별 상태·진행·실패·재시도 및 파기. 현재 선점도 담당

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|job_id|작업키|`uuid DEFAULT gen_random_uuid()`|아니요|
|run_id|실행키|`uuid`|예|
|job_type|작업종류|`text DEFAULT 'RECOMMEND'::text`|아니요|
|resource_id|탈퇴대상회원키|`uuid`|예|
|warning_code|부분완료경고|`text`|예|
|missing_reason|누락이유|`text`|예|
|attempt|시도차수|`integer DEFAULT 1`|아니요|
|retry_of|앞선실패작업키|`uuid`|예|
|status|작업상태|`text DEFAULT 'QUEUED'::text`|아니요|
|stage|단계|`text`|예|
|progress|진행률|`integer`|예|
|worker_id|실행주체|`text`|예|
|claim_id|선점토큰|`uuid`|예|
|lease_expires_at|임대만료|`timestamp with time zone`|예|
|error_code|오류코드|`text`|예|
|created_at|접수시각|`timestamp with time zone DEFAULT now()`|아니요|
|available_at|선점가능시각|`timestamp with time zone DEFAULT now()`|아니요|
|started_at|시작시각|`timestamp with time zone`|예|
|completed_at|종료시각|`timestamp with time zone`|예|

- `PRIMARY KEY (job_id)`
- `UNIQUE (retry_of)`
- `UNIQUE (run_id, attempt)`
- `UNIQUE (run_id, job_id)`
- `FOREIGN KEY (run_id) REFERENCES reco.runs(run_id)`
- `FOREIGN KEY (run_id, retry_of) REFERENCES ops.jobs(run_id, job_id)`

## reco.candidates

한 작업과 한 동당 item_id 하나. 제외·결측도 보존

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|item_id|결과키|`uuid DEFAULT gen_random_uuid()`|아니요|
|job_id|작업키|`uuid`|아니요|
|run_id|실행키|`uuid`|아니요|
|release_id|판본키|`bigint`|아니요|
|dong|행정동코드|`text`|아니요|
|evaluation_status|평가상태|`text`|아니요|
|total_rank|전체순위|`integer`|예|
|total_score|총점|`numeric(9,6)`|예|
|housing_score|주거비점수|`numeric(9,6)`|예|
|commute_score|통근점수|`numeric(9,6)`|예|
|facility_score|시설점수|`numeric(9,6)`|예|
|avg_minutes|평균통근분|`numeric(9,3)`|예|
|within_limits|예산조건충족여부|`boolean`|예|
|details|모델상세근거|`jsonb`|아니요|

- `UNIQUE (job_id, dong)`
- `UNIQUE (job_id, item_id)`
- `UNIQUE (job_id, total_rank)`
- `PRIMARY KEY (item_id)`
- `FOREIGN KEY (release_id, dong) REFERENCES ops.release_dongs(release_id, dong)`
- `FOREIGN KEY (run_id, job_id) REFERENCES ops.jobs(run_id, job_id)`
- `FOREIGN KEY (run_id, release_id) REFERENCES reco.runs(run_id, release_id)`

## reco.items

같은 후보의 서울/선택 × 기본/조건 내 순위

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|job_id|작업키|`uuid`|아니요|
|item_id|결과키|`uuid`|아니요|
|region_scope|지역범위|`text`|아니요|
|list_type|목록구분|`text`|아니요|
|list_rank|목록순위|`integer`|아니요|

- `UNIQUE (job_id, region_scope, list_type, item_id)`
- `PRIMARY KEY (job_id, region_scope, list_type, list_rank)`
- `FOREIGN KEY (job_id, item_id) REFERENCES reco.candidates(job_id, item_id)`

## reco.points

후보별 가변 대표점. 통근과 시설 평가 공용

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|item_id|결과키|`uuid`|아니요|
|point_no|대표점순번|`integer`|아니요|
|longitude|경도|`numeric(10,7)`|아니요|
|latitude|위도|`numeric(10,7)`|아니요|
|point_weight|대표점가중치|`numeric(7,6)`|아니요|
|station_name|역이름|`text`|예|
|access_method|접근방식|`text`|예|
|calculation_status|경로계산상태|`text`|아니요|
|data_status|대표점자료상태|`text`|아니요|
|trade_count|거래표본수|`integer`|예|
|commute_minutes|통근분|`numeric(9,3)`|예|

- `PRIMARY KEY (item_id, point_no)`
- `FOREIGN KEY (item_id) REFERENCES reco.candidates(item_id)`

## auth.actor_bindings

전용 DB 로그인 매핑 보조. 공유 로그인에서도 R4 함수가 참조

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|db_login|격리 시험용 DB 로그인|`name`|아니요|
|user_id|소유회원키|`uuid`|아니요|

- `PRIMARY KEY (db_login)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## auth.refresh_sessions

세션별 갱신 토큰 해시·회전·철회

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|session_id|세션키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|token_hash|갱신토큰해시|`text`|아니요|
|issued_at|발급|`timestamp with time zone DEFAULT now()`|아니요|
|expires_at|만료|`timestamp with time zone`|아니요|
|revoked_at|철회|`timestamp with time zone`|예|
|rotated_from|이전세션|`uuid`|예|

- `PRIMARY KEY (session_id)`
- `UNIQUE (rotated_from)`
- `UNIQUE (token_hash)`
- `UNIQUE (user_id, session_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`
- `FOREIGN KEY (user_id, rotated_from) REFERENCES auth.refresh_sessions(user_id, session_id)`

## auth.social_accounts

제공자와 외부 주체 식별자 유일성·연동 해제

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|social_id|연결키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|provider|제공자|`text`|아니요|
|provider_subject|외부식별키|`text`|아니요|
|linked_at|연결|`timestamp with time zone DEFAULT now()`|아니요|
|unlink_requested_at|해제요청|`timestamp with time zone`|예|
|unlinked_at|해제|`timestamp with time zone`|예|

- `PRIMARY KEY (social_id)`
- `UNIQUE (provider, provider_subject)`
- `UNIQUE (user_id, provider)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## auth.user_consents

정책 버전·목적별 동의 및 철회 이력

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|consent_id|동의키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|purpose|목적|`text`|아니요|
|policy_version|약관판본|`text`|아니요|
|granted_at|동의|`timestamp with time zone DEFAULT now()`|아니요|
|revoked_at|철회|`timestamp with time zone`|예|

- `PRIMARY KEY (consent_id)`
- `UNIQUE (user_id, consent_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## auth.policy_profiles

정책용 추가정보와 동의 연결, 별도 파기

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|user_id|회원|`uuid`|아니요|
|consent_id|동의|`uuid`|아니요|
|applicant_homeless_scope|본인무주택|`text`|예|
|spouse_homeless_scope|배우자무주택|`text`|예|
|householder_status|세대주상태|`text`|예|
|marital_status|혼인|`text`|예|
|applicant_income_band|소득구간|`text`|예|
|couple_income_band|부부소득|`text`|예|
|confirmed_at|확인|`timestamp with time zone DEFAULT now()`|아니요|
|reconfirm_at|재확인|`timestamp with time zone`|아니요|

- `PRIMARY KEY (user_id)`
- `FOREIGN KEY (user_id, consent_id) REFERENCES auth.user_consents(user_id, consent_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## auth.auth_challenges

가입 대기·카카오 state·탈퇴 재인증. 목적별 만료와 단회 소비

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|challenge_id|절차키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|예|
|purpose|용도|`text`|아니요|
|state_hash|상태해시|`text`|아니요|
|provider_subject|카카오식별자|`text`|예|
|redirect_uri|콜백|`text`|예|
|pending_cipher|가입대기암호문|`bytea`|예|
|issued_at|생성|`timestamp with time zone DEFAULT now()`|아니요|
|expires_at|만료|`timestamp with time zone`|아니요|
|consumed_at|사용|`timestamp with time zone`|예|

- `PRIMARY KEY (challenge_id)`
- `UNIQUE (state_hash)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## chat.sessions

회원별 대화와 현재 단계·버전·설계 참조

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|session_id|대화키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|design_id|설계|`uuid`|예|
|kind|대화종류|`text`|아니요|
|step|단계|`text`|아니요|
|context_version|상태판본|`integer DEFAULT 1`|아니요|
|title|제목|`text`|예|
|created_at|시작|`timestamp with time zone DEFAULT now()`|아니요|
|updated_at|갱신|`timestamp with time zone DEFAULT now()`|아니요|
|contract_id|등록계약키|`uuid`|예|
|field_states|항목별대화상태|`jsonb DEFAULT '{}'::jsonb`|아니요|
|question_key|현재질문키|`text`|예|

- `PRIMARY KEY (session_id)`
- `UNIQUE (user_id, session_id)`
- `FOREIGN KEY (user_id, contract_id) REFERENCES contract.contracts(user_id, contract_id) ON DELETE SET NULL (contract_id)`
- `FOREIGN KEY (user_id, design_id) REFERENCES design.designs(user_id, design_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## chat.messages

세션별 발화 순번·근거 식별자. 저장 허용 내용만

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|message_id|발화키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|session_id|대화|`uuid`|아니요|
|seq|발화순서|`integer`|아니요|
|speaker|화자|`text`|아니요|
|safe_text|허용된본문|`text`|아니요|
|client_key|중복방지|`text`|예|
|created_at|생성|`timestamp with time zone DEFAULT now()`|아니요|
|citation_ids|인용근거키|`uuid[] DEFAULT '{}'::uuid[]`|아니요|

- `PRIMARY KEY (message_id)`
- `UNIQUE (session_id, client_key)`
- `UNIQUE (session_id, seq)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`
- `FOREIGN KEY (user_id, session_id) REFERENCES chat.sessions(user_id, session_id) ON DELETE CASCADE`

## ref.boundaries

판본별 행정동 경계 도형과 공간 인덱스

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|release_id|배포|`bigint`|아니요|
|dong|행정동|`text`|아니요|
|geom_wkb|경계WKB|`bytea`|아니요|
|srid|좌표계|`integer DEFAULT 4326`|아니요|

- `PRIMARY KEY (release_id, dong)`
- `FOREIGN KEY (release_id, dong) REFERENCES ops.release_dongs(release_id, dong)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`

## ref.dong_links

판본별 법정동과 행정동 다대다 대응

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|release_id|배포|`bigint`|아니요|
|dong|행정동|`text`|아니요|
|legal_code|법정동|`text`|아니요|

- `PRIMARY KEY (release_id, dong, legal_code)`
- `FOREIGN KEY (legal_code) REFERENCES ref.legal_dongs(legal_code)`
- `FOREIGN KEY (release_id, dong) REFERENCES ops.release_dongs(release_id, dong)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`

## ref.legal_dongs

법정동 코드·명칭, 법정동별 시세

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|legal_code|법정동코드|`text`|아니요|
|name|법정동명|`text`|아니요|
|gu_code|구코드|`text`|아니요|

- `PRIMARY KEY (legal_code)`

## ref.parcels

필지 키·좌표·품질 상태

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|parcel_id|필지키|`uuid DEFAULT gen_random_uuid()`|아니요|
|pnu|필지번호|`text`|아니요|
|legal_code|법정동|`text`|아니요|
|quality|위치품질|`text`|예|
|lon|경도|`numeric(11,7)`|예|
|lat|위도|`numeric(10,7)`|예|

- `UNIQUE (parcel_id, legal_code)`
- `PRIMARY KEY (parcel_id)`
- `UNIQUE (pnu)`
- `FOREIGN KEY (legal_code) REFERENCES ref.legal_dongs(legal_code)`

## core.building_parcels

다필지 건물과 필지의 연결

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|building_id|건물|`uuid`|아니요|
|parcel_id|필지|`uuid`|아니요|
|is_main|주필지|`boolean DEFAULT false`|아니요|

- `PRIMARY KEY (building_id, parcel_id)`
- `FOREIGN KEY (building_id) REFERENCES core.buildings(building_id)`
- `FOREIGN KEY (parcel_id) REFERENCES ref.parcels(parcel_id)`

## core.buildings

건물 식별과 위치, 장소 검색

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|building_id|건물키|`uuid DEFAULT gen_random_uuid()`|아니요|
|source_key|원천키|`text`|아니요|
|name|건물명|`text`|예|
|road_address|도로명|`text`|예|
|built_year|준공연도|`integer`|예|
|coordinate_source|좌표출처|`text`|예|
|lon|경도|`numeric(11,7)`|예|
|lat|위도|`numeric(10,7)`|예|

- `PRIMARY KEY (building_id)`
- `UNIQUE (source_key)`

## core.facilities

원천 분류와 점포 위치. 추천 제외 코드도 유지

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|release_id|배포|`bigint`|아니요|
|source_key|원천키|`text`|아니요|
|name|명칭|`text`|아니요|
|dong|행정동|`text`|예|
|address|주소|`text`|예|
|source_code|원천분류|`text`|아니요|
|catalog_version|시설판본|`text`|예|
|code|점수코드|`text`|예|
|lon|경도|`numeric(11,7)`|예|
|lat|위도|`numeric(10,7)`|예|

- `PRIMARY KEY (release_id, source_key)`
- `FOREIGN KEY (catalog_version, code) REFERENCES ref.facility_catalog(catalog_version, code) MATCH FULL`
- `FOREIGN KEY (release_id, dong) REFERENCES ops.release_dongs(release_id, dong)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`

## core.rent_assignments



|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|release_id|배포|`bigint`|아니요|
|trade_id|거래|`uuid`|아니요|
|legal_code|기준일법정동|`text`|아니요|
|dong|행정동|`text`|예|
|parcel_id|필지|`uuid`|예|
|method|배정법|`text`|아니요|
|quality|배정품질|`text`|아니요|

- `PRIMARY KEY (release_id, trade_id)`
- `FOREIGN KEY (legal_code) REFERENCES ref.legal_dongs(legal_code)`
- `FOREIGN KEY (parcel_id, legal_code) REFERENCES ref.parcels(parcel_id, legal_code)`
- `FOREIGN KEY (release_id, dong, legal_code) REFERENCES ref.dong_links(release_id, dong, legal_code)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`
- `FOREIGN KEY (trade_id) REFERENCES core.rent_transactions(trade_id)`

## core.rent_transactions



|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|trade_id|거래키|`uuid DEFAULT gen_random_uuid()`|아니요|
|source_key|원천거래ID|`text`|아니요|
|source_version|원천판본|`text`|아니요|
|legal_code|계약일법정동|`text`|예|
|sigungu_code|자치구코드|`text`|아니요|
|legal_dong_name|원천법정동명|`text`|아니요|
|legal_match_status|계약일매칭상태|`text`|아니요|
|housing_code|주택유형|`text`|아니요|
|contract_date|계약일|`date`|아니요|
|lease_kind|신규갱신|`text`|아니요|
|rent_type|임대유형|`text`|아니요|
|deposit_won|보증금(원)|`bigint`|아니요|
|rent_won|월세(원)|`bigint`|아니요|
|exclusive_area_m2|전용면적(㎡)|`numeric`|예|
|gross_floor_area_m2|연면적(㎡)|`numeric`|예|
|floor_no|층|`integer`|예|
|cancellation_status|취소상태|`text DEFAULT 'UNKNOWN'::text`|아니요|
|cancelled_at|취소일|`date`|예|

- `PRIMARY KEY (trade_id)`
- `UNIQUE (source_key, source_version)`
- `FOREIGN KEY (housing_code) REFERENCES ref.housing_types(code)`
- `FOREIGN KEY (legal_code) REFERENCES ref.legal_dongs(legal_code)`

## core.transit_stops

역/정류장·호선·좌표

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|release_id|배포|`bigint`|아니요|
|source_key|원천키|`text`|아니요|
|name|명칭|`text`|아니요|
|dong|행정동|`text`|예|
|address|주소|`text`|예|
|stop_type|정류장종류|`text`|아니요|
|line_name|노선|`text`|예|
|lon|경도|`numeric(11,7)`|예|
|lat|위도|`numeric(10,7)`|예|

- `PRIMARY KEY (release_id, source_key)`
- `FOREIGN KEY (release_id, dong) REFERENCES ops.release_dongs(release_id, dong)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`

## core.interest_rates

출처·금리 종류·기준일별 값과 단위

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|source|출처|`text`|아니요|
|rate_code|지표|`text`|아니요|
|as_of|기준일|`date`|아니요|
|rate_pct|연이율퍼센트|`numeric(10,6)`|아니요|
|source_version|원천판본|`text`|아니요|

- `PRIMARY KEY (source, rate_code, as_of, source_version)`

## ops.data_runs

수집·가공·검증 실행 이력과 재실행 계보, 배포 연결

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|data_run_id|적재키|`uuid DEFAULT gen_random_uuid()`|아니요|
|release_id|배포|`bigint`|예|
|dataset|데이터셋|`text`|아니요|
|manifest_uri|입력목록경로|`text`|아니요|
|checksum|검증값|`text`|예|
|retry_of|이전실행|`uuid`|예|
|status|상태|`text DEFAULT 'QUEUED'::text`|아니요|
|accepted_rows|통과행|`bigint`|예|
|rejected_rows|반려행|`bigint`|예|
|error_code|오류|`text`|예|
|created_at|생성|`timestamp with time zone DEFAULT now()`|아니요|
|finished_at|종료|`timestamp with time zone`|예|
|stage|적재단계|`text`|예|

- `PRIMARY KEY (data_run_id)`
- `FOREIGN KEY (release_id) REFERENCES ops.data_releases(release_id)`
- `FOREIGN KEY (retry_of) REFERENCES ops.data_runs(data_run_id)`

## contract.contract_documents

가림 파일 임시 위치와 독립적인 승인·추출 결과. object_key는 file_deleted_at이 기록될 때만 NULL이며 삭제 시각은 접수 이후다. expires_at은 접수 후 최대 24시간이다. 미확인은 1시간, 번호·읽기 실패·추출 완료는 즉시 정리한다.

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|document_id|문서키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|version|판본|`integer DEFAULT 1`|아니요|
|object_key|임시 키, 삭제 확인 시 NULL|`text`|예|
|file_digest|파일해시|`text`|아니요|
|created_at|접수|`timestamp with time zone DEFAULT now()`|아니요|
|expires_at|파기예정|`timestamp with time zone`|아니요|
|mask_state|가림검사|`text DEFAULT 'PENDING'::text`|아니요|
|approved_version|승인판본|`integer`|예|
|approved_at|승인|`timestamp with time zone`|예|
|confirmed_at|필드확인|`timestamp with time zone`|예|
|processing_id|처리키|`uuid DEFAULT gen_random_uuid()`|아니요|
|processing_state|처리상태|`text DEFAULT 'UPLOADED'::text`|아니요|
|error_code|오류|`text`|예|
|deposit_won|보증금|`bigint`|예|
|rent_won|월세|`bigint`|예|
|management_won|관리비|`bigint`|예|
|start_date|시작|`date`|예|
|end_date|종료|`date`|예|
|payment_day|납부일|`smallint`|예|
|address_cipher|주소암호문|`bytea`|예|
|file_deleted_at|실제 파일 삭제 확인 및 OCR 정리 시각|`timestamp with time zone`|예|
|lease_type|임대유형|`text`|예|
|review_expires_at|검토기한|`timestamp with time zone`|예|
|field_evidence|필드별근거|`jsonb`|예|
|item_id|추천후보키|`uuid`|예|

- `UNIQUE (object_key)`
- `PRIMARY KEY (document_id)`
- `UNIQUE (processing_id)`
- `UNIQUE (user_id, document_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## contract.ocr_pages

페이지별 OCR 교정본·좌표, 파일과 함께 만료

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|document_id|문서|`uuid`|아니요|
|user_id|회원|`uuid`|아니요|
|page_no|쪽|`integer`|아니요|
|ocr_cipher|OCR암호문|`bytea`|아니요|
|corrected_cipher|교정암호문|`bytea`|예|
|updated_at|갱신|`timestamp with time zone DEFAULT now()`|아니요|

- `PRIMARY KEY (document_id, page_no)`
- `UNIQUE (user_id, document_id, page_no)`
- `FOREIGN KEY (user_id, document_id) REFERENCES contract.contract_documents(user_id, document_id) ON DELETE CASCADE`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## contract.masking_reviews

검출 위치별 오탐 확인. 동일 판본 검사와 사용자 승인 분리

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|review_id|위치키|`uuid DEFAULT gen_random_uuid()`|아니요|
|document_id|문서|`uuid`|아니요|
|user_id|회원|`uuid`|아니요|
|version|검사판본|`integer`|아니요|
|page_no|쪽|`integer`|아니요|
|kind|민감정보종류|`text`|아니요|
|bbox|정규화좌표|`numeric[]`|아니요|
|false_positive|오탐확인|`boolean`|예|
|reviewed_at|판단시각|`timestamp with time zone`|예|

- `PRIMARY KEY (review_id)`
- `FOREIGN KEY (user_id, document_id, page_no) REFERENCES contract.ocr_pages(user_id, document_id, page_no) ON DELETE CASCADE`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## contract.contracts

직접 입력 또는 승인 필드로 등록한 계약. 문서 만료와 독립

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|contract_id|계약키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|document_id|원문참조|`uuid`|예|
|item_id|추천후보|`uuid`|예|
|notification_opt_in|알림동의|`boolean DEFAULT false`|아니요|
|created_at|등록|`timestamp with time zone DEFAULT now()`|아니요|
|deposit_won|보증금|`bigint`|예|
|rent_won|월세|`bigint`|예|
|management_won|관리비|`bigint`|예|
|start_date|시작|`date`|예|
|end_date|종료|`date`|예|
|payment_day|납부일|`smallint`|예|
|address_cipher|주소암호문|`bytea`|예|
|version|계약판본|`integer DEFAULT 1`|아니요|
|lease_type|임대유형|`text`|예|
|dong|행정동코드|`text`|예|

- `PRIMARY KEY (contract_id)`
- `UNIQUE (user_id, contract_id)`
- `FOREIGN KEY (dong) REFERENCES ref.admin_dongs(dong)`
- `FOREIGN KEY (item_id) REFERENCES reco.candidates(item_id)`
- `FOREIGN KEY (user_id, document_id) REFERENCES contract.contract_documents(user_id, document_id) ON DELETE SET NULL (document_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## contract.contract_clauses

분석판별 비식별 특약·위험도·근거 참조, 계약 또는 문서 소유

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|clause_id|특약키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|document_id|승인문서|`uuid`|예|
|document_version|문서판본|`integer`|예|
|contract_id|등록계약|`uuid`|예|
|analysis_version|분석판본|`integer`|아니요|
|ordinal|순번|`integer`|아니요|
|safe_text|비식별특약|`text`|아니요|
|risk_level|위험도|`text`|예|
|explanation|설명|`text`|예|
|evidence_ids|근거조각|`uuid[] DEFAULT '{}'::uuid[]`|아니요|
|created_at|생성|`timestamp with time zone DEFAULT now()`|아니요|
|contract_version|분석대상계약판본|`integer`|예|
|title|특약제목|`text`|예|
|check_points|확인할점|`text[] DEFAULT '{}'::text[]`|아니요|
|standard_difference|표준계약과차이|`text`|예|
|data_status|근거상태|`text`|예|

- `UNIQUE NULLS NOT DISTINCT (document_id, contract_id, analysis_version, ordinal)`
- `PRIMARY KEY (clause_id)`
- `FOREIGN KEY (user_id, contract_id) REFERENCES contract.contracts(user_id, contract_id) ON DELETE CASCADE`
- `FOREIGN KEY (user_id, document_id) REFERENCES contract.contract_documents(user_id, document_id) ON DELETE CASCADE`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## rag.sources

출처 문서 판본별 URL·종류·시행일·해시

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|source_id|출처키|`uuid DEFAULT gen_random_uuid()`|아니요|
|kind|문서종류|`text`|아니요|
|title|제목|`text`|아니요|
|uri|출처|`text`|아니요|
|edition|판본|`text`|아니요|
|digest|내용해시|`text`|아니요|
|effective_on|시행|`date`|예|
|valid_until|종료|`date`|예|
|approved_at|검증|`timestamp with time zone`|예|

- `PRIMARY KEY (source_id)`
- `UNIQUE (uri, edition)`

## rag.legal_chunks

문서 조각별 본문·위치·임베딩·모델 버전

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|chunk_id|조각키|`uuid DEFAULT gen_random_uuid()`|아니요|
|source_id|출처|`uuid`|아니요|
|ordinal|순서|`integer`|아니요|
|locator|인용위치|`text`|아니요|
|body|본문|`text`|아니요|
|embedding|벡터|`real[]`|예|
|model_version|모델판본|`text`|예|
|dimensions|차원|`integer`|예|

- `PRIMARY KEY (chunk_id)`
- `UNIQUE (source_id, ordinal)`
- `FOREIGN KEY (source_id) REFERENCES rag.sources(source_id)`

## policy.youth_policies

정책별 판본·기간·신청 방법과 적용 지역 코드

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|policy_id|정책판본키|`uuid DEFAULT gen_random_uuid()`|아니요|
|policy_key|원천정책키|`text`|아니요|
|version|판본|`text`|아니요|
|title|제목|`text`|아니요|
|summary|개요|`text`|아니요|
|region_codes|적용지역|`text[] DEFAULT '{}'::text[]`|아니요|
|opens_on|시작|`date`|예|
|closes_on|마감|`date`|예|
|apply_url|신청주소|`text`|예|
|required_docs|구비서류|`text[]`|예|
|source_uri|근거|`text`|아니요|
|published_at|게시|`timestamp with time zone`|예|
|category|정책분류|`text`|예|
|region_scope|적용지역범위|`text`|예|
|domain_type|세부 분류|`text`|예|
|period_status|접수 기간 제공 상태|`text`|예|
|opens_at_kst|접수 시작 시각(한국)|`time without time zone`|예|
|closes_at_kst|접수 종료 시각(한국)|`time without time zone`|예|
|display_placement|노출 위치|`text`|예|
|parent_id|상위 정책|`uuid`|예|
|eligibility_status|자격 판정 상태|`text DEFAULT 'UNKNOWN'::text`|예|

- `PRIMARY KEY (policy_id)`
- `UNIQUE (policy_key, version)`
- `FOREIGN KEY (parent_id) REFERENCES policy.youth_policies(policy_id)`

## policy.policy_eligibility

정책 판본별 조건 ID·비교 규칙·근거

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|condition_id|조건키|`uuid DEFAULT gen_random_uuid()`|아니요|
|policy_id|정책|`uuid`|아니요|
|field_code|비교필드|`text`|아니요|
|operator|비교방식|`text`|아니요|
|operands|기준값|`text[]`|아니요|
|description|표시문구|`text`|아니요|
|locator|근거위치|`text`|예|
|group_no|조건 묶음(팀 확인 필요)|`integer DEFAULT 1`|아니요|
|question_prompt|사용자질문|`text`|예|
|answer_type|답변형식|`text`|예|
|options|선택지|`jsonb`|예|

- `PRIMARY KEY (condition_id)`
- `FOREIGN KEY (policy_id) REFERENCES policy.youth_policies(policy_id)`

## life.policy_bookmarks

회원별 관심 정책, 중복 저장 금지

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|user_id|회원|`uuid`|아니요|
|policy_id|정책|`uuid`|아니요|
|saved_at|저장|`timestamp with time zone DEFAULT now()`|아니요|

- `PRIMARY KEY (user_id, policy_id)`
- `FOREIGN KEY (policy_id) REFERENCES policy.youth_policies(policy_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## life.visits

방문별 일정·추천 후보 연결과 장소 요약

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|visit_id|방문키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|item_id|추천후보|`uuid`|예|
|title|방문명|`text`|아니요|
|address_cipher|주소암호문|`bytea`|예|
|scheduled_at|방문예정|`timestamp with time zone`|예|
|template_version|양식판본|`text`|아니요|
|memo|메모|`text`|예|
|version|방문판본|`integer DEFAULT 1`|아니요|
|admin_dong_id|행정동코드|`text`|예|
|created_at|방문생성시각|`timestamp with time zone DEFAULT now()`|아니요|

- `PRIMARY KEY (visit_id)`
- `UNIQUE (user_id, visit_id)`
- `FOREIGN KEY (admin_dong_id) REFERENCES ref.admin_dongs(dong)`
- `FOREIGN KEY (item_id) REFERENCES reco.candidates(item_id)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## life.visit_checks

방문별 항목 문구와 상태. 초기 NULL

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|visit_id|방문|`uuid`|아니요|
|user_id|회원|`uuid`|아니요|
|code|항목|`text`|아니요|
|label|항목문구|`text`|아니요|
|status|점검결과|`text`|예|
|note|내용|`text`|예|
|checked_at|점검시각|`timestamp with time zone`|예|
|check_id|점검항목키|`uuid DEFAULT gen_random_uuid()`|아니요|
|category|점검분류|`text`|예|
|stage|방문전중후|`text`|예|
|version|항목판본|`integer DEFAULT 1`|아니요|

- `UNIQUE (check_id)`
- `PRIMARY KEY (visit_id, code)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`
- `FOREIGN KEY (user_id, visit_id) REFERENCES life.visits(user_id, visit_id) ON DELETE CASCADE`

## life.notification_rules

반복 규칙·대상·동의·다음 예정 시각

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|rule_id|규칙키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|kind|알림종류|`text`|아니요|
|contract_id|계약|`uuid`|예|
|policy_id|정책|`uuid`|예|
|dong|행정동|`text`|예|
|title|제목|`text`|아니요|
|next_at|다음예정|`timestamp with time zone`|예|
|repeat_rule|반복규칙|`text`|예|
|day_of_month|반복일|`integer`|예|
|version|수정판본|`integer DEFAULT 1`|아니요|
|event_id|연계일정|`uuid`|예|
|lead_days|사전일수|`integer DEFAULT 0`|아니요|
|enabled|활성|`boolean DEFAULT true`|아니요|
|threshold_pct|시세변동기준퍼센트|`numeric`|예|
|housing_codes|주택유형코드|`text[]`|예|

- `PRIMARY KEY (rule_id)`
- `UNIQUE (user_id, rule_id)`
- `FOREIGN KEY (dong) REFERENCES ref.admin_dongs(dong)`
- `FOREIGN KEY (policy_id) REFERENCES policy.youth_policies(policy_id)`
- `FOREIGN KEY (user_id, contract_id) REFERENCES contract.contracts(user_id, contract_id) ON DELETE CASCADE`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`

## life.notifications

회차별 알림과 읽음·월세 납입 확인 시각

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|notification_id|알림키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|rule_id|규칙|`uuid`|예|
|kind|종류|`text`|아니요|
|title|제목|`text`|아니요|
|body|본문|`text`|예|
|due_at|회차|`timestamp with time zone`|아니요|
|sent_at|발송|`timestamp with time zone`|예|
|read_at|읽음|`timestamp with time zone`|예|
|paid_at|월세납입확인|`timestamp with time zone`|예|
|created_at|알림생성시각|`timestamp with time zone DEFAULT now()`|아니요|

- `PRIMARY KEY (notification_id)`
- `UNIQUE (rule_id, due_at)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`
- `FOREIGN KEY (user_id, rule_id) REFERENCES life.notification_rules(user_id, rule_id) ON DELETE SET NULL (rule_id)`

## life.push_devices

회원별 여러 수신 기기와 해지·토큰 교체

|컬럼|의미|형식과 기본값|NULL 허용|
|---|---|---|---|
|device_id|기기키|`uuid DEFAULT gen_random_uuid()`|아니요|
|user_id|회원|`uuid`|아니요|
|platform|플랫폼|`text`|아니요|
|token_hash|토큰해시|`text`|아니요|
|token_cipher|토큰암호문|`bytea`|아니요|
|registered_at|등록|`timestamp with time zone DEFAULT now()`|아니요|
|revoked_at|해제|`timestamp with time zone`|예|

- `PRIMARY KEY (device_id)`
- `UNIQUE (token_hash)`
- `FOREIGN KEY (user_id) REFERENCES auth.users(user_id)`
