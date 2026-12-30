# 회원 도우미 모델 및 근거 검증 연동 명세

- 관련 이슈: #177, #178, #179, #180
- 대상 API: API-066~070
- 내부 모델 API: M-002
- 공통 법률 근거 계약 참조: M-015
- 계약 상태: 모델 담당자 협의 전 개발 가안

## 1. 처리 구조

회원 인증 및 소유권 검증
-> 대화 Snapshot 확보
-> DB 트랜잭션 해제
-> 도우미 Supervisor 호출
-> 응답 상태 검증
-> 검색 근거 검증
-> 등록 출처 검증
-> 공개 답변 DTO 생성
-> 대화 상태 재검증 및 메시지 저장

## 2. 환경변수

| 환경변수 | 목적 |
|---|---|
| ASSISTANT_MODEL_ENDPOINT | M-002 전체 Endpoint |
| MODEL_SERVICE_TOKEN | 내부 서비스 인증 |
| MODEL_TIMEOUT_SECONDS | 모델 호출 Timeout |
| GUEST_LEGAL_SOURCE_REGISTRY | 회원/비회원 법률 출처 레지스트리 |
| ASSISTANT_POLICY_SOURCE_REGISTRY | 정책 출처 레지스트리 |

실제 인증 토큰 및 운영 설정은 Git에 저장하지 않는다.
모델 서버 미설정 시 503을 반환한다.

## 3. 모델 응답 근거 필드

| 필드 | 설명 |
|---|---|
| intent | 질의 유형 |
| answer_status | 전체 답변 상태 |
| legal_answer_status | 법률 답변 상태 |
| needs_clarification | 추가 정보 요청 여부 |
| citations | 답변에서 인용한 근거 ID |
| evidence | 모델 검색 근거 |
| claim_evidence | 주장별 근거 ID |
| index_version | 검색 인덱스 버전 |

## 4. 답변 상태

| 상태 | 처리 |
|---|---|
| ANSWERED | 근거 검증 후 공개 응답 |
| CLARIFICATION_REQUIRED | 추가 정보 요청 |
| NO_EVIDENCE | 근거 부족 안내 및 빈 출처 |
| 상태 또는 근거 불일치 | 502 |
| 모델 또는 출처 설정 미확보 | 503 |
| 모델 Timeout | 504 |

## 5. 출처 레지스트리

JSON 객체의 키는 모델 검색 근거 ID이다.

각 출처 객체는 다음 필드로 구성한다.

- source_id
- title
- reference
- url
- effective_date
- data_status

모델이 생성한 URL을 그대로 출처로 사용하지 않는다.
등록된 출처 ID, URL, 시행일을 검증한다.

운영 레지스트리는 검증된 원천 데이터로 구성해야 한다.

## 6. 질의별 처리 기준

- 법률: 등록 근거 검증 및 개인정보 마스킹
- 계약: 계약 안전 여부 또는 법적 효력 확정 금지
- 정책: 신청 자격 및 모집 여부 미확인 상태 유지

계약 및 정책 답변은 현재 보수적인 안내 문구를 제공한다.

## 7. 데이터베이스

- Schema: contract
- Table: chat_turns
- Column: assistant_metadata
- Type: JSONB
- Nullable: true
- Alembic: 0016_assistant_metadata

기존 메시지는 NULL로 유지한다.
신규 메시지는 검증된 공개 Metadata만 저장한다.

중복 요청과 대화 내역 조회 시 저장된 출처를 재사용한다.

## 8. 공개 API

API-068:
POST /api/v1/chats/{chat_id}/messages

API-069:
GET /api/v1/chats/{chat_id}/messages

답변 상태, 추가 질문, 인용 출처, 경고 문구를 제공한다.
내부 검색 근거, 인덱스 정보 및 Tool 결과는 공개하지 않는다.

## 9. 검증 현황

- 회원 도우미 관련 테스트: 79 passed
- #179 신규 테스트: 50
- 전체 테스트: 793 passed, 5 failed, 9 errors, 1 skipped
- 실패 및 오류: 비회원 도우미 및 Health API
- Alembic 오프라인 SQL 생성 검증 완료

## 10. 운영 적용 전 필수 확인

- 모델 담당자와 M-002 계약 확정
- 실제 운영 출처 레지스트리 확보
- 실제 PostgreSQL 마이그레이션 적용 승인
- LIVE 모델 통합 검증
- 법률 답변의 실제 주장과 원문 근거 간 정확성 검증
- 비회원 API 및 Health 회귀 오류 해결

현재 인용 정합성 검증만으로 법률 답변 내용의
정확성이나 전체 개인정보 제거를 보장하지 않는다.

공유 DB에는 승인 없이 마이그레이션을 적용하지 않는다.
