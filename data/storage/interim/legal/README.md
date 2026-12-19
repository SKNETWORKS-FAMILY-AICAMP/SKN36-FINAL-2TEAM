# legal

## 데이터 분야
법률, 계약서, 특약

## 처리 단계
전처리 완료 데이터

실제 데이터 파일은 GitHub에 업로드하지 않습니다.

## prevention_cases (WBS-045 피해예방 사례, Issue #80)

판례·생활법령·백문백답·공식 PDF 정제 결과입니다. 실행마다 `runs/{run_id}/`에 저장하고,
검증을 통과한 실행만 `latest_success.json`이 가리킵니다.
파일 목록·manifest 명세·읽는 방법은 `data/preprocessing/README.md`의 "출력 구조 (handling 연계 명세)"를 참고합니다.

- 개인정보 사람 검토 전이므로 공유·서비스 사용 불가 상태입니다 (`service_use_status`).
- `source_collection_type=LEGACY_SNAPSHOT` 실행은 기존 스냅샷으로 만든 검증용 결과이며 최신 원천이 아닙니다.
  이런 실행은 `latest_legacy_success.json`만 가리키며 `latest_success.json`(수집기 원천 전용)은 바뀌지 않습니다.
  handling은 `latest_success.json`만 읽습니다.
