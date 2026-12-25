# 교통 행정동 피처 증분 검증 (#124)

전국 버스정류장 원천만 변경된 경우 기존 서울 공식 정류장·노선 및 지하철 물리역 인벤토리를 재검증하고 427개 행정동별 시설 수를 생성한다. 신규 전국 정류장 매핑 후보는 탑승·동일성 검증을 거치지 않았으므로 집계하지 않는다. 이전 버스 행정동 집계와 차이가 있으면 실패한다. GTFS 원천 또는 캐시를 읽지 않는다.

## 오프라인 계획

```powershell
python -m data.pipelines.run_transit_facility_update --baseline $obs --current $current
```

변경이 없으면 `NO_OBSERVED_TRANSIT_CHANGE`, 전국 버스 원천만 변경되면 `NATIONAL_BUS_DELTA_REVIEW_REQUIRED`, 서울 노선/역사/경계 등 다른 입력도 변경되면 `NEW_OFFICIAL_INVENTORY_REVIEW_REQUIRED`를 출력한다. 관측 불가능한 입력은 `unobserved_dependencies`로 보존하며 기존 검토 참조를 대체하지 않는다.

## 검토 후 로컬 실행

먼저 `run_file_source_update`에서 변경된 `bus_stops`를 처리하고 `run_bus_reference_update`를 실행한다. 해당 실행의 파일 처리 보고서와 버스 참조 실행 ID 및 report.json SHA256을 고정한다. 다음 private JSON 파일에 실제 검토된 `bus_run`, `subway_run`, `boundary`의 data 기준 상대 경로 및 `reviewed_by`, `review_ref`를 입력한다. 기존 `native_update_adapters`의 `transit_evidence`가 지원하는 검토된 공식 인벤토리만 사용한다. 새로운 공식 인벤토리 판본은 이 어댑터에서 자동 승인하지 않는다.

```powershell
python -m data.pipelines.run_transit_facility_update `
    --baseline $obs --current $current --file-report $fileReport `
    --bus-run $busRun --bus-report-sha256 $busReportSha `
    --reference $transitReference --execute-local
```

원천 S3 관측, 파일 전처리 매니페스트, 버스 핸들링 보고서, 기존 공식 버스/지하철 인벤토리의 파일 해시 및 FK를 검증한다. 기존 노선·노선별 정류장 데이터의 원천 컬럼 전체가 신규 버스 핸들링 산출물과 일치해야 한다. 기존 `build_facility`를 호출하고 시설별 집계 및 행정동별 버스 집계 동일성을 독립 대조한다. 산출물은 `data/storage/.runs/transit_facility_update/<run>/transit_admin_dong_features.parquet`, `report.json`이다.

이 경로의 성공은 공식 인벤토리 재사용 및 검증을 뜻하며 전국 정류장 신규 후보 검토 완료나 새 공식 인벤토리 갱신 완료를 의미하지 않는다. S3 업로드, 서비스 승인, RDS 적재, 체크포인트 변경, Glue 호출, GTFS 접근 없음. 실제 신규 버스 원천을 이용한 통합 실행은 별도 필요하다.
