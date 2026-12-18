# 공통 데이터 승격 모듈

## 목적

핸들링 및 품질 검증을 완료한 데이터를
.staging에서 processed/{domain}/으로 안전하게 반영한다.

## 사용 방법

### 승격 가능 여부 확인

```bash
python -m data.common.promotion DATASET_ID RUN_ID --domain legal --check
```

### 승인 데이터 승격

```bash
python -m data.common.promotion DATASET_ID RUN_ID --domain legal
```

### 이전 승인 버전으로 롤백

```bash
python -m data.common.promotion DATASET_ID RUN_ID --domain legal --rollback
```

### Python 코드에서 호출

```python
from data.common.promotion import promote, resolve_current

promote("DATASET_ID", "RUN_ID", domain="legal")

release = resolve_current("DATASET_ID", "FEATURE_ID")
```

## 공통 규칙

- 품질 검증 및 활용 승인 완료 후 승격
- SHA-256 기반 파일 무결성 검증
- 미승인 및 검증 실패 데이터 승격 차단
- 실행 ID별 데이터 보존
- current.json 기반 활성 버전 관리
- 승격 실패 시 기존 정상 버전 유지
- 기존 .staging 데이터 삭제 금지
- 팀원별 승격 로직 중복 구현 금지
- 후속 데이터 적재 시 resolve_current 사용

## 테스트

```bash
python -m pytest data/tests/test_promotion.py -v
```

## 제한 사항

- 부분 승인 및 조건부 승인 미지원
- 자동 스케줄러 미구현
- 운영 DB 적재 미포함
- 승인된 실제 데이터의 승격 검증은 승인 이후 진행

관련 이슈: #61