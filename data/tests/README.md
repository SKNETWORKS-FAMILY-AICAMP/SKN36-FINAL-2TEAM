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

### Issue #80 전처리 테스트 (합성 데이터만 사용)

```bash
python -m pytest data/tests/test_preprocess_prevention_precedents.py data/tests/test_preprocess_prevention_lifelaw.py \
    data/tests/test_preprocess_prevention_qa.py data/tests/test_preprocess_prevention_pdfs.py \
    data/tests/test_preprocess_youth_life_survey_2024.py -q
# 필요 패키지: pymupdf, pyarrow, pyyaml, pytest
```

| 파일 | 대상 |
|---|---|
| `test_preprocess_prevention_precedents.py` | 날짜 변환, OC 제거(인코딩·중첩), 【】 분할 오프셋, 건수 대조, 목록 위치와 무관한 ID, 확정 개인정보 마스킹·후보 비노출, 수집기 manifest/ZIP 입력, 실행 격리 저장(실패 시 이전 포인터 유지, 재현성, 인증값 차단), 완전성(상세 누락·target_ids·source_id 불일치·충돌 중복·입력 없음), 중첩·HTML 엔티티 PII 마스킹과 잔존 0건, 구간의 상태 상속, legacy 실행이 `latest_success.json`을 덮지 않음, manifest 중복·이탈 경로 거부 |
| `test_preprocess_prevention_lifelaw.py` | 트리 경로, 부모 누락·단계 불일치·순환, 후보 키 중복 보존, 연결 판례 평탄화, totalCount 대조, 범위 밖 분야, 필수 분야 응답 누락·입력 없음 FAIL, 연결 판례 공식 0건 허용, PII 마스킹 |
| `test_preprocess_prevention_qa.py` | 459 요청 파라미터 근거, 시간대 미부여, 질문·답변 분리, 중복, 84/459 요청·중분류 불일치 FAIL, 0건·누락 FAIL, 답변 내 이메일 마스킹 |
| `test_preprocess_prevention_pdfs.py` | 페이지 완전성, 인쇄 쪽번호, 펼침면 읽기 순서, 빈 페이지·OCR 상태, 검토 기록 판본 대조, 해시 불일치 거부, 필수 문서 0건·1건 누락 FAIL, 상태·이용조건 전파, PDF 본문 PII 마스킹, 이용조건 확인/서비스 허용 분리 |
| `test_preprocess_youth_life_survey_2024.py` | 만원→원, 0·99 처리, 세부 합계 초과 WARNING, 동일 행 보존, 거부 사유(값 미포함), 레포 내 저장 거부, Parquet 실행·재현성, 거부 행·빈 원천 시 실패와 포인터 유지, Parquet 스키마·값 불일치 탐지 |
