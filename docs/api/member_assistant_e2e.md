# 회원 도우미 챗봇 E2E 검증 및 개발 인계

- 관련 이슈: #177, #178, #179, #180
- 검증일: 2026-12-30
- 대상: API-066~070, M-002

## 1. 개발 목적

추천 챗봇과 독립된 도우미 챗봇 세션을 제공하고,
법률, 계약, 정책 관련 모델 답변의 출처 및 상태를 검증한다.

## 2. API

| Method | Endpoint | 기능 |
|---|---|---|
| POST | /api/v1/chats | 대화 세션 생성 |
| GET | /api/v1/chats | 대화 목록 조회 |
| POST | /api/v1/chats/{chat_id}/messages | 메시지 전송 |
| GET | /api/v1/chats/{chat_id}/messages | 대화 내역 조회 |
| DELETE | /api/v1/chats/{chat_id} | 대화 삭제 |

## 3. 주요 소스코드 및 함수

| 파일 | 핵심 함수 또는 클래스 | 역할 |
|---|---|---|
| router.py | send_message | API 요청 및 환경설정 전달 |
| service.py | send_message | 소유권, 유형, 중복 요청 검증 |
| service.py | _send_assistant_message | 도우미 처리 경로 |
| service.py | _persist_message | 검증된 메시지 원자적 저장 |
| service.py | _replay_message | 동일 요청 결과 재사용 |
| service.py | list_messages | 대화 내역 페이지네이션 |
| assistant_request.py | build_assistant_request | 모델 요청 및 이전 대화 구성 |
| assistant_service.py | request_assistant_response | 모델 호출 |
| assistant_service.py | validate_snapshot | 대화 상태 변경 검증 |
| assistant_contract.py | AssistantRequest | 모델 입력 DTO |
| assistant_contract.py | AssistantResponse | 모델 출력 DTO |
| assistant_answer.py | validate_answer_state | 답변 상태 정합성 검증 |
| assistant_evidence.py | validate_evidence_links | 검색 근거 및 인용 관계 검증 |
| assistant_sources.py | resolve_registered_citations | 등록 출처 매핑 |
| assistant_public.py | AssistantPublicMetadata | 공개 응답 DTO |
| assistant_reply.py | resolve_public_reply | 질의 유형별 공개 답변 구성 |
| assistant_model.py | AssistantModelClient.respond | 내부 모델 HTTP 호출 |
| model_http.py | ModelHttpClient.post | 인증, Timeout, HTTP 및 DTO 검증 |
| privacy.py | mask_personal_text | 정규식 기반 개인정보 마스킹 |
| pagination.py | message_cursor_position | Cursor 소유권 및 세션 검증 |
| models.py | ChatSession, ChatTurn | 세션 및 대화 데이터 저장 |

## 4. 데이터 정합성

- 모델 호출 전 Snapshot 확보
- 모델 호출 중 DB 트랜잭션 해제
- 모델 호출 후 소유권 및 Snapshot 재검증
- 동일 client_message_id 재전송 처리
- 컨텍스트 버전 및 대화 턴 변경 감지
- 검증 실패 시 신규 메시지 저장 금지

## 5. 보안

- 회원 인증 및 리소스 소유권 검증
- 내부 모델 서버에 회원 JWT 전달 금지
- 서비스 인증 토큰 사용
- 정규식 기반 개인정보 마스킹
- 내부 구조화 모델 데이터 공개 응답 제외
- 등록 출처 기반 인용 검증
- 다른 회원 및 세션의 Cursor 재사용 차단

## 6. DB 변경

- contract.chat_turns.assistant_metadata
- Nullable JSONB
- Alembic: 0016_assistant_metadata

기존 데이터와 추천 대화에는 NULL을 유지한다.

## 7. 테스트 결과

LIVE 테스트 추가 전 전체 회귀 테스트:

- 878 passed
- 1 skipped
- 1 warning
- 0 failed
- 0 errors

회원 도우미 관련 기존 테스트: 79 passed
신규 HTTP MockTransport E2E: 13 passed

## 8. E2E 테스트 구성

### MockTransport E2E

- 전체 대화 서비스 사이클
- 법률, 계약, 정책 연속 질의
- 최근 5턴 대화 유지
- 출처 저장 및 대화 재조회
- 중복 메시지 처리
- HTTP 오류 및 Timeout
- 허위 출처 및 미래 시행일 차단
- 페이지네이션 및 Cursor 범위 검증
- 모델 호출 중 삭제 및 대화 턴 변경
- Swagger 공개 응답 스키마

### LIVE E2E

RUN_ASSISTANT_LIVE_E2E=1 설정 시에만 실행한다.

필수 환경변수:

- ASSISTANT_MODEL_ENDPOINT
- MODEL_SERVICE_TOKEN
- GUEST_LEGAL_SOURCE_REGISTRY
- ASSISTANT_POLICY_SOURCE_REGISTRY

실제 모델과 통신하지만 DB는 격리된 SQLite를 사용한다.

## 9. 장애 해결 이력

- 비회원 API 및 Health Router 관련 기존 오류 해결 확인
- python-multipart 의존성 설치 후 계약서 테스트 정상화
- AssistantResponse의 citations 중복 선언 제거

## 10. 제한사항 및 후속 검증

- 실제 모델 서버 연결 및 출처 계약 검증 대기
- 실제 PostgreSQL 마이그레이션 및 Row Lock 검증 대기
- 계약 및 정책의 상세 판단은 후속 모델 계약 필요
- 등록 출처의 정합성만으로 답변의 법적 정확성을 보장하지 않음
- 정규식 마스킹은 모든 개인정보를 제거하는 방식이 아님
- 추천 실데이터 E2E는 별도 opt-in 테스트

공유 DB는 승인 없이 변경하지 않는다.

## 11. 최종 LIVE 연동 확인 결과

검증일: 2026-12-30

### 환경설정 확인

| 환경변수 | 상태 |
|---|---|
| ASSISTANT_MODEL_ENDPOINT | NOT_CONFIGURED |
| MODEL_SERVICE_TOKEN | NOT_CONFIGURED |
| GUEST_LEGAL_SOURCE_REGISTRY | NOT_CONFIGURED |
| ASSISTANT_POLICY_SOURCE_REGISTRY | NOT_CONFIGURED |
| DATABASE_URL | NOT_CONFIGURED |

### 최종 테스트 결과

- 전체 백엔드 회귀 테스트: 878 passed, 1 skipped
- HTTP MockTransport E2E: 13 passed
- 기본 LIVE E2E: 1 skipped
- 명시적 LIVE E2E: 1 failed (필수 환경설정 미확보)
- 실제 외부 모델 호출: 미실행
- 실제 PostgreSQL 검증: 미실행

### 개발 완료 범위

백엔드 구현 및 격리된 테스트 환경의 검증 완료.
실제 모델과 데이터베이스를 사용하는 운영 검증은 미완료.

모델 서버 및 등록 출처 데이터가 준비된 이후
LIVE E2E 테스트를 실행해야 한다.

공유 데이터베이스의 마이그레이션 및 동시성 검증은
DB 담당자 승인 이후 별도로 수행한다.
