# 행정구역·건축물 증분 핸들링 (#124)

기존 `native_update_adapters`의 실제 핸들러를 재사용하는 로컬 실행 체인입니다. 단계별 결과를 다음 단계에 전달하며 변경이 없는 입력은 검증된 기존 실행을 재사용합니다. 원천 자동 수집, 신규 판본 전처리, S3 저장 승인, 서비스 승인은 별개입니다.

## 실행 순서

`admin_region_master` → `admin_region_boundary` → `navigation_building_link` → `building_composition_age`.

- 변경 감지는 기존 원천 관측 DAG를 이용합니다. S3에 관측되지 않는 로컬 데이터는 별도로 확인 후 `manual_tasks`에 해당 직접 처리 단계를 명시합니다.
- 변경된 직접 입력이 기존 판본과 동일하면 차단합니다. 처리 단계는 정확한 입력 및 출력 SHA256, 검토 대상 파일, 실행 코드와 연결됩니다. 바뀌지 않은 입력은 기존 결과를 재사용합니다.
- 기존 #79/#81/#82의 재현성 게이트를 유지합니다. 변경된 네이티브 단계는 최초 실행 및 독립 재현성 비교를 수행하며, 건축물 피처는 두 독립 preview의 입력과 Parquet 해시를 비교합니다. 실패 후 자동 재시작하지 않습니다.
- 경계만 변경되면 내비게이션-건축물 입력이 그대로일 수 있으므로 실제 입력이 동일한 경우 기존 매핑을 재사용합니다. 건축물 집계에는 변경된 경계를 전달합니다.
- 서비스 활용, RDS, S3, Glue, 글로벌 체크포인트 갱신은 수행하지 않습니다. `security_lights`, `street_lights`, GTFS, 제한된 치안 원천은 입력 대상이 아닙니다.

## 1. 관측 기반 계획 조회 (AWS 접속 없음)

```powershell
python -m data.pipelines.run_region_housing_update --baseline $obs --current $current
```

기존 관측본에서 이 체인에 해당하는 변화가 없다면 `REGION/HOUSING TASKS: []`입니다. 미관측 로컬 원천을 갱신 완료로 취급하지 않습니다.

## 2. 실제 새 로컬 전처리 판본 검토 시에만 실행 준비

아래 JSON 구조로 실제 경로와 기존 검증 완료 실행 ID를 지정합니다. 경로는 `data/` 기준이며 예시의 `...`는 반드시 검토한 정확한 경로로 교체합니다. 기존 출력을 수정하거나 덮어쓰지 않습니다.

```json
{
  "parameters": {
    "admin_region_master": {
      "admin": "storage/interim/region/.../mois_seoul_admin_dong_cleaned.parquet",
      "legal": "storage/interim/region/.../molit_seoul_legal_dong_cleaned.parquet",
      "navigation": "storage/interim/housing/.../juso_seoul_navigation_building_cleaned.parquet"
    },
    "admin_region_boundary": {
      "sgis": "storage/interim/region/.../sgis_seoul_admin_boundary_cleaned.parquet",
      "official_mapping": "storage/.../official_mapping.csv",
      "official_source": "storage/raw/...",
      "admin_boundaries": "storage/interim/region/.../admin_boundaries.parquet"
    },
    "navigation_building_link": {
      "navigation": "storage/interim/housing/...",
      "basic": "storage/interim/housing/...",
      "title": "storage/interim/housing/..."
    }
  },
  "prior": {
    "admin_region_master": "region79_20261219_211606_first_repeat",
    "admin_region_boundary": "sgis81_20261222_103039_release_repeat",
    "navigation_building_link": "nav82_20261220_201336_repeat",
    "building_composition_age": "dh065_v4_repeat_20261222_123210",
    "housing_first": "dh065_classification_v4_20261222_122902"
  },
  "manual_tasks": ["navigation_building_link"]
}
```

`manual_tasks`는 실제 변경된 로컬 직접 입력에만 지정합니다. 관측본에서 이미 변화가 감지된 직접 단계는 중복 지정할 필요가 없습니다. 상기 prior 실행 ID는 프로젝트의 기존 참조 예시이며 로컬 파일 검증을 통과해야 합니다.

```powershell
python -m data.pipelines.run_region_housing_update --baseline $obs --current $current --prepare $regionHousingSpec
```

생성된 binding JSON에서 실제 변경된 입력, 이전 실행 참조 및 미관측 원천을 검토합니다. `BINDING SHA256`을 확인하고 다음 명령에 전달합니다.

```powershell
python -m data.pipelines.run_region_housing_update --baseline $obs --current $current `
  --execute-local $regionHousingBinding --binding-sha256 $regionHousingBindingSha `
  --reviewed-by $reviewer --review-ref $reviewRef
```

성공한 로컬 후보 상태: `LOCAL_CHAIN_PENDING_REVIEW`. 보고서 `runs`에는 새 실행 또는 재사용한 기존 실행 ID와 독립 housing preview ID가 기록됩니다. 이후 추천 피처 조립의 입력으로 사용할 수 있지만 자동 승인된 데이터는 아닙니다.

## 남은 제한

- 원래 #79/#81/#82/#65 핸들러의 2026-10 기준 판본 및 경계 정책은 수정하지 않습니다. 신규 월/행정구역 개편 데이터는 기존 정책 검토 없이는 통과하지 않을 수 있습니다.
- `building_private_common_area` 변화는 기존 native 경로가 직접 처리하지 않으므로 관측된 변경 시 체인을 차단합니다.
- 새 S3 원천의 내용과 로컬 전처리 결과가 동일 원천으로부터 생성되었는지 자동 증명하지 않습니다. 운영자가 실제 로컬 전처리 판본을 검토해야 합니다.
- 기존 입력·코드·출력의 해시와 네이티브 품질 게이트를 검증하되 공식 법적/공간적 판본 승인과 서비스 권한은 부여하지 않습니다.
- 클라우드 Worker 통합, 전체 추천 피처 조립, 실제 신규 판본의 네이티브 실행과 E2E 검증은 별도입니다.
