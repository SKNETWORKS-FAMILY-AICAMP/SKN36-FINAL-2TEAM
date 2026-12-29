
# 회원 가용 예산 및 시장 월세 비교 API

## 1. 기본 정보

- 관련 이슈: #159, #161
- API ID: TBD-MEMBER-BUDGET-COMPARE
- Method: POST
- Endpoint: /api/v1/designs/{design_id}/budget/compare
- 인증: 회원 Access Token
- 선행 API: API-017 LIMITS
- 모델 계약: R1-T02 compare_budget_to_market
- 기준 명세: 전체 API Endpoint 목록 V08

## 2. 구현 목적

회원의 가용 월세 상한과 통근 및 주거 조건을
충족하는 서울 신규 월세 실거래 중앙값(Q2)을 비교한다.

## 3. 요청 필드

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| version | integer | Y | 최신 설계 버전 |
| calculation_id | UUID | Y | LIMITS 계산 결과 ID |

가용 월세와 시장 조회 조건은 서버 저장값을 사용한다.

## 4. 응답 필드

| 필드 | 설명 |
|---|---|
| design_id | 설계 ID |
| version | 설계 버전 |
| calculation_id | 비교 대상 계산 ID |
| status | OK / PARTIAL / NO_DATA |
| comparison_status | SHORT / SUFFICIENT / null |
| monthly_rent_q2_won | 시장 월세 중앙값 |
| comparison_rent_won | 사용자 가용 월세 상한 |
| sample_count | 유효 거래 표본 수 |
| period_start | 조회 시작일 |
| period_end | 조회 종료일 |
| coverage | 통근 평가 커버리지 |
| scope_status | COMPLETE / PARTIAL / UNKNOWN |
| data_version | 사용한 데이터 판본 |
| warnings | 데이터 품질 및 결측 경고 |

## 5. 시장 비교 기준

- 서울특별시
- 기준일을 포함한 최근 12개월
- 신규 월세 계약
- 선택 주택 유형 OR 조건
- 최대 보증금 이하
- 선택 면적 범위
- 최대 통근시간 이하
- 갱신 계약 및 전세 제외
- 통근 미확인 지역 제외

희망 월세, 가용 월세 상한, 최소 보증금,
희망 행정동으로 거래 표본을 제한하지 않는다.

## 6. 비교 산식

R_calc: 사용자 가용 월세 상한
Q2: 유효 거래 월세 중앙값

- R_calc < Q2: SHORT
- R_calc >= Q2: SUFFICIENT
- 평가 불가: null

거래 금액별 빈도를 집계하여 거래 단위 중앙값을 계산한다.
행정동별 중앙값의 평균은 사용하지 않는다.

## 7. 데이터베이스

- core.rent_transactions
- core.rent_assignments
- ops.data_releases

거래 데이터 연결 키:
release_id + record_id

시장 비교 과정에서는 DB 쓰기를 수행하지 않는다.

## 8. 모듈 구성

| 파일 | 역할 |
|---|---|
| schemas.py | API 및 모델 입출력 계약 |
| scope.py | 시장 조회 조건 변환 |
| repository.py | 설계 및 계산 스냅샷 조회 |
| trade_repository.py | 거래 조회 및 빈도 집계 |
| commute_provider.py | 통근 조회 인터페이스 |
| statistics.py | Q2 계산 및 예산 비교 |
| service.py | 시장 비교 처리 흐름 관리 |
| router.py | FastAPI Endpoint |

## 9. 보안 및 정합성

- 회원 인증 및 설계 소유권 검증
- 설계 버전 및 계산 ID 검증
- SQL 파라미터 바인딩
- 외부 Provider 응답 검증
- 비교 중 설계 및 릴리스 변경 확인
- Cache-Control: no-store
- 미확인 데이터를 0으로 대체하지 않음
- 임의의 거래 데이터 및 통근 결과 생성 금지


# 회원 가용 예산 및 시장 월세 비교 API

## 1. 기본 정보

- 관련 이슈: #159, #161
- API ID: TBD-MEMBER-BUDGET-COMPARE
- Method: POST
- Endpoint: /api/v1/designs/{design_id}/budget/compare
- 인증: 회원 Access Token
- 선행 API: API-017 LIMITS
- 모델 계약: R1-T02 compare_budget_to_market
- 기준 명세: 전체 API Endpoint 목록 V08

## 2. 구현 목적

회원의 가용 월세 상한과 통근 및 주거 조건을
충족하는 서울 신규 월세 실거래 중앙값(Q2)을 비교한다.

## 3. 요청 필드

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| version | integer | Y | 최신 설계 버전 |
| calculation_id | UUID | Y | LIMITS 계산 결과 ID |

가용 월세와 시장 조회 조건은 서버 저장값을 사용한다.

## 4. 응답 필드

| 필드 | 설명 |
|---|---|
| design_id | 설계 ID |
| version | 설계 버전 |
| calculation_id | 비교 대상 계산 ID |
| status | OK / PARTIAL / NO_DATA |
| comparison_status | SHORT / SUFFICIENT / null |
| monthly_rent_q2_won | 시장 월세 중앙값 |
| comparison_rent_won | 사용자 가용 월세 상한 |
| sample_count | 유효 거래 표본 수 |
| period_start | 조회 시작일 |
| period_end | 조회 종료일 |
| coverage | 통근 평가 커버리지 |
| scope_status | COMPLETE / PARTIAL / UNKNOWN |
| data_version | 사용한 데이터 판본 |
| warnings | 데이터 품질 및 결측 경고 |

## 5. 시장 비교 기준

- 서울특별시
- 기준일을 포함한 최근 12개월
- 신규 월세 계약
- 선택 주택 유형 OR 조건
- 최대 보증금 이하
- 선택 면적 범위
- 최대 통근시간 이하
- 갱신 계약 및 전세 제외
- 통근 미확인 지역 제외

희망 월세, 가용 월세 상한, 최소 보증금,
희망 행정동으로 거래 표본을 제한하지 않는다.

## 6. 비교 산식

R_calc: 사용자 가용 월세 상한
Q2: 유효 거래 월세 중앙값

- R_calc < Q2: SHORT
- R_calc >= Q2: SUFFICIENT
- 평가 불가: null

거래 금액별 빈도를 집계하여 거래 단위 중앙값을 계산한다.
행정동별 중앙값의 평균은 사용하지 않는다.

## 7. 데이터베이스

- core.rent_transactions
- core.rent_assignments
- ops.data_releases

거래 데이터 연결 키:
release_id + record_id

시장 비교 과정에서는 DB 쓰기를 수행하지 않는다.

## 8. 모듈 구성

| 파일 | 역할 |
|---|---|
| schemas.py | API 및 모델 입출력 계약 |
| scope.py | 시장 조회 조건 변환 |
| repository.py | 설계 및 계산 스냅샷 조회 |
| trade_repository.py | 거래 조회 및 빈도 집계 |
| commute_provider.py | 통근 조회 인터페이스 |
| statistics.py | Q2 계산 및 예산 비교 |
| service.py | 시장 비교 처리 흐름 관리 |
| router.py | FastAPI Endpoint |

## 9. 보안 및 정합성

- 회원 인증 및 설계 소유권 검증
- 설계 버전 및 계산 ID 검증
- SQL 파라미터 바인딩
- 외부 Provider 응답 검증
- 비교 중 설계 및 릴리스 변경 확인
- Cache-Control: no-store
- 미확인 데이터를 0으로 대체하지 않음
- 임의의 거래 데이터 및 통근 결과 생성 금지

## 10. 테스트 결과

실행 환경:
- Python 3.13.15
- pytest 9.2.0
- SQLite 테스트 DB

개발 전: 94 passed
신규 테스트: 61개
전체: 155 passed, 1 warning

검증 범위:
- 시장 조건 및 소유권 검증
- 거래 SQL 필터링
- 통근 조건 분류
- 중앙값 및 예산 비교
- 결측값 처리
- API 응답 및 OpenAPI
- 회원 인증부터 시장 비교까지 통합 테스트
- 비활성 릴리스 접근 차단

## 11. 서비스 연동 전 남은 작업

- 실제 통근 Provider 연결
- 최소 거래 표본 기준 확정 및 설정
- 취소 미확인 거래 처리 정책 확정
- 추정 행정동 배정 활용 정책 확정
- 릴리스 서비스 승인 메타데이터 검증
- 거래 데이터 기간 및 수집 완전성 검증
- PostgreSQL 환경 통합 테스트
- 실제 DB 스키마와 백엔드 ORM 정합성 확인
- 모델 R1-T02 실행 책임 및 인터페이스 합의

현재 테스트 결과는 백엔드 구현 및 합성 데이터
검증 결과이며 운영 서비스 사용 승인을 의미하지 않는다.
