# 회원 주거지역 추천 API E2E 통합 검증

## 1. 목적

회원 주거지역 추천 서비스의 전체 API 흐름과 데이터 정합성을 검증한다. 개별 API의 정상 동작뿐 아니라 사용자 입력, 예산 계산, 시장 비교, 설계 확정, 생활 유형 분석, 가중치 저장 및 추천 결과 생성까지의 연속적인 서비스 흐름을 검증한다.

- 관련 이슈: #159, #164, #165
- 검증 기준일: 2026-12-29

## 2. 테스트 환경

| 항목 | 구성 |
|---|---|
| Python | 3.13.15 |
| pytest | 9.2.0 |
| 운영체제 | Windows |
| API Framework | FastAPI |
| 테스트 DB | SQLite In-memory |
| 모델 연동 | Mock Provider 및 Loopback HTTP |
| 추천 데이터 | 합성 Fixture 및 실제 Parquet |
| API 명세 | FastAPI OpenAPI |

## 3. 테스트 파일 구조

기존 test_auth.py에 집중되어 있던 통합 테스트를 기능별로 분리하였다. 공통 인증 및 데이터 생성 함수는 _support.py로 이동하고, 공통 Fixture는 conftest.py에서 관리한다.

| 파일 | 검증 대상 |
|---|---|
| conftest.py | 공통 Fixture |
| _support.py | 공통 테스트 Helper |
| test_auth.py | 회원 인증 |
| test_guest_flow.py | 비회원 서비스 |
| test_member_designs.py | 회원 독립생활 설계 |
| test_member_budget.py | 예산 계산 |
| test_member_market.py | 시장 시세 비교 |
| test_member_chat.py | 추천 챗봇 |
| test_member_chat_model.py | 추천 모델 연동 |
| test_member_lifestyle.py | 생활 유형 분석 |
| test_member_weights.py | 가중치 관리 |
| test_member_reports.py | 보고서 |
| test_member_recommendations.py | 추천 API |
| test_member_recommendation_worker.py | 추천 Worker |
| test_region_endpoints.py | 지역 조회 |
| test_member_recommendation_e2e.py | 회원 추천 전체 E2E |
| test_member_recommendation_openapi.py | Swagger 및 API 계약 |
| test_recommendation_real_data_e2e.py | 실제 Parquet 기반 추천 E2E |

## 4. 회원 추천 전체 검증 흐름

1. 회원 인증 및 독립생활 설계 생성
2. 추천 챗봇 세션 생성
3. 자연어 기반 조건 수집 및 사용자 확인
4. 경제·주거·통근 조건 저장
5. 가용 예산 상한 계산
6. 시장 월세 비교
7. 희망 월세 설정 및 최종 예산 재계산
8. 독립생활 설계 확정
9. 생활 유형 분석 및 가중치 제안
10. 사용자 가중치 확정 및 최신 가중치 조회
11. 추천 후보 조회 및 작업 접수
12. Worker 처리 및 추천 결과 목록·상세 조회

## 5. 주요 시나리오

| 시나리오 | 검증 결과 |
|---|---|
| 가용 예산 부족 | PASS |
| 가용 예산과 시장 중앙값 일치 | PASS |
| 가용 예산 충분 | PASS |
| 유효 거래 표본 부족 | PASS |
| 모델 장애 및 추천 작업 복구 | PASS |
| 소유권·버전 충돌·중복 요청 | PASS |

모델이 제안한 조건 및 가중치는 사용자 확인 없이 확정되지 않도록 검증하였다. 이전 계산 결과와 버전으로 설계를 확정하는 요청을 차단하고, 추천 재시도 시 기존 입력 Snapshot을 유지하도록 검증하였다.

## 6. API 계약 검증

회원 추천 관련 24개 Endpoint를 대상으로 다음 항목을 검증하였다.

- HTTP Method 및 Endpoint
- Operation ID 및 중복 여부
- Bearer 인증
- 성공 및 오류 응답 구조
- 요청·응답 Schema
- LIMITS 및 FINAL 계산 모드
- 생활 유형 분석 모드
- Idempotency-Key
- Swagger UI 및 OpenAPI JSON 접근

## 7. 실제 데이터 검증

실제 로컬 Parquet 데이터와 합성 HTTP 모델 서버를 연결하여 개발용 추천 흐름을 검증하였다.

- 전체 후보 행정동: 427개
- 점수 산출 행정동: 370개
- 추천 목록 항목: 12개
- 모델 HTTP 호출: 1회

위 수치는 개발용 데이터 및 합성 공간 평가 조건에서 얻은 결과이며 운영 환경의 추천 품질을 보장하지 않는다.

## 8. 회귀 오류 수정

추천 후보 조회 및 추천 작업 접수 API에 Cache-Control: no-store 응답 헤더를 복원하였다.

중복 테스트 함수 정의를 정리하고, 테스트 파일 분리 전후 기존 기능의 회귀 검증을 수행하였다.

## 9. 테스트 결과

| 구분 | 테스트 수 | 결과 |
|---|---:|---|
| 기존 단위 테스트 | 570 | PASS |
| 기존 통합 테스트 | 105 | PASS |
| 신규 회원 추천 E2E | 6 | PASS |
| 신규 OpenAPI 검증 | 33 | PASS |
| 실제 Parquet E2E | 1 | PASS |
| 합계 | 715 | PASS |

최종 실행 결과: 715 passed, 1 warning in 101.88s

기존 Starlette TestClient 관련 Deprecation Warning이 발생하였으며 테스트 실패는 없다.

## 10. 실행 방법

기본 회귀 테스트:

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
```

실제 Parquet 데이터를 포함한 전체 테스트:

```powershell
$env:ESCAPEHOME_REAL_PARQUET_E2E = "1"

try {
    .\.venv\Scripts\python.exe -m pytest backend/tests -q
} finally {
    Remove-Item Env:ESCAPEHOME_REAL_PARQUET_E2E -ErrorAction SilentlyContinue
}
```

## 11. 제한사항 및 후속 작업

현재 검증은 독립적인 SQLite DB, Mock Provider 및 개발용 Parquet 데이터를 기준으로 수행하였다.

다음 항목은 실제 연동 환경 확정 후 추가 검증한다.

- PostgreSQL 기반 API 통합 테스트
- DB 마이그레이션 적용 및 정합성 검증
- 실제 AI 모델 서버와의 입출력 계약 검증
- 실제 통근 및 생활 인프라 평가 결과 검증
- 운영 데이터 릴리스 승인 및 추천 품질 검증
- 운영 환경 Swagger 및 인증 연동 검증

실제 서비스 환경 검증이 남아 있으므로 #165 및 상위 이슈 #159는 종료하지 않는다.