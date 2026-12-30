# 본가탈출 PostgreSQL v08

[백엔드·Flutter 연동 문서와 ERD](docs/README.md)

현재 공용 개발 DB에는 설치·적재·권한 설정이 끝났다. 다시 실행하지 않는다.
일상 변경은 [migrations](migrations/README.md), 개발 계정 사용법은 [permissions](permissions/README.md)를 본다.

## 처음부터 개발 환경을 재현할 때만

PostgreSQL 16.16, PostGIS 3.7.1, vector 1.0.0을 준비한다. 전용 빈 클러스터에 escapehome_admin 관리 계정과 UTF8 escapehome_dev_v08 DB를 만들고 기존 eh 역할 8개가 없는지 확인한다.
각 파일은 UTF8, psql -X -v ON_ERROR_STOP=1 로 개별 실행한다. 종료 코드가 0이 아니거나 사전 검사 결과가 CHECK이면 중지한다. PASS를 출력하는 단계는 PASS까지 확인한다. 단계마다 커밋하므로 실패 시 처음부터 다시 돌리지 않는다.

1. init/001_schema.sql → 002_extensions.sql → 003_policy.sql 순서로 실행한다. 기본 53표에 정책 열 7개와 공개 뷰 등을 반영한다.
2. permissions/00_review_dev.sql 로 비공개 보관함을 만든다. 운영 자동 배포 대상에서 제외한다.
3. [입력 명세](loaders/INPUTS.md)와 크기·해시를 비교한다. 각 CSV 폴더에서 해당 SQL을 절대 경로로 호출한다. 외부 파일은 Git에 넣지 않는다.
4. loaders/01_rent → 02_facility_transit → 03_building_parcel → 04_finance 순으로 각각 01 사전 검사 → 02 적재 → 03 검증을 실행한다. 04는 02_load_rates.sql, 03_verify_rates.sql이다.
5. loaders/05_policy → 06_legal_contract 순으로 각각 00_run.sql만 실행한다. 연결이 끊겼다면 03_verify.sql로 저장 여부부터 확인한다.
6. validation/validate_all.sql에서 26항목과 PHASE1_5_CHECK_OK를 확인한다. 추천 판본 비활성, 정책 미게시, 법령 검색 차단이 기준이다.
7. 개발용 로그인 dev_backend, dev_model, dev_infra, dev_frontend, dev_owner, etl_worker를 별도 준비한다. permissions/team_access_v01의 01_grant.sql, 02_verify.sql 후 team_access_v02의 01_apply.sql, 02_verify.sql 순이다. 반영할 때만 -v apply=true 를 준다. 철회·시험·내부 호출용 파일을 일괄 실행하지 않는다.

이 기준본은 개발 DB 재현용이다. 운영 DB 초기화는 계정·확장·데이터 공개 범위를 별도로 검토한다. 운영 자동화는 아직 연결되지 않았다.
