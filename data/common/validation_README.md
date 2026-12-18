# 공통 데이터 품질 검증 모듈

## 목적

데이터셋별 품질 검증 기준을 통일하고 중복 코드를 줄인다.

## 주요 함수

| 함수 | 역할 |
|---|---|
| read_records() | CSV, JSONL, Parquet 읽기 |
| validate_rows() | 컬럼, 타입, 결측치, 중복, 외래키, 범위 검증 |
| check_counts() | 데이터 건수 정산 |
| check_files() | SHA-256 파일 무결성 검증 |
| check_reproducibility() | 실행 결과 재현성 검증 |
| check_quality() | 품질 검증 통과 여부 확인 |
| write_report() | 검증 보고서 JSON 생성 |

## 사용 예시

```python
from data.common.validation import read_records, validate_rows

rows = read_records(output_path)

result = validate_rows(
    rows,
    required=["adm_cd", "latitude", "longitude"],
    not_null=["adm_cd"],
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

## 공통 규칙

- 검증 과정에서 원본 데이터를 수정하지 않는다.
- 검증 실패 원인과 건수를 기록한다.
- CSV는 문자열로 읽으며 타입 변환은 전처리에서 수행한다.
- 검증 통과와 서비스 활용 승인은 별도로 관리한다.
- 미실행 검증을 PASS로 기록하지 않는다.

## 제한 사항

- 대용량 배치 검증 미지원
- Parquet 물리 스키마 검증 미포함
- 결측치 및 이상치 자동 보정 미포함

관련 이슈: #66