# 공용 개발 DB 조회 권한 v03

v01·v02 적용 후 escapehome_admin으로 실행한다. 운영 배포에서 제외한다.
01_apply.sql은 기본적으로 전체 시험 뒤 롤백한다. 실제 반영은 psql -X -v ON_ERROR_STOP=1 -v apply=true -f 01_apply.sql -f 02_verify.sql 로 실행한다.
TEAM_V3_COMMIT_OK 뒤에 접속이 끊기거나 검증에 실패하면 02_verify.sql만 다시 실행한다. 기존 역할이 있으면 설치 대신 검증한다.
v01·v02 검사는 당시의 권한 범위를 고정한다. v03 이후 권한 점검은 02_verify.sql을 사용한다.

dev_frontend, dev_backend, dev_model, dev_infra에 기존 15개 외 정책 뷰 2개, core 뷰 6개, ref.lifestyle_presets, ops.data_releases, ops.release_dongs 조회를 허용한다.
ops의 나머지 표와 policy.policy_eligibility 직접 조회는 허용하지 않는다. 정책 미게시 및 판본 비활성 상태에서 뷰가 비어 있을 수 있다.
검증 단계에서는 네 계정의 역할로 각 객체에서 SELECT * LIMIT 0을 실행한다. 테스트 표와 뷰는 저장점으로 롤백한다.

escapehome_admin이 core, ref, policy에 새로 만드는 표와 뷰에 SELECT가 자동 부여된다. 다른 생성 역할, 기존 객체, ops는 대상이 아니다.
세 스키마에는 비공개 자료 또는 민감한 자료를 노출하는 뷰를 추가하지 않는다. 예외는 생성 트랜잭션에서 커밋 전에 v03 역할의 권한을 회수한다.

철회는 03_revoke.sql을 먼저 기본 모드에서 시험하고 필요할 때만 -v apply=true로 실행한다.
v03 전용 역할과 이 역할의 자동 권한 및 이후 생긴 관련 조회 권한도 제거한다. 타 DB에서 이 역할을 재사용하지 않는다.
개발자 컴퓨터에서 메타데이터를 새로 고친다. 앱 계정이나 프론트 코드에 개발자 계정을 넣지 않는다.
