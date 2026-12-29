# 회원 주거지역 추천 — 실제 거래 데이터 기반 개발 연동

- 관련 이슈: #164 / 상위 #159 / 후속 검증 #165
- 선행 이슈: #160, #161, #162, #163
- 작성일: 2026-12-29
- 상태: 개발용 구현 및 실제 Parquet + MOCK HTTP E2E 검증 완료, LIVE 연동 보류

## 1. 목적 및 범위

기존 합성 데이터 추천 경로를 유지하면서 확정 설계 및 확정 가중치를 실제 로컬 거래 데이터에 적용할 수 있는 개발용 추천 실행 경로를 추가한다. 실제 서비스 승인, PostgreSQL 연동, 좌표 사용 권한 및 실제 모델 서버 검증은 이 변경의 완료 범위에 포함하지 않는다.

## 2. 대상 API

| ID | Method | Endpoint | 역할 |
|---|---|---|---|
| API-026 | POST | /api/v1/recommendations/candidates | 후보 행정동 및 희망 지역 조회 |
| API-028 | POST | /api/v1/recommendations | 추천 Job 접수 |
| API-029 | GET | /api/v1/recommendations/{job_id} | 상태 및 진행률 조회 |
| API-030 | GET | /api/v1/recommendations/{job_id}/items | 순위 및 추천 목록 조회 |
| API-031 | GET | /api/v1/recommendations/{job_id}/items/{item_id} | 행정동 상세 분석 조회 |
| API-032 | POST | /api/v1/recommendations/{job_id}/retry | 실패한 작업 재시도 |
| M-007 (협의안) | POST | /internal/v1/recommendations/evaluate | 모델 서버 지역 평가 |

기존 외부 Request/Response 구조를 유지한다. 실행 모드는 서버 설정으로 관리하며 외부 요청에서 지정하지 않는다. M-007의 최종 계약은 모델 담당자와 합의해야 한다.

## 3. 실행 구조

```mermaid
flowchart TD
    A[확정 설계 및 가중치] --> B[Job Snapshot 생성]
    B --> C[ops.jobs 접수]
    C --> D{실행 모드}
    D -->|FIXTURE| E[Fixture Executor]
    D -->|DEVELOPMENT| F[Local Parquet Housing Provider]
    F --> G[거래 매핑 및 표본 집계]
    G --> H[M-007 MOCK HTTP 평가]
    H --> I[종합 점수 및 순위 산정]
    E --> J[추천 결과 저장]
    I --> J
    J --> K[목록 및 상세 조회]
```

| 모듈 | 책임 |
|---|---|
| executor.py | 실행 인터페이스 및 기존 Fixture 경로 |
| data_contract.py / data_provider.py | 거래 데이터 요청, 후보 및 표본 계약 |
| mapped_trade_repository.py / parquet_provider.py | 거래 원장·가격 표본·행정동 매핑 결합, 판본 및 SHA-256 검증 |
| housing_aggregation.py / housing_expansion.py | 조건별 거래 집계 및 공간 확장 순서의 순수 로직 |
| local_housing_provider.py | 행정동 마스터, 거래 기간 및 품질 정책 통합 |
| spatial_contract.py / spatial_provider.py | 대표점·통근·시설 평가 및 커버리지 계약 |
| model_contract.py / integrations/recommendation_evaluation.py | M-007 요청·응답 및 기존 ModelHttpClient 재사용 |
| scoring.py / result_builder.py | 결정론적 종합 순위 및 기존 API 응답 생성 |
| data_executor.py / runtime.py | 개발 전용 실행 경로 및 Provider Factory |
| job_snapshot.py / lease.py | 실행 조건 고정 및 개발용 Worker 장애 복구 |

## 4. 데이터 및 주거비 정책

개발 검증에 사용한 자료는 로컬 staging 산출물이며 운영 승인된 데이터 릴리스가 아니다.

| 자료 | 확인된 행 수 |
|---|---:|
| rental_transactions.parquet | 633,062 |
| rent_price_samples.parquet | 633,062 |
| admin_dong_rent_assignments.parquet | 427,852 |
| admin_region_master.parquet | 427 |
| 결합된 월세 거래 | 311,859 |

- 검증한 거래 기간: 2025-12-01~2026-11-30. 원천 수집 완전성은 별도 검증한다.
- 행정구역 기준일: 2026-10-30.
- 검증된 개발 데이터 판본: `d3a316a233f0404a2eae26d4d8bcbc5ac632edf73aa32be2afbeb032a13b8086`.
- 신규 월세 계약 중 사용자가 선택한 주택 유형 및 전용면적 조건을 충족한 유효 거래를 분모로 한다. 보증금 상한과 월세 상한을 동시에 충족한 거래를 분자로 한다.
- 면적 조건이 활성화된 경우 전용면적 결측 거래는 제외하며 다른 면적 값으로 대체하지 않는다.
- 행정동 미배정 거래는 제외한다. 추정 배정 및 취소 여부 미확인 거래의 포함 여부는 명시적인 표본 정책으로 관리한다.
- 개발 검증에서는 추정 배정과 취소 미확인 거래를 허용했다. 월세 결합 자료의 취소 상태는 미확인 상태였으므로 운영 적용 시 원천 검증 및 승인 정책이 필요하다.
- 개발용 최소 유효 표본 30건, 동 내부 조건 동시 충족 10건을 사용한다.
- 동 → 경계 외부 500m → 1km → 자치구 순 확장 로직은 구현했다. 실제 공간 증거를 연결하지 못한 경우 확장 필요 상태를 유지하며 임의 좌표·거리·표본을 생성하지 않는다.
- 법정동 선택에는 검증된 법정동-행정동 매핑이 필요하다. 미설정 상태에서는 해당 선택을 차단한다.

## 5. 점수 및 결과 처리

- 주거비 점수 H = 100 × (보증금·월세 상한 동시 충족 건수 / 유효 표본 건수).
- 총점 S = wH × H + wC × C + wF × F. 상위 가중치 및 활성 시설 하위 가중치는 확정값을 사용한다.
- 통근 상한 초과 및 통근 미확인은 통근 가중치가 0이어도 추천에서 제외한다.
- 양의 가중치가 적용되는 점수가 결측이면 총점을 확정하지 않는다. 임의 재정규화는 하지 않는다.
- 총점 내림차순, 동일 점수에서는 행정동 코드 순으로 정렬한다.
- 전체 순위를 계산한 다음 SELECTED/SEOUL, DEFAULT/WITHIN_LIMITS 목록별 최대 3개를 추출한다. 동 내부 충족 표본 기준을 만족해야 WITHIN_LIMITS에 포함한다.
- 기존 API 호환을 위해 동일 행정동도 범위 및 목록 종류별 item_id를 유지한다. 동일 행정동 ID 통합 정책은 미확정이다.
- 개발 모드 결과에는 MOCK 및 서비스 승인 미확인 경고를 제공한다. 실제 통근·시설 점수의 산식 및 대표점 가중치 재검증은 후속 과제다.

## 6. Job 및 Worker 정책

- 확정 설계 revision_id와 확정 weight_id를 사용한다.
- Snapshot에 주거 조건, 목적지, 통근 상한, 가중치, 실행 모드, 데이터/산식 판본, 거래 기간, 표본/순위 정책, 원천 파일 해시 및 행정구역 매핑 해시를 저장한다. 로컬 절대 경로와 서비스 토큰은 저장하지 않는다.
- 저장된 Snapshot과 실행 프로필이 불일치하면 실행을 차단한다. Idempotency-Key로 중복 요청을 방지하고 재시도 시 원본 Snapshot을 유지한다.
- FIXTURE Worker와 DEVELOPMENT Worker의 Job 선점 조건을 분리한다. 개발용 Job은 MOCK 응답만 허용한다.
- 개발용 Heartbeat 주기 20초, Lease 120초를 임시 적용한다. 만료 작업을 FAILED로 전환하고 claim_id로 이전 Worker의 늦은 결과 저장을 차단한다.
- 재시도 가능한 오류: INTERNAL_ERROR, MODEL_TIMEOUT, MODEL_PROVIDER_UNAVAILABLE, WORKER_LEASE_EXPIRED. DATA_UNAVAILABLE 및 MODEL_EVALUATION_FAILED는 자동 재시도 대상에서 제외한다.
- 기존 started_at을 개발용 마지막 Heartbeat 시각으로 재사용한다. 이는 DB 확정 전 임시 설계이며 외부 모델 실행 자체의 강제 종료를 보장하지 않는다.

## 7. 환경설정 및 실행

기본값은 FIXTURE다. 실제 운영 환경에서는 DEVELOPMENT를 활성화하지 않는다. LIVE는 지원하지 않는다. 개발 모드에서만 APP_ENV=development, 로컬 바인딩 파일, loopback M-007 주소 및 서비스 토큰을 명시해야 한다.

```dotenv
APP_ENV=development
RECOMMENDATION_JOB_MODE=DEVELOPMENT
RECOMMENDATION_DEVELOPMENT_CONFIG=data/storage/recommendation-development.json
RECOMMENDATION_EVALUATION_ENDPOINT=
MODEL_SERVICE_TOKEN=
MODEL_TIMEOUT_SECONDS=15
```

위 환경변수는 개발 설정의 구조를 보여 주기 위한 예시다. 실제 토큰이나 Endpoint는 저장하지 않는다. JSON에는 거래 기간, 기준일, 데이터 판본, 4개 Parquet 파일의 경로 및 SHA-256, 표본 정책, 순위 정책, 검증된 법정동 매핑이 필요하다. 로컬 설정 및 원천 파일은 Git에 포함하지 않는다.

Python 3.13 환경에서 개발 의존성의 pyarrow를 설치해야 한다. opt-in E2E는 자체 loopback HTTP 서버와 SQLite 테스트 DB를 사용하므로 실제 .env 및 공유 DB를 변경하지 않는다.

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
$env:ESCAPEHOME_REAL_PARQUET_E2E = "1"
try {
    .\.venv\Scripts\python.exe -m pytest backend/tests/integration/test_recommendation_real_data_e2e.py -v -s
} finally {
    Remove-Item Env:ESCAPEHOME_REAL_PARQUET_E2E -ErrorAction SilentlyContinue
}
```

## 8. 확인된 테스트 결과

환경: Windows, Python 3.13.15, pytest 9.2.0, SQLite, 실제 로컬 Parquet, 합성 loopback HTTP 모델.

| 테스트 | 확인 결과 |
|---|---|
| 전체 백엔드 단위 테스트 | 570 passed, 1 warning (4.06초) |
| 개발용 추천 통합 테스트 | 8 passed, 96 deselected, 1 warning (6.52초) |
| 추천 API 회귀 테스트 (Lease 변경 전) | 8 passed, 91 deselected, 1 warning (7.78초) |
| 실제 데이터 + MOCK HTTP E2E | 1 passed, 1 warning (20.49초) |

각 테스트 실행 범위는 중복될 수 있으므로 합산하지 않는다. 최종 전체 백엔드 회귀 테스트 결과는 PR에 별도로 기록한다. 기존 Starlette TestClient의 HTTPX DeprecationWarning 1건이 남아 있다.

E2E에서는 427개 행정동 중 370개에 종합 점수가 산출되었고, 4개 목록에 총 12개 항목이 반환되었다. 모델 HTTP 호출은 1회였다. 12개는 목록 항목 합계이며 고유 행정동 개수를 의미하지 않는다. 합성 공간 평가가 사용되었으므로 실제 서비스 품질이나 성능을 보증하지 않는다.

## 9. DB 및 후속 작업

이번 변경에서는 기존 ops.jobs JSON Snapshot 및 결과 구조를 활용하며 신규 테이블·컬럼·마이그레이션을 도입하지 않는다. 기존 Alembic 판본 확인 및 적용은 DB 설계 확정 이후 수행한다.

- 승인된 실제 서비스 데이터 릴리스 및 PostgreSQL 조회 연동
- 실제 대표점 생성, 경계 거리 조회, 통근 및 생활시설 평가
- 원천 좌표 사용 권한 및 데이터 서비스 승인
- M-007 최종 계약, 원천 공간 판본 고정, 점수·커버리지 검증
- PostgreSQL 동시성, Heartbeat 장애 복구, Lease 운영 정책 검증
- 관련 비교·보고서 등 후속 기능의 실제 데이터 일관성 검증
- 정적 OpenAPI 명세와 모델·프론트 계약 갱신
- #165 전체 통합 검증

#164의 실제 서비스 데이터 및 LIVE 모델 연동 완료 조건은 아직 충족하지 않았다. 개발 연동 PR에서는 `Refs #164`로 연결하며 이슈를 자동 종료하지 않는다.
