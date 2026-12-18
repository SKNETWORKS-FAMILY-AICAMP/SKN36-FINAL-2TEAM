# 공통 데이터 관리 산출물 생성 모듈

## 목적

데이터 핸들링 이후 필요한 관리 산출물을 자동 생성하고
팀원별 산출물 형식을 통일한다.

## 주요 함수

| 함수 | 역할 |
|---|---|
| get_schema() | 실제 데이터 기반 스키마 추출 |
| save_xlsx() | Excel 정의서 생성 |
| build_lineage() | 데이터 추적 관계 생성 및 검증 |
| generate_metadata() | 전체 관리 산출물 생성 |

## 사용 방법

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

- inputs: data 폴더 기준 상대 경로
- outputs: staging 실행 폴더 기준 파일명
- id_columns: 파일별 고유 식별자 컬럼
- relations: 원천 및 파생 데이터 연결 관계
- results: validation 모듈의 검증 결과
- features: 서비스 기능별 활용 파일 목록
- definitions: 파생변수명, 생성 기준, 활용 목적
- previous_run: 재현성 비교 대상 실행 ID
- pytest_status: 실제 테스트 실행 결과

## 자동 생성 산출물

- manifest.json
- schema.json
- validation_report.json
- data_dictionary.xlsx
- feature_definition.xlsx
- handling_report.md
- service_eligibility.json
- lineage.parquet

## 공통 규칙

- 기존 실행 및 승인 기록 덮어쓰기 금지
- 원천 데이터와 파생 데이터의 연결 관계 보존
- 실제 데이터 기반 스키마 추출
- 미실행 테스트의 PASS 기록 금지
- 자동 활용 승인 금지

## 제한 사항

- 대용량 배치 처리 미지원
- Lineage 순환 참조 검사 미포함
- 산출물 생성 실패 시 자동 복구 미포함

관련 이슈: #69