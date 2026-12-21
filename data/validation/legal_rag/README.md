# 법령 데이터 검증

## 1. 목적

국가법령정보센터 공식 API와 기존 법령 핸들링 데이터를
비교하여 현행 판본, 시행일 및 조문 내용의 정합성을 검증한다.

미검증 법령이 PostgreSQL 및 pgvector 기반 RAG 서비스에
사용되는 것을 방지한다.

## 2. 실행 방법

프로젝트 루트의 .env에 LAW_API_OC를 설정한다.

국가법령정보 공동활용 API의 시행일 기준 목록 JSON 및
본문 XML 조회 권한이 필요하다.

실행 명령:

    python -m data.validation.legal_rag.verify_law_editions <source_run_id>

## 3. 검증 항목

- 원천 핸들링 데이터 SHA-256 무결성
- 법령 ID 및 MST
- 공포일 및 공포번호
- 현행 법령 시행일
- 공식 목록과 본문 메타데이터 일치 여부
- 최상위 조문 원문 일치 여부
- 조문 추가, 변경 및 제외 여부
- API 응답 오류 및 인증정보 노출 방지
- 후속 처리 대상 자동 분류

## 4. 후속 처리 상태

| 상태 | 설명 |
|---|---|
| RECOLLECT_REQUIRED | 법령 재수집 필요 |
| DETAILED_REVIEW_REQUIRED | 하위 조문 및 적용 조건 검토 필요 |
| VERIFICATION_REQUIRED | API 오류 또는 검증 불가 |

## 5. 결과 저장 경로

    data/validation/legal_rag/edition_verification/runs/
        {run_id}/edition_verification_report.json

기존 핸들링 데이터와 검증 결과는 덮어쓰지 않는다.

## 6. 실제 검증 결과

- 검증일: 2026-12-21
- 원천 실행 ID: 20261218T225402_7631
- 검증 실행 ID: 20261221T111206_aad8
- 전체 법령: 16개
- 판본 메타데이터 일치: 12개
- 공식 본문 메타데이터 일치: 16개
- 최상위 조문 일치: 12개
- 재수집 필요: 6개
- 세부 검토 필요: 10개
- API 오류: 0건

## 7. 테스트

    python -m pytest data/tests/test_law_editions.py -v

    python -m pytest data/tests -q

전체 회귀 테스트: 374 passed, 4 subtests passed

## 8. 활용 제한

판본 및 조문 검증 결과는 기술적 정합성 검증 결과이며
법적 적용 적합성이나 서비스 활용 승인을 의미하지 않는다.

하위 항·호·목, 부칙, 경과조치 및 법령 참조 관계는
후속 검증 대상으로 관리한다.

검증 결과에 따른 자동 승인 및 pgvector 적재는 수행하지 않는다.

## 9. 시행일 기준 법령 수집 및 판본 식별 개선 (Issue #105)

### 작업 목적

- 공포일 기준 본문 조회에 따른 시행 판본 불일치 해소
- 시행일 기준 목록 및 본문 조회 방식 통일
- 동일 MST 내 복수 시행 판본 구분
- 원천, 전처리, 핸들링 실행 이력 관리
- 법령 데이터 재현성 및 추적 가능성 확보

### 수집 및 처리 원칙

- 목록 조회: target=eflaw
- 본문 조회: target=eflaw, MST, efYd
- 목록과 본문의 메타데이터 불일치 시 수집 중단
- 미래 시행 법령 및 조문 혼입 방지
- 원천 및 전처리 데이터를 실행 ID별로 저장
- 기존 데이터와 승인 기록 보존
- Manifest 및 SHA-256 기반 무결성 검증
- 동일 입력에 대한 독립적인 핸들링 실행 결과 비교
- 미검증 데이터의 자동 활용 승인 금지

### 판본 식별 체계

| 구분 | 생성 기준 |
|---|---|
| 법령 판본 복합 키 | law_id + law_mst + effective_from |
| record_id | 복합 판본 키 + record_type + identity의 SHA-256 |
| law_edition_id | 복합 판본 키의 SHA-256 |
| handled_record_id | 데이터셋 및 원천 record_id 기반 SHA-256 |

하위 항·호·목은 상위 조문의 law_edition_id를 상속한다.

동일 법령 내 참조 관계는 law_edition_id를 기준으로
후보를 탐색하며, 법적 참조 관계는 별도 검증한다.

### 실행 방법

프로젝트 루트 .env에 LAW_API_OC를 설정한다.

시행일 기준 법령 목록 JSON, 본문 JSON 및
본문 XML 조회 권한이 필요하다.

#### 1. 수집

```bash
python -m data.collection.collect_rental_laws
```

#### 2. 전처리

```bash
python -m data.preprocessing.preprocess_rental_laws <collection_run_id>
```

#### 3. 재현성 비교용 핸들링

```bash
python -m data.handling.legal.run_legal_handling <reference_date> <preprocess_run_id>
```

#### 4. 통합 파이프라인

```bash
python -m data.handling.run_handling_pipeline legal_rag --previous <baseline_run_id> --preprocess-run <preprocess_run_id> --date <reference_date>
```

#### 5. 공식 법령 재검증

```bash
python -m data.validation.legal_rag.verify_law_editions <handling_run_id>
```

### 저장 구조

- Raw
  - storage/raw/legal/rental_laws/runs/{run_id}/
- Interim
  - storage/interim/legal/rental_laws/runs/{run_id}/
- Staging
  - storage/processed/.staging/legal_rag/runs/{run_id}/
- Handling Validation
  - validation/legal_rag/handling/runs/{run_id}/
- Pipeline
  - validation/legal_rag/pipeline/runs/{run_id}/
- Edition Verification
  - validation/legal_rag/edition_verification/runs/{run_id}/

모든 경로는 data 디렉터리를 기준으로 한다.

### 실제 실행 이력

| 처리 단계 | 실행 ID |
|---|---|
| 수집 | 20261221T112752_d2b8 |
| 전처리 | 20261221T113002_1506 |
| 재현성 비교 기준 | 20261221T113638_999a |
| 최종 핸들링 | 20261221T114037_829c |
| 공식 API 재검증 | 20261221T114141_b74b |

### 개선 결과

| 항목 | 개선 전 | 개선 후 |
|---|---:|---:|
| 판본 메타데이터 일치 | 12/16 | 16/16 |
| 최상위 조문 일치 법령 | 12/16 | 16/16 |
| 재수집 필요 법령 | 6 | 0 |
| 미래 시행 법령 판본 | 2 | 0 |
| 법령 레코드 | 3567 | 3562 |
| 하위 항·호·목 | 8123 | 8100 |
| 법령 참조 관계 | 6808 | 6785 |
| RAG Corpus | 15695 | 15667 |
| Lineage | 27090 | 27057 |

공식 최상위 조문 2428건이 모두 일치한다.

### PostgreSQL 적재 설계

법령 판본 테이블의 기본키는 law_edition_id로 구성한다.

복합 유일성 제약조건:

```sql
UNIQUE (law_id, law_mst, effective_from)
```

시행 기간 제약조건:

```sql
CHECK (
    effective_to IS NULL
    OR effective_to >= effective_from
)
```

effective_to가 NULL인 경우 시행 종료일이 확인되지
않았음을 의미할 수 있으므로 현행 여부를 단정하지 않는다.

실제 테이블 생성 및 pgvector 적재는 후속 작업으로 진행한다.

### 테스트 결과

- 전체 회귀 테스트: 407 passed
- 서브테스트: 4 passed
- 실패: 0건
- 경고: 1건
- 실행 시간: 23.00초
- JSONL 8종 재현성: PASS
- Lineage 무결성: PASS

### 버전 및 호환성

- 수집 버전: 2.0.0
- 전처리 버전: 2.0.0
- 공통 핸들링 버전 필드: 기존 1.0.0 유지
- 신규 전처리 실행은 collection_run_id 입력 필수
- 신규 핸들링 실행은 preprocess_run_id 명시 권장

공통 핸들링 버전 변경은 기존 계약 위험 모듈과
산출물 재현성에 영향을 주므로 별도 관리한다.

### 남은 검증 사항

- 하위 항·호·목 공식 원문 검증
- 부칙 및 경과조치 검증
- 과거 및 폐지 법령 판본 검증
- 법령 참조 관계 검증
- 계약 위험 및 판례 데이터의 신규 법령 ID 재연결
- 문서 품질 및 법적 적용 적합성 검토
- PostgreSQL 및 pgvector 적재

서비스 활용 승인 상태는 PENDING으로 유지한다.

## 10. 법령 상세 정합성 검증 (Issue #108)

### 실행

    python -m data.validation.legal_rag.verify_law_details <handling_run_id>

### 검증 범위

- 공식 법령 판본 및 메타데이터
- 최상위 조문 원문, 구조 및 시행일
- 하위 항·호·목 원문, 번호 및 부모 관계
- 부칙 원문 및 구조
- 별표·서식 API 데이터
- 법령 참조 대상 및 원문 위치
- 참조 대상 하위 조문 식별
- 입력 및 출력 SHA-256 추적

### 검증 결과

- 원천 실행 ID: 20261221T114037_829c
- 검증 실행 ID: 20261221T115012_7988
- 법령 판본: 16/16 MATCH
- 조문 구조: 2428/2428 MATCH
- 하위 조문: 8100/8100 MATCH
- 부칙: 674/674 MATCH
- 별표 및 서식: 147/147 MATCH
- 상세 레코드: 11349/11349 MATCH
- 참조 관계: 6785건
- 참조 무결성 오류: 0건

### 저장 경로

    data/validation/legal_rag/detail_verification/runs/{run_id}/

- detail_results.jsonl
- reference_review.jsonl
- detail_verification_report.json

### 활용 제한

- 참조 관계는 검증 후보로만 관리한다.
- 별표 첨부파일 자체의 내용 검증은 제외한다.
- 법적 적용 적합성을 자동 확정하지 않는다.
- 기존 데이터 및 승인 기록은 변경하지 않는다.
- 서비스 활용 승인 상태는 PENDING으로 유지한다.