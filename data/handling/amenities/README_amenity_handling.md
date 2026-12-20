# 생활 인프라 시설물 통합 및 표준 분류 핸들링 v1.0

## 범위
D07 8종(상권, 병원, 약국, 미술관, 문화/복지/시군구회관, 도서관, 박물관, 공연장)의
전처리 결과를 읽어 원천 레코드 단위 시설 마스터와 중복 검토 후보를 생성한다.
물리 시설 확정 병합, 서울 경계 공간조인, 지역별 집계, 접근성 점수, DB 승격은 수행하지 않는다.
기존 공통 모듈 및 기존 README.md, 전처리 코드를 덮어쓰지 않는 별도 패치다.
dataset_id=amenity_reference 및 AMENITY_REFERENCE_REVIEW_ONLY는 팀 협의 전 임시 ID다.

## 배치 및 실행
ZIP 내부 data/ 경로를 기존 SKN36-FINAL-2TEAM 저장소 프로젝트 루트에 병합한다.
기존 공통 모듈(특히 manifest, promotion, validation, metadata, approval, pipeline)이 필요하다.
Python 3.12 / pyarrow 26.0.1 기준 검증.

입력은 사용자가 실제로 보낸 amenities.zip의 run_01 구조다. 기존 프로젝트의 위치:
data/storage/interim/amenities/d06_d07_d08/runs/run_01/<dataset_id>/
각 폴더에 <dataset_id>_cleaned.parquet, manifest.json, schema.json, validation_report.json.
8개 원천을 모두 사용하며, test_01 제한 실행은 사용하지 않는다.
data/storage/interim/_runs/d06_d07_d08/run_01/run_summary.json이 있으면 일치·완전성 여부도 검사한다.
없으면 8종의 개별 sidecar 무결성과 full-run 상태를 검증하고 global summary 미검증 경고를 남긴다.
원천 수집 자체의 완전성/권리/CRS 검증은 별도다. 추가 raw 다운로드는 이 단계에 필요 없다.

프로젝트 루트에서:

    python -m pip install -r data/configs/requirements_amenity_handling.txt
    python -m pytest -q data/tests/test_amenity_handling.py
    python -m data.handling.amenities.run_amenity_handling --preprocess-run run_01 --run-id amenity_handle_01 --actor Seona-jang --run-tests
    python -m data.handling.amenities.run_amenity_handling --preprocess-run run_01 --run-id amenity_handle_02 --previous-run amenity_handle_01 --actor Seona-jang --run-tests

run ID는 예시이며 기존 run ID가 있으면 새 ID를 사용한다. 두 실행 사이 입력/코드/환경 변경 금지.
위 명령은 PowerShell에서도 한 줄씩 실행한다. 첫 실행은 재현성 NOT_RUN, 두 번째는 PASS일 때
PENDING_REVIEW가 정상이며 최종 품질 WARNING, 서비스 PENDING은 남은 검토가 있다는 뜻이다.
전체 58만여 레코드 처리에는 시간이 걸리고 수 GB의 메모리 여유 및 수백 MB 이상의 디스크가 필요하다.

## 파일
- contracts.py : 입력/출력 스키마, 명칭, 버전
- input_contract.py : full-run sidecar, hash, schema, 건수, 식별자, 원천 버전 검증
- classification.py : 247개 관측 상가 업종 코드 매핑, 전문 원천 분류
- amenity_category_mapping.csv : 관측 상가 소분류 247종을 보존한 검토용 표준 분류 규칙
- handle_facilities.py : 시설 ID, 위치·범위, 원천 우선순위, 중복 후보 탐지
- run_amenity_handling.py : staging, 결과 검증, lineage, 공통 관리 산출물 및 승인대기
- tests/test_amenity_handling.py : 분류/좌표/중복/키/주소 검증
기존 공통 manifest/validation/approval/metadata의 문서 작성 함수 등을 재사용한다.
대량 데이터 때문에 전체 원천의 dict를 메모리에 올리는 공통 generate_metadata 대신
컬럼 선택/배치 읽기와 bounded lineage 작성 및 재검증을 사용한다. 공통 모듈 자체 변경 없음.

## 결과 경로
data/storage/processed/.staging/amenity_reference/runs/<HANDLE_RUN>/
- amenity_facility_master.parquet: source_dataset_id + source_facility_id + source_version당 한 행.
  원천 물리 시설에 대한 고유 ID가 아니다. 같은 물리 시설이 여러 원천에 등장할 수 있다.
  원천 시설명/지점명/주소/업종/원천 행 식별자/좌표를 보존. admin_dong_id는 NULL.
- amenity_duplicate_candidate.parquet: 두 마스터 행의 후보 관계. 확정 crosswalk가 아니다.
- lineage.parquet: 마스터 -> 각 입력 원천 레코드, 후보 -> 양쪽 마스터 레코드.
재현성은 2종 데이터 파일의 해시를 비교한다. lineage에는 실행별 경로가 포함되므로 byte 비교 제외,
대신 행 수 및 각 batch의 읽기 결과를 동일하게 생성한 관계와 대조한다.

data/validation/amenity_reference/handling/runs/<HANDLE_RUN>/
manifest.json, schema.json, validation_report.json, data_dictionary.xlsx, feature_definition.xlsx,
handling_report.md, amenity_quality_report.json, run_context.json
data/validation/amenity_reference/pipeline/runs/<HANDLE_RUN>/pipeline_report.json
data/validation/amenity_reference/handling/service_eligibility.json

## 분류와 분석 제한
- 원천 상가 247개 코드 전부 보존, 12개 상위 프로젝트 분류(FOOD, RETAIL, PROFESSIONAL,
  PERSONAL, EDUCATION, BUSINESS_SERVICE, REAL_ESTATE, LEISURE, HEALTH, LODGING, CULTURE, PET).
  전문 병원/약국과 동일한 유형은 표준 코드를 연결하되 원천 소분류는 별도 필드로 남긴다.
  모든 시설이 추천 점수에 유용하다는 뜻은 아니다. 영화관, 은행, 공원 등 미관측 유형은 임의 생성하지 않는다.
  운영상 카테고리 선택/가중치와 사용자용 분류체계는 팀 협의 필요.
- 문화시설 전국 6,765건은 원천 주소가 전부 비어 있고 좌표 제공: SCOPE_REVIEW, 서울로 가정하지 않는다.
- 나머지 SOURCE_SEOUL 역시 원천 기준이며 공간 경계 검증이 아니다.
- 의료기관/약국과 상가 의료 유형은 전문 원천 우선 검토 제안. 상가 Q101/Q102 및 G21501은
  SECONDARY_HEALTH_REVIEW. 미연결도 보존하고 자동 삭제/카운트 확정하지 않는다.
- SOURCE_PREFERRED_REVIEW는 단지 원천 우선 검토 대상이지 서비스 승인이나 확정 시설 수가 아니다.
  duplicate_status가 CANDIDATE_REVIEW인 행은 별도로 검토해야 한다.
- 중복 후보: 동일 NFKC 정규화 명칭 + 비교 가능한 카테고리 + 직선거리 30m 이내,
  또는 동일 정규화 주소(거리 초과 시 좌표 충돌 후보). 주소의 하이픈 및 숫자 경계를 보존.
  지점/층 차이는 충돌 표시. 좌표 기준 30m는 제안값, 공식 기준 아님.
  유사명/별칭/변경 상호/다른 유형/좌표 결측 등의 중복을 모두 찾는 것은 아니다.
- 매핑 규칙이 없는 신규 유형은 UNCLASSIFIED/REVIEW로 유지한다.
- 모든 후보는 검토용이며 병합 0건, 운영 집계 금지. #81 행정동 코드와 DH-039 공간조인 후
  실제 범위 검증 및 후보 검토/승인을 거쳐야 한다.
- 시설 이름/주소가 담긴 데이터 파일을 Github에 바로 추가하지 않는다. 코드·분류표·승인된 검증 문서만 커밋.
