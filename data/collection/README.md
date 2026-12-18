# collection

원천 데이터 수집 코드

## collect_law_prevention_cases.py (WBS-045 피해예방 사례)

판례(국가법령정보 공동활용), 생활법령·백문백답(공공데이터포털) 원천을 수집합니다.
수집 조건은 `data/configs/sources.yaml`, 저장 구조와 재수집 규칙은
`data/storage/raw/legal/prevention_cases/README.md`를 참고하세요.

```bash
# 레포 루트에서 (필요 패키지: requests, python-dotenv, pyyaml)
python -m data.collection.collect_law_prevention_cases check   # 소규모 연결 확인 (저장 안 함)
python -m data.collection.collect_law_prevention_cases prec
python -m data.collection.collect_law_prevention_cases lifelaw
python -m data.collection.collect_law_prevention_cases qa
python -m data.collection.collect_law_prevention_cases prec --max-requests 500   # 요청 상한 (재시도 포함)
```

실행마다 `runs/{run_id}/`에 독립 데이터셋을 저장하고, 성공한 실행만 `latest_success.json`으로 가리킵니다.

인증 환경변수: `LAW_API_OC`, `PUBLIC_DATA_API_KEY`

## collect_prevention_pdfs.py (WBS-045 피해예방 공식 PDF)

공식 기관 도메인의 PDF 직접 다운로드 주소로 전세피해 예방 PDF를 받습니다 (크롤링 없음, 인증 불필요).
대상 문서·주소·발행일/게시일·이용 조건은 `data/configs/sources.yaml`의 `prevention_official_pdfs.params.documents`에 있습니다.

```bash
# 레포 루트에서 (필요 패키지: requests, pyyaml)
python -m data.collection.collect_prevention_pdfs
python -m data.collection.collect_prevention_pdfs --output-dir <경로>   # 기본 data/storage/raw/legal/prevention_cases
```

- HTTP 상태, HTML 응답, `%PDF-` 서명, `%%EOF`, Content-Length를 확인한 뒤에만 저장합니다.
- 파일은 `pdfs/files/{doc_id}/{sha256 앞 12자리}_{filename}`로 저장합니다. 내용이 같으면 다시 쓰지 않고, 바뀌면 새 파일을 추가하며 이전 판은 지우지 않습니다.
- 실행마다 `pdfs/runs/{run_id}/manifest.json`을 남기고, 모든 문서가 성공한 실행만 `pdfs/latest_success.json`으로 가리킵니다.
