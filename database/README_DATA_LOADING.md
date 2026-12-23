# #123 — 공통 DB 적재 엔진 (1단계)

- 운영 테이블/스키마 확정 전 공통 코드만 제공한다. 영구 테이블/확장 설치/마이그레이션은 수행하지 않는다.
- 기존 `data.common.promotion.resolve_current`가 승인 및 활성화한 로컬 릴리스만 읽는다. `processed/candidates` S3 객체를 서비스 데이터로 취급하지 않는다. S3 승인 릴리스 전달 방식은 후속 구현 대상이다.
- 기본 실행은 DB에 연결하지 않고 승인·해시·매핑·행 변환을 검증한다. `--apply`와 전용 `ESCAPEHOME_DB_LOAD_DSN`이 있어야 연결한다. 승인 데이터와 실제 테이블 매핑이 준비되기 전 적용하지 않는다.
- PostgreSQL 트랜잭션 안에서 임시 테이블을 생성하고 PK 중복/NULL을 확인하며, 일정 크기로 읽어 INSERT 후 대상에 UPSERT한다. 실패하면 트랜잭션 전체를 롤백한다. 동일 PK의 재적재로 행이 증가하지 않지만, 원본에서 없어진 키의 삭제·스냅샷 교체는 지원하지 않는다.
- 대상 테이블은 사전에 생성되어 있어야 하며, 매핑의 key_columns와 일치하는 NOT DEFERRABLE UNIQUE/PK 제약과 INSERT/UPDATE/SELECT 권한 및 TEMP 권한이 필요하다. PostGIS/pgvector는 관리자 설치 및 컬럼 정의가 선행돼야 한다. 승인/릴리스 변경을 커밋 직전에 재검사하지만 외부 승인 파일과 DB 커밋 사이의 분산 원자성이나 이미 적재된 버전의 승인 철회 자동 반영은 제공하지 않는다.
- 데이터 적재 시 개별 행 값은 바인딩하며 식별자는 엄격히 제한한다. 승인된 파일의 private temp 사본을 검증한 뒤 읽는다. 로그에 DSN이나 행 데이터를 출력하지 않는다.

## 설치 및 단위 테스트

```powershell
python -m pip install -r data/configs/requirements_db_loading.txt
python -m pytest data/tests/test_db_loading.py -q
```

## 매핑 계약 (예시 전용, 실제 서비스 테이블 아님)

```json
{
  "dataset": "approved_dataset_example",
  "feature_id": "실제 승인된 기능 ID",
  "file": "example.parquet",
  "target_schema": "example_schema",
  "target_table": "example_table",
  "key_columns": ["record_id"],
  "extension_schema": "public",
  "columns": {
    "record_id": {"kind": "scalar", "source": "record_id"},
    "geometry": {"kind": "point_4326", "lon": "lon", "lat": "lat"},
    "embedding": {"kind": "vector", "source": "embedding", "dimensions": 3},
    "metadata": {"kind": "jsonb", "source": "metadata"}
  }
}
```

벡터는 이미 생성된 수치 배열만 적재하며 차원은 실제 모델·DDL에 맞춘다. geometry는 WGS84 경도·위도 점만 지원한다. 확장 스키마 기본값 public은 실제 설치 위치와 일치해야 한다. JSONB는 JSON 직렬화 가능한 값만 지원한다.

```powershell
# 실제 승인 릴리스 및 검토 완료된 매핑을 준비한 후
python -m data.pipelines.run_service_data_load --mapping <mapping.json>
# 실제 스테이징 DB와 권한을 검증한 후에만 --apply 사용
```

단위 테스트는 DB 연결 모의 객체를 사용한다. PostgreSQL/PostGIS/pgvector 실서버 테스트 및 운영 DDL은 미완료다. 최초 적재, 중복 적재, 실패 롤백, 공간·벡터 조회 검증을 별도 통합 테스트에서 수행해야 한다.
