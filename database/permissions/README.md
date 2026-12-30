# v08 개발 DB 사용 안내

Tailscale 연결 후 DBeaver의 기존 접속을 복제해 DB를 `escapehome_dev_v08`로 바꿔 주세요. 기존 담당자별 계정과 비밀번호를 사용합니다. 접속 주소와 자격 증명은 저장소에 올리지 않습니다. 이 계정은 개발 확인용이며 서비스 연결에 사용하지 않습니다.

| 계정 | 개인 개발 영역 | 공용 컬럼 변경 대상 |
|---|---|---|
| dev_backend | sandbox_backend | design의 designs, design_results, design_revisions, expense_items, preference_inputs / chat의 sessions, messages / life의 visits, visit_checks, notification_rules, notifications, policy_bookmarks / contract의 contracts, contract_clauses |
| dev_model | sandbox_model | reco의 runs, items, candidates, points / design.preference_weights / rag.legal_chunks |
| dev_frontend | 없음 | 조회만 가능 |
| dev_infra | 없음 | 조회·이력 확인 |

## 접속 확인

```sql
undefined
```

기대값은 427 / 633918 / 226050 / 26입니다. 결과와 로그인 계정명만 공유해 주세요. 세 개발 담당자와 인프라 계정은 ref 7개, core 7개, policy.youth_policies를 조회할 수 있습니다. 미확정·미게시 자료가 포함됩니다. 조회가 곧 서비스 공개 승인을 의미하지 않습니다.

## 백엔드·모델 팀원용

실험은 본인의 sandbox 스키마에 새 표를 만들어 진행합니다. 직접 생성한 표에서 데이터 입력·수정·삭제와 구조 변경이 가능합니다. 테스트용 가상 데이터만 사용하고 개인정보, 원문 계약서, 인증 정보를 복사하지 마세요. 공용 표의 행 쓰기 권한과 전체 테이블 소유권은 부여하지 않았습니다.

```sql
SELECT schema_name, table_name FROM dev_change.scope
WHERE login = session_user ORDER BY 1,2;
SELECT * FROM dev_change.history ORDER BY change_id DESC LIMIT 20;
```

공용 표는 본인 계정으로 직접 로그인하고 아래 함수로 변경합니다. 작업 전에 담당 채널에 표·열·영향과 이유를 공유하고, 변경 후에는 변경 ID와 실제 SQL을 남겨 주세요. 열 이름을 바꾸면 API·모델·트리거에서 이전 이름을 계속 참조할 수 있습니다. 먼저 호출부를 확인하세요. 사유에는 이슈 번호와 작업 목적만 적습니다. 민감정보를 넣지 마세요.

예시는 **아래 전체를 같은 세션에서 한 번에 실행하면 취소됩니다**. 실제 적용은 필요한 한 문장만 별도 검토 후 실행하고 트랜잭션을 커밋합니다. 함수는 변경 ID를 반환합니다. 모델 담당자는 아래 예시의 chat.sessions를 reco.items로 바꿔 주세요.

```sql
BEGIN;
SELECT dev_change.change_column('chat.sessions','ADD','sample_count','integer','실험용 건수 컬럼 추가');
SELECT dev_change.change_column('chat.sessions','TYPE','sample_count','bigint','실험용 건수 범위 확장');
SELECT dev_change.change_column('chat.sessions','RENAME','sample_count','test_count','실험용 건수 이름 정리');
SELECT dev_change.change_column('chat.sessions','DROP','test_count',NULL,'빈 실험 컬럼 제거');
ROLLBACK;
```

영문 소문자·숫자·밑줄로 된 열 이름을 사용합니다. 지원 자료형은 text, integer, bigint, smallint, boolean, numeric, double precision, date, timestamp, timestamptz, jsonb, uuid, text[], integer[], real[]입니다. 값이 있는 열 삭제, 일부 식별자·보호 열, 기본값·NOT NULL·제약·의존성이 있는 열의 직접 변경은 제한됩니다. 데이터가 있는 열의 타입은 허용된 확장 변환만 가능합니다. 거절되면 오류와 필요한 작업을 DB 담당자에게 보내 주세요.

이력은 전용 함수로 커밋한 공용 표 변경만 기록합니다. 별도 관리자 작업과 개인 스키마 작업은 자동 수집되지 않습니다. 커밋한 SQL은 후속 마이그레이션으로도 저장하고 이미 적용한 DB에 중복 실행하지 마세요.
