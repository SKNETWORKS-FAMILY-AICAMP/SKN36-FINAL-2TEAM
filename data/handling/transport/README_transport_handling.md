# 대중교통 노선·정류장·운임 데이터 통합 핸들링 v1.1.0

## 설치
이 ZIP은 SKN36-FINAL-2TEAM 저장소 루트에 복사하는 추가 코드 패치다. 기존 data/common/, 전처리 코드, README.md, DB 스키마를 덮어쓰지 않는다. PR #91 전처리 및 공통 모듈(#61, #64, #66, #69, #71)을 포함한 최신 develop을 먼저 반영한다. Python 3.12 / pyarrow 26.0.1로 테스트했다. 원본/정제 데이터 및 실제 실행 산출물은 ZIP에 포함하지 않는다.

    python -m pip install -r data/configs/requirements_transport_handling.txt
    python -m pytest -q data/tests/test_transport_handling.py

## 입력 및 실행

- data/storage/interim/transport/d06_d07_d08/runs/<PREPROCESS_RUN>/<dataset_id>/ 아래 bus_stops, bus_routes, subway_stations, bus_fare, subway_fare 각각의 cleaned.parquet, manifest.json, schema.json, validation_report.json.
- data/storage/interim/_runs/d06_d07_d08/<PREPROCESS_RUN>/run_summary.json.
- 선택 입력(두 파일 모두 또는 둘 다 생략): data/storage/raw/transport_rules/seoul_bus_fare_rule.csv 와 data/storage/raw/transport_rules/transit_transfer_rule.csv. 이전 raw ZIP에 없어 별도 배치해야 한다. PARTIAL, UNVERIFIED, 확인일, 효력일, 원문 URL은 변경하지 않는다.
- 규칙 CSV가 없으면 기본 운임 및 샘플 처리는 가능하며 환승 규칙 통합은 대기 상태로 기록된다.

전처리 run이 없거나 limit 테스트만 실행했다면, 실제 원본 ZIP으로 먼저 실행한다.

    python -m data.pipelines.run_d06_d07_d08_preprocessing --input "data/storage/raw/raw.zip" --dataset D06 --run-id transit_preprocess_01

ZIP 이름은 실물 경로로 변경. 기존 정식 전처리 run이 있으면 생략.

저장소 루트에서 아래 명령을 실행한다. run ID와 actor는 예시로 변경 가능하다.

    python -m data.handling.transport.run_transport_handling --preprocess-run transit_preprocess_01 --run-id transit_handle_01 --actor Seona-jang --bus-rule data/storage/raw/transport_rules/seoul_bus_fare_rule.csv --transfer-rule data/storage/raw/transport_rules/transit_transfer_rule.csv --run-tests

규칙 CSV가 없는 경우 --bus-rule과 --transfer-rule을 함께 삭제한다.
동일 입력/코드/환경 재현성 확인:

    python -m data.handling.transport.run_transport_handling --preprocess-run transit_preprocess_01 --run-id transit_handle_02 --previous-run transit_handle_01 --actor Seona-jang --bus-rule data/storage/raw/transport_rules/seoul_bus_fare_rule.csv --transfer-rule data/storage/raw/transport_rules/transit_transfer_rule.csv --run-tests

기존 run ID 덮어쓰기는 거부한다. raw와 interim은 읽기 전용이다.

## 파일별 기능

| 파일 | 역할 |
|---|---|
| contracts.py | 출력 테이블명·컬럼·Arrow 타입·버전 고정 |
| input_contract.py | 선택한 run의 hash·스키마·건수·기본키·source version 대조 |
| handle_bus_network.py | 정류장/노선/서울 NODE/노선별 순번 및 crosswalk 후보 |
| handle_rail_network.py | 운영기관+노선별 마스터, 역 레코드, 원천 환승 선언 |
| handle_fares.py | 운임표, CSV 규칙의 타입·단위 검증, 단일 OD 샘플·후보 역 연결 |
| run_transport_handling.py | 실행, FK·PK 검증, 관리 산출물, 승인 대기, 재현성 검사 |
| data/tests/test_transport_handling.py | 단위 테스트 |

## 출력

data/storage/processed/.staging/transit_reference/runs/<HANDLE_RUN>/

| 파일 | 레코드 단위 및 의미 |
|---|---|
| bus_stop_master.parquet | 전국 정류장 원천 ID+판본별 1행. 서울시 도시코드 필터는 공간 검증과 다르다. |
| bus_route_master.parquet | 서울 ROUTE_ID+판본별 1행. 이름 충돌 및 순번 누락 집계. |
| bus_route_node_master.parquet | 서울 NODE_ID+판본별 1행. 관측 원천 좌표 및 속성 충돌 표시. |
| bus_route_stop.parquet | 노선+순번별 1행. route_key와 route_node_key FK. |
| bus_stop_crosswalk_candidate.parquet | 서울 NODE와 전국 정류장 후보 쌍 또는 미연결 NODE 1행. 확정 매핑 아님. |
| subway_line_master.parquet | 운영기관+노선+판본별 1행. 물리 노선 통합 아님. |
| subway_station_master.parquet | 운영기관+노선+역코드+판본별 1행. scope_status로 지역 확인 대기 표시. |
| subway_transfer_declaration.parquet | 역 레코드+원천 환승 노선명 1행. 그래프 링크 아님. |
| bus_base_fare.parquet | 지역+버스 유형+승객 유형+효력 시작일별 1행. 규칙 연결 후보 표시. |
| bus_fare_rule.parquet | 규칙 CSV의 버스 유형별 1행(선택 입력). |
| integrated_transfer_rule.parquet | 규칙 CSV의 환승 규칙 ID별 1행(선택 입력). |
| subway_fare_observation.parquet | 출발·도착 코드+관측일별 1행. 실제 API 샘플 한정. |
| lineage.parquet | 출력 레코드의 원천 입력/파생 출력 연결 관계. CSV는 파일 및 행 번호로 추적. |

handled_record_id는 namespace+자연키+원천 판본 또는 관련 식별키의 해시다. 최종 DB transit_stop/transit_route 키 및 dataset_id는 통합 담당자와 협의한다.

## 매핑과 검토 제한

- 전국 정류장 stop_id에는 SEB/GGB 등이 포함되고 서울 NODE_ID는 숫자 문자열이다. 접두사 제거 혹은 ARS 번호만으로 매핑하지 않는다. 후보 생성은 숫자 접미사나 ARS 일치; 강한 후보 조건은 접미사+ARS+정류장명+직선거리 50m 이내+NODE 속성 일관성이다. 50m는 검토용 임계값(제안)이지 공식 기준이 아니다. 모든 후보를 공식 연결표 또는 검토 전 확정하지 않는다. 노선 연결은 서울 원천 NODE_ID로 수행한다.
- ARS 앞자리 0은 비교용으로만 정규화하고 원본 문자열은 유지한다. 정류장 두 원천 단순 합산은 중복 집계 위험이 있다.
- 지역 미확인 철도 행은 SCOPE_REVIEW; 같은 역 이름을 물리 환승역으로 병합하지 않는다. 환승 노선명은 선언만 보존하고 실제 역 간 이동 링크나 운행 순서를 추정하지 않는다.
- 샘플 운임은 OD 관측 한정. 거리 단위가 미확인인 경우 distance_m NULL. 현재 전체 운임표·거리별 규칙으로 일반화 금지.
- 규칙 CSV의 TRUE/FALSE/NULL, 금액/초/m/날짜를 타입화하고 단위 일관성 검증. 버스 유형명의 완전 일치만 규칙 연결 후보로 기록. 실제 노선별 버스 유형과 효력일 확인 필요.
- GTFS trips/stop_times/calendar 등 장반석 담당 데이터, #81 경계 및 #79 마스터는 후속 공간조인·통근 단계에서 필요하다.

## 공통 관리 산출물
data/validation/transit_reference/handling/runs/<HANDLE_RUN>/:
manifest.json, schema.json, validation_report.json, data_dictionary.xlsx,
feature_definition.xlsx, handling_report.md, transport_quality_report.json, run_context.json.

data/validation/transit_reference/pipeline/runs/<HANDLE_RUN>/pipeline_report.json:
상태 및 미해결 의존성. 공통 service_eligibility.json에는 PENDING만 생성한다.
pytest 및 동일 입력 재현성 PASS는 구조·재현성 검증이며 실제 운영 승인 의미가 아니다.
자동 승격/DB 적재 없음. TRANSIT_REFERENCE_REVIEW_ONLY는 임시 검토용 기능 ID이며 정식 서비스 ID는 통합 담당자와 협의한다.
생성 관리 문서에는 원천 식별자가 포함될 수 있으므로 git status --short로 확인하고 이 패치의 코드 파일만 올린다.

## v1.1 추가: 서울시 공식 정류소 마스터 우선
v1.0의 전체 패치에 두 엑셀을 위한 독립 전처리와 공식 NODE_ID 매핑을 추가했다.
기존 5종 전처리 결과는 다시 만들 필요가 없다. 아래 두 파일을 raw에 배치한다.

    data/storage/raw/seoul_bus_stops/서울시버스정류소위치정보(20261102).xlsx
    data/storage/raw/seoul_bus_stops/컬럼정의_서울시 버스정류소 위치정보.xlsx

정확한 파일명으로 독립 전처리 실행 (reference-date는 제공 파일 판본과 일치시켜야 함):

    python -m data.handling.transport.official_seoul_stops --input "data/storage/raw/seoul_bus_stops/서울시버스정류소위치정보(20261102).xlsx" --dictionary "data/storage/raw/seoul_bus_stops/컬럼정의_서울시 버스정류소 위치정보.xlsx" --reference-date 2026-11-02 --run-id seoul_stops_01

기존 전처리 run ID를 transit_preprocess_01 대신 지정하고 핸들링 명령에 --seoul-stop-run 옵션 추가.

    python -m data.handling.transport.run_transport_handling --preprocess-run transit_preprocess_01 --seoul-stop-run seoul_stops_01 --run-id transit_handle_v11_01 --actor Seona-jang --bus-rule data/storage/raw/transport_rules/seoul_bus_fare_rule.csv --transfer-rule data/storage/raw/transport_rules/transit_transfer_rule.csv --run-tests

재현성 검증은 새 run ID와 --previous-run transit_handle_v11_01을 사용.
official_seoul_stops.py는 원본과 컬럼 정의 파일의 해시, 필수 헤더, NODE_ID PK, 좌표 수치 범위, 기준일, 원천 행 번호를 기록하고 별도 interim을 만든다. 이후 핸들링은 검증된 interim만 읽는다.
공식 파일에 STDR_DE 컬럼이 실제 없으므로 명령에서 명시한 판본 날짜를 별도로 보존한다.
정류소 위치정보는 경위도 형태 숫자로 제공되지만 실제 CRS 설명이 모호하므로 공식 CRS 확인 후 공간조인한다.

새 출력:
- seoul_bus_stop_master.parquet (11,223행): 공식 NODE_ID와 ARS ID, 정류소 유형, 공식 좌표, 원천 판본, 해당 노선에서 관측되었는지 분리. 한강선착장 8행은 일반 버스 정류장과 구분.
- seoul_bus_route_node_mapping.parquet (12,887행): 노선 NODE_ID와 공식 NODE_ID의 FK, 이름/ARS 일치, 판본, 두 원천 좌표 간 거리, 예외 상태. 공식 파일에 없는 노선 정류장은 NULL FK로 보존.
- OFFICIAL_NODE_MATCH 11,025행: 동일 판본의 ID/ARS/정류소명 일치. 공간 이용 승인과는 별개.
- COORDINATE_REVIEW 28행: 동일 ID지만 좌표 거리가 50m 초과. 공식 CRS와 좌표 확인 전 자동 위치 집계 금지. 50m는 제안 임계값.
- NOT_IN_OFFICIAL_SNAPSHOT 1,862행: 경기·인천 등 외부 노선 정류장 후보 또는 서울 파일 내 누락 가능성. 접두사만으로 행정구역을 확정하지 않는다. 경로 데이터에서 삭제 금지.
- 공식 위치정보에만 존재하는 198행도 보존. 미운행·폐지라고 단정 금지.

서울 공간 집계 시 seoul_bus_stop_master를 우선 기준으로 삼되 한강선착장 및 좌표 검증 대기 건은 별도 관리하고, 기존 전국 정류장 마스터 또는 서울 NODE를 더하여 중복 집계하지 않는다.
전국 정류장 crosswalk는 v1.0과 같이 보조 후보로만 유지. 서울 노선-공식 정류소의 직접 연결을 전국 ID 확정 매핑으로 오인하지 않는다.
