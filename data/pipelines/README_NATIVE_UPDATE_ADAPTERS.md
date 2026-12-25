# #124 지역·건축·전월세 핸들러 연결 (로컬 준비 단계)

## 범위

기존 공통 배치의 Glue 자동 실행 어댑터 2개는 변경하지 않는다. 신규 모듈은
기존 지역·건축·전월세 핸들링 함수 6개를 직접 호출한다. 21개 작업 인벤토리를 출력하되
미연결 작업을 완료로 표시하지 않는다. 운영 Glue Worker의 `bind.SPECS`, 스케줄,
체크포인트 및 소스 ZIP은 변경하지 않는다.

- admin_region_master: `run_region_master.build_run`
- admin_region_boundary: `run_sgis_admin_mapping.build_run`
- navigation_building_link: `run_navigation_building_link.build_run`
- rent_parcel_link: `run_rent_parcel_link.build_run`
- regional_rent: `run_seoul_rent_benchmarks.run`
- admin_dong_rent_stats: `run_seoul_admin_dong_rent_stats.run`

이들은 현재 로컬 전처리/검증 산출물에 의존한다. S3 RTMS API CSV를 수도권 월별
원본/보강 CSV로 해석하는 어댑터는 아직 없다. 고정된 2026-10 지역·건축 판본과
2025-11~2026-10 전처리 기간도 다음 배포 판본에 맞게 별도 검토해야 한다.
현재 로컬 작업은 팀의 명시적 입력 검토를 전제로 한다. 자동 원천 동일성 검증,
정기 수집, S3 업로드, Glue 호출, RDS 적재, 서비스 승인과는 별개다.

## 현재 실행 (비용 없음)

```powershell
python -m pytest data/tests/test_native_update_adapters.py -q
python -m data.pipelines.native_update_adapters --baseline $obs --current $obs --checkpoints $cp
```

현재 관측 기준점에는 변경된 데이터가 없으므로 네이티브 처리기를 실행하지 않는다.
S3에서 아직 관측되지 않는 데이터의 변경 여부는 확인할 수 없다.

## 변경 발생 시: 로컬 입력 결합 절차

기존 관측/체크포인트와 신규 관측을 사용한다. 아래의 JSON은 예시 형식이다.
실제 검증 완료된 새 전처리 경로/실행 ID로 바꾸기 전에는 실행하지 않는다.
`--task`와 `--parameters`는 처리기를 실행하지 않고 기존 핸들러의 입력 계약으로
정확한 파일 SHA256 및 크기 목록을 생성한다. 이 결과를 확인한 뒤 별도로 실행한다.

### 지역 및 건축 입력 형식 (예시 경로)

`admin_region_master`:
```json
{"admin":"storage/interim/region/ADMIN_RUN/mois_seoul_admin_dong_cleaned.parquet","legal":"storage/interim/region/LEGAL_RUN/molit_seoul_legal_dong_cleaned.parquet","navigation":"storage/interim/housing/NAV_RUN/juso_seoul_navigation_building_cleaned.parquet"}
```
기존 핸들러의 공식 판본 KIKmix/KIKcd_H/KIKcd_B 20261026 세 파일이 모두 필요하다.
부분 마스터는 성공으로 취급하지 않는다. 내비게이션 전처리본은 비교 근거이다.

`admin_region_boundary`:
```json
{"sgis":"storage/interim/region/SGIS_RUN/sgis_seoul_admin_boundary_cleaned.parquet","admin_master":"storage/processed/.staging/region_master/runs/REGION_RUN/admin_region_master.parquet","official_mapping":"storage/interim/region/MAPPING_RUN/official_mapping.csv","official_source":"storage/raw/ACTUAL_OFFICIAL_SOURCE","admin_boundaries":"storage/interim/region/GEMD_RUN/admin_boundaries.parquet"}
```
SGIS/행정동 전처리 검증 근거와 GEMD GeoParquet에 기록된 원본 ZIP을 결합한다.
`RELEASE_READY`는 공간 경계 검증 계약의 상태이며 서비스 승인이 아니다.

`navigation_building_link`:
```json
{"navigation":"storage/interim/housing/NAV_RUN","basic":"storage/interim/housing/BASIC_RUN","title":"storage/interim/housing/TITLE_RUN","region_master_run":"REVIEWED_REGION_RUN"}
```
지역 마스터 ID는 필수이며, 기존 2026-10 판본 및 DH-010 좌표 제한을 유지한다.
입력 파일을 명시한 뒤 기존 검증 함수를 호출한다. 새 판본에서 동 개수, 지역코드,
건축 기준월이 바뀌면 고정 조건을 검토해야 한다. DAG는 아직 보수적 영향 그래프이며
위의 로컬 비교 입력(내비게이션 등)의 변경까지 완전히 관측하지 못한다.
모든 로컬 연결은 실제 새 입력으로 실행하기 전까지 클라우드 자동 갱신으로 취급하지 않는다.

`rent_parcel_link` parameters:
```json
{"rent":"storage/interim/price/NEW_RENT_INTERIM_ID","annex_run":"REVIEWED_ANNEX_ID","building_run":"REVIEWED_BUILDING_ID","region_run":"REVIEWED_REGION_ID","sgis_run":null,"spatial_run":null}
```
SGIS와 공간 배정 run은 함께 제공하거나 함께 null로 지정한다. 기존 검증 정책은 유지한다.

`regional_rent` parameters:
```json
{"rent_run":"NEW_VERIFIED_RENT_PARCEL_ID","region_run":"REVIEWED_REGION_ID"}
```

`admin_dong_rent_stats` parameters:
```json
{"price_run":"NEW_VERIFIED_BENCHMARK_ID","rent_run":"NEW_VERIFIED_RENT_PARCEL_ID","region_run":"REVIEWED_REGION_ID","sgis_run":"REVIEWED_SGIS_ID","building_run":"REVIEWED_BUILDING_ID","road_csv":"storage/raw/전월세_실거래가/ACTUAL_REVIEWED_ROAD_CSV.csv"}
```
최소 표본 30, 보증금 구간 500만 원, 월세 구간 10만 원으로 기존 정책을 유지한다.
도로명 보완 CSV는 필수로 결합한다. 새로운 파일이 확인되지 않은 상태에서 기존 입력을
자동 재처리하지 않는다.

```powershell
python -m data.pipelines.native_update_adapters --baseline $obs --current $newObs --checkpoints $cp --task regional_rent --parameters $params --reviewed-by $reviewer --review-ref $reviewRef
# 실제 binding.json을 확인한 후에만 명시적으로 실행
python -m data.pipelines.native_update_adapters --baseline $obs --current $newObs --checkpoints $cp --binding $binding --execute-local
```

각 작업은 독립적인 staging run을 만든다. 실행 전에 입력을 다시 해시 검증하고 실행 후
네이티브 manifest의 입력 목록, 출력 위치, SHA256, 파일/lineage/pytest 상태를 확인한다.
재현성 검증은 기존 핸들러의 `--previous-run` 계약에 맞는 별도 비교 실행으로만 수행한다.
재현성 미검증은 PENDING 상태이며 자동 발행 또는 체크포인트 갱신을 하지 않는다.
실행 시점의 지역/건축 입력 선택 및 RTMS 원천과 전처리 결과의 일치 여부는 팀 검토가 필요하다.

## 다음 연결

S3 전처리 산출물에 대한 원천 해시 및 의존성 결합 계약, rolling RTMS 전처리,
새 지역·건축 판본 정책, 지역 추천 통합, 그리고 분산 작업 상태를 먼저 확정해야 한다.
그 전까지 월 1회 Glue 운영 실행을 활성화하지 않는다. 보안등/가로등, GTFS,
CCTV/비상벨 원본을 신규 자동화 입력으로 사용하지 않는다.

## 건축물 구성, 생활 인프라, 교통 시설 (추가 로컬 어댑터)

이 세 작업은 현재 확인된 원천 판본과 팀 검토 산출물을 재사용하는 로컬 단계이다.
새로운 월의 원천 수집·전처리·검토 전체를 자동화한 것이 아니다. `NATIVE_LOCAL`은
호출 인터페이스 연결 상태이지 Glue Worker 연결 또는 서비스 승인 상태가 아니다.

- `building_composition_age`: `{"navigation_run":"...","region_run":"...","sgis_run":"..."}`.
  기존 DH-065 `preflight` 및 `run_preview` 호출. DRAFT 정책과 2026-10 판본을 유지한다.
  두 Parquet의 해시와 행 수를 검증하지만 재현성/전체 lineage 검증/서비스 승인은 별도이다.
- `amenity_dong_feature_quality`: `{"previous":"storage/.../step4","classified_run":"storage/.../step3"}`.
  기존 Step 5 finalizer를 호출하며 Step 3/4 report 및 실제 입력 해시를 결합한다.
  427동, 17종, 7,259행의 품질 그리드를 재검증한다. 신규 시설 분류·중복 검토·공간 배정은 선행 작업이다.
- `transit_facility_features`: `{"bus_run":"storage/.../bus_final","subway_run":"storage/.../subway_final","boundary":"storage/processed/.staging/region_master/runs/.../admin_region_boundary.parquet"}`.
  기존 Step 8의 `validate_inventory`와 `build_facility` 함수만 호출하며 GTFS bundle `run`은 호출하지 않는다.
  기존 코드에 명시된 두 검토 보고서 SHA256과 경계 SHA256을 강제한다. 다른 판본은 재검토 및 코드 계약 변경이 필요하다.
  427동의 시설 집계 Parquet와 로컬 보고서만 저장한다. 원본 좌표, GTFS 데이터/매핑, routing 결과는 저장하거나 업로드하지 않는다.
  모듈 경로에 `gtfs`가 포함된 것은 기존 공통 시설 집계 함수 위치 때문이며, GTFS 파일 경로 입력은 계속 차단한다.

세 작업의 `--previous-run` 자동 비교는 지원하지 않는다. 기존 네이티브 검증 절차를 별도 수행해야 한다.
모든 결과는 `service_eligible=False`, `reproducibility=NOT_RUN` 상태로 유지한다. S3 업로드, Glue 실행, RDS 적재, 체크포인트 전진은 하지 않는다.
새 파일을 임의로 기존 판본에 끼워 넣지 않으며, 입력이 바뀌지 않았을 때는 인벤토리 조회만 수행한다.

단위 테스트는 모의 native handler 호출, 보고서 해시 체인, 제외 경로 검증 중심이다. 실제 데이터 실행, pandas/pyarrow를 포함한 Glue 런타임 재패키징 및 전체 의존성 테스트는 별도이다.

## 치안 참조 스냅샷 (읽기 전용)

기존 `safety_reference_candidate`의 4개 참조는 `LOCAL_SNAPSHOT`으로 구분한다.
`NATIVE_LOCAL` 처리기를 추가한 것으로 보지 않는다. 변경 발생 시 `BLOCKED_FRESH_RECOMPUTE_REQUIRED`로
표시하며 자동 갱신, 발행, 체크포인트 갱신은 수행하지 않는다. 원천 치안 핸들링과 CCTV·비상벨
공간 집계의 새로운 판본 실행 계약은 별도로 연결해야 한다.

```powershell
python -m data.pipelines.safety_snapshot_adapters --run-id 20261224T093719_92f8
```

명시한 기존 run의 manifest, 행정동 마스터 및 경계 2개, 4개 후보 Parquet의 SHA256/크기,
행정동 427개 일치 여부, 식별키·집계 필드 및 비승인 상태를 확인한다. 원천 데이터는
열지 않으며, 보안등/가로등 및 GTFS가 기록된 스냅샷은 거부한다. 기존 CCTV/비상벨의
집계 결과만 확인하고 원천 파일은 읽거나 업로드하지 않는다. 기존 파일의 해시와 직접
참조만 검증하는 것으로, 전체 원천 lineage·서비스 승인·새 데이터 계산을 보증하지 않는다.
검증 실패 시 기존 스냅샷을 바꾸지 말고 실제 manifest 및 스키마를 검토한다.

## 금융·법령 (로컬 재실행 2개, 기존 S3 참조 2개)

- `brokerage_fee_rules`: `{"laws":"storage/raw/legal/brokerage_laws.json","tables":"storage/raw/legal/brokerage_tables.json"}`.
  명시적 로컬 입력 검토 및 원천 변경 계획을 요구한다. 기존 법령·요율표 전처리와 중개보수 핸들러를 격리된 임시 repo에서 호출한다. 요율표는 로컬 처리만 허용하며 저장 권한/법률 유효성을 자동 승인하지 않는다.
- `rental_law_snapshot`: `{"source_folder":"storage/raw/legal/rental_laws/runs/<native-run>"}`.
  기존 수집 manifest의 source run, 파일 해시와 기준일을 확인하고 해당 기준일로 전처리 및 `handle_laws`만 재실행한다. 법령 레코드와 조문 노드의 계보를 검사한다. 전체 RAG 처리/검색 검증이 아니다.
- 두 로컬 처리기는 기존 `--task`, `--parameters`, `--reviewed-by`, `--review-ref`, `--binding`, `--execute-local` 절차를 사용한다. 변경 없는 계획에는 실행되지 않는다. 검토자 입력은 사용자의 명시적 로컬 입력 검토 기록이지 독립 승인이나 S3 원천 결합 근거가 아니다. 실행 결과는 `storage/.runs/native_update_artifacts/<task>/<run>/`에만 저장하고 기존 처리 결과를 덮어쓰지 않는다. `--previous-run`은 지원하지 않으며, 품질·재현성·서비스 검증은 별도다.
- `legal_conversion_rules`와 `law_review_corpus`: `S3_CANDIDATE_REFERENCE`로만 등록한다. 기존 후보 인덱스를 이용하며, 새 원천이 변경되면 `BLOCKED_FRESH_RECOMPUTE_REQUIRED`로 유지한다. 기존 전환율 코드의 고정 법령 판본·2026-12-18 기준일, RAG 문서 재사용 권한과 다중 입력 연결 계약을 우회하지 않는다.

```powershell
python -m data.pipelines.finance_legal_candidate_references
```

이 명령은 기존 후보 인덱스의 고정 키만 출력하며 AWS에 접근하지 않는다. 필요할 때만 `--verify-existing`을 붙여 기존 `run_handling_integration.verify_existing_candidate`와 S3 manifest/checksum 검증을 재사용한다. 이는 읽기 전용 후보 무결성 검사이며 신규 원천 일치나 서비스 승인을 의미하지 않는다.

모든 모드에서 신규 S3 발행, Glue 호출, RDS 쓰기, 서비스 승격 및 체크포인트 전진은 수행하지 않는다. 단위 테스트는 모의 실행 및 산출물 검증이며 실제 팀 데이터 처리와 Glue 실행은 미검증 상태이다.
