
# 회원 생활 유형 분석 및 추천 가중치 연동

- 관련 이슈: #163
- 상위 이슈: #159
- 선행 이슈: #160, #161, #162
- 작성자: 안효원
- 작성일: 2026-12-29
- 상태: 백엔드 구현 및 합성 통합 테스트 완료

## 1. 개발 목적

사용자의 추천 챗봇 대화 내용을 기반으로 생활 유형을
분석하고 개인화된 추천 가중치를 제안한다.

설계 확정 이전에도 생활 유형 분석이 가능하도록 개선하며,
AI 제안값과 사용자의 최종 확정값을 분리한다.

기존에 확정한 추천 가중치를 새로운 설계에 재사용할 수
있도록 최근 가중치 조회 기능을 제공한다.

## 2. 관련 API

| API ID | Method | Endpoint |
|---|---|---|
| API-105 | POST | /api/v1/designs/{design_id}/lifestyle/questions |
| API-106 | POST | /api/v1/designs/{design_id}/lifestyle/analyze |
| API-027 | PUT | /api/v1/designs/{design_id}/weights |
| TBD-WEIGHTS-LAST | GET | /api/v1/users/me/weights/latest |

## 3. 주요 정책 변경

기존 생활시설 분류별 상·중·하 중요도 입력 방식을 제거한다.

변경된 방식에서는 AI 모델이 실제 사용자 대화를 분석하여
시설별 연속 가중치를 직접 제안한다.

- 생활 유형 10종 유지
- 생활시설 7개 분류 유지
- 중요도 0/1/2 단계 제거
- HIGH 원점수 환산 제거
- AI 기반 시설별 가중치 추론
- 사용자 직접 수정 및 최종 확인 유지

모델의 제안 결과는 자동 확정하지 않는다.

## 4. 서비스 이용 흐름

1. 추천 챗봇 대화
2. 사용자 생활 유형 분석
3. 추가 질문 및 생활 유형 후보 확인
4. AI 추천 가중치 제안
5. 사용자 확인 및 수정
6. 독립생활 설계 확정
7. 확정 가중치 저장
8. 주거지역 추천 실행

추천 실행 시 revision_id와 weight_id를 연결한다.

## 5. 생활 유형 분류

| 코드 | 유형 |
|---|---|
| growth | 자기계발형 |
| health | 건강관리형 |
| convenience | 생활편의형 |
| leisure | 여가문화형 |
| food | 음식생활형 |
| pet | 반려동물형 |
| vehicle | 차량이용형 |
| balanced | 균형형 |
| home | 집 중심형 |
| rest | 휴식형 |

생활 유형은 최대 3개 후보로 반환한다.

각 후보에는 다음 정보를 포함한다.

- type
- evidence_message_ids
- rationale

모델의 추론 근거는 실제 회원의 사용자 발화 ID를
참조해야 하며, 임의의 발화 ID는 허용하지 않는다.

발화 ID의 존재를 검증하지만 추론 내용의 의미적 정확성까지
보장하지는 않는다.

## 6. 생활시설 분류

- education: 교육
- health: 의료 및 건강
- convenience: 생활편의
- leisure: 여가문화
- food: 음식
- pet: 반려동물
- vehicle: 차량

기존 추천 엔진과의 호환성을 위해 현재 가중치는 개별
시설 코드 단위로 반환한다.

현재 백엔드 지원 시설 코드 14종을 사용하며 실제 운영
데이터 카탈로그와의 정합성 검증은 별도로 진행한다.

## 7. 가중치 처리

### 7.1 상위 가중치

- housing_cost_weight
- commute_weight
- facility_weight

기본 비중:

- 주거비: 0.45
- 통근: 0.35
- 생활시설: 0.20

AI는 사용자 발화를 기반으로 가중치를 제안한다.

각 비중은 0 이상 1 이하이며 정규화 후 합은 1이다.

### 7.2 시설별 하위 가중치

- 허용된 시설 코드만 사용
- 각 가중치는 0 이상 1 이하
- NaN 및 Infinity 허용 금지
- 생활시설 활성화 시 하위 비중 합계 1
- 생활시설 비활성화 시 하위 비중 null

기존 weights.py의 정규화 함수를 재사용한다.

### 7.3 사용자 확정

AI 제안에는 requires_confirmation=true를 포함한다.

AI 분석 요청은 확정 가중치를 생성하지 않는다.

API-027을 통한 명시적 저장 요청에서만 확정 가중치를
생성한다.

## 8. 설계 확정 전 분석

API-105 및 API-106에 draft_preferences 모드를 추가한다.

질문 세트 ID는 설계 ID와 설계 버전을 기반으로 생성한다.

설계가 변경된 경우 이전 버전의 질문 세트를 사용할 수 없다.

초안 상태의 분석 결과는 영속 저장하지 않는다.

## 9. 대화 기반 분석

API-106에 chat_preferences 모드를 추가한다.

요청 예시:

{
  "mode": "chat_preferences",
  "version": 1,
  "chat_id": "<chat_id>",
  "priority": "commute",
  "confirmed_lifestyle_type": null
}

회원이 소유한 현재 설계에 연결된 추천 챗봇 대화만 사용한다.

최근 사용자 발화 5개를 최대 1,200자씩 전달한다.

AI가 생성한 이전 답변은 생활 유형 추론 근거에서 제외한다.

사용자 발화는 모델 전송 전 개인정보 패턴을 마스킹한다.

모델 호출 중에는 DB 트랜잭션을 종료하며 응답 이후
설계 버전과 사용자 발화 변경 여부를 다시 확인한다.

## 10. 내부 모델 연동

### R2-T01: classify_lifestyle_type

- 생활 유형 후보 분류
- 사용자 발화 근거 반환
- 추가 질문 제안
- 누락된 생활시설 선호 영역 확인

### R2-T02: suggest_weights

- 상위 가중치 제안
- 개별 시설별 연속 가중치 제안
- 사용자 확인 필요 상태 반환

### 가중치 검증 및 정규화

백엔드에서 기존 정규화 함수를 사용한다.

상·중·하 중요도 환산은 수행하지 않는다.

실제 내부 모델 REST 경로 및 입출력 계약은 모델 담당자와
최종 합의해야 한다.

## 11. 환경변수

LIFESTYLE_CLASSIFICATION_ENDPOINT=
LIFESTYLE_WEIGHT_ENDPOINT=
MODEL_SERVICE_TOKEN=
MODEL_TIMEOUT_SECONDS=15

기존 ModelHttpClient를 재사용한다.

- 내부 Bearer 인증
- HTTPS 연결
- 로컬 loopback HTTP 허용
- Redirect 제한
- 모델 타임아웃 처리
- 모델 응답 스키마 검증

모델 주소 미설정 시 신규 대화 기반 분석은 503을 반환한다.

## 12. 최근 확정 가중치 조회

GET /api/v1/users/me/weights/latest

응답 상태:

- AVAILABLE: 최근 확정 가중치 조회 성공
- NO_HISTORY: 저장 기록 없음
- LEGACY_UNKNOWN: 이전 기록의 저장 시각 미확인

가중치의 created_at을 기준으로 최신 기록을 조회한다.

회원의 설계 및 확정본에 연결된 가중치만 조회한다.

조회 결과를 새로운 설계에 자동 저장하지 않는다.

## 13. DB 변경

테이블: design.preference_weights

추가 컬럼:

- created_at
- timestamp with time zone
- nullable
- 신규 레코드의 기본값: now()

Alembic revision:

0015_weights_created_at

기존 데이터의 저장 시각은 임의로 생성하지 않는다.

과거 저장 시각이 없는 가중치를 다시 확정하면 새 버전을
생성하고 실제 저장 시각을 기록한다.

기존 가중치 이력은 유지한다.

## 14. 주요 오류 처리

| HTTP | Error code |
|---|---|
| 404 | CHAT_NOT_FOUND |
| 404 | DESIGN_NOT_FOUND |
| 409 | VERSION_CONFLICT |
| 409 | REVISION_CONFLICT |
| 409 | CONTEXT_CONFLICT |
| 422 | INVALID_ANSWERS |
| 422 | INVALID_WEIGHTS |
| 422 | LIFESTYLE_INPUT_REQUIRED |
| 502 | INVALID_LIFESTYLE_RESPONSE |
| 502 | INVALID_LIFESTYLE_EVIDENCE |
| 502 | INVALID_WEIGHT_SUGGESTION |
| 503 | MODEL_PROVIDER_UNAVAILABLE |
| 504 | MODEL_TIMEOUT |

## 15. 테스트 결과

실행 환경:

- Windows
- Python 3.13.15
- pytest 9.2.0
- FastAPI TestClient
- SQLite
- HTTPX MockTransport

| 검증 영역 | 신규 테스트 수 |
|---|---:|
| 설계 확정 전 분석 | 6 |
| 생활 유형 및 발화 근거 검증 | 17 |
| 생활 유형 모델 Adapter | 25 |
| 대화 기반 분석 API | 6 |
| 최근 가중치 조회 및 확정본 검증 | 4 |
| 합계 | 58 |

기존 테스트: 310 passed

최종 회귀 테스트:
368 passed, 1 warning in 277.70s

기존 Starlette TestClient의 HTTPX 관련 DeprecationWarning
1건이 남아 있다.

## 16. 후속 작업

- 실제 R2 모델 서버 Endpoint 및 인증 계약 확정
- 실제 사용자 대화 기반 추론 품질 검증
- 운영 데이터의 활성 시설 카탈로그 연결
- 시설 코드 단위 및 그룹 단위 가중치 계약 최종 확정
- 초안 생활 유형 분석 결과의 영속 저장 정책 확정
- 분석 요청 제한 및 호출 비용 관리
- 공용 PostgreSQL 스키마 정합성 확인
- Alembic 마이그레이션 적용 및 검증
- 정적 OpenAPI 명세 갱신
- 추천 결과까지 연결되는 E2E 검증

실제 모델 서버 및 공용 PostgreSQL 마이그레이션 테스트는
아직 수행하지 않았다.
