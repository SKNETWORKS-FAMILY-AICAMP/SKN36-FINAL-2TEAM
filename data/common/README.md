# data/common

## 폴더 설명

데이터 처리 공통 모듈를 관리하는 디렉터리입니다.

## 모듈

| 파일 | 역할 |
|---|---|
| `redaction.py` | API 인증값 마스킹. 중첩 JSON, URL(상대 URL 포함)의 `OC=`/`serviceKey=`, URL 인코딩된 값, 예외 메시지 처리 및 잔존 검사 |
| `manifest.py` | 수집 실행 이력 기록. run_id, 상태 판정(success/partial/failed), SHA256, git commit, 임시 파일 경유 원자적 JSON 저장, 실행별 데이터셋 검증(`verify_files`)과 `latest_success.json` 포인터 읽기·교체(`load_latest_success`, `publish_latest_success`) |

다른 수집기에서 사용 예:

```python
from data.common.redaction import redact, assert_no_secret, safe_error
from data.common.manifest import new_run_id, decide_status, write_manifest, publish_latest_success
```
