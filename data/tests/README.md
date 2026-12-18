# data/tests

## 폴더 설명

데이터 파이프라인 테스트를 관리하는 디렉터리입니다.

## 실행

네트워크 없이 실행되는 단위 테스트입니다 (표준 라이브러리 `unittest`).
가짜 인증값과 가짜 API 응답(PDF는 가짜 바이트)만 사용합니다.

```bash
# 레포 루트에서 (필요 패키지: requests, python-dotenv, pyyaml)
python -m unittest discover -s data/tests -v

# uv 사용 시
uv run --with requests --with python-dotenv --with pyyaml python -m unittest discover -s data/tests -v
```

| 파일 | 대상 |
|---|---|
| `test_redaction.py` | 인증값 마스킹 (중첩 JSON, 상대/절대 URL, URL 인코딩, 예외 메시지) |
| `test_manifest.py` | 상태 판정, 원자적 저장, manifest 마스킹, latest_success 포인터 검증·교체 |
| `test_collect_law_prevention_cases.py` | 인증값 누락, API 오류 본문 재시도, HTTP 429 Retry-After, 판례·생활법령 페이지네이션(페이지 번호·중복·음수 건수), check 명령 PASS/FAIL/SKIP, 부분 실패·재수집, 실행별 데이터셋 무결성(이전 success 유지·SHA256), 요청 상한 |
| `test_collect_prevention_pdfs.py` | 공식 PDF 정상 저장, HTML 오류 응답·HTTP 오류·잘린 파일·Content-Length 불일치·크기 상한 거부, 일시 오류 재시도, 다운로드 실패 시 기존 파일 유지, 동일 PDF 중복 저장 방지, 변경된 판 별도 보존, manifest(발행일·게시일·수집일 분리, SHA256 검증, latest_success), 설정 검증 |

실제 API 연결 확인은 단위 테스트와 분리되어 있습니다:
`python -m data.collection.collect_law_prevention_cases check`
(PDF는 `python -m data.collection.collect_prevention_pdfs --output-dir <임시 경로>`로 실제 다운로드를 확인합니다)
