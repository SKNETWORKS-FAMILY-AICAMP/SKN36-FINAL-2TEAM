# data/common

## 폴더 설명

데이터 처리 공통 모듈를 관리하는 디렉터리입니다.


## 1. 개요

본가탈출 프로젝트의 데이터 수집, 전처리, 핸들링,
품질 검증, 활용 승인 및 승격 과정에서 사용하는 공통 모듈이다.

팀원별 중복 코드 작성을 방지하고 데이터 처리 기준을 통일한다.

## 2. 모듈 구성

| 모듈 | 역할 | 관련 이슈 |
|---|---|---|
| manifest.py | 실행 이력 및 파일 해시 관리 | - |
| redaction.py | API Key 및 인증정보 보호 | - |
| promotion.py | 데이터 승격, 버전 관리, 롤백 | #61 |
| approval.py | 데이터 활용 승인 및 변경 이력 관리 | #64 |
| validation.py | 데이터 품질 및 무결성 검증 | #66 |
| metadata.py | 관리 산출물 자동 생성 | #69 |
| pipeline.py | 전체 데이터 처리 실행 및 상태 관리 | #71 |

## 3. 데이터 처리 흐름

```text
데이터 수집
    ↓
storage/raw/
    ↓ 전처리
storage/interim/
    ↓ 핸들링
storage/processed/.staging/
    ↓ validation.py
품질 및 무결성 검증
    ↓ metadata.py
관리 산출물 생성
    ↓ approval.py
독립 검토 및 활용 승인
    ↓ promotion.py
storage/processed/{domain}/
    ↓
후속 DB 적재 및 서비스 활용
```

pipeline.py는 위 과정의 실행 흐름과 상태를 관리한다.
manifest.py와 redaction.py는 필요한 모든 단계에서 사용한다.

## 4. 모듈별 사용 방법

### 4.1 manifest.py

실행 이력, 데이터 버전 및 파일 무결성을 관리한다.

| 함수 | 역할 |
|---|---|
| new_run_id() | 고유 실행 ID 생성 |
| now_kst() | 한국 기준 현재 시간 반환 |
| sha256_file() | 파일 SHA-256 해시 계산 |
| file_entry() | 파일 경로, 해시, 용량 추출 |
| git_commit() | 현재 Git 커밋 확인 |
| decide_status() | 수집 성공·부분 성공·실패 판정 |
| write_manifest() | Manifest 생성 및 인증정보 검사 |
| write_json_atomic() | JSON 파일 원자적 저장 |
| read_json() | JSON 파일 읽기 |
| verify_files() | 파일 무결성 검증 |
| load_latest_success() | 최근 성공 실행 조회 |
| publish_latest_success() | 성공 실행 포인터 갱신 |

사용 예시:

```python
from pathlib import Path
from data.common.manifest import (
    new_run_id, file_entry, write_manifest,
)

base = Path("data").resolve()
run_id = new_run_id()

write_manifest(
    base / "validation/example/manifest.json",
    {
        "run_id": run_id,
        "outputs": [
            file_entry(base / "storage/example.jsonl", base)
        ],
    },
)
```

### 4.2 redaction.py

API 인증값이 로그, URL, Manifest 등에 노출되는 것을 방지한다.

| 함수 | 역할 |
|---|---|
| redact() | 중첩 JSON 및 문자열 인증값 마스킹 |
| redact_text() | 문자열 인증값 마스킹 |
| redact_params() | 요청 파라미터 마스킹 |
| contains_secret() | 인증값 잔존 여부 확인 |
| assert_no_secret() | 인증값 잔존 시 예외 발생 |
| safe_error() | 인증정보가 제거된 오류 메시지 반환 |

사용 예시:

```python
from data.common.redaction import (
    redact, assert_no_secret, safe_error,
)

safe_data = redact(data, secrets=[api_key])
assert_no_secret(str(safe_data), secrets=[api_key])
```

API 인증값 원문, URL 인코딩 형태 및
OC, serviceKey 쿼리 파라미터를 처리한다.

### 4.3 validation.py

데이터 품질 및 참조 무결성을 검증한다.

| 함수 | 역할 |
|---|---|
| read_records() | CSV, JSONL, Parquet 읽기 |
| validate_rows() | 레코드 단위 품질 검증 |
| check_counts() | 데이터 건수 정산 |
| check_files() | 파일 무결성 검증 |
| check_reproducibility() | 실행 결과 해시 비교 |
| check_quality() | 활용 승인 및 승격 전 품질 확인 |
| write_report() | 검증 보고서 생성 |

사용 예시:

```python
from data.common.validation import (
    read_records, validate_rows,
)

rows = read_records(output_path)

result = validate_rows(
    rows,
    required=["adm_cd", "latitude", "longitude"],
    not_null=["adm_cd", "latitude", "longitude"],
    primary_key=["adm_cd"],
    types={"adm_cd": str},
    ranges={
        "latitude": (-90, 90),
        "longitude": (-180, 180),
    },
)

if result["status"] == "FAIL":
    raise ValueError(result["errors"])
```

validate_rows() 추가 검증 옵션:

| 옵션 | 역할 |
|---|---|
| required | 필수 컬럼 |
| not_null | 결측치 허용 여부 |
| types | 데이터 타입 |
| primary_key | 기본키 및 중복 |
| references | 외래키 참조 관계 |
| ranges | 수치 및 좌표 범위 |
| allowed | 허용값 |
| dates | ISO 날짜 형식 |
| periods | 시작일 및 종료일 관계 |
| expected_count | 예상 데이터 건수 |

CSV는 문자열로 읽으며 숫자형 변환은 전처리에서 수행한다.

### 4.4 metadata.py

핸들링 완료 이후 필요한 관리 산출물을 자동 생성한다.

| 함수 | 역할 |
|---|---|
| get_schema() | 실제 데이터 기반 스키마 추출 |
| save_xlsx() | Excel 정의서 생성 |
| build_lineage() | 원천 및 파생 데이터 관계 검증 |
| generate_metadata() | 전체 관리 산출물 생성 |

사용 예시:

```python
from data.common.metadata import generate_metadata

generate_metadata(
    dataset=dataset_id,
    run=run_id,
    inputs=input_paths,
    outputs=output_names,
    id_columns=id_columns,
    relations=lineage_relations,
    results=validation_results,
    features=service_features,
    actor="담당자",
    previous_run=previous_run_id,
    pytest_status=test_status,
    definitions=feature_definitions,
    warnings=warnings,
)
```

주요 입력값:

| 항목 | 설명 |
|---|---|
| inputs | data/ 기준 원천 파일 상대 경로 |
| outputs | staging 실행 폴더 기준 출력 파일명 |
| id_columns | 파일별 고유 식별자 컬럼 |
| relations | 원천 및 파생 데이터 연결 관계 |
| results | 실제 데이터 품질 검증 결과 |
| features | 서비스 기능별 출력 파일 목록 |
| actor | 담당자 |
| previous_run | 재현성 비교 실행 ID |
| pytest_status | 실제 pytest 실행 결과 |
| definitions | 파생 항목명, 생성 기준, 활용 목적 |
| warnings | 미해결 검토 사항 |

Lineage 연결 예시:

```python
relations = [{
    "output_file": output_relative_path,
    "handled_record_id": handled_id,
    "input_file": input_relative_path,
    "input_record_id": source_id,
    "relation_type": "SOURCE",
}]
```

파일 경로는 data/ 기준 상대 경로를 사용한다.

자동 생성 산출물:

```text
validation/{dataset}/handling/
├── service_eligibility.json
└── runs/{run_id}/
    ├── manifest.json
    ├── schema.json
    ├── validation_report.json
    ├── data_dictionary.xlsx
    ├── feature_definition.xlsx
    └── handling_report.md

storage/processed/.staging/{dataset}/runs/{run_id}/
└── lineage.parquet
```

### 4.5 approval.py

데이터셋 및 서비스 기능별 활용 승인 상태를 관리한다.

| 함수 | 역할 |
|---|---|
| create_pending() | 활용 승인 대기 기록 생성 |
| transition() | 승인 상태 변경 및 이력 기록 |

승인 대기 기록 생성:

```python
from data.common.approval import create_pending, transition

create_pending(
    dataset_id,
    run_id,
    {"feature_id": ["output.jsonl"]},
    actor="담당자",
)
```

generate_metadata()를 사용하면 승인 대기 기록도 생성되므로
create_pending()을 중복 호출하지 않는다.

독립 검토:

```python
transition(
    dataset_id, run_id, "feature_id", "IN_REVIEW",
    actor="검토자",
    reason="품질 및 원문 검토",
)
```

최종 승인:

```python
transition(
    dataset_id, run_id, "feature_id", "APPROVED",
    actor="승인자",
    reason="활용 적합성 검토 완료",
    acknowledged=reviewed_warnings,
)
```

reviewed_warnings에는 실제 검토한 보고서의
unresolved_warnings 목록을 전달한다.

승인 상태:

| 상태 | 의미 |
|---|---|
| PENDING | 승인 대기 |
| IN_REVIEW | 독립 검토 진행 |
| APPROVED | 전체 승인 |
| PARTIALLY_APPROVED | 부분 승인 |
| CONDITIONAL | 조건부 승인 |
| REJECTED | 승인 거절 |
| REVOKED | 승인 취소 |

검토자와 승인자는 서로 달라야 한다.
자동 승인 및 미검토 데이터 승격은 금지한다.

### 4.6 promotion.py

승인된 데이터를 정식 processed 경로로 반영한다.

| 함수 | 역할 |
|---|---|
| promote() | 승인 데이터 승격 및 롤백 |
| resolve_current() | 현재 승인된 활성 데이터 조회 |

승격 가능 여부 확인:

```bash
python -m data.common.promotion DATASET_ID RUN_ID --domain legal --check
```

승인된 데이터 승격:

```bash
python -m data.common.promotion DATASET_ID RUN_ID --domain legal
```

이전 승인 버전으로 롤백:

```bash
python -m data.common.promotion DATASET_ID RUN_ID --domain legal --rollback
```

Python 호출:

```python
from data.common.promotion import promote, resolve_current

promote(dataset_id, run_id, domain="legal")

release = resolve_current(dataset_id, feature_id)
```

domain은 데이터셋의 지정 도메인에 맞게 설정한다.
등록된 기본 도메인은 임의 변경하지 않는다.

기존 데이터는 삭제하거나 덮어쓰지 않고
실행 ID별로 보존한다.

current.json을 통해 활성 버전을 관리하며
후속 데이터 적재 시 resolve_current()를 사용한다.

### 4.7 pipeline.py

전체 데이터 처리 흐름 및 단계별 실행 상태를 관리한다.

| 함수 | 역할 |
|---|---|
| run_pipeline() | 수집부터 승인 대기까지 실행 |
| publish_pipeline() | 승인 완료 데이터 승격 |
| report_path() | 실행 보고서 경로 조회 |

사용 예시:

```python
from data.common.pipeline import (
    run_pipeline, publish_pipeline,
)

report = run_pipeline(
    dataset=dataset_id,
    steps={
        "collect": collect_data,
        "preprocess": preprocess_data,
        "handle": handle_data,
        "validate": validate_data,
    },
)
```

각 처리 함수는 ctx를 인자로 받고
실행 결과를 딕셔너리로 반환한다.

| 단계 | 반환 항목 |
|---|---|
| collect | status 및 수집 결과 |
| preprocess | status 및 전처리 결과 |
| handle | status, metadata 생성 설정 |
| validate | status, results, pytest_status, warnings |

승인 완료 이후:

```python
publish_pipeline(
    dataset=dataset_id,
    run=report["run_id"],
    domain="legal",
)
```

실행 상태:

| 상태 | 의미 |
|---|---|
| RUNNING | 실행 중 |
| FAILED | 실행 실패 |
| PENDING_APPROVAL | 활용 승인 대기 |
| PROMOTED | 정식 데이터 반영 완료 |

#### 핸들링 전용 실행

이미 수집 및 전처리가 완료된 데이터는
finalize 콜백을 사용하여 핸들링부터 실행할 수 있다.

```python
report = run_pipeline(
    dataset=dataset_id,
    steps={"handle": handle_data},
    finalize=finalize_metadata,
)
```

- 기존 데이터셋별 Lineage 및 출력 스키마 유지
- 데이터셋별 관리 산출물 생성 로직 재사용
- 파일 무결성 및 재현성 검증
- 활용 승인 기록 및 출력 해시 검증
- 차단된 의존성 기록
- 미실행 수집·전처리 단계의 PASS 기록 금지
- 미승인 데이터 정식 승격 금지

관련 이슈: #73

실행 결과는 다음 경로에 기록한다.

validation/{dataset}/pipeline/runs/{run_id}/pipeline_report.json

## 5. 팀원 공통 작업 규칙

- 기존 공통 모듈을 최대한 재사용한다.
- 원본 데이터 및 전처리 데이터 임의 수정 금지
- 핸들링 결과는 processed/.staging/에 저장한다.
- 실행 ID별 데이터와 검증 결과를 보존한다.
- 결측치, 이상치, 제외 데이터 처리 근거를 기록한다.
- 미실행 검증 및 테스트를 PASS로 기록하지 않는다.
- 기존 승인 기록 덮어쓰기 금지
- 코드 Merge와 데이터 활용 승인을 구분한다.
- 정식 데이터 승격은 반드시 promotion.py를 사용한다.
- 실제 데이터, API Key, 개인정보는 GitHub에 올리지 않는다.

## 6. 공통 모듈 테스트

```bash
python -m pytest data/tests/test_pipeline.py data/tests/test_metadata.py data/tests/test_validation.py data/tests/test_approval.py data/tests/test_promotion.py -v
```

개발 및 검증 환경:

- Python 3.13.15
- pytest 9.2.0
- PyArrow
- OpenPyXL
- 공통 모듈 테스트: 61 passed

## 7. 현재 제한 사항

- 팀원별 실제 파이프라인 연결 필요
- 대용량 배치 검증 미지원
- Parquet 물리 스키마 검증 미포함
- Lineage 순환 참조 검사 미포함
- 부분 승인 데이터 물리적 필터링 미지원
- 사용자 인증 및 권한 관리 미포함
- 자동 재시도 및 장애 자동 복구 미포함
- 운영 스케줄러 및 DB 적재 미포함

## 8. 관련 이슈

- #57 전체 데이터 통합 및 품질 검증
- #61 공통 데이터 승격 모듈
- #64 공통 데이터 활용 승인 모듈
- #66 공통 데이터 품질 검증 모듈
- #69 공통 관리 산출물 생성 모듈
- #71 공통 파이프라인 실행 모듈