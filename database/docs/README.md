# 본가탈출 v08 연동 안내

2026-12-30 · 백엔드·Flutter·모델 공통 · 개발 DB 기준

**먼저 할 일**은 백엔드에서 사용자 한 명으로 로그인 → 설계 저장 → 같은 사용자로 재조회를 연결하는 것이다. 다른 사용자로 같은 자료가 보이지 않는지 확인한다. 프론트는 이때 확정된 API 응답을 기준으로 가짜 저장소를 하나씩 교체한다. 테이블 변경이 화면 변경을 반드시 요구하는 것은 아니다.

[모델별 차이](Backend.md) · [53표 전체 컬럼](Tables.md) · [영역별 ERD](ERD.md) · [개발 계정](../permissions/README.md)

## 확인 기준

공용 개발 DB는 escapehome_dev_v08이다. 5차 백업에서 업무 53표·551열·외래 키 86개를 확인했다. 기본 544열에 정책 7열과 상위 정책 참조가 추가됐다. 비공개 자료 보관 1표와 이후 개발 변경 관리 2표를 포함하면 56표다. 백업 이후 팀원 변경은 별도 대조한다.

|기능|DB에서 볼 곳|개발할 때 주의할 점|
|---|---|---|
|회원·인증|auth.users, social_accounts, refresh_sessions, auth_challenges, user_consents|사용자 키는 user_id다. 소셜 가입·일반 가입과 세션 만료를 분리한다.|
|독립 설계|design.designs, expense_items, design_results, design_revisions|현재 입력과 계산 결과, 확정 당시 사본을 구분한다. 금액은 원 단위다.|
|선호·유형|design.preference_inputs, preference_weights, ref.lifestyle_presets|입력·유형·순위가 바뀌면 이전 가중치를 무효화한다. 아래 미반영 사항을 확인한다.|
|거래·공간|ref.admin_dongs, ref.boundaries, core.rent_transactions, core.rent_assignments, core.building_parcels|행정동과 법정동을 구별한다. 같은 공개 정보의 반복 행을 임의로 합치지 않는다. 좌표는 경도·위도 순서를 확인한다.|
|추천|reco.runs → ops.jobs → reco.candidates → reco.items / reco.points|사용자 결과는 reco.published에서 확인한다. 순위는 list_rank와 total_rank를 구분한다.|
|채팅|chat.sessions, chat.messages|session_id, seq, client_key와 safe_text를 확인한다. citation_ids와 기존 assistant_metadata는 의미가 다르다.|
|계약|contract.contract_documents, ocr_pages, masking_reviews, contracts, contract_clauses|소유자는 user_id다. 파일 삭제와 계약 저장의 수명이 다르다. object_key, 암호문, OCR 원문을 화면 응답에 그대로 넣지 않는다.|
|정책·대출|policy.published, policy.conditions, life.policy_bookmarks|대출은 정책 카드에서 공식 신청 링크로 연결한다. 상품별 금리·기간·한도 표를 만들지 않는다.|
|법률 검색|rag.sources, rag.legal_chunks, rag.searchable, rag.vector_search|비공개 eh_review는 앱에서 읽지 않는다. 자료 보관과 검색 준비 완료를 구분한다.|
|방문·알림|life.visits, visit_checks, notification_rules, notifications, push_devices|기기 등록·방문 체크·알림 상태를 사용자별로 분리한다.|

## 백엔드 작업 순서

1. backend/app/db/session.py와 modules/account부터 확인한다. dev_backend는 개발자 확인 계정이다. 앱에는 인증·회원 API·워커 역할을 각각 연결하고 실제 서비스 로그인 준비 여부를 DB 담당자와 확인한다. 관리자 계정을 앱에 넣지 않는다.
2. 회원 요청은 서버 인증으로 얻은 UUID를 같은 트랜잭션에 바인딩한다. 실패 시 롤백한다. 아래 $1은 파라미터 자리다. SQLAlchemy에서는 바인드 문법을 맞춘다.

~~~sql
BEGIN;
SELECT set_config('app.user_id', $1::text, true);
SELECT * FROM reco.published;
COMMIT;
~~~

3. modules/*/models.py뿐 아니라 repository, service, worker, 원시 SQL, 테스트 픽스처의 스키마와 JOIN도 점검한다. 조회·저장 모델과 화면 응답 모델을 분리해 기존 API 필드를 유지할 수 있는지 먼저 본다.
4. 설계·채팅·계약 문서 → 추천 작업과 결과 → 정책·방문·알림 순으로 연결한다. 재시도 시 중복 저장, 만료된 세션, 다른 회원 자료 접근, 실패 후 재조회도 시험한다.
5. 동작하는 요청과 성공·빈 결과·오류 JSON 예시, 필수값·단위·NULL 허용 여부를 프론트에 공유한다. 요청·응답 형식이 달라질 때는 API 명세와 테스트를 함께 갱신한다.

## Flutter 작업 순서

- frontend/lib/data/create_repositories.dart는 API_BASE_URL이 비면 전부 가짜 저장소를 사용한다. 주소를 넣어도 현재 실제 연동은 게스트 추천에 한정된다. 로그인·설계 등은 각 실제 저장소를 연결한 뒤 화면에서 확인한다.
- data/api/api_guest_recommendation_repository.dart에서 /guest/recommendations로 보내는 facility_weights를 확인한다. 모델 내부 group_weights를 모바일 요청 필드로 바로 치환하지 않는다. 최종 API에서 누가 가중치를 계산할지 맞춘다.
- data/api/recommendation_mapper.dart와 data/models/recommendation.dart는 그룹별 점수와 개별 시설 표시를 구분한다. 누락된 값과 실제 0점을 다르게 표시한다. 기존 채팅 응답 response_type, message, data, actions는 유지한다.
- data/models/policy.dart는 SUPPORT, LOAN, PUBLIC_RENTAL 세 값을 확인한다. domain_type은 세부 분류다. API 필터·응답 제공 여부는 백엔드와 확인한다. UNKNOWN은 자격 미판정이며 탈락으로 표시하지 않는다. apply_url이 비면 신청 버튼을 숨기거나 비활성 처리한다.
- ID는 API에서 받은 값을 유지한다. 원 단위 금액은 화면 표시 단계에서만 만원 등으로 변환한다. 날짜와 한국 시각을 구분하고 비어 있는 건축 연도는 미상으로 표시한다. 앱에 DB 접속 정보는 넣지 않는다.

## DB·모델 공동 변경이 필요한 부분

|항목|현재 구현|팀 결정 또는 다음 작업|
|---|---|---|
|우선순위|DB 트리거가 45/35/20 이외 값을 거부|50/30/20으로 변경하는 후속 SQL과 구버전 호환 시험이 필요하다.|
|시설|쇼핑 제외 14종, facility_weights와 개별 코드 검증|14종은 보존한다. 7그룹 매핑·10유형 프리셋·버전·그룹 점수 저장을 별도 변경한다.|
|결측|새 그룹 계산 규칙은 연동 전|과반 유효할 때만 남은 값으로 계산한다. 3개 중 2개는 계산, 1개는 정보 부족이다. ready=false이면 추천 실행을 중지한다.|
|판본·공개|거래 633,918건, 시설 226,050건, 교통 11,356건, 정책 26건 보관|판본 비활성·정책 미게시 상태다. 추천용 거래와 공개 정책이 0건이어도 정상이다. 개발 편의를 위해 원본을 사용자에게 노출하지 않는다.|

## PR 완료 조건

- [ ] 로그인한 A의 저장·재조회가 되고 B로는 A의 자료를 읽을 수 없다.
- [ ] 같은 요청 재전송, NULL, 미공개, 결과 없음, 서버 오류를 각각 시험했다.
- [ ] 프론트의 실제 API 연결 여부와 남은 가짜 저장소를 PR에 명시했다.
- [ ] 공용 DB 변경은 사전에 공유하고 실행한 SQL과 검증 결과·복구 방법을 PR에 첨부했다. 설치·적재 SQL을 재실행하지 않는다.
