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
