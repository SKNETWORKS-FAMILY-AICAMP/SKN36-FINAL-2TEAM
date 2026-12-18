# 공통 데이터 활용 승인 모듈

## 목적

데이터셋 및 서비스 기능별 활용 승인 기록을 통합 관리한다.

## 사용 방법

### 승인 대기 기록 생성

```python
from data.common.approval import create_pending, transition

create_pending(
    dataset_id,
    run_id,
    {"feature_id": ["output.jsonl"]},
    actor="담당자",
)
```

### 독립 검토

```python
transition(
    dataset_id, run_id, "feature_id",
    "IN_REVIEW",
    actor="검토자",
    reason="데이터 검토",
)
```

### 최종 승인

```python
transition(
    dataset_id, run_id, "feature_id",
    "APPROVED",
    actor="승인자",
    reason="품질 및 활용 적합성 검토 완료",
)
```

WARNING이 있는 경우 실제 검증 보고서의
unresolved_warnings를 acknowledged 인자로 전달해야 한다.

### 승인 취소

```python
transition(
    dataset_id, run_id, "feature_id",
    "REVOKED",
    actor="승인자",
    reason="데이터 오류 발견",
)
```

## 공통 규칙

- 검토자와 승인자는 서로 달라야 한다.
- 자동 승인을 금지한다.
- 기존 승인 기록을 덮어쓰지 않는다.
- Manifest 및 검증 보고서의 해시를 검증한다.
- 승인 상태 변경 이력을 보존한다.
- 부분 승인 및 조건부 승인은 정식 승격을 제한한다.
- 실제 승인 이후 promotion.py를 통해 데이터를 승격한다.

## 제한 사항

- 사용자 인증 및 권한 관리 미포함
- 부분 승인 데이터의 물리적 필터링 미포함

관련 이슈: #64