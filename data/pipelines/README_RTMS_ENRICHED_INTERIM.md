# RTMS 원천 결합 전처리 → 기존 보강 모듈 (검토용)

- `--replay-run`으로 이미 검증된 48개 S3 파티션의 로컬 replay 결과만 사용합니다. 현재 S3를 새로 조회하거나 원본을 다시 수집하지 않습니다.
- 기존 receipt, 원본 결합 CSV, identity overlay, 전처리 출력, 3개 구현 파일을 SHA256으로 재검증합니다. 현 로컬 참조 파일은 실행 전후 해시를 기록하지만 독립적인 최신성/라이선스 검토를 대신하지 않습니다.
- `enrich_rent.run()`의 기존 정책을 사용합니다. 시군구명 보강은 공식 법정동 참조를 이용하고, 건축물대장 기반 보강은 202610 기준월에만 허용합니다. 202611 등 다른 월에 202610 값을 강제로 적용하지 않습니다.
- `preprocess_seoul_rent.run()`을 실제 12개월 입력 쌍으로 재실행합니다. 기존 고정 월 CLI를 수정하지 않습니다. 원본 거래 ID, 행 위치/해시, 보증금, 월세, 계약 및 취소 유형의 동일성을 확인합니다.
- 신규 `storage/interim/price/<native_run_id>` 및 `storage/.runs/rtms_enriched/<run_id>/report.json`과 overlay를 생성합니다. 기존 결과를 덮어쓰지 않습니다. 실패/중단 시 report 없는 디렉터리는 미완료입니다. 자동 재시도하지 않습니다.
- 운영자 검토 참조값은 독립 품질 승인이나 S3 저장 허락을 뜻하지 않습니다. 처리 산출물은 `handling_ready=False`, `service_eligible=False` 상태입니다. 필지 핸들링의 기존 2026-10-26 관할 이력에 대해서 11월 거래 적용 가능 여부를 별도 검토해야 합니다.

```powershell
python -m data.pipelines.prepare_rtms_enriched_interim --replay-run 20261224T125550_d3d8
python -m data.pipelines.prepare_rtms_enriched_interim --replay-run 20261224T125550_d3d8 --execute-local --reviewed-by "$env:USERNAME" --review-ref "기존 법정동 및 202610 건축물대장 참조 사용 검토"
```

테스트는 실제 S3, PyArrow 처리 및 운영 데이터 실행 없이 receipt 검증을 대상으로 합니다. Python 3.11 구문 검사를 수행했습니다.

## Drive 참조 파일명 수정

- `storage/raw/국토교통부_전국_법정동_20260630.csv`
- `storage/interim/수도권_건축물대장_기본개요_202610_정제.csv`
- `storage/interim/수도권_건축물대장_표제부_202610_정제.csv`

원본 파일명 유지, 필수 CSV 헤더 및 첫 레코드 검사, 실제 실행 시 기존 전체 검증 유지. 기존 replay의 구현 해시 보존을 위해 `integration/enrich_rent.py`는 수정하지 않고 실행 중에만 참조를 결합합니다. 파일 전체의 의미적 동등성 및 판본은 운영자가 검토해야 합니다. Windows 테스트에서는 고유한 짧은 `--basetemp`를 사용합니다.
