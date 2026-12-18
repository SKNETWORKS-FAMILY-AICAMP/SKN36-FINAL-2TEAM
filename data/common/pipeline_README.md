# 공통 데이터 파이프라인 모듈

## 목적

데이터 수집부터 전처리, 핸들링, 품질 검증,
관리 산출물 생성 및 승격까지의 실행 흐름을 통일한다.

## 주요 함수

| 함수 | 역할 |
|---|---|
| run_pipeline() | 전체 데이터 처리 실행 |
| publish_pipeline() | 승인 데이터 정식 경로 반영 |
| report_path() | 파이프라인 실행 보고서 경로 조회 |

## 사용 방법

```python
from data.common.pipeline import run_pipeline, publish_pipeline

report = run_pipeline(
    dataset="dataset_id",
    steps={
        "collect": collect_data,
        "preprocess": preprocess_data,
        "handle": handle_data,
        "validate": validate_data,
    },
)
```

각 처리 함수는 ctx를 인자로 받고 딕셔너리를 반환한다.

- collect: 수집 결과 및 실행 상태
- preprocess: 전처리 결과 및 실행 상태
- handle: 핸들링 결과 및 metadata 생성 설정
- validate: 품질 검증 결과 및 테스트 상태

## 승인 이후 승격

```python
publish_pipeline(
    dataset="dataset_id",
    run=report["run_id"],
    domain="legal",
)
```

## 공통 규칙

- 단계별 실행 상태 및 소요 시간 기록
- 실행 실패 시 후속 단계 중단
- 기존 실행 기록 덮어쓰기 금지
- 미승인 데이터 승격 금지
- 실패 시 기존 정상 데이터 유지
- 자동 활용 승인 금지

## 실행 상태

- RUNNING: 실행 중
- FAILED: 실행 실패
- PENDING_APPROVAL: 활용 승인 대기
- PROMOTED: 정식 데이터 반영 완료

## 제한 사항

- 자동 재시도 미지원
- 실패 단계부터 재실행 미지원
- 운영 스케줄러 미포함
- 운영 DB 적재 미포함

관련 이슈: #71