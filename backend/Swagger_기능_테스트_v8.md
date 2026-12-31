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

