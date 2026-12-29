
# 회원 추천 챗봇 및 AI 모델 서버 연동

- 관련 이슈: #162
- 상위 이슈: #159
- 선행 이슈: #160, #161
- 작성자: 안효원
- 작성일: 2026-12-29
- 상태: 백엔드 구현 및 합성 통합 테스트 완료

## 1. 개발 목적

사용자의 자연어 메시지에서 독립생활 및 주거지역 추천에
필요한 조건을 수집하고, 사용자 확인 상태와 대화 이력을
관리하며, AI 모델 서버와 연동한다.

모델이 생성한 추정값과 사용자가 확인한 실제 입력값을
분리하고, 검증된 예산 계산 및 시장 비교 결과를 기반으로
추천 대화를 진행한다.

## 2. 관련 API

| API ID | Method | Endpoint |
|---|---|---|
| API-066 | POST | /api/v1/chats |
| API-068 | POST | /api/v1/chats/{chat_id}/messages |
| API-108 | GET | /api/v1/chats/{chat_id}/context |
| API-109 | PATCH | /api/v1/chats/{chat_id}/context |
| API-017 | POST | /api/v1/designs/{design_id}/calculate |
| TBD-MEMBER-BUDGET-COMPARE | POST | /api/v1/designs/{design_id}/budget/compare |

기존 공개 Endpoint를 재사용하며 신규 공개 Endpoint는
추가하지 않는다.

## 3. 시스템 구성

Frontend
  -> Backend FastAPI
  -> RecommendationModelClient
  -> ModelHttpClient
  -> AI Model Server
  -> Recommendation Supervisor R0

경제성 계산:

API-017 LIMITS
  -> BudgetLimitProvider
  -> BudgetLimitModelClient
  -> R1-T01

시장 비교:

MarketEvidence
  -> MarketComparisonService
  -> 거래 데이터 조회
  -> 통근 조건 필터링
  -> 시장 월세 Q2 계산
  -> SHORT / SUFFICIENT 판정

백엔드는 모델 서버 내부 Agent를 직접 호출하거나
LLM의 자유 텍스트를 계산 근거로 사용하지 않는다.

## 4. 주요 모듈

| 파일 | 역할 |
|---|---|
| integrations/model_http.py | 공통 모델 HTTP 통신 |
| integrations/recommendation_model.py | 추천 Supervisor Adapter |
| integrations/budget_model.py | R1-T01 계산 Adapter |
| chats/model_contract.py | 내부 모델 입출력 계약 |
| chats/model_request.py | 모델 요청 및 이전 대화 구성 |
| chats/dialogue_state.py | 추천 대화 진행 조건 판단 |
| chats/budget_evidence.py | 예산 계산 근거 검증 |
| chats/market_evidence.py | 시장 비교 근거 검증 |
| chats/context.py | 사용자 입력 및 확인 상태 관리 |
| chats/schemas.py | 챗봇 입력 및 응답 스키마 |
| chats/repository.py | 최근 대화 이력 조회 |
| chats/service.py | 모델 호출 및 대화 저장 |
| chats/router.py | 공개 API 연결 |
| config.py | 모델 환경변수 관리 |
| main.py | 모델 Provider 생명주기 관리 |

## 5. 대화 컨텍스트 관리

### 5.1 입력 상태

- SUGGESTED: AI 또는 사용자가 제안한 미확정 조건
- CONFIRMED: 사용자가 명시적으로 확인한 조건
- DELETED: 사용자가 삭제한 조건

AI 추출 결과는 SUGGESTED 상태로 저장한다.

AI는 CONFIRMED 또는 DELETED 상태를 임의로 변경하지 않는다.

사용자의 명시적인 수정 및 확정은 API-109를 통해 처리한다.

실제 0원과 미입력 null을 구분한다.

### 5.2 경제 정보

- 월 실수령액
- 월 생활비 합계 또는 세부 지출
- 월 저축 목표
- 가용 자산
- 비상금
- 소득 유형

생활비 합계와 세부 지출의 중복 사용을 방지한다.

### 5.3 주거 및 통근 정보

- 주택 유형
- 최소·최대 보증금
- 희망 월세
- 최소·최대 전용면적
- 희망 지역
- 통근 목적지 좌표
- 최대 통근시간

## 6. 대화 진행 단계

1. 경제 필수 조건 수집 및 확인
2. 가용 예산 상한 계산 근거 확인
3. 주거 및 통근 조건 수집 및 확인
4. 시장 월세 비교
5. 희망 월세 확인
6. 최종 계산 및 설계 확정 단계 안내

단계 진행 조건은 백엔드가 판단한다.

실제 계산 또는 시장 비교가 완료되지 않은 상태를
완료로 간주하지 않는다.

최종 설계 확정 및 추천 실행은 기존 API에서 처리한다.

## 7. 모델 서버 연동

### 7.1 실행 모드

LEGACY:
기존 규칙 기반 챗봇을 사용한다.

MODEL:
내부 AI 모델 서버를 사용한다.
모델 Provider가 없거나 장애가 발생한 경우
LEGACY 모드로 자동 전환하지 않는다.

### 7.2 환경변수

RECOMMENDATION_CHAT_MODE=LEGACY
RECOMMENDATION_MODEL_ENDPOINT=
BUDGET_MODEL_ENDPOINT=
MODEL_SERVICE_TOKEN=
MODEL_TIMEOUT_SECONDS=15

실제 Endpoint 및 서비스 인증 계약은 모델 담당자와
협의한 후 적용한다.

### 7.3 통신 정책

- 내부 서비스 Bearer 인증
- HTTPS 사용
- 로컬 개발 환경에 한하여 loopback HTTP 허용
- Redirect 자동 추적 금지
- 시스템 프록시 환경변수 사용 제한
- 연결 재사용 및 종료 시 Client 정리
- 자동 재시도 미적용

15초는 HTTPX 타임아웃 설정값이며,
전체 API 실행 시간의 절대 상한을 의미하지 않는다.

## 8. 계산 근거 검증

### 8.1 가용 예산

다음 세 가지 입력을 비교한다.

- 챗봇의 사용자 확인값
- 현재 설계 저장값
- 계산 스냅샷의 입력값

일치하는 계산 근거만 모델에 전달한다.

경제 조건 변경 시 기존 계산 근거를 사용하지 않는다.

경제 조건이 동일하고 주거 조건만 변경된 경우
이전 경제 계산 근거를 대화에 활용할 수 있다.

시장 비교에는 최신 설계 버전의 계산 결과가 필요하다.

### 8.2 시장 비교

기존 #161 시장 비교 서비스를 재사용한다.

- 사용자 확인 주거 및 통근 조건 검증
- 설계 버전 및 계산 ID 검증
- 승인된 활성 데이터 릴리스 사용
- 거래 수집 기간 검증
- 거래 품질 및 유효 표본 검증
- 시장 월세 중앙값과 가용 월세 상한 비교

SHORT:
가용 월세 상한이 시장 월세 Q2보다 낮은 경우.

SUFFICIENT:
가용 월세 상한이 시장 월세 Q2 이상인 경우.

PARTIAL / NO_DATA:
표본 또는 데이터 품질 제한으로 확정하기 어려운 경우.

UNAVAILABLE:
데이터 또는 통근 서비스가 준비되지 않은 경우.

현재 구현에서는 OK 및 COMPLETE 조건을 충족한
비교 결과만 희망 월세 확인 단계 진행에 사용한다.

PARTIAL 결과의 허용 여부는 팀 협의 대상이다.

## 9. 개인정보 및 동시성

- 모델 요청 전 개인정보 패턴 마스킹
- 이전 대화 재마스킹
- 최근 5개 대화 턴 전달
- 이전 발화별 최대 1,200자 제한
- 사용자 인증 토큰의 모델 요청 전달 금지
- 모델 호출 중 챗봇 Row Lock 해제
- 모델 응답 이후 소유권 및 컨텍스트 상태 재검증
- 동일 client_message_id의 저장 결과 재사용
- 컨텍스트 버전 충돌 시 저장 차단
- 모델 장애 또는 응답 검증 실패 시 저장 차단

동시 요청에서 동일한 모델 호출 자체가 중복될 수 있으나
중복 메시지 저장은 방지한다.

정규표현식 기반 마스킹은 모든 개인정보의 제거를
보장하지 않으므로 실제 모델 전송 정책 검토가 필요하다.

## 10. 오류 처리

| HTTP | Error code | 설명 |
|---|---|---|
| 409 | CONTEXT_CONFLICT | 컨텍스트 또는 계산 근거 변경 |
| 409 | MARKET_RELEASE_CHANGED | 시장 데이터 변경 |
| 422 | INVALID_INPUT | 입력 검증 실패 |
| 429 | RATE_LIMITED | 대화 요청 제한 |
| 502 | INVALID_MODEL_RESPONSE | 모델 응답 검증 실패 |
| 502 | MODEL_UPSTREAM_ERROR | 모델 서버 HTTP 오류 |
| 503 | MODEL_PROVIDER_UNAVAILABLE | 모델 서버 미준비 |
| 503 | MODEL_CONFIG_INVALID | 모델 서버 설정 오류 |
| 504 | MODEL_TIMEOUT | 모델 서버 타임아웃 |

외부 모델 서버의 오류 메시지 원문을
클라이언트에게 직접 노출하지 않는다.

## 11. 테스트 결과

실행 환경:

- Windows
- Python 3.13.15
- pytest 9.2.0
- SQLite 테스트 DB
- FastAPI TestClient
- HTTPX MockTransport

| 테스트 | 추가 검증 수 |
|---|---:|
| 챗봇 컨텍스트 | 13 |
| 추천 모델 HTTP Client | 23 |
| 모델 요청 및 대화 이력 | 16 |
| 대화 상태 관리 | 19 |
| 예산 모델 Adapter | 20 |
| 예산 계산 근거 | 20 |
| 시장 비교 근거 | 19 |
| 회원 챗봇 API 통합 | 15 |
| 합계 | 145 |

최종 전체 회귀 테스트:

310 passed, 1 warning in 51.67s

기존 테스트 165개를 포함한 결과이다.

회원 챗봇 통합 테스트:

15 passed, 65 deselected, 1 warning in 12.80s

git diff --check: PASS

기존 Starlette TestClient의 HTTPX 관련
DeprecationWarning 1건이 남아 있다.

실제 AI 모델 서버 및 운영 PostgreSQL 연결 테스트는
수행하지 않았다.

## 12. 후속 작업 및 제한 사항

- 실제 모델 서버 Endpoint 및 인증 방식 확정
- Supervisor 입출력 필드 및 enum 확정
- R1-T01 실제 계산 결과의 수치 정합성 검증
- 자연어 응답의 계산 근거 일치 여부 검증
- 자연어 확인·건너뛰기 UX 및 모델 대화 품질 검증
- 실제 통근 Provider 연결
- 최소 거래 표본 및 데이터 품질 정책 확정
- 운영 시장 데이터 릴리스 승인
- 시장 비교 결과 영속 저장 및 캐싱 검토
- 동시 모델 호출 중복 방지 검토
- 실제 PostgreSQL 기반 통합 검증
- 공개 OpenAPI 정적 명세 갱신

별도의 DB 테이블이나 마이그레이션은 추가하지 않았다.

현재 시장 비교 결과는 요청 단위로 재조회되며,
영속적인 비교 완료 상태로 저장하지 않는다.
