# Swagger 기능 테스트 v8

> Swagger로 각 API 기능을 테스트하는 방법을 아래처럼 명확하고 명료하게 적는다.

````
### 9-3. 희망지역·통근 조건 저장 · `PUT /api/v1/designs/{design_id}/location` (API-013)

```json
{
  "version": 3,
  "location": {
    "selected_dong_ids": ["1111051500"],
    "region_selections": [
      { "region_level": "SIGUNGU", "region_code": "11620" },
      { "region_level": "LEGAL_DONG", "region_code": "1111010100" }
    ],
    "destination": { "longitude": 127.03, "latitude": 37.5 },
    "max_commute_minutes": 45
  }
}
```

**기대 결과:** `200`, `data.version: 4`와 `data.location`이 반환됩니다.
````

격리 PostgreSQL에서 Swagger의 **Authorize**에 회원 액세스 토큰을 넣습니다. 비회원 API는 토큰을 지우고 호출합니다. `{document_id}`, `{contract_id}`, `{chat_id}`는 이전 응답에서 받은 실제 값으로 바꿉니다. 공용 DB는 카탈로그 조회에만 사용했고, 모델은 모의 HTTP 응답으로 검증했습니다. API-055·056은 1차 제외입니다.

## 24. 계약서 접수·개인정보 검사·필드 추출

### 24-1. 계약서 업로드·검사 접수 · `POST /api/v1/contracts/documents` (API-053)

**입력:** `multipart/form-data`에서 `file`에 개인정보를 가린 합성 PDF·PNG·JPEG(최대 10 MiB)를 올립니다. `consent`에는 아래 JSON을 문자열로 입력합니다. `item_id`와 `replace_document_id`는 선택 항목입니다.

```json
{
  "accepted": true,
  "version": "v1"
}
```

**기대 결과:** `202`, `data.document_id`와 `data.document_status: CHECK_QUEUED`가 반환됩니다. 이후 호출에 `document_id`를 사용합니다. 파일 형식 오류는 `415`, 크기 초과는 `413`입니다.

### 24-2. 계약서 처리 상태 조회 · `GET /api/v1/contracts/documents/{document_id}/status` (API-054)

API-053에서 받은 `document_id`를 입력합니다.

**기대 결과:** `200`, `data.document_status`, `data.document_version`, `data.review_expires_at`, `data.file_delete_at`이 반환됩니다.

### 24-3. 개인정보 잔존 검사 요청 · `POST /api/v1/contracts/documents/{document_id}/mask` (API-057)

`document_id`를 입력하고 요청 본문을 비워 호출합니다.

**기대 결과:** `202`, `data.document_status: CHECK_QUEUED`가 반환됩니다. 업로드 때 이미 접수된 검사는 중복으로 생성되지 않습니다.

### 24-4. 개인정보 검사 결과 조회 · `GET /api/v1/contracts/documents/{document_id}/mask` (API-058)

모의 M-009가 오탐 후보를 반환하도록 설정하고 문서 워커를 실행한 뒤 조회합니다.

**기대 결과:** `200`, `data.check_version`과 `data.findings`가 반환됩니다. `REVIEW_REQUIRED`에서 검출 종류·페이지·좌표를 확인할 수 있습니다. 검출된 원문 값은 응답에 포함되지 않습니다.

### 24-5. 개인정보 검사 결과 승인 · `POST /api/v1/contracts/documents/{document_id}/mask/approve` (API-059)

`check_version`에는 API-058에서 받은 값을 넣습니다. 검출 항목이 없는 예시입니다. 오탐이 있으면 실제 `finding_id`마다 `NOT_PERSONAL_INFO` 결정을 넣습니다.

```json
{
  "check_version": 1,
  "approved": true,
  "decisions": []
}
```

**기대 결과:** `200`, `data.document_status: APPROVED`와 `data.approved: true`가 반환됩니다. 이전 검사 버전은 `409`입니다.

### 24-6. 계약서 필드 추출 요청 · `POST /api/v1/contracts/documents/{document_id}/extract` (API-060)

승인한 검사 버전으로 요청합니다.

```json
{
  "check_version": 1
}
```

**기대 결과:** `202`, `data.document_status: EXTRACT_QUEUED`가 반환됩니다. 개인정보 검사를 통과했어도 사용자 승인 전에는 `409`입니다.

### 24-7. 추출 필드·근거 조회 · `GET /api/v1/contracts/documents/{document_id}/fields` (API-061)

모의 M-010을 연결한 문서 워커에서 추출을 완료한 뒤 조회합니다.

**기대 결과:** `200`, `data.fields`, `data.field_evidence`, `data.version`이 반환됩니다. 최초 추출 때는 `data.confirmed: false`입니다. 모의 응답이 값이 있는 필드를 누락으로 표시하거나 빈 필드에 `AVAILABLE` 근거를 붙이면 해당 결과가 정상 추출로 저장되지 않습니다.

### 24-8. 추출 필드 수정·확정 · `PUT /api/v1/contracts/documents/{document_id}/fields` (API-062)

API-061에서 받은 최신 `version`과 확인한 전체 `fields`를 보냅니다.

```json
{
  "version": 1,
  "fields": {
    "lease_type": "MONTHLY_RENT",
    "deposit": 20000000,
    "monthly_rent": 500000,
    "clauses": []
  },
  "confirmed": true
}
```

**기대 결과:** `200`, `data.confirmed: true`와 증가한 `data.version`이 반환됩니다. 이전 `version`을 보내면 `409 FIELD_VERSION_CONFLICT`입니다.

### 24-9. 업로드 문서 삭제 · `DELETE /api/v1/contracts/documents/{document_id}` (API-075)

별도의 합성 문서 ID를 사용합니다. 요청 본문은 없습니다.

**기대 결과:** `204`와 빈 응답 본문이 반환됩니다. 다른 회원의 문서 ID를 사용하면 `404`입니다.

## 25. 등록 계약 관리·특약 분석·표준계약서 비교

### 25-1. 등록 전 문서 특약 분석 요청 · `POST /api/v1/contracts/documents/{document_id}/clause-analysis` (TBD-DOC-ANALYZE)

API-062로 필드 확인을 마친 `document_id`에 본문 없이 요청합니다.

**기대 결과:** `202`와 `data.job.job_type: CLAUSE_ANALYSIS`가 반환됩니다. 같은 버전으로 반복하면 기존 작업을 재사용합니다. 필드 확인 전에는 `409`입니다.

### 25-2. 등록 전 문서 특약 분석 결과 조회 · `GET /api/v1/contracts/documents/{document_id}/clause-analysis` (TBD-DOC-ANALYSIS-GET)

등록 전 문서의 `document_id`를 사용합니다. 모의 M-011을 연결한 워커 실행 전후로 각각 조회합니다.

**기대 결과:** 진행 중에는 `409`, 완료 후에는 `200`과 `data.analysis`가 반환됩니다. 필드를 다시 확정한 뒤 기존 분석에서 `data.analysis.stale: true`를 확인합니다.

### 25-3. 임대차 계약 등록 · `POST /api/v1/contracts` (API-071)

아래처럼 직접 입력하거나, 직접 입력 필드 대신 API-062에서 확인을 마친 `document_id`를 보냅니다.

```json
{
  "fields": {
    "lease_type": "MONTHLY",
    "deposit": 20000000,
    "monthly_rent": 500000,
    "end_date": "2028-12-31"
  }
}
```

**기대 결과:** `201`과 `data.contract.contract_id`, `data.contract.version: 1`이 반환됩니다. `notification_opt_in`을 생략하면 `false`입니다.

### 25-4. 등록 계약 목록 조회 · `GET /api/v1/contracts` (API-072)

Query에 `limit=1`을 지정합니다. `data.next_cursor`가 있으면 다음 호출의 `cursor`에 넣습니다.

**기대 결과:** `200`, 본인의 계약 목록인 `data.items`가 반환됩니다. 목록에는 직접 입력한 특약 자유문이 표시되지 않습니다. 잘못된 커서는 `400`입니다.

### 25-5. 등록 계약 수정 · `PATCH /api/v1/contracts/{contract_id}` (API-073)

계약의 현재 `version`으로 수정합니다.

```json
{
  "version": 1,
  "fields": {
    "end_date": "2029-01-31"
  },
  "notification_opt_in": true
}
```

**기대 결과:** `200`과 증가한 `data.contract.version`이 반환됩니다. 이전 버전으로 다시 수정하면 `409`입니다.

### 25-6. 등록 계약 삭제 · `DELETE /api/v1/contracts/{contract_id}` (API-074)

별도로 등록한 테스트 계약의 `contract_id`를 사용합니다.

**기대 결과:** `204`와 빈 응답 본문이 반환됩니다. 본인 계약 목록에서 해당 계약이 제외되고, 타인 계약 삭제 요청은 `404`입니다. 업로드 문서는 API-075로 별도 삭제합니다.

### 25-7. 등록 계약 특약 분석 요청 · `POST /api/v1/contracts/{contract_id}/clause-analysis` (API-063)

현재 계약 버전을 보냅니다.

```json
{
  "version": 1
}
```

**기대 결과:** `202`, `data.job.job_type: CLAUSE_ANALYSIS`가 반환됩니다. 이전 계약 버전으로 요청하면 `409`입니다.

### 25-8. 등록 계약 특약 분석 결과 조회 · `GET /api/v1/contracts/{contract_id}/clause-analysis` (API-064)

모의 M-011을 연결한 분석 워커를 실행한 뒤 조회합니다. 미확정 동작을 확인할 때는 모델 응답에 `review_status: UNKNOWN`과 등록된 근거 ID를 설정합니다.

**기대 결과:** `200`, `data.analysis.contract_version`, `data.analysis.clauses`가 반환됩니다. `UNKNOWN`인 분석의 설명은 `NOT_VERIFIED`이고 인용 배열은 비어 있습니다. 계약 수정 후 이전 결과는 `stale: true`를 반환합니다.

### 25-9. 표준 임대차계약서 비교 · `GET /api/v1/contracts/{contract_id}/standard-comparison` (API-065)

`CONTRACT_STANDARD_CATALOG`에 합성 표준 기준을 설정한 뒤 본인 계약을 조회합니다.

**기대 결과:** `200`, `data.standard_version`과 항목별 `MATCH`·`DIFFERENT`·`MISSING` 결과가 반환됩니다. 기준을 설정하지 않으면 `503 STANDARD_UNAVAILABLE`입니다.

## 26. 회원 도우미·비회원 법률 상담

### 26-1. 회원 도우미 대화 생성 · `POST /api/v1/chats` (API-066)

```json
{
  "chat_type": "ASSISTANT"
}
```

**기대 결과:** `201`, `data.chat.chat_id`가 반환됩니다. 같은 요청에 유효한 UUID 형식의 `contract_id`를 추가하면 현재 구현에서 `422 INVALID_CHAT_CONTEXT`입니다.

### 26-2. 회원 도우미 대화 목록 조회 · `GET /api/v1/chats` (API-067)

Query에 `chat_type=ASSISTANT`와 `limit=1`을 입력합니다.

**기대 결과:** `200`, 본인의 도우미 대화가 `data.items`에 반환됩니다. 다음 페이지가 있으면 `data.next_cursor`를 사용할 수 있습니다.

### 26-3. 회원 도우미 메시지 전송 · `POST /api/v1/chats/{chat_id}/messages` (API-068)

API-066에서 받은 `chat_id`와 새 `client_message_id`를 사용하고 모의 M-002를 설정합니다.

```json
{
  "content": "임대차계약을 맺은 뒤 확정일자는 언제 필요한가요?",
  "client_message_id": "9a7eda70-7243-4f29-a529-5a5af17bb75f"
}
```

**기대 결과:** `200`, `data.user_message`와 `data.assistant_message`가 반환됩니다. 같은 메시지 ID와 본문을 다시 보내면 기존 응답을 받습니다. 같은 ID의 본문을 바꾸면 `409`입니다. 근거가 없는 모의 응답으로는 `NO_EVIDENCE`를 확인합니다.

### 26-4. 회원 도우미 대화 내역 조회 · `GET /api/v1/chats/{chat_id}/messages` (API-069)

API-068로 메시지를 보낸 뒤 같은 `chat_id`로 조회합니다.

**기대 결과:** `200`, `data.items`에 사용자와 도우미 메시지가 반환됩니다. 저장된 도우미 답변 상태와 인용을 확인할 수 있으며 타인 대화는 `404`입니다.

### 26-5. 회원 도우미 대화 삭제 · `DELETE /api/v1/chats/{chat_id}` (API-070)

별도로 만든 테스트 대화의 `chat_id`를 사용합니다.

**기대 결과:** `204`와 빈 응답 본문이 반환됩니다. 삭제한 대화의 메시지 조회는 `404`입니다.

### 26-6. 비회원 도우미 질문 · `POST /api/v1/guest/chats/messages` (TBD-GUEST-CHAT)

Swagger의 회원 토큰을 지우고 아래 요청을 보냅니다. 모의 M-002에는 출처가 검증되지 않은 법률 결론을 `ANSWERED`로 설정합니다.

```json
{
  "chatbot_type": "ASSISTANT",
  "content": "임대차계약 조항이 궁금해요"
}
```

**기대 결과:** `200`, `data.answer_status: NO_EVIDENCE`, `data.legal_answer_status: NO_EVIDENCE`와 법률 질문 이용 안내가 반환됩니다.

### 26-7. 비회원 법률 질의응답 · `POST /api/v1/guest/legal/ask` (API-103)

Swagger의 회원 토큰을 지우고, 모의 M-015와 검증용 출처 레지스트리를 설정한 뒤 호출합니다.

```json
{
  "question": "임대차계약을 맺은 뒤 확정일자는 어떤 경우에 필요한가요?"
}
```

**기대 결과:** 근거가 확인되면 `200`, `data.answer_status: ANSWERED`와 `data.citations`가 반환됩니다. 모의 M-015의 검색 자료 효력일을 등록 출처와 다르게 설정하면 `502 INVALID_LEGAL_EVIDENCE`입니다.

## 27. 회원 정보·탈퇴 (#224)

Swagger의 **Authorize**에 합성 회원의 액세스 토큰을 넣습니다. 탈퇴는 별도로 만든 테스트 회원으로 수행합니다. 아래의 설계·작업·후보 ID는 이전 응답에서 받은 실제 값으로 바꿉니다. 쓰기 요청은 #224 격리 V08 PostgreSQL을 사용합니다.

### 27-1. 내 정보 조회 · `GET /api/v1/users/me` (API-005)

**입력:** 본문 없음. **기대 결과:** `200`, `data.user`에 토큰 소유자만 반환됩니다. 토큰을 지우면 `401`입니다.

### 27-2. 내 정보 수정 · `PATCH /api/v1/users/me` (API-006)

**입력:** `{"age_band":"35_PLUS","employment_type":"EMPLOYED","household_size":2}`. **기대 결과:** `200`, 이어서 내 정보 조회에 변경값이 반영됩니다.

### 27-3. 탈퇴 재인증 시작 · `POST /api/v1/users/me/deletion-reauth/start` (TBD-DELETION-START)

**입력:** `redirect_uri`에 테스트 카카오 앱에 등록된 콜백을 넣습니다. **기대 결과:** `200`과 인가 URL·state. 다른 세션의 확인 요청에는 이 state를 사용할 수 없습니다.

### 27-4. 탈퇴 재인증 확인 · `POST /api/v1/users/me/deletion-reauth` (TBD-DELETION-REAUTH)

**입력:** 테스트 카카오 콜백의 코드를 `authorization_code`에 넣고, `state`·이전 응답의 `flow_token`·동일한 `redirect_uri`를 입력합니다. **기대 결과:** `200`, `reauth_token`과 만료 시간. 같은 인가 요청을 재사용하면 거절됩니다.

### 27-5. 탈퇴 접수 · `DELETE /api/v1/users/me` (API-007)

**입력:** `{"confirmation":true,"reauth_token":"<27-4 토큰>"}`. **기대 결과:** `202 ACCEPTED`. 접수 후 이전 액세스 토큰으로 내 정보를 조회하면 `401`입니다. 격리 테스트의 카카오 응답은 모의입니다.

## 28. 독립생활 설계·예산 (#224)

### 28-1. 설계 생성 · `POST /api/v1/designs` (API-008)

**입력:** `{"title":"#224 합성 설계","assets":12000000,"monthly_income":3000000,"income_type":"EXPECTED"}`. **기대 결과:** `201`, `data.design.design_id`와 `version: 1`.

### 28-2. 내 설계 목록 · `GET /api/v1/designs` (API-009)

**입력:** `limit=10`. 다음 페이지가 있으면 반환된 `next_cursor`를 `cursor`로 넘깁니다. **기대 결과:** `200`, 내 설계만 표시됩니다.

### 28-3. 설계 상세 · `GET /api/v1/designs/{design_id}` (API-010)

**입력:** 28-1의 ID. **기대 결과:** `200`과 설계·지출·활성 확정판. 다른 회원 토큰은 `404`입니다.

### 28-4. 소득·저축 목표 수정 · `PATCH /api/v1/designs/{design_id}` (API-011)

**입력:** 최신 버전이 1이면 `{"version":1,"savings_goal_won":500000}`. **기대 결과:** `200`, 버전 증가. 이전 버전으로 수정하면 `409`입니다.

### 28-5. 지출 저장 · `PUT /api/v1/designs/{design_id}/expenses` (API-012)

**입력:** `{"version":2,"monthly_expenses_won":650000}`. **기대 결과:** `200`과 증가한 버전. 다음 쓰기에 반환 버전을 사용합니다.

### 28-6. 희망지역·통근 조건 · `PUT /api/v1/designs/{design_id}/location` (API-013)

**입력:** 최신 `version`과 `location`에 `region_selections: [{"region_level":"SIGUNGU","region_code":"11110"}]`, `destination: {"longitude":126.98,"latitude":37.55}`, `max_commute_minutes: 25`를 넣습니다. **기대 결과:** `200`과 저장된 통근 조건.

### 28-7. 희망 주거 조건 · `PUT /api/v1/designs/{design_id}/housing-conditions` (API-014)

**입력:** 최신 `version`과 `housing: {"max_deposit":10000000,"rent_limit_won":500000,"housing_types":["APARTMENT"],"min_area_m2":12.5}`. **기대 결과:** `200`과 저장된 조건.

### 28-8. 참고 생활비 가이드 · `GET /api/v1/expense-guides` (API-015)

**입력:** 예시 query `age_band=19-24&household_size=1`. 합성 `EXPENSE_GUIDE_CATALOG`에는 `data_version`과 `items`를 지정합니다. 각 항목에 `category`, `data_status`, `source`, `as_of`를 넣고 해당 집단의 연령대·가구원 수 및 금액을 기록합니다.

**기대 결과:** `200`과 기준일·출처·자료 버전. 표본 부족 항목의 금액은 `null`로 설정하고 응답에서 그대로 확인합니다. 가이드가 없으면 `503 DATA_UNAVAILABLE`입니다. 가이드 조회 전후 28-3의 지출이 같습니다.

### 28-9. 누락 지출 확인 · `POST /api/v1/designs/{design_id}/missing-expenses/check` (API-016)

**입력:** 설계 ID, 본문 없음. **기대 결과:** `200`과 입력된 지출 기준의 점검 결과.

### 28-10. 예산 계산 · `POST /api/v1/designs/{design_id}/calculate` (API-017)

**입력:** 최신 `version`. **기대 결과:** `200`, `calculation_id`와 계산 결과. 같은 항목으로 비교할 때 최종 희망 월세와 가용 월세 상한을 구분합니다.

### 28-11. 설계 확정 · `POST /api/v1/designs/{design_id}/revisions` (API-018)

**입력:** 최신 `version`, 28-10의 `calculation_id`, 필요 시 `budget_overrun_confirmed: true`. **기대 결과:** `201`과 `revision_id`.

### 28-12. 설계 확정판 목록 · `GET /api/v1/designs/{design_id}/revisions` (API-019)

**입력:** 설계 ID. **기대 결과:** `200`과 최신 확정판, 페이지 커서. 이전 확정판은 당시 값을 반환합니다.

### 28-13. 회원 시장 월세 비교 · `POST /api/v1/designs/{design_id}/budget/compare` (TBD-MEMBER-BUDGET-COMPARE)

**입력:** 최신 `version`과 28-10에서 발급한 `calculation_id`를 입력합니다. 월세 상한·주거·통근 조건은 서버가 해당 계산과 설계에서 읽습니다. **기대 결과:** 승인 릴리스와 표본을 준비하면 `200`과 Q2·표본 수. 승인 릴리스 없음은 `503`, 표본 부족이면 상태는 미확인입니다. 공용 트랜잭션에 테스트 데이터를 넣지 않습니다.

## 29. 라이프스타일·가중치 (#224)

### 29-1. 생활유형 질문 · `POST /api/v1/designs/{design_id}/lifestyle/questions` (API-105)

**입력:** 최신 `version`, `mode: "draft_preferences"`, `max_questions: 1`. **기대 결과:** `200`과 `question_set_id`, 질문과 선택지.

### 29-2. 생활유형 분석 · `POST /api/v1/designs/{design_id}/lifestyle/analyze` (API-106)

**입력:** 29-1의 `mode`, `version`, `question_set_id`와 해당 `question_id`·선택 답변으로 구성한 `answers`. **기대 결과:** 모의 분석 응답으로 `200`과 생활유형 제안. 제안 응답과 저장된 사용자 가중치는 별도입니다.

### 29-3. 가중치 저장 · `PUT /api/v1/designs/{design_id}/weights` (API-027)

**입력:** 최신 `version`, 확정 `revision_id`, `weights: {"housing_cost_weight":0.45,"commute_weight":0.35,"facility_weight":0.20,"facility_weights":{"hospital":1}}`. **기대 결과:** `200`과 API `weight_id`. 추천 실행용 확정 가중치가 없는 신규 회원의 연결은 #200 후속 작업에 남아 있습니다.

### 29-4. 최근 가중치 · `GET /api/v1/users/me/weights/latest` (TBD-WEIGHTS-LAST)

**입력:** 본문 없음. **기대 결과:** 기존 저장 응답에서 동일한 가중치와 일시가 확인됩니다. 처음 이용한 회원의 `latest`는 `null`이며 저장 시각을 알 수 없는 과거 값은 `LEGACY_UNKNOWN`입니다.

## 30. 추천 실행·결과 (#224)

### 30-1. 후보 조회 · `POST /api/v1/recommendations/candidates` (API-026)

**입력:** `{"revision_id":"<28-11 확정판>"}`. **기대 결과:** 승인 릴리스가 있을 때 `200`, 총 후보와 선택 후보 수. 타인의 확정판은 `422`입니다.

### 30-2. 추천 접수 · `POST /api/v1/recommendations` (API-028)

**입력:** `revision_id`, `weight_id`, 선택 헤더 `Idempotency-Key`. **기대 결과:** 실행용 확정 가중치와 승인 릴리스가 있으면 `202 QUEUED`. 같은 키·같은 본문은 같은 작업을 반환합니다.

### 30-3. 추천 작업 조회 · `GET /api/v1/recommendations/{job_id}` (API-029)

**입력:** 30-2의 작업 ID. **기대 결과:** `200`과 상태·진행률·오류 정보. 다른 회원은 `404`입니다.

### 30-4. 추천 목록 · `GET /api/v1/recommendations/{job_id}/items` (API-030)

**입력:** 완료된 작업 ID. **기대 결과:** `200`과 영역·목록 유형별 상위 결과. 완료 전에는 `409`입니다.

### 30-5. 추천 상세 · `GET /api/v1/recommendations/{job_id}/items/{item_id}` (API-031)

**입력:** 30-4의 행정동 항목 ID. **기대 결과:** `200`과 점수·표본·대표점의 당시 기록.

### 30-6. 추천 재시도 · `POST /api/v1/recommendations/{job_id}/retry` (API-032)

**입력:** 재시도 가능한 실패 작업 ID, 선택 헤더 `Idempotency-Key`. **기대 결과:** `202`와 새 작업 ID. 이미 성공한 작업은 `409`입니다.

### 30-7. 4위 이하 조회 · `GET /api/v1/recommendations/{job_id}/other-items` (TBD-REC-OTHER-RANKS)

**입력:** `region_scope=SEOUL&limit=20`, 필요 시 이전 응답의 `next_cursor`. **기대 결과:** `200`과 정상 순위 4위 이하 스냅샷. `SELECTED`는 당시 지역 선택으로 범위를 제한합니다. 다른 범위의 커서를 넘기면 `400`, 다른 회원은 `404`입니다.

### 30-8. 대표점 경로 · `GET /api/v1/recommendations/{job_id}/items/{item_id}/points/{point_no}/routes` (TBD-REC-ROUTES)

**입력:** 30-5의 대표점 번호. **기대 결과:** `200`, 계산 당시 저장된 최대 3개 경로와 기준 시각·통근 계산 버전. 저장된 경로가 없으면 빈 배열과 `ROUTE_UNAVAILABLE`입니다. 다른 회원 또는 존재하지 않는 대표점은 `404`입니다.

## 31. 추천 기록·고정 (#224)

### 31-1. 추천 기록 목록 · `GET /api/v1/users/me/recommendations` (TBD-REC-HISTORY)

**입력:** 본문 없음. **기대 결과:** `200`, 최근 완료 추천 최대 10개와 고정 추천 최대 5개. 같은 추천은 각 목록에 한 번만 나오며 두 목록에 모두 포함될 수 있습니다.

### 31-2. 과거 추천 상세 · `GET /api/v1/users/me/recommendations/{job_id}` (TBD-REC-HISTORY-DETAIL)

**입력:** 31-1의 작업 ID. **기대 결과:** `200`과 해당 목록 원소와 동일한 조건·예산·가중치·생활유형·상위 결과 및 판본. 다른 회원은 `404`입니다.

### 31-3. 추천 고정 · `PUT /api/v1/users/me/recommendations/{job_id}/pin` (TBD-REC-PIN)

**입력:** 완료된 작업 ID, 본문 없음. **기대 결과:** `200`과 `pinned: true`. 같은 요청을 반복해도 고정 개수가 늘지 않으며 여섯 번째 고정은 `409`입니다.

### 31-4. 추천 고정 해제 · `DELETE /api/v1/users/me/recommendations/{job_id}/pin` (TBD-REC-UNPIN)

**입력:** 같은 작업 ID. **기대 결과:** `200`과 `pinned: false`. 반복 해제 후에도 과거 추천 상세를 조회할 수 있습니다.

## 32. 청년 주거정책 (#226)

읽기·쓰기 예시는 격리 V08 PostgreSQL에서 실행합니다. 정책 ID는 목록에서 얻은 공개 코드를 사용하고, 회원 API는 Swagger의 **Authorize**에 합성 회원 토큰을 넣습니다. 공용 DB의 정책 조회는 공식 공개 뷰를 사용합니다.

### 32-1. 공개 정책 목록 · `GET /api/v1/policies` (API-033)

**입력:** 토큰 없이 `region_code=11&limit=20`. **기대 결과:** `200`과 공개 정책, 데이터 판본, 다음 커서. 미공개 정책은 목록에 나오지 않습니다.

### 32-2. 정책 상세 · `GET /api/v1/policies/{policy_id}` (API-034)

**입력:** 32-1의 공개 코드. **기대 결과:** `200`과 정책, 조건별 근거, 응답할 수 있는 질문 ID. 미공개 코드는 `404`, 토큰이 없으면 `401`입니다.

### 32-3. 관심 정책 저장 · `PUT /api/v1/policies/{policy_id}/bookmark` (API-035)

**입력:** 공개 코드, 본문 없음. **기대 결과:** `200` 및 `bookmarked: true`. 같은 계정으로 반복 저장해도 한 건만 표시됩니다.

### 32-4. 관심 정책 해제 · `DELETE /api/v1/policies/{policy_id}/bookmark` (API-036)

**입력:** 32-3의 공개 코드. **기대 결과:** `204`와 빈 본문. 계정의 저장 목록에서 사라집니다.

### 32-5. 내 관심 정책 · `GET /api/v1/users/me/policy-bookmarks` (API-037)

**입력:** 선택 `limit`, `cursor`. **기대 결과:** `200`, 내 관심 정책만 반환됩니다.

### 32-6. 신청 서류·작성 항목 안내 · `POST /api/v1/policies/{policy_id}/document-draft` (API-110)

**입력:** `{"policy_version":"1"}` 또는 현재 공개 판본, 확정 설계 연결 시 본인 `revision_id`를 추가합니다. **기대 결과:** `200`과 공고에 기록된 서류·출처. 등록되지 않은 작성 항목은 빈 배열, 이전 판본 요청은 `409`입니다.

### 32-7. 정책 추가 정보 조회 · `GET /api/v1/users/me/policy-profile` (API-111)

**입력:** 본문 없음. **기대 결과:** `200`, 처음 사용하거나 철회한 계정에서는 `profile`과 `consent`가 각각 `null`입니다.

### 32-8. 정책 추가 정보 저장 · `PUT /api/v1/users/me/policy-profile` (API-112)

**입력:** `{"consent":{"accepted":true,"version":"2026-11"},"applicant_homeless_scope":"HOUSEHOLD"}`에서 테스트 앱의 개인정보 동의 버전을 사용합니다. **기대 결과:** `200`, 확인일과 재확인 예정일. 첫 저장이나 재동의에 필요한 동의를 생략하면 `422`입니다.

### 32-9. 정책 추가 정보 삭제·철회 · `DELETE /api/v1/users/me/policy-profile` (API-113)

**입력:** 본문 없음. **기대 결과:** `204`, 32-7에 저장값이 없고 이후 판정에서 철회한 값을 사용하지 않습니다.

### 32-10. 정책 조건 비교 · `POST /api/v1/policies/{policy_id}/eligibility-check` (API-114)

**입력:** 32-2의 질문 ID를 사용해 `{"policy_version":"1","use_saved_profile":false,"answers":[{"question_id":"<질문 ID>","value":"HOUSEHOLD"}]}`. **기대 결과:** `200` 및 등록 조건별 상태·근거. 미응답은 `UNKNOWN`이고, 일회성 응답은 32-7에 저장되지 않습니다. 복합 규칙이 확정되지 않은 공고의 전체 판정은 `UNKNOWN`입니다.

## 33. 부동산 방문 점검 (#226)

### 33-1. 공개 방문 템플릿 · `GET /api/v1/visits/templates` (API-076)

**입력:** `template_version=1`. **기대 결과:** `200`, 방문 전·현장·방문 후 항목. 존재하지 않는 판본은 `404`입니다.

### 33-2. 방문 생성 · `POST /api/v1/visits` (API-077)

**입력:** `{"title":"합성 방문","template_version":1}`. 추천과 연결할 경우 소유한 게시 추천의 `item_id`를 추가합니다. **기대 결과:** `201`, 방문 ID·버전과 템플릿 복제. 타인 추천 ID는 `404`입니다.

### 33-3. 방문 목록 · `GET /api/v1/visits` (API-078)

**입력:** 선택 `limit`, `cursor`. **기대 결과:** `200`, 본인 방문만 반환됩니다.

### 33-4. 방문과 항목 상세 · `GET /api/v1/visits/{visit_id}` (API-079)

**입력:** 33-2에서 얻은 ID. **기대 결과:** `200`, 방문 정보와 단계별 항목·상태·버전. 타인은 `404`입니다.

### 33-5. 점검 항목 수정 · `PATCH /api/v1/visits/{visit_id}/checks/{check_id}` (API-080)

**입력:** `{"version":1,"status":"NEEDS_REVIEW","note":"추가 확인"}`. **기대 결과:** `200`과 증가한 항목 버전. 이전 버전을 재전송하면 `409`입니다.

### 33-6. 방문 정보 수정 · `PATCH /api/v1/visits/{visit_id}` (API-081)

**입력:** 최신 방문 `version`과 `memo`, 필요하면 `title` 또는 `scheduled_at`. **기대 결과:** `200` 및 증가한 방문 버전. 항목 메모와 별도입니다.

### 33-7. 방문 점검 요약 · `GET /api/v1/visits/{visit_id}/summary` (API-082)

**입력:** 본인 방문 ID. **기대 결과:** `200`, 세 상태의 합계가 전체 항목 수와 일치합니다.

### 33-8. 방문 삭제 · `DELETE /api/v1/visits/{visit_id}` (API-083)

**입력:** 본인 방문 ID. **기대 결과:** `204`, 다시 조회하면 `404`입니다. 연결했던 추천은 그대로 조회됩니다.

## 34. 보고서 버전·PDF (#226)

### 34-1. 보고서 생성 · `POST /api/v1/reports` (API-045)

**입력:** `{"revision_id":"<본인 확정 설계 ID>","title":"합성 보고서"}`, 선택 `job_id`. **기대 결과:** 보고서 워커가 설정되면 `202` 및 보고서 ID와 작업 ID.

### 34-2. 보고서 상태 · `GET /api/v1/reports/{report_id}/status` (API-046)

**입력:** 34-1의 보고서 ID. **기대 결과:** `200`과 최신 버전 작업 상태. 생성 후 `QUEUED`, 격리 워커 처리 후 `SUCCEEDED`입니다.

### 34-3. 내 보고서 목록 · `GET /api/v1/reports` (API-047)

**입력:** 선택 `limit`, `cursor`. **기대 결과:** `200`, 본인 보고서와 최신 완료 버전. 한 보고서를 여러 버전으로 중복 표시하지 않습니다.

### 34-4. 보고서 상세 · `GET /api/v1/reports/{report_id}` (API-048)

**입력:** 선택 `version=1`. 생략 시 최신 완료 버전. **기대 결과:** `200` 및 보고서 당시 원본. 최초 작업 완료 전에는 `409`입니다.

### 34-5. 새 버전 생성 · `POST /api/v1/reports/{report_id}/versions` (API-049)

**입력:** `{"revision_id":"<본인의 변경 확정 설계 ID>"}`, 선택 `job_id`. **기대 결과:** `202), 같은 보고서 ID와 새 작업 ID. 진행 중 재요청은 `409`, 기존 완료 버전은 조회됩니다.

### 34-6. 동일 보고서 버전 비교 · `GET /api/v1/reports/{report_id}/versions/compare` (API-050)

**입력:** `from_version=1&to_version=2`. **기대 결과:** `200`, 저장 당시 조건·예산·추천 변경 및 판본 차이. 동일 버전 비교는 `422`입니다.

### 34-7. PDF 생성 접수 · `POST /api/v1/reports/{report_id}/pdf` (API-051)

**입력:** `{"version":1}`. **기대 결과:** `202` 및 PDF 작업 ID. 같은 버전을 반복 요청하면 동일 작업을 반환합니다.

### 34-8. PDF 다운로드 링크 · `GET /api/v1/reports/{report_id}/pdf` (API-052)

**입력:** 선택 `version=1`. **기대 결과:** 격리 렌더러 완료 후 `200`, 단기 서명 경로와 만료 시각. 반환 경로를 같은 API 원본에 붙이고 같은 회원 토큰으로 조회하면 `application/pdf`가 내려옵니다. 생성 전 `409`, 다른 회원의 링크 발급은 `404`입니다.

### 34-9. 서로 다른 보고서 비교 · `GET /api/v1/reports/compare` (API-100)

**입력:** `report_ids=<보고서 A>&report_ids=<보고서 B>`. 선택 `versions`는 ID 순서에 맞춰 반복합니다. **기대 결과:** `200`과 두 보고서·변경 사항. 타인 보고서를 포함하면 `404`입니다.

## 35. 운영 및 데이터 파이프라인 (#226)

운영 경로는 격리 환경의 `ops.api_data_operators`에 등록된 합성 회원만 호출합니다. 격리 관리자가 `ops.api_data_inputs`에 승인 데이터셋·단계·고정 manifest를 등록합니다.

### 35-1. 생존 확인 · `GET /api/v1/health/live` (API-091)

**입력:** 토큰과 본문 없음. **기대 결과:** `200`. DB·워커 상태는 준비 확인에서 다룹니다.

### 35-2. 준비 확인 · `GET /api/v1/health/ready` (API-092)

**입력:** 토큰과 본문 없음. **기대 결과:** 필요한 DB 경로와 설정상 필수 워커가 준비되면 `200`. SQL 미적용이나 필수 워커 증적 누락은 `503`입니다.

### 35-3. 데이터 작업 이력 · `GET /api/v1/admin/data-runs` (API-093)

**입력:** 등록 운영자 토큰과 선택 `dataset`, `status`, `cursor`, `limit`. **기대 결과:** `200`, 공개 가능한 작업 정보만 반환합니다. 일반 회원은 `403`입니다.

### 35-4. 데이터 작업 접수 · `POST /api/v1/admin/data-runs` (API-094)

**입력:** `{"dataset":"<승인 테스트 데이터셋>","stage":"VALIDATE"}`. **기대 결과:** `202`, 작업과 상태 조회 ID. 같은 데이터셋·단계의 활성 작업은 `409`. 미등록 조합은 `422`이며 클라이언트가 명령·경로를 보낼 수 없습니다.

### 35-5. 실패 작업 재실행 · `POST /api/v1/admin/data-runs/{run_id}/retry` (API-095)

**입력:** 격리에서 실패로 전이한 작업 ID. **기대 결과:** `202` 및 `retry_of`가 포함된 새 작업. 대기·진행·완료 상태나 이미 재시도한 원본은 `409`입니다.

### 35-6. 공통 작업 상태 · `GET /api/v1/jobs/{job_id}` (API-098)

**입력:** 회원 추천·보고서·PDF·계약 분석 작업 ID 또는 계약서 업로드의 문서 ID. 운영 토큰으로는 운영 작업 ID도 조회할 수 있습니다. **기대 결과:** `200`과 종류·상태·시각. 타인 또는 권한 없는 운영 작업은 `404`입니다.

## #230 추천 챗봇 개정 계약

### 7단계 상태와 사용자 확인

1. 회원 토큰으로 추천 채팅을 만들고 소유한 설계 ID를 연결합니다. `GET /api/v1/chats/{chat_id}/recommendation-workflow`에서 단계, 누락 필드와 서버가 허용한 액션을 조회합니다.
2. 기존 채팅 컨텍스트 API로 경제·주거·통근 조건을 확인하고, 같은 값을 설계에 반영한 뒤 `POST /api/v1/designs/{design_id}/calculate`의 `LIMITS` 모드로 예산 상한을 저장합니다. 정기·일시 지원은 채팅 입력에서 원래 값과 구분하고 설계에서 각각의 합산값으로 검증합니다.
3. `POST /api/v1/chats/{chat_id}/recommendation-workflow/actions`에 조회한 `context_version`, `workflow_version`과 `action`을 보냅니다. `COMPARE_MARKET`은 월세 상한으로 제한하지 않은 표본에서 Q1·Q2·Q3를 산출합니다. 시장 상태가 `SHORT`이면 `CHOOSE_BUDGET_RESPONSE`에 안내된 `budget_choice`를 보낸 후 계속합니다.
4. 희망 월세를 확인한 뒤 `CONFIRM_HOUSING`, `SET_PRIORITY`를 실행합니다. 우선순위는 `housing`, `commute`, `life`를 한 번씩 지정합니다. 채팅의 사용자 발화 ID와 키워드로 `CONFIRM_SIGNALS`를 실행하고 `CONFIRM_INPUTS`로 입력을 확인합니다.
5. 실제 서버 대신 모의 V3.0 모델의 `OK` 분류 응답을 사용해 `CLASSIFY`를 실행합니다. 허위 발화 ID는 `502`, `NEEDS_INPUT`은 4단계 재수집으로 처리되는지 확인합니다.
6. 기존 설계 확정 API에서 FINAL 계산을 확정한 뒤 `CONFIRM_LIFESTYLE`를 실행합니다. 분류와 다른 유형을 선택하면 `override_description`을 함께 보냅니다. 승인 프리셋이 있는 격리 DB에서는 고정 50/30/20 가중치와 `revision_id`, `weight_id`가 반환됩니다.
7. 두 ID를 기존 `POST /api/v1/recommendations`로 보내 `202 QUEUED`를 확인합니다. 컨텍스트를 변경하고 같은 가중치로 신규 접수를 시도하면 `409 CONTEXT_CONFLICT`가 반환됩니다.

예시 액션 요청

```json
{
  "action": "SET_PRIORITY",
  "context_version": 2,
  "workflow_version": 2,
  "priority_order": ["commute", "housing", "life"]
}
```

### 모델·공용 Tool 모의 검증

- M-001은 `RECOMMENDATION_CHAT_MODE=MODEL` 및 `RECOMMENDATION_MODEL_CONTRACT_VERSION=3.0` 설정에서 V3.0 Supervisor 요청을 사용합니다. 모델의 다음 단계와 Tool 제안은 백엔드 상태를 직접 변경할 수 없습니다.
- S-T01~03은 동일한 계약으로 시장·추천 모드를 처리합니다. 모의 응답에서는 대표점과 통근 지표의 식별자·가중치·판본을 검증합니다. 후보·대표점·통근 주소와 출발 시각·라우팅 모드·판본은 `.env.example`의 `SPATIAL_` 설정을 사용합니다.
- 저장된 추천 결과는 기존 목록과 대표점 경로 조회를 사용합니다. 가격 중심 목록은 회원이 선택하고 활성 판본에 가격 순위 정책 버전이 있으며 모델 출력에 확인된 표본 근거가 있을 때 별도 필드에 표시합니다.
- 모델 헬스 주소는 `MODEL_HEALTH_LIVE_ENDPOINT`, `MODEL_HEALTH_READY_ENDPOINT`입니다. readiness 주소가 설정된 환경에서 모의 `503`은 백엔드 준비 상태에 반영되고, 백엔드 자체 liveness에는 영향을 주지 않습니다.
