# Swagger 기능 테스트

[Swagger UI](http://localhost:8000/docs)의 **account** 섹션에서 **Try it out → 입력 → Execute**로 실행하고 **Server response**를 확인합니다. 이메일 가입·로그인 경로는 제거됐습니다.

## 준비

- [카카오디벨로퍼스](https://developers.kakao.com/docs/ko/kakaologin/rest-api)에서 카카오 로그인, OpenID Connect, 클라이언트 시크릿을 활성화하고 테스트용 리다이렉트 URI를 등록합니다. 가입·탈퇴에 모두 쓸 수 있는 테스트 카카오 계정으로 진행합니다.
- 카카오 로그인·가입에는 프로젝트 루트의 `.env`에 `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`, `KAKAO_REDIRECT_URIS`를 설정합니다. 여러 콜백 주소는 쉼표로 구분합니다. 아래 URI는 카카오 콘솔에 실제로 등록한 값으로 바꿉니다. 탈퇴 후 카카오 연결 해제까지 테스트할 때는 서버와 워커에 `KAKAO_ADMIN_KEY`도 설정합니다.
- 기존 PostgreSQL을 켜 둔 채 마이그레이션을 적용하고 FastAPI를 실행합니다. 카카오 전환 마이그레이션(`0005_kakao_accounts`)을 처음 적용하는 DB에만 기존 이메일 테스트 계정을 비활성화하고 삭제 대기열에 등록하는 작업이 실행됩니다.
- 1~9절의 Swagger 테스트에서는 `X-Refresh-Transport`를 비워 두고 아래 예시대로 JSON 본문을 보냅니다. API-115의 `transport`는 비워 두거나 `body`로 선택합니다.

```powershell
uv pip install --python .\.venv\Scripts\python.exe -r backend/requirements-dev.txt
# 공용 개발 DB v08 연결 확인 후 진행 (database/README.md 참고)
.\.venv\Scripts\python.exe -m backend.app.main
```

## 1. 카카오 인증 시작 · TBD-KAKAO-START · `POST /api/v1/auth/kakao/start`

Swagger의 **Authorize**를 해제하고 카카오 콘솔과 서버에 등록한 콜백 주소를 보냅니다.

```json
{
  "redirect_uri": "http://localhost:3000/auth/kakao/callback"
}
```

**`200`**과 `Cache-Control: no-store`를 확인합니다. `data.authorization_url`을 새 브라우저 탭에서 열어 카카오 인증을 마칩니다. 콜백 URL의 `code`와 `state`, **같은 시작 응답**의 `data.flow_token`, 처음 보낸 `redirect_uri`를 2절의 API-115에 5분 안에 전달합니다. 프런트엔드 콜백이 API-115를 이미 호출했다면 Swagger 테스트용 인증을 새로 시작합니다.

| 행동 | 기대 결과 |
|---|---|
| 등록하지 않은 콜백 주소로 시작 | `422 INVALID_REDIRECT_URI` |
| 허용 출처에 없는 브라우저에서 시작 | `403 FORBIDDEN` |
| 같은 클라이언트에서 시작 요청 한도 초과 | `429 RATE_LIMITED` |
| 콜백 목록, REST API 키 또는 클라이언트 시크릿 설정 누락 | `503 KAKAO_UNAVAILABLE` |
| 다른 인증 시도의 `state`나 `flow_token`을 섞거나 다른 등록 콜백 주소를 API-115에 전송 | `401 INVALID_KAKAO_FLOW`. 같은 시도의 값을 다시 확인합니다. |
| 만료됐거나 이미 사용한 인증을 API-115에서 재사용 | `401 INVALID_KAKAO_FLOW`. 새 인증부터 시작합니다. |
| 카카오 화면에서 인증 취소 | 가입·로그인 미완료. 새 인증부터 시작 |

`test_auth.py`는 Swagger 계약, 시작 API와 API-115 간의 인증 시도 검증, 최초 동의 가입 및 재로그인을 모의 카카오 응답으로 검증합니다.

## 2. 카카오 가입·로그인 · API-115 · `POST /api/v1/auth/kakao`

```json
{
  "authorization_code": "<콜백의 code>",
  "redirect_uri": "http://localhost:3000/auth/kakao/callback",
  "state": "<콜백의 state>",
  "flow_token": "<인증 시작 응답의 flow_token>"
}
```

| 행동 | 기대 결과 |
|---|---|
| 가입 이력이 없는 카카오 계정으로 위 요청 실행 | `409 CONSENT_REQUIRED`, `data.signup_token`과 약관별 종류·버전을 담은 `data.required_consents` 반환 |
| 가입된 같은 카카오 계정으로 새 인증을 시작해 다시 요청 | `200`, `data.is_new_user: false`. 최초 가입과 같은 `data.user.user_id` |
| 이미 사용한 코드·상태를 그대로 다시 전송 | `401 INVALID_KAKAO_FLOW` |

최초 가입이라면 서비스 이용약관과 개인정보 처리방침을 확인하고, **같은 API-115**에 아래처럼 동의와 가입 토큰을 보냅니다. 각 `version`은 앞의 `data.required_consents`에서 해당 약관의 값으로 바꿉니다.

```json
{
  "signup_token": "<409 응답에서 받은 signup_token>",
  "flow_token": "<같은 인증 시작 응답의 flow_token>",
  "consents": [
    {"consent_type": "TERMS", "accepted": true, "version": "2026-12"},
    {"consent_type": "PRIVACY", "accepted": true, "version": "2026-12"}
  ],
  "transfer_guest_conditions": false
}
```

기대 결과는 **`200`**, `data.is_new_user: true`, `data.user`, `data.tokens`입니다. `user_id`를 기록하고 `access_token`은 Swagger 상단 **Authorize**에 따옴표나 `Bearer` 접두사 없이 붙여 넣습니다. `refresh_token`은 재발급과 로그아웃의 본문에 넣으므로 따로 복사해 두세요.

최초 가입과 재로그인 모두 `data.tokens.expires_in: 1800`을 반환합니다. 액세스 토큰의 유효기간은 발급 시점부터 30분입니다.

두 필수 동의 중 하나를 빼거나 거절하거나 이전 버전을 보내면 `422`입니다. 인가 코드와 가입 토큰을 같은 본문에 넣어도 `422`입니다. `transfer_guest_conditions`는 선택 사항이며, 조건 이관을 선택한 경우 프런트엔드가 로그인 성공 후 설계 API에 조건을 보내 재계산합니다.

## 3. 내 정보 조회 · API-005 · `GET /api/v1/users/me`

**Authorize**가 설정된 상태에서 별도 입력 없이 실행하세요.

| 행동 | 기대 결과 |
|---|---|
| 방금 로그인한 계정으로 조회 | `200`, `data.user.user_id`가 API-115 응답과 같고 닉네임을 확인할 수 있음 |
| 신규 가입 후 프로필을 설정하기 전에 조회 | `200`, `data.user.age_band`, `age_band_detail`, `household_size`, `employment_type`은 `null` |
| **Authorize** 창에서 인증을 해제한 뒤 조회 | `401`, `error.code`는 `UNAUTHENTICATED`. 다음 단계 전에 액세스 토큰을 다시 등록합니다. |

## 4. 내 정보 수정 · API-006 · `PATCH /api/v1/users/me`

아래 요청으로 닉네임과 연령대를 바꿔 보세요.

```json
{
  "nickname": "수정된 이름",
  "age_band": "25_29",
  "household_size": 1,
  "employment_type": "EMPLOYED"
}
```

| 행동 | 기대 결과 |
|---|---|
| 위 요청으로 수정하고 API-005를 다시 실행 | 둘 다 `200`. 닉네임은 `수정된 이름`, 연령대는 `25_29`, 가구원 수는 `1`, 고용 상태는 `EMPLOYED` |
| `{"nickname":"이름만 수정"}` 전송 | `200`, 닉네임만 변경되고 연령대는 `25_29` 유지 |
| `{"age_band":null}` 전송 | `200`, 연령대가 `null`로 지워지고 닉네임은 유지 |
| `{"age_band":"25-29"}` 또는 `{"nickname":null}` 전송 | `422`, `error.code`는 `INVALID_INPUT`. 조회하면 직전 저장 값이 유지됨 |
| `{"age_band":"35_PLUS","age_band_detail":"35_39"}` 전송 | `200`, 기존 연령대 코드 `35_PLUS`와 세부 연령대 `35_39` 반환 |
| `{"household_size":0}` 또는 `{"age_band":"25_29","age_band_detail":"40_PLUS"}` 전송 | `422 INVALID_INPUT` |

## 5. 토큰 재발급 · API-003 · `POST /api/v1/auth/refresh`

로그인에서 받은 갱신 토큰을 요청 본문에 넣고 실행하세요. **`200 OK`**와 `data.tokens`에 새 액세스 토큰과 갱신 토큰이 나옵니다. `data.tokens.expires_in: 1800`을 확인하세요. 리프레시 세션의 만료 시점은 최초 로그인으로부터 30일입니다.

```json
{
  "refresh_token": "<로그인에서 받은 refresh_token>"
}
```

후속 테스트에서는 **두 토큰을 모두 새 값으로 교체**하세요. Swagger에 등록된 액세스 토큰도 **Authorize** 창에서 인증을 해제하고 새 값으로 다시 등록합니다.

| 추가 행동 | 기대 결과 |
|---|---|
| `{"refresh_token":"invalid-token"}` 전송 | `401`, `error.code`는 `INVALID_REFRESH_TOKEN` |
| 이미 교체된 이전 갱신 토큰을 다시 전송 | `401`, `error.code`는 `INVALID_REFRESH_TOKEN`. 재사용 감지로 해당 로그인 세션도 폐기되므로 이 테스트를 했다면 다음 단계 전에 다시 로그인합니다. |
| 격리된 테스트 계정에서 같은 갱신 토큰으로 동시에 두 번 요청 | 성공은 한 건만 `200`입니다. 다른 요청은 `401 INVALID_REFRESH_TOKEN`이고, 재사용이 감지된 로그인 세션은 폐기됩니다. 동시 요청은 `test_auth.py`의 통합 테스트로 재현할 수 있습니다. |

## 6. 로그아웃 · API-004 · `POST /api/v1/auth/logout`

**Authorize**에 현재 액세스 토큰이 등록된 상태에서, 같은 로그인 세션의 최신 갱신 토큰을 아래처럼 보내세요. 성공하면 **`200 OK`**, `data.logged_out`은 `true`입니다.

```json
{
  "refresh_token": "<현재 로그인 세션의 최신 refresh_token>"
}
```

로그아웃이 서버에서 반영됐는지 확인하려면 아래 두 요청을 이어서 실행하세요.

| 행동 | 기대 결과 |
|---|---|
| 로그아웃에 사용한 갱신 토큰으로 API-003 재발급 | `401`, `error.code`는 `INVALID_REFRESH_TOKEN` |
| Swagger에 남아 있는 액세스 토큰으로 API-005 내 정보 조회 | `401`, `error.code`는 `UNAUTHENTICATED` |

확인이 끝나면 **Authorize** 창에서 인증을 해제하세요.

## 7. 카카오 재인증과 회원 탈퇴 · API-007

6번에서 로그아웃했다면 테스트 카카오 계정으로 새로 로그인하세요. 새 `access_token`을 **Authorize**에 등록하고 `refresh_token`과 `data.user.user_id`를 기록합니다. 로컬에서 접수와 삭제를 따로 확인할 때는 워커를 7-4까지 대기시킵니다.

### 7-1. 카카오로 본인 다시 확인

1. 로그인된 상태에서 `POST /api/v1/users/me/deletion-reauth/start`에 1번과 같은 `redirect_uri`를 보냅니다. `200`과 새 `authorization_url`, `flow_token`이 나옵니다.
2. 그 URL을 **외부 브라우저**에서 열어 현재 서비스 계정에 연결된 카카오 계정으로 다시 인증합니다. 카카오톡 인앱 브라우저는 다시 로그인을 요구하는 방식을 지원하지 않습니다.
3. `POST /api/v1/users/me/deletion-reauth`에 2번 첫 요청과 같은 형식으로 **이번 재인증**의 `code`, `state`, `flow_token`, `redirect_uri`를 보냅니다.

| 행동 | 기대 결과 |
|---|---|
| 동일 카카오 계정으로 다시 인증 | `200`, `data.reauth_token`과 `data.expires_in: 300` |
| 다른 카카오 계정으로 인증 | `403 KAKAO_ACCOUNT_MISMATCH`. 탈퇴 토큰 발급 없음 |
| 인증을 시작한 세션과 다른 세션에서 재인증 완료 요청 | `401 INVALID_KAKAO_FLOW` |

### 7-2. 탈퇴 접수 · `DELETE /api/v1/users/me`

같은 액세스 토큰을 Authorize에 둔 상태로 실행하세요.

```json
{
  "reauth_token": "<7-1에서 받은 reauth_token>",
  "confirmation": true
}
```

**`202 Accepted`**, `data.status: "ACCEPTED"`와 데이터가 순차 삭제된다는 안내가 나옵니다.

### 7-3. 삭제 전 접근 차단 확인

| 행동 | 기대 결과 |
|---|---|
| 기존 액세스 토큰으로 `GET /api/v1/users/me` 요청 | `401 UNAUTHENTICATED` |
| 기존 갱신 토큰으로 `POST /api/v1/auth/refresh` 요청 | `401 INVALID_REFRESH_TOKEN` |
| 워커가 삭제하기 전에 같은 카카오 계정으로 새 인증을 시작해 API-115 요청 | `409 DELETION_PENDING` |

### 7-4. 카카오 연결 해제와 DB 삭제 확인

FastAPI는 켜 둔 상태로 프로젝트 루트의 별도 터미널에서 워커를 실행합니다. 워커는 카카오 연결을 해제한 뒤 DB를 삭제합니다. 연결 해제가 실패하면 그 단계부터 다시 시도합니다.

```powershell
.\.venv\Scripts\python.exe -m backend.app.worker
```

카카오 계정의 연결된 서비스 목록에서 테스트 앱 연결이 해제됐는지 확인한 뒤, 기존 PostgreSQL에 접속해 기록해 둔 `user_id`로 아래를 조회하세요.

```powershell
docker compose -f infra/docker/compose.yml exec postgres psql -U postgres -d escape_home
```

```sql
\set test_user '테스트 계정 UUID'
SELECT 'users' AS item, count(*) AS remaining FROM account.users WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'kakao_accounts', count(*) FROM account.kakao_accounts WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'user_profiles', count(*) FROM account.user_profiles WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'user_consents', count(*) FROM account.user_consents WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'auth_sessions', count(*) FROM account.auth_sessions WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'push_devices', count(*) FROM account.push_devices WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'deletion_authorizations', count(*) FROM account.deletion_authorizations WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'account_deletions', count(*) FROM account.account_deletions WHERE user_id = :'test_user'::uuid
UNION ALL SELECT 'designs', count(*) FROM design.designs WHERE user_id = :'test_user'::uuid;
```

모든 `remaining`이 **`0`**이면 현재 범위에서 실제 삭제가 완료된 것입니다. 같은 카카오 계정으로 다시 가입해 보려면 이 확인을 마친 뒤 진행하세요. 종료할 때는 `psql`에서 `\q`를 입력하고 Swagger의 Authorize에서 인증을 해제합니다.

## 8. 독립생활 설계 · API-008~010

공용 개발 DB v08 연결과 테스트 계정 권한을 확인합니다. 1~2번 절차로 서로 다른 테스트 카카오 계정 A와 B에 로그인하고, 두 계정의 `user_id`와 액세스 토큰을 각각 기록합니다. 이후 새 섹션 **designs**에서 테스트합니다. 계정을 바꿀 때는 Swagger **Authorize → Logout**으로 기존 토큰을 지우고 해당 계정의 새 토큰을 등록합니다.

### 8-1. 설계 생성 · `POST /api/v1/designs` (API-008)

계정 A로 아래를 실행하고 응답의 `data.design.design_id`를 저장합니다.

```json
{
  "title": "계정 A의 독립생활 설계"
}
```

**`201 Created`**와 `data.design`이 반환됩니다. `status`는 `DRAFT`, `version`은 `1`, `calculation_stale`은 `false`이고, 입력하지 않은 `assets`, `monthly_income`, `income_type`은 `null`입니다. 같은 방식으로 계정 A에 두 번째 설계를 만들고, 계정 B에도 다른 제목으로 설계를 한 건 만든 뒤 각각의 ID를 기록합니다.

| 추가 행동 | 기대 결과 |
|---|---|
| `{"title":"예산 입력","assets":0,"monthly_income":3000000,"income_type":"ACTUAL"}` 전송 | `201`, `assets`에 `0`이 저장됨 |
| `{"title":"잘못된 금액","assets":-1}` 전송 | `422 INVALID_AMOUNT` |
| 제목을 빼거나 공백만 전송 | `422 INVALID_INPUT` |
| 먼저 API-006으로 가구원 수를 설정하고, `profile` 없이 설계를 생성한 뒤 계정의 가구원 수를 수정 | API-010에서 읽은 설계의 `data.design.profile.household_size`는 생성 시점의 값 |

### 8-2. 내 설계 목록과 페이지 이동 · `GET /api/v1/designs` (API-009)

| 행동 | 기대 결과 |
|---|---|
| A와 B의 토큰으로 각각 목록 조회 | 둘 다 `200`, `data.items`에 현재 계정의 설계만 반환 |
| 확정본이 없는 설계를 목록에서 확인 | 해당 항목의 `active_revision_id`는 `null` |
| A의 토큰으로 `limit=1`, `cursor` 비워서 조회 | `200`, 가장 최근 수정된 설계 1건과 `data.next_cursor` 반환 |
| 같은 A의 토큰으로 응답의 `next_cursor`를 `cursor`에 넣어 다시 조회 | 다음 설계가 반환되고 마지막 페이지의 `next_cursor`는 `null` |
| A가 받은 커서를 B가 사용 | `400 INVALID_CURSOR` |
| 설계를 아직 만들지 않은 계정으로 조회 | `200`, `data.items: []`, `data.next_cursor: null` |

### 8-3. 상세 조회와 다른 계정 접근 차단 · `GET /api/v1/designs/{design_id}` (API-010)

| 행동 | 기대 결과 |
|---|---|
| A가 방금 만든 설계를 자기 `design_id`로 조회 | `200`, `data.design`, `data.expenses: []`, `data.active_revision: null` 반환 |
| B가 A의 `design_id`로 조회하거나 A가 B의 `design_id`로 조회 | `404 DESIGN_NOT_FOUND` |
| 인증을 해제하고 008~010을 호출 | 모두 `401 UNAUTHENTICATED` |

### 8-4. API-007 탈퇴 후 설계 삭제 확인

1. **계정 A만** Authorize에 등록하고 7번의 카카오 재인증과 탈퇴 접수를 진행합니다. `202`를 받으면 A의 토큰으로 A의 설계 상세를 호출해 `401`이 나오는지 확인합니다.
2. 7-4대로 워커를 실행합니다. PostgreSQL에서 A의 `user_id`로 7-4의 조회를 실행하면 `designs`의 `remaining`도 `0`이어야 합니다.
3. B의 토큰으로 다시 Authorize를 설정합니다. B의 설계는 여전히 목록에 있고 상세 조회가 `200`이어야 합니다. A의 설계 ID로 조회하면 `404 DESIGN_NOT_FOUND`입니다.

## 9. 설계 수정 · API-011~014

기존 PostgreSQL에 새 마이그레이션 `0008_design_profiles_revisions`까지 적용하고, Swagger를 새로고침합니다. **Authorize**에 로그인한 계정의 액세스 토큰을 등록하고, API-008로 제목만 있는 새 설계를 생성합니다. 응답의 `design_id`를 아래 모든 요청에 사용합니다.

```powershell
# 공용 개발 DB v08 연결 확인 후 진행 (database/README.md 참고)
```

아래 예시는 새 설계(`version: 1`)부터 순서대로 실행하는 경우입니다. 기존 설계를 사용한다면 API-010의 `data.design.version`을 먼저 조회합니다. **각 저장 응답에서 받은 버전**을 다음 요청에 넣으세요.

### 9-1. 제목·자산·소득 수정 · `PATCH /api/v1/designs/{design_id}` (API-011)

```json
{
  "version": 1,
  "title": "독립 준비 초안",
  "assets": 20000000,
  "monthly_income": 3000000,
  "income_type": "ACTUAL",
  "profile": { "age_band": "25_29", "household_size": 1 },
  "emergency_reserve_won": 1500000,
  "savings_goal_won": 300000
}
```

**기대 결과:** `200`, `data.design.version: 2`, `data.design.calculation_stale: true`. 요청에 생략한 필드는 유지되고, 금액에 명시적으로 `null`을 보내면 해당 값이 지워집니다.

### 9-2. 지출 전체 저장 · `PUT /api/v1/designs/{design_id}/expenses` (API-012)

```json
{
  "version": 2,
  "expenses": [{ "category": "FOOD", "monthly_amount": 400000 }]
}
```

**기대 결과:** `200`, `data.version: 3`, `data.total_won: 400000`과 저장한 `data.expenses`가 반환됩니다. 현재 버전으로 빈 배열 `[]`을 보내면 지출이 초기화되고 합계는 `0`입니다. 그러면 이후 단계의 예시 버전도 새 응답 값으로 바꿔 주세요.

### 9-3. 희망지역·통근 조건 저장 · `PUT /api/v1/designs/{design_id}/location` (API-013)

```json
{
  "version": 3,
  "location": {
    "selected_dong_ids": ["1111051500"],
    "region_selections": [
      { "region_level": "SIGUNGU", "region_code": "11620" },
      { "region_level": "LEGAL_DONG", "region_code": "1111010100" }
    ],
    "destination": { "longitude": 127.03, "latitude": 37.5 },
    "max_commute_minutes": 45
  }
}
```

**기대 결과:** `200`, `data.version: 4`와 `data.location`이 반환됩니다. `location: {}`를 현재 버전과 보내면 지역을 선택하지 않은 상태로 저장할 수 있습니다.

### 9-4. 희망 주거 조건 저장 · `PUT /api/v1/designs/{design_id}/housing-conditions` (API-014)

```json
{
  "version": 4,
  "housing": {
    "max_deposit": 10000000,
    "rent_limit_won": 600000,
    "housing_types": ["MULTI_FAMILY", "OFFICETEL", "OFFICETEL"]
  }
}
```

**기대 결과:** `200`, `data.version: 5`. `data.housing.min_deposit`은 `0`이고, `housing_types`에는 각 유형이 한 번씩 들어갑니다. API-010을 다시 조회해 `data.housing.rent_limit_won`에 `600000`이 저장됐는지 확인합니다. 월세 상한은 원 단위의 0 이상 정수이며, 생략하거나 음수를 보내면 `422 INVALID_INPUT`입니다. 이 필드를 추가하기 전에 저장한 설계는 상한을 설정할 때까지 API-010 응답에서 해당 키가 생략됩니다.

### 9-5. 버전 충돌과 소유권 확인

| 행동 | 기대 결과 |
|---|---|
| 본인 토큰으로 수정한 바로 전 요청을 **이전 버전 그대로** 재전송 | `409 VERSION_CONFLICT`, API-010의 저장값과 버전 유지 |
| 본인 토큰으로 현재 버전과 동일한 저장값을 재전송 | `200`, 실제 변경이 없어 버전 유지 |
| 다른 테스트 카카오 계정이 A의 설계 ID로 011~014 요청 | 모두 `404 DESIGN_NOT_FOUND`. A로 다시 조회하면 값과 버전 유지 |
| 현재 버전으로 지출에 같은 `category`를 두 번 보냄 | `422 DUPLICATE_EXPENSE` |
| 현재 버전으로 서울 행정동 목록에 없는 코드나 잘못된 좌표를 보냄 | `422 INVALID_LOCATION` |
| `region_selections`에서 법정동 코드 `1111010100`을 `ADMIN_DONG`으로 보냄 | `422 INVALID_LOCATION` |
| 현재 버전으로 최소 보증금 또는 면적을 최대값보다 크게 보냄 | `422 INVALID_HOUSING_RANGE` |

별도 카카오 테스트 계정이 없다면 본인 계정으로 정상 저장과 버전 충돌만 Swagger에서 확인할 수 있습니다. 다른 계정의 수정 차단은 백엔드 통합 테스트에서도 확인합니다.

## 10. 웹 쿠키 로그인·재발급·로그아웃 · API-115·003·004

HTTPS 웹 프런트엔드에서 아래 순서대로 확인합니다. 프런트와 API는 같은 사이트에 두고, 프런트 출처가 API와 다르면 `AUTH_ALLOWED_ORIGINS`에 해당 출처를 넣으세요. 브라우저 요청에는 `credentials: "include"`를 사용합니다. API-115는 `?transport=cookie`, API-003·004는 `X-Refresh-Transport: cookie`를 사용합니다. API-115에서 기존 헤더 방식도 지원합니다.

| 행동 | 기대 결과 |
|---|---|
| API-115로 카카오 가입·로그인 완료 | `200`, `data.tokens.access_token`과 `HttpOnly`, `Secure`, `SameSite=Strict` 속성이 있는 `Set-Cookie` 반환. JSON에 갱신 토큰은 생략됨 |
| 본문 없이 API-003 호출 | `200`, 새 액세스 토큰과 `data.tokens.expires_in: 1800` 반환, 갱신 쿠키 교체 |
| 본문 없이 API-004 호출 | `200`, `data.logged_out: true`와 쿠키 만료. 같은 요청을 다시 보내도 `200` |
| 로그아웃한 뒤 본문 없이 API-003 호출 | `401 INVALID_REFRESH_TOKEN` |

## 11. 지출 누락 확인과 예산 계산 · API-016·017

기존 PostgreSQL에 `0010_design_confirmation`까지 적용한 뒤 Swagger를 새로고침합니다. 아직 적용하지 않았다면 아래 명령을 실행하세요. **Authorize**에 테스트 계정 토큰을 등록하고, API-008로 제목만 입력한 새 설계를 만든 뒤 `design_id`를 기록하세요.

```powershell
# 공용 개발 DB v08 연결 확인 후 진행 (database/README.md 참고)
```

### 11-1. 지출 입력과 누락 확인 · API-012·016

1. **POST** `/api/v1/designs/{design_id}/missing-expenses/check`에 설계 ID만 넣고 실행합니다. 새 설계라면 `200`, `is_complete: false`와 함께 `missing_categories: ["FOOD", "TRANSPORT", "TELECOM"]`이 반환됩니다. `guides`는 빈 배열입니다.
2. **PUT** `/api/v1/designs/{design_id}/expenses`에 다음 지출을 저장합니다. 보험료·공과금·관리비는 선택 입력입니다. 예시에서는 금액을 입력하고 대출 월 납부액은 생략합니다.

```json
{
  "version": 1,
  "expenses": [
    {"category": "FOOD", "monthly_amount": 650000},
    {"category": "TRANSPORT", "monthly_amount": 100000},
    {"category": "TELECOM", "monthly_amount": 50000},
    {"category": "INSURANCE", "monthly_amount": 100000},
    {"category": "UTILITIES", "monthly_amount": 100000},
    {"category": "MANAGEMENT_FEE", "monthly_amount": 300000}
  ]
}
```

3. API-016을 다시 실행합니다. **기대 결과** `missing_categories: []`, `is_complete: true`입니다. 아래 예시 순서를 그대로 따르면 설계 버전은 `2`입니다.

### 11-2. 경제·주거 조건 저장 · API-011·014

API-011 `PATCH /api/v1/designs/{design_id}`에 아래 값을 저장합니다. 현재 버전이 예시와 다르면 API-010에서 조회한 값을 입력합니다. 월소득은 세후 기준입니다.

```json
{
  "version": 2,
  "assets": 10000000,
  "monthly_income": 2500000,
  "income_type": "ACTUAL",
  "emergency_reserve_won": 1000000,
  "savings_goal_won": 500000
}
```

API-014 `PUT /api/v1/designs/{design_id}/housing-conditions`로 아래 희망 상한을 저장하고, 응답의 버전을 기록합니다.

```json
{
  "version": 3,
  "housing": {
    "max_deposit": 10000000,
    "rent_limit_won": 400000,
    "housing_types": ["APARTMENT"]
  }
}
```

### 11-3. 계산하고 결과 확인 · API-017

**POST** `/api/v1/designs/{design_id}/calculate`에 아래 본문을 보냅니다. `other_initial_cost_won`에는 이사비·가구비 등 확인한 초기부대비 합계를 넣습니다.

```json
{
  "version": 4,
  "other_initial_cost_won": 300000
}
```

| 행동 | 기대 결과 |
|---|---|
| 위 요청으로 계산 | `200`, `data.calculation_id`, `calculation.available_monthly_rent: 700000`, `brokerage_fee: 200000`, `initial_cost: 10500000`, `shortfall_won: 1500000`, `data_status: ESTIMATED` |
| 대출 월 납부액 미입력 확인 | `warnings`에 이번 계산에서 대출 월 납부액을 0원으로 가정했다는 안내가 표시됩니다. API-010의 `data.expenses`에는 `LOAN_REPAYMENT` 항목이 생기지 않습니다. |
| 입주 전 월 저축 가능액을 생략한 응답 확인 | `calculation.preparation_months: null`. 화면에는 부족액까지 표시합니다. |
| 같은 요청에 `"pre_move_monthly_savings_won": 550000`을 추가해 재계산 | `200`, 같은 설계 버전에서 `preparation_months: 3` |
| 검토 중인 매물의 `target_deposit_won`과 `target_monthly_rent_won`을 함께 전송 | 매물의 월세·보증금으로 재계산. 두 금액 중 하나만 보내면 `422 INVALID_INPUT` |
| API-010에서 계산한 설계를 조회 | `calculation_stale: false`. API-011로 자산을 바꾸면 `true`로 전환됩니다. |
| 수정 전 버전으로 API-017 호출 | `409 VERSION_CONFLICT` |
| 필수 입력을 저장하지 않은 새 설계로 호출 | `422 INCOMPLETE_DESIGN` |
| 다른 계정 토큰으로 해당 설계의 API-016·017 호출 | `404 DESIGN_NOT_FOUND` |

마지막으로 API-012에서 **보험료·공과금·관리비를 뺀 식비·교통비·통신비만** 현재 버전으로 저장해 보세요. API-016은 여전히 `is_complete: true`를 반환합니다. API-017에 새 버전으로 다시 요청하면 가용 월세는 **120만 원**, `warnings`에는 보험료·공과금·관리비가 미반영됐다는 안내가 표시됩니다. 통신비까지 빼면 API-016은 `TELECOM`을 누락으로 반환하고, API-017은 통신비도 미반영됐다고 표시하면서 추정 결과를 반환합니다.

## 12. 설계 확정과 이력 조회 · API-018·019

11번의 경제·주거 조건과 식비·교통비·통신비가 저장된 설계를 사용하세요. API-016이 `is_complete: true`를 반환하는지 확인한 다음 API-010에서 현재 `data.design.version`을 확인합니다. 예시의 `4`는 실제 버전으로 바꿔 주세요. 가중치는 API-027을 사용할 수 있을 때 별도로 설정합니다.

### 12-1. 같은 버전에서 재계산하고 확정 · API-017·018

1. API-017에 아래 본문을 보내고 응답의 `data.calculation_id`를 **첫 번째 ID**로 기록합니다. 아래 요청을 그대로 다시 보내도 같은 ID가 반환됩니다.

```json
{
  "version": 4,
  "other_initial_cost_won": 300000
}
```

2. 같은 본문에 `"pre_move_monthly_savings_won": 550000`을 추가해 API-017을 다시 호출합니다. 초안 버전은 그대로이고 **두 번째 ID**가 반환됩니다.
3. **POST** `/api/v1/designs/{design_id}/revisions`를 실행합니다. 먼저 아래 자리표시자에 첫 번째 ID를 넣고, 다음에는 두 번째 ID를 넣어 실행하세요.

```json
{
  "version": 4,
  "calculation_id": "<API-017 응답에서 복사한 UUID>"
}
```

| 행동 | 기대 결과 |
|---|---|
| 첫 번째 ID로 확정 | `409 VERSION_CONFLICT` |
| 두 번째 ID로 확정 | `201`, `data.revision`에 두 번째 계산의 입력값과 결과 반환 |
| 두 번째 ID와 같은 버전으로 확정을 다시 실행 | `201`, 같은 `revision_id`와 `revision_no` 반환. 이력은 한 건만 추가됨 |
| API-009·010 조회 | 목록의 `active_revision_id`가 새 확정본 ID이고, 상세의 `active_revision`에 같은 확정본이 표시됨 |
| 기본 지출 중 하나를 생략한 초안으로 계산 후 확정 | API-017은 추정 결과를 반환하고, API-018은 해당 항목을 안내하는 `422 INCOMPLETE_DESIGN` 반환 |

### 12-2. 확정 이력 조회 · API-019

1. **GET** `/api/v1/designs/{design_id}/revisions`를 실행합니다. 새 설계라면 `data.items`에 방금 확정한 한 건만 있습니다.
2. API-011로 자산을 변경한 후, 새 버전으로 API-017 계산 → API-018 확정을 진행합니다.
3. API-019에 `limit=1`을 넣어 실행합니다. 최신 확정본과 `next_cursor`가 반환됩니다. 같은 설계에 그 값을 `cursor`로 넣어 호출하면 이전 확정본이 반환됩니다. 저장 당시의 입력과 계산 결과가 유지되는지 확인하세요.
4. 다른 계정 토큰으로 이 설계의 API-018·019를 호출하면 `404 DESIGN_NOT_FOUND`가 반환됩니다.

## 13. 생활 유형 질문·AI 제안·가중치 저장 · API-105·106·027

기존 PostgreSQL에 `0011_lifestyle_and_weights`까지 적용합니다. AI 제안 성공 경로를 확인하려면 프로젝트 루트의 `.env`에 서버용 `OPENAI_API_KEY`를 설정한 뒤 FastAPI를 실행하세요. 기본 모델은 `gpt-6-luna`입니다. `LIFESTYLE_AI_MODEL`을 비워 두거나 생략하면 기본 모델이 적용되고, 값을 설정하면 지정한 모델을 사용합니다.

```powershell
# 공용 개발 DB v08 연결 확인 후 진행 (database/README.md 참고)
.\.venv\Scripts\python.exe -m backend.app.main
```

Swagger **Authorize**에 소유자 토큰을 등록합니다. 12번에서 확정한 설계의 `design_id`, `revision_id`, API-010의 현재 `data.design.version`을 기록하세요.

### 13-1. 질문 받고 분석 · API-105 → 106

**POST** `/api/v1/designs/{design_id}/lifestyle/questions`를 실행합니다.

```json
{
  "revision_id": "<확정본의 revision_id>",
  "max_questions": 3
}
```

`200`과 `data.question_set_id`, 각 질문의 `question_id`·`prompt`·`options`가 반환됩니다. 같은 요청을 반복하면 질문 ID와 순서가 유지됩니다.

**POST** `/api/v1/designs/{design_id}/lifestyle/analyze`에 실제 질문 세트 ID와, 해당 질문의 `options`에서 고른 값을 보냅니다. 아래는 첫 질문의 응답 예시입니다.

```json
{
  "question_set_id": "<105의 question_set_id>",
  "answers": [
    {"question_id": "<첫 질문의 question_id>", "answer": "매우 중요"}
  ]
}
```

`200`, `data.weights`에 AI 제안, `rationale`에 이유, `missing_categories`에 아직 답하지 않은 항목이 나옵니다. `data.profile_id`를 기록하세요. 선택지에 없는 답이나 다른 질문 세트의 질문 ID를 보내면 `422 INVALID_ANSWERS`입니다.

### 13-2. 사용자 가중치 저장 · API-027

**PUT** `/api/v1/designs/{design_id}/weights`에 API-106의 `weights`를 복사하거나 아래처럼 직접 수정해 보냅니다. 요청의 `version`은 현재 **설계 버전**, 응답의 `version`은 해당 확정본의 **가중치 버전**입니다. `lifestyle_profile_id`에는 API-106의 `profile_id`를 넣으세요.

```json
{
  "version": 4,
  "revision_id": "<확정본의 revision_id>",
  "lifestyle_profile_id": "<106의 profile_id>",
  "weights": {
    "housing_cost_weight": 0.45,
    "commute_weight": 0.35,
    "facility_weight": 0.20,
    "facility_weights": {"hospital": 0.5, "pharmacy": 0.5}
  }
}
```

| 행동 | 기대 결과 |
|---|---|
| 처음 저장 | `200`, 정규화된 `data.weights`, `weight_id`, 가중치 `version: 1` |
| 동일한 요청을 다시 전송 | 같은 `weight_id`와 가중치 버전 반환 |
| 주거비를 0.50, 통근을 0.30으로 바꿔 전송 | 새 `weight_id`와 다음 가중치 버전 반환. API-019의 확정 이력은 그대로 유지 |
| 생활 인프라 비중이 양수인 상태에서 `facility_weights: {}` 전송 | `422 INVALID_WEIGHTS` |
| 이전 초안 버전으로 전송 | `409 VERSION_CONFLICT` |

### 13-3. AI 실패 후 직접 저장

서버를 종료한 뒤 아래 명령으로 **이 테스트 프로세스에서만** AI 키를 비워 실행합니다. 기존 `.env`는 그대로 둡니다.

```powershell
.\.venv\Scripts\python.exe -c "import os; os.environ['OPENAI_API_KEY'] = ''; import uvicorn; from backend.app.main import create_app; uvicorn.run(create_app())"
```

1. 위 API-106 요청을 실행해 `502 AI_UPSTREAM_ERROR`를 확인합니다.
2. 위 API-027 본문에서 `lifestyle_profile_id`를 빼고 직접 선택한 `weights`를 보냅니다. **`200`과 `weight_id`**가 나오면 수동 저장이 정상입니다.
3. 테스트를 마친 뒤 일반 실행 명령으로 서버를 다시 시작하면 `.env` 설정으로 돌아갑니다.

## 14. 대화에서 설계 조건 추출 후 확인

API-008로 만든 초안이나 기존 설계를 사용합니다. API-010에서 현재 `data.design.version`을 확인하세요. 이 절차의 조건 추출은 서버에서 처리하므로 OpenAI 키가 비어 있어도 실행됩니다.

1. API-105에 `{"mode":"conditions"}`를 보내 `question_set_id`를 받습니다.
2. API-106에 아래 요청을 보냅니다. `version`은 현재 초안 버전으로 바꿉니다.

```json
{
  "mode": "conditions",
  "version": 1,
  "question_set_id": "<API-105에서 받은 ID>",
  "message": "희망 지역은 관악구, 보증금 최대 1000만 원, 월세 50만 원, 통근 45분 이내. 주택 유형은 오피스텔."
}
```

3. `200`과 `data.extracted_conditions`를 확인합니다. 지역명은 `관악구`, 보증금은 `10000000`, 월세는 `500000`입니다. 문장에서 월세를 생략하면 `monthly_rent_won: null`과 `missing_fields`의 `monthly_rent_won`을 확인할 수 있습니다. API-010으로 조회해 초안과 버전에 저장 변경이 없는지도 확인하세요.
4. 값을 확인한 뒤 지역·통근은 API-013, 보증금·월세·주택 유형은 API-014로 저장합니다. 이 예시에서 관악구는 `{"region_level":"SIGUNGU","region_code":"11620"}`입니다. 저장 응답마다 새 버전을 사용하세요.
5. 필요한 경제 조건과 기본 지출을 저장한 뒤 API-017 계산 → API-018 확정 → API-019 이력 조회를 실행합니다. 이력에서 실제로 확인해 저장한 조건을 확인하세요. 이어 API-027로 비중만 바꾼 뒤 같은 입력으로 API-017을 호출하면 계산 결과와 `calculation_id`가 유지됩니다.

### 부정 표현과 모호한 금액 확인 · API-106

조건을 저장하기 전에 2번 요청에서 `message`만 아래 문장으로 바꿔 각각 실행합니다. 결과는 `data.extracted_conditions`에서 확인하세요.

| 입력 문장 | 기대 결과 |
|---|---|
| 월세 50만 원은 안 돼요. 보증금 최대 1000만 원. | `200`, `monthly_rent_won: null`, `missing_fields`에 `monthly_rent_won` 포함. `deposit_won: 10000000` |
| 월세 50만 원대. 보증금 최대 1000만 원. | `200`, `monthly_rent_won: null`, `missing_fields`에 `monthly_rent_won` 포함. `deposit_won: 10000000` |
| 월세 50만 원은 안 되고 월세는 45만 원 이하. | `200`, `monthly_rent_won: 450000` |

## 15. 추천 후보 조회, 추천 요청, 결과 조회 및 재시도 · API-026, 028~032

### 15-1. 준비

기존 PostgreSQL을 켜 둔 상태에서 API 서버와 워커를 종료하고 프로젝트 루트에서 아래 명령을 순서대로 실행합니다.

```powershell
# 공용 개발 DB v08 연결 확인 후 진행 (database/README.md 참고)
.\.venv\Scripts\python.exe -m backend.app.main
```

Swagger UI에서 로그인 후 **Authorize**에 액세스 토큰을 넣습니다. 설계 초안에 다음 값을 저장한 뒤 API-017에서 계산하고 API-018에서 확정합니다. API-018의 `data.revision.revision_id`와 API-027에서 해당 확정본에 가중치를 직접 저장해 받은 `data.weight_id`를 복사해 둡니다.

| API | 테스트 입력 |
|---|---|
| API-013 | `region_selections: [{"region_level":"SIGUNGU","region_code":"11620"}]`, `destination: {"longitude":127.03,"latitude":37.5}`, `max_commute_minutes: 40` |
| API-014 | `max_deposit: 10000000`, `rent_limit_won: 500000`, `housing_types: ["APARTMENT"]`. 면적 조건은 생략합니다. |
| API-027 | `housing_cost_weight: 0.45`, `commute_weight: 0.35`, `facility_weight: 0.20`, `facility_weights: {"hospital":1}` |

추천 테스트의 지역·거래·통근·시설 데이터는 샘플입니다. 응답의 `FIXTURE_DATA`와 데이터 버전 `api_design_v3-recommendation-fixtures-v1`으로 확인할 수 있습니다.

### 15-2. 접수와 결과 조회

1. **API-026** `POST /api/v1/recommendations/candidates`에 `{"revision_id":"<확정본 ID>"}`를 보냅니다. **`200`**, `candidate_count: 7`, `selected_count: 3`을 확인합니다.
2. **API-028** `POST /api/v1/recommendations`에 `{"revision_id":"<확정본 ID>","weight_id":"<가중치 ID>"}`를 보냅니다. `Idempotency-Key` 입력칸에는 이번 테스트에서 처음 쓰는 값을 넣습니다. **`202`**, `data.job.status: QUEUED`가 나오면 `data.job.job_id`를 복사합니다. 같은 키와 본문을 보내면 같은 `job_id`가 반환됩니다.
3. **API-029** `GET /api/v1/recommendations/{job_id}`에 방금 받은 ID를 넣어 **`200`**, `QUEUED`를 확인합니다. 워커를 시작하기 전에 **API-030** `GET /api/v1/recommendations/{job_id}/items`를 호출하면 **`409 JOB_NOT_COMPLETED`**가 나옵니다.
4. 다른 PowerShell 창에서 프로젝트 루트로 이동한 뒤 `.\.venv\Scripts\python.exe -m backend.app.worker`를 실행합니다. API-029를 다시 호출해 **`SUCCEEDED`**를 확인합니다. 테스트 데이터가 작아 `RUNNING`이 보이기 전에 끝날 수 있습니다.
5. **API-030**을 다시 호출하면 **`200`**과 `data.lists`가 나옵니다. 위 조건이면 `WITHIN_LIMITS`에 해당하는 후보는 전체에서 2곳이고, 통근 정보가 없는 후보는 `commute_unknown_count: 1`로 표시됩니다. 각 목록은 최대 3건이며 `SELECTED` 목록이 먼저 나옵니다. `data.lists[].items[]`에서 `item_id` 하나를 복사합니다.
6. **API-031** `GET /api/v1/recommendations/{job_id}/items/{item_id}`에 두 ID를 넣습니다. **`200`**, 목록과 같은 `item`, `representative_points`, `score_breakdown`, `data_version`을 확인합니다. 다른 계정의 토큰으로 같은 `job_id`를 조회하면 **`404 JOB_NOT_FOUND`**가 나옵니다.

### 15-3. 실패 후 재시도

1. 일반 워커를 `Ctrl+C`로 종료합니다. API-028을 **새 `Idempotency-Key`**로 한 번 더 호출해 실패 테스트용 `job_id`를 받습니다.
2. 같은 프로젝트 루트에서 테스트 옵션을 켜 워커를 실행합니다. 이 옵션은 워커가 처음 가져간 추천 작업 한 건에만 실패를 발생시킵니다. 다른 대기 작업이 없는 상태에서 실행하세요.

   ```powershell
   .\.venv\Scripts\python.exe -m backend.app.worker --fail-next-recommendation
   ```

3. API-029에서 **`FAILED`**와 `error_code: INTERNAL_ERROR`를 확인합니다. 같은 ID로 API-030을 호출하면 **`409 JOB_NOT_COMPLETED`**가 나옵니다.
4. **API-032** `POST /api/v1/recommendations/{job_id}/retry`에 실패한 ID를 넣습니다. 본문은 없으며 `Idempotency-Key`에는 재시도용 새 값을 넣습니다. **`202`**와 새 `job_id`가 나옵니다. 같은 키로 다시 호출하면 같은 새 ID가 나옵니다.
5. 새 ID로 API-029에서 **`SUCCEEDED`**, API-030에서 **`200`**과 결과 목록을 확인합니다. 원래 ID는 `FAILED`를 유지합니다. 성공한 새 ID에 API-032를 호출하면 **`409 JOB_NOT_RETRYABLE`**가 나옵니다.

## 16. 지역·목적지 검색부터 추천까지 · API-101·020·022

API 서버를 실행하고 Swagger의 **`regions`** 섹션을 엽니다. **Authorize**에서 인증 정보를 지운 상태로 API-101·020·022를 호출합니다. 세 공개 조회는 회원 세션 없이 실행할 수 있습니다.

기본 지역 데이터 모드에서는 아래의 예시 지역 데이터가 반환됩니다. 행정동 마스터를 설정한 `DEVELOPMENT` 모드에서는 해당 마스터의 구·동 목록과 `data_version`을 확인합니다. 실제 목적지 검색은 카카오 로컬 REST API 키를 `KAKAO_LOCAL_API_KEY`에 설정하고 서버를 다시 시작해 확인합니다. 키가 비어 있으면 테스트용 목적지 목록을 사용합니다.

| 순서 | Swagger에서 실행할 요청 | 기대 결과 |
|---|---|---|
| 1 | **API-101** `GET /api/v1/regions`를 입력 없이 호출 | `200`, 종로구·동작구·관악구와 추천 테스트에 쓰는 행정동 7곳. `data_version: api_design_v3-region-fixtures-v1` |
| 2 | **API-020** `GET /api/v1/regions/search`에서 `q=관악구`, `limit=1` | `200`, 보라매동과 `district_id: "11620"`, `next_cursor`. 같은 `q`, `limit`에 이 커서를 넣으면 다음 동이 나옵니다. |
| 3 | **API-022** `GET /api/v1/locations/search`에서 `q=테스트 관악` | 키가 비어 있으면 `200`, `name: "테스트 관악 목적지"`, `place_type: ADDRESS` 및 `coordinate`. |
| 4 | 카카오 로컬 키를 설정한 뒤 **API-022**에서 서울 주소, 강남역 또는 수도권 역 이름 검색 | `200`, 경도·위도와 `place_type`을 확인합니다. 카카오 분류상 지하철역은 `STATION`, 건물은 `BUILDING`, 주소 및 주소로 전달하는 장소는 `ADDRESS`입니다. 호선이 제공된 역은 `line_names`를 확인합니다. |

비회원 추천 요청에는 API-022의 `coordinate`를 `input.location.destination`으로 전달합니다. 회원 추천까지 확인하려면 15절에 따라 로그인하고 **Authorize**에 액세스 토큰을 넣습니다. 검색 결과의 `district_id`와 목적지 정보를 **API-013** `PUT /api/v1/designs/{design_id}/location`에 전달하면서 아래 `version`을 현재 초안 버전으로 바꿉니다.

```json
{
  "version": 3,
  "location": {
    "region_selections": [{"region_level": "SIGUNGU", "region_code": "11620"}],
    "destination_name": "테스트 관악 목적지",
    "destination": {"longitude": 127.03, "latitude": 37.5},
    "max_commute_minutes": 40
  }
}
```

1. API-013이 `200`을 반환하면 API-010으로 목적지 이름·좌표·지역이 저장됐는지 확인합니다.
2. 15절의 주거 조건과 가중치 예시를 사용해 **API-017 → 018 → 027 → 026**을 실행합니다. `selected_count: 3`을 확인합니다.
3. API-028로 접수하고 워커를 실행합니다. API-029의 `SUCCEEDED`와 API-030의 `SELECTED` 목록을 확인합니다. 실제 주소를 선택해도 이 추천의 통근시간은 테스트 데이터입니다.

| 추가 확인 | 기대 결과 |
|---|---|
| 인증을 해제하고 유효한 입력으로 101·020·022 호출 | `200`, `Cache-Control: no-store` |
| 같은 IP에서 지역 공개 조회 경로 합산 분당 30회 초과 | `429 RATE_LIMITED` |
| 인증 없이 지역 경계·시설·시세 조회 | `200`, 자세한 예시는 17절과 20절 |
| 빈 검색어 또는 공백만 입력 | `422 INVALID_QUERY` |
| API-020에서 기존 커서를 넣고 검색어나 `limit` 변경 | `400 INVALID_CURSOR` |
| 일치하는 검색 결과가 없음 | `200`, `items: []`. 서울의 건물·주소 및 서울·경기·인천의 역이 공개 범위입니다. 지역 범위 필터로 현재 페이지가 비어도 원천에 다음 페이지가 있으면 `next_cursor`가 반환될 수 있습니다. |
| 주소 제공자 오류 또는 시간 초과 | 각각 `502 LOCATION_UPSTREAM_ERROR`, `504 LOCATION_TIMEOUT` |

## 17. 추천 지역의 경계·시설·시세 조회 · API-021·024·025

Swagger **Authorize**를 해제하고, API-101·020이 반환한 `admin_dong_id`를 아래 `dong_id`에 사용합니다. 회원도 같은 경로를 호출할 수 있습니다. 아래 예시는 기본 `FIXTURE` 모드의 샘플이며 `data_version`으로 식별합니다. 실제 자료를 사용하는 `DEVELOPMENT` 모드에서 공개 상세용 원천이 준비되지 않으면 503을 반환합니다.

| API | 요청 | 기대 결과 |
|---|---|---|
| **021** | `GET /api/v1/regions/{dong_id}/boundary` | `200`, `data.boundary.type: Feature`. `properties.admin_dong_id`는 API-031에서 복사한 코드와 같습니다. 좌표는 경도·위도 순입니다. |
| **024** | `GET /api/v1/regions/{dong_id}/facilities` | `200`, `data.items`에 시설명·분류·좌표, `data_status: ESTIMATED`. `limit=1`로 조회한 뒤 `next_cursor`가 있으면 같은 조건으로 다음 페이지를 요청할 수 있습니다. |
| **025** | `GET /api/v1/regions/{dong_id}/price-distribution`에 `housing_types`로 `APARTMENT` 선택 | `200`, 거래 건수·기간·상태, 지역 내·확장·면적 제외·추정 배정 건수와 `histograms`. 월세 표본이 30건 이상이면 보증금·월세 분위수도 표시됩니다. |

위 요청에 보라매동 `1162052500`을 쓰면 API-021에서 `Polygon`, API-025에서 아파트 표본 `32건`, 보증금 중앙값 `9000000`, 월세 중앙값 `400000`을 확인할 수 있습니다. API-024에서 `category=FOOD`를 보내면 `restaurant`와 `cafe` 시설만 반환됩니다.

`histograms.monthly_rent`와 `histograms.deposit`은 월세 계약의 월세·보증금을 각각 집계합니다. `histograms.jeonse`는 전세 보증금만 집계합니다. 각 구간은 `min_won` 이상, `upper_exclusive_won` 미만입니다. 예시 보라매동에서는 월세·보증금 분포가 각각 32건이고 전세 분포는 비어 있습니다.

### 빈 데이터와 표본 부족 구분

| 입력 | 기대 결과 |
|---|---|
| API-021에 상도제1동 `1159053000` | `200`, 두 부분으로 구성된 `MultiPolygon` |
| API-024에 보라매동 `1162052500`, `category=pharmacy` | `200`, `items: []`, `NO_FACILITY` |
| API-024에 같은 동, `category=shopping` | `200`, `items: []`, `MISSING_DATA` |
| API-025에 상도제1동 `1159053000`, `housing_types=APARTMENT` | `200`, `sample_count: 8`, `INSUFFICIENT_SAMPLE`. 분위수 필드는 생략됩니다. |
| 위 API-025 요청에 `max_area_m2=10` 추가 | `200`, `sample_count: 0`, `area_excluded_count: 8`, 빈 분포. 샘플 원천이 있어 `ESTIMATED`가 표시됩니다. |
| API-025에 `min_deposit=10000000`, `max_deposit=9000000` | `422 INVALID_RANGE` |
| 세 API에 등록되지 않은 10자리 코드 `1100000000` | `404 REGION_NOT_FOUND` |
| 같은 IP에서 공개 지역 조회의 분당 30회 한도 초과 | `429 RATE_LIMITED` |

## 18. 추천 대화와 핵심 정보 · API-066~070·108·109

기존 PostgreSQL을 켜 둔 상태에서 API 서버를 종료하고 프로젝트 루트에서 실행합니다. Swagger에서 새로 로그인해 **Authorize**에 액세스 토큰을 넣은 뒤 **`chats`** 섹션을 엽니다.

```powershell
# 공용 개발 DB v08 연결 확인 후 진행 (database/README.md 참고)
.\.venv\Scripts\python.exe -m backend.app.main
```

### 대화 생성부터 조건 확인까지

1. **API-066** `POST /api/v1/chats`에 `{"chat_type":"RECOMMENDATION"}`을 보냅니다. **대화 삭제 후 확정본 유지**까지 확인하려면 `design_id`에 본인의 기존 확정 설계 ID도 넣으세요. `201` 응답에서 `data.chat.chat_id`를 복사합니다.
2. **API-067** `GET /api/v1/chats`에서 본인의 대화를 조회합니다. **API-108** `GET /api/v1/chats/{chat_id}/context`는 새 대화에 `version: 1`, 빈 `values`와 `item_statuses`를 반환합니다.
3. **API-068** `POST /api/v1/chats/{chat_id}/messages`에 아래 요청을 보냅니다. 새 메시지마다 다른 UUID를 사용합니다. `200` 응답에서 두 메시지 ID와 `context.version: 2`를 확인합니다. 지역·월세·보증금의 상태는 `SUGGESTED`입니다.

   ```json
   {
     "content": "희망 지역은 관악구, 월세는 50만 원, 보증금 1000만 원.",
     "client_message_id": "ac2b16a1-52cf-5c74-ab3c-e36604a4e923",
     "context_version": 1
   }
   ```

4. 같은 요청을 한 번 더 보냅니다. 두 메시지 ID가 같고 **API-069** `GET /api/v1/chats/{chat_id}/messages`에 `USER`, `ASSISTANT` 두 건만 있어야 합니다. 같은 ID로 내용을 바꾸거나 새 메시지에 이전 `context_version`을 보내면 `409 CONTEXT_CONFLICT`가 나옵니다.
5. **API-109** `PATCH /api/v1/chats/{chat_id}/context`에 아래 요청을 보냅니다. `200`과 `version: 3`을 확인합니다. 월세는 `450000`과 `CONFIRMED`로 표시됩니다. 삭제한 보증금은 `values`에서 빠지고 상태에만 `DELETED`로 남습니다.

   ```json
   {
     "version": 2,
     "values": {"housing": {"rent_limit_won": 450000}},
     "item_statuses": {
       "housing.rent_limit_won": "CONFIRMED",
       "housing.max_deposit": "DELETED"
     }
   }
   ```

6. 같은 API-109 요청을 이전 버전으로 반복하면 `409 CONTEXT_CONFLICT`가 나옵니다. 같은 계정으로 다시 로그인해 API-108을 조회하면 최신 값이 복원됩니다. 월세·보증금을 다시 말해도 현재 챗봇은 확정·삭제 상태를 자동으로 덮어쓰지 않습니다.
7. 다른 계정의 토큰으로 이 대화의 조회·수정·삭제를 시도하면 `404 CHAT_NOT_FOUND`가 나옵니다. 본인 토큰으로 **API-070** `DELETE /api/v1/chats/{chat_id}`를 실행하면 본문 없는 `204`가 나옵니다. 이후 API-069·108은 `404 CHAT_NOT_FOUND`이고, 연결했던 설계는 API-010에서 기존 확정본을 조회할 수 있습니다.

추천 챗봇은 API-106의 조건 추출을 재사용하므로 AI 키 없이 동작합니다. 대화에서 확인한 조건을 실제 설계에 적용하려면 별도로 설계 입력 API를 호출합니다. 재전송은 기존 메시지와 최신 핵심 정보를 반환합니다.

## 19. 비회원 추천 흐름 · 챗봇, API-102, 시장 비교, 생활유형, GUEST-001

Swagger의 **Authorize**를 해제하고 `guest` 섹션을 엽니다. 호출은 동기이며 비회원 설계와 추천 작업을 저장하지 않습니다.

| 준비 항목 | 설정과 확인 |
|---|---|
| 예산 및 추천 대화 | `BUDGET_MODEL_ENDPOINT`, `RECOMMENDATION_MODEL_ENDPOINT`, `MODEL_SERVICE_TOKEN` |
| 도우미 대화 | `GUEST_ASSIST_MODEL_ENDPOINT` |
| 시장 비교 | 승인된 활성 거래 배포본, `GUEST_MARKET_MIN_SAMPLES`, `GUEST_MARKET_COMMUTE_ENDPOINT`. 통근 제공자는 `destination:{lat,lon},dong_codes,data_version`을 받아 `minutes_by_dong,method_version,data_version`을 반환합니다. |
| 생활유형 | `LIFESTYLE_CLASSIFICATION_ENDPOINT`, 승인된 시설 프리셋 JSON을 담은 `GUEST_LIFESTYLE_PRESETS`. 예시 형식은 `{"version":"test-v1","facility_weights":{"health":{"fitness":1.0}}}`입니다. |
| 최종 추천 | 기존 `DEVELOPMENT` 추천 데이터 프로필과 `GUEST_RECOMMENDATION_ENDPOINT`의 LIVE 공간 평가 서비스. 워커는 비회원 요청에 필요하지 않습니다. |

### 19-1. 로그인 없이 호출

1. **TBD-GUEST-CHAT** `POST /api/v1/guest/chats/messages`에 `{"content":"월 실수령액은 300만 원이에요.","current_question_key":"monthly_income","structured_context":{}}`를 보냅니다. `assistant_message`, 추출 후보, 상태, 다음 질문 키를 확인합니다. 이전 답변을 수정할 때는 현재 질문 키와 갱신된 구조화 조건을 전달합니다.
2. **API-102** `POST /api/v1/guest/designs/calculate`에 `{"input":{"monthly_income":3000000,"monthly_expenses_total_won":900000,"savings_goal_won":500000}}`를 보냅니다. `data.calculation.calculated_rent_limit_won`의 기대값은 `1600000`입니다.
3. **TBD-GUEST-BUDGET-COMPARE** `POST /api/v1/guest/budget/compare`에 API-102의 상한과 API-022에서 받은 좌표를 전달합니다.

   ```json
   {
     "calculated_rent_limit_won": 1600000,
     "housing": {"max_deposit": 10000000, "housing_types": ["APARTMENT"]},
     "location": {"destination": {"longitude": 127.03, "latitude": 37.5}, "max_commute_minutes": 40}
   }
   ```

   `comparison_rent_won`, `monthly_rent_q2_won`, `sample_count`를 확인합니다. 비교 상한만 바꾸면 표본 수와 중앙값이 유지됩니다. 데이터가 부족하면 판정은 `null`입니다.
4. **TBD-GUEST-LIFESTYLE** `POST /api/v1/guest/lifestyle/analyze`에 `{"answers":[{"question_id":"leisure","answer":"퇴근하면 운동해요."}]}`를 보냅니다. 실제 답변을 근거로 한 후보를 확인합니다. 최종 유형을 고른 뒤 `confirmed_lifestyle_type`과 중복 없는 `priority_order`를 함께 보내면 `suggested_weights`를 받을 수 있습니다.
5. **GUEST-001** `POST /api/v1/guest/recommendations`에 `input.housing`의 희망 보증금·월세·주택 유형, `input.location`의 목적지·통근 상한, 최상위의 `weights`를 보냅니다. 계산 월세 상한과 최종 희망 월세를 구분합니다. 정상 응답은 목록 하나와 최대 3개 항목이며, 항목에는 동 코드·동 이름·구 이름·순위·종합 점수만 있습니다. `result_status`에서 정상 결과·빈 목록·통근 미확인을 확인합니다.

설정이나 승인 데이터가 없으면 503을 확인합니다. 조회 및 계산 응답에 작업 ID, 회원 설계 ID, 모델 Tool 결과 전문이 노출되지 않는지 확인합니다.

### 19-2. 가입 후 같은 조건으로 다시 계산

카카오 가입 후 API-009에서 신규 설계가 자동 생성되지 않았는지 확인합니다. 조건 이관에 동의한 뒤 API-008·011~014로 설계를 저장하고 API-017 → 018 → 027 → 028 순으로 검증합니다. 같은 확정 입력의 비교 가능한 계산값을 대조하고, 회원 추천의 작업 상태와 목록은 API-029·030에서 확인합니다.

## 20. 행정동에서 연결된 법정동의 시세 조회 · API-104

Swagger **Authorize**를 해제하고 **`regions`**의 `GET /api/v1/regions/{dong_id}/legal-dong-prices`를 실행합니다. 기본 샘플 모드에서 보라매동 `1162052500` 또는 청림동 `1162054500`을 넣고 `housing_types`로 `APARTMENT`를 선택합니다.

- **`200`**과 `data_version: api_design_v3-legal-price-fixtures-v1`을 확인합니다.
- 두 행정동을 각각 조회하면 두 응답 모두 `items`에 봉천동 `legal_dong_id: "1162010100"`이 한 번씩 나옵니다. `distribution.sample_count`는 양쪽 모두 **36건**, 보증금 중앙값은 **`8000000`**, 월세 중앙값은 **`420000`**입니다. 같은 법정동의 통계이므로 두 응답의 건수를 합산하지 않습니다.
- 기간은 `2026-10-01`~`2026-10-31`로 고정되어 있고, 충분한 표본으로 계산한 샘플 통계는 `ESTIMATED`로 표시됩니다.
- 각 `distribution`의 `sample_scope`는 `LEGAL_DONG`입니다. 17절과 같은 세 분포와 지역 내·확장·면적 제외·추정 배정 건수를 확인합니다.

| 입력 | 기대 결과 |
|---|---|
| 보라매동 `1162052500`에 `housing_types=APARTMENT`와 `MULTI_FAMILY`를 함께 입력 | `200`, 봉천동 표본 **44건** |
| 사직동 `1111053000` | `200`, `items: []` · 연결된 법정동 샘플 없음 |
| 보라매동에 `housing_types=OFFICETEL` | `200`, 봉천동 항목은 있고 `sample_count: 0`, 빈 분포, `ESTIMATED` |
| 보라매동에 `housing_types=MULTI_FAMILY` | `200`, `sample_count: 8`, `INSUFFICIENT_SAMPLE`. 분위수 필드는 생략됩니다. |
| `min_deposit=10000000`, `max_deposit=9000000` | `422 INVALID_RANGE` |
| 경로에 행정동 코드 대신 법정동 코드 `1162010100` 입력 | `404 REGION_NOT_FOUND` |
| 같은 IP에서 공개 지역 조회의 분당 30회 한도 초과 | `429 RATE_LIMITED` |

## 21. 추천 동네 비용 비교와 보고서 생성 · API-038·045~048

### 21-1. 준비와 비용 비교

기존 PostgreSQL을 켜 둔 채 서버와 워커를 종료하고, 프로젝트 루트에서 새 마이그레이션을 적용한 뒤 서버를 시작합니다.

```powershell
# 공용 개발 DB v08 연결 확인 후 진행 (database/README.md 참고)
.\.venv\Scripts\python.exe -m backend.app.main
```

Swagger **Authorize**에 본인의 액세스 토큰을 넣습니다. 15절처럼 확정 설계와 완료된 추천을 준비해 `revision_id`와 추천 `job_id`를 복사합니다. 029에서 `SUCCEEDED`인지 확인한 뒤 030의 목록에서 비교할 **서로 다른 행정동**의 `item_id`를 최대 3개 복사합니다.

**API-038** `POST /api/v1/comparisons`에 아래처럼 입력합니다.

```json
{
  "revision_id": "<추천에 사용한 확정 설계 ID>",
  "item_ids": ["<API-030의 추천 결과 ID>"]
}
```

**`200`** 응답에서 동별 `initial_cost`, `brokerage_fee`, `monthly_cost`, `annual_cost`와 `data_status`를 확인합니다. 예를 들어 아파트 조건에서 보라매동 `1162052500`은 샘플 월세가 `400000`원이고 중개보수는 `185000`원입니다. 월·연 비용은 설계에 저장한 지출을 반영합니다. 표본이 부족한 동은 비용 필드가 생략됩니다. 다른 계정의 추천 결과는 `404 ITEM_NOT_FOUND`, 본인 결과라도 확정본이 다르면 `422 INVALID_COMPARISON`입니다.

### 21-2. 보고서 접수와 완료 조회

1. 추천이 완료됐다면 **워커만** `Ctrl+C`로 종료합니다. **API-045** `POST /api/v1/reports`에 다음 본문을 보냅니다. `job_id`에는 029에서 확인한 **추천 작업 ID**를 넣습니다.

   ```json
   {
     "revision_id": "<추천에 사용한 확정 설계 ID>",
     "job_id": "<완료된 추천 작업 ID>",
     "title": "독립생활 추천 보고서"
   }
   ```

2. **`202`**와 `data.job.status: QUEUED`가 나오면 `data.report_id`를 복사합니다. 응답의 `data.job.job_id`는 새 보고서 작업 ID입니다. 다른 계정의 추천 작업, 아직 완료되지 않은 추천 작업, 다른 확정본의 추천 작업을 보내면 `422 INVALID_REPORT_SOURCE`가 나옵니다.
3. **API-046** `GET /api/v1/reports/{report_id}/status`에서 `QUEUED`, **API-047** `GET /api/v1/reports`에서 접수한 보고서를 확인합니다. 워커를 켜기 전에 **API-048** `GET /api/v1/reports/{report_id}`를 호출하면 **`409 REPORT_NOT_READY`**가 나옵니다.
4. 별도 PowerShell 창에서 `.\.venv\Scripts\python.exe -m backend.app.worker`로 워커를 실행합니다. API-046에서 **`SUCCEEDED`**, `data.version: 1`이 나오면 API-048을 다시 실행합니다. `200` 응답의 `data.content`에서 확정 설계의 예산, 추천 목록과 산식·데이터 버전을 확인합니다. API-045에서 추천 `job_id`를 생략하면 예산만 포함한 보고서를 생성합니다.
5. API-011로 같은 설계 초안의 월소득을 바꾸고, API-048에 `version=1`로 다시 조회합니다. 앞에서 기록한 **`data.content`와 같은 값**이 나와야 합니다. 다른 계정의 토큰으로 같은 보고서를 조회하면 `404 REPORT_NOT_FOUND`가 나오고 목록에도 보이지 않습니다.

## 22. 청년 주거정책·방문 점검표·비회원 법률 질의 · API-033·076·103

Swagger UI의 `/docs`에서 아래 경로를 열고 **Try it out**을 선택합니다. 공개 조회를 확인할 때는 **Authorize**에서 토큰을 지웁니다. API-076은 바로 호출할 수 있습니다. API-033과 API-103의 성공 응답은 AI 모델과 자료 설정이 필요합니다.

| API | 모델 및 설정 |
|---|---|
| API-033 | `PUBLIC_POLICY_MODEL_ENDPOINT`에 M-012 `/internal/v1/policies/search`의 전체 URL, `MODEL_SERVICE_TOKEN`에 모델 서비스 토큰 |
| API-076 | 별도 설정 없이 템플릿 버전 `1` 사용 |
| API-103 | `GUEST_LEGAL_MODEL_ENDPOINT`에 M-015 `/internal/v1/legal/answer`의 전체 URL, `MODEL_SERVICE_TOKEN`과 `GUEST_LEGAL_SOURCE_REGISTRY` 설정 |

`GUEST_LEGAL_SOURCE_REGISTRY`는 M-015가 인용하는 `evidence_id`를 키로 삼습니다. 값은 팀에서 확인한 `source_id`, `title`, `reference`, `url`, `effective_date`(YYYY-MM-DD), `data_status`(`AVAILABLE`)를 담은 JSON 객체입니다. `url`은 HTTPS 출처 주소이고, `effective_date`는 법적 효력일입니다.

### 22-1. 청년 주거정책 목록 · API-033

1. `GET /api/v1/policies`에 `region_code=11110`, `age_band=19-24`, `q=월세`, `limit=1`을 입력합니다. `200`과 `data.data_version`, `data.policies`를 확인합니다. 항목의 `source_url`, `region_scope`, `status`, `age_match`를 확인합니다. `age_match`는 선택한 연령대 조건에 대한 값입니다. 40세 이상은 `40+`로 입력합니다.
2. `next_cursor`가 있으면 검색 조건과 `limit`을 유지한 채 `cursor`에 넣습니다. 다음 항목이 나오고, 마지막 페이지는 `next_cursor=null`입니다. 검색 조건, 데이터 판본 또는 후보 목록이 바뀌면 `422 INVALID_CURSOR`이므로 첫 페이지부터 조회합니다. 페이지는 M-012의 검색 후보 최대 100건을 기준으로 나눕니다.
3. `status=OPEN` 또는 `status=ALWAYS_OPEN`으로 다시 조회합니다. 마지막 모집일 당일까지는 `OPEN`입니다. 목업과 같이 모집 종료일 없이 상시 모집하는 정책은 `ALWAYS_OPEN`입니다. 검색 결과가 비어 있으면 `200`과 빈 `policies`입니다.
4. 추천 결과의 `item_id`를 토큰 없이 보내면 `401`입니다. 추천 결과 소유자의 토큰을 넣으면 해당 결과의 구 코드로 조회합니다. 다른 회원의 추천 결과는 `404`, `item_id`와 `region_code`를 함께 보내면 `422`입니다.

### 22-2. 기본 방문 점검표 · API-076

1. `GET /api/v1/visits/templates`에 `template_version=1`을 입력합니다. `200`에서 `BEFORE` 3개, `DURING` 4개, `AFTER` 3개가 나오는지 확인합니다. 최초 상태는 모두 `UNCONFIRMED`입니다.
2. 같은 버전으로 다시 조회하고 `check_id`가 같은지 확인합니다. `template_version=2`는 `404 VISIT_TEMPLATE_NOT_FOUND`, `0`은 `422`입니다.

### 22-3. 비회원 법률 질의 · API-103

1. `POST /api/v1/guest/legal/ask`에 아래 본문을 보냅니다.

   ```json
   {"question": "임대차계약을 맺은 뒤 확정일자는 어떤 경우에 필요한가요?"}
   ```

2. M-015의 검증용 데이터에서 근거가 확보된 질문이라면 `200 ANSWERED`와 등록된 `citations`가 나옵니다. 상황 확인이 필요하면 `CLARIFICATION_REQUIRED`와 별도 `followup_question`, 자료가 부족하면 `NO_EVIDENCE`와 빈 `citations`가 나옵니다.
3. API-033과 API-103 공통으로 모델 또는 필수 설정을 사용할 수 없으면 `503`, 모델이 반환한 근거가 유효하지 않으면 `502`, 모델 시간 초과는 `504`입니다. 세 경로 모두 요청 한도를 넘으면 `429`입니다.

자동 테스트는 `backend/tests/integration/test_guest_assistance.py`에서 Swagger 경로 등록과 백엔드 API 요청을 검증합니다. M-012와 M-015는 모의 HTTP 응답을 사용합니다.

## 23. 애플리케이션 생존·준비 상태 · API-091·092

Swagger의 **health**에서 두 경로를 엽니다. 토큰과 입력값 없이 실행합니다.

| 환경 | API-091 `GET /api/v1/health/live` | API-092 `GET /api/v1/health/ready` |
|---|---|---|
| DB와 필수 배포 자료 사용 가능 | `200`, `data.status: UP` | `200`, `data.status: READY` |
| 로컬 격리 환경에서 DB 연결이 끊기거나 필수 큐 테이블을 읽을 수 없음 | `200`, `data.status: UP` | `503 NOT_READY` |
| DB 복구 후 같은 경로 다시 호출 | `200`, `data.status: UP` | `200`, `data.status: READY` |

준비 확인은 최대 2초 동안 DB와 DB 기반 작업 큐, `DEVELOPMENT` 모드에서 선택한 필수 Parquet 파일의 존재 여부를 점검합니다. 장애 응답에는 내부 접속 주소, 테이블명, 파일 경로가 나오지 않습니다. `backend/tests/integration/test_health.py`에서 DB 연결 실패, 복구, 큐 테이블 및 자료 누락, 시간 초과를 재현합니다.

## 24. 회원 계약서 검사와 필드 확인 · 이슈 #184

테스트 DB에 마이그레이션 `0016_contract_documents`을 적용하고, 로그인 후 Swagger의 **Authorize**에 액세스 토큰을 넣습니다. 합성 문서를 사용합니다. API와 워커에 같은 비공개 디렉터리의 절대 경로를 `CONTRACT_QUARANTINE_DIR`로 설정합니다. 서비스 계정과 로컬 문서 처리기만 파일에 접근할 수 있도록 디렉터리 권한을 설정합니다.

서버와 `python -m backend.app.worker`를 실행합니다. 로컬 처리기는 루프백 주소의 `CONTRACT_PROCESSOR_URL`에서 M-009 `/internal/v1/contracts/verify`, M-010 `/internal/v1/contracts/extract`를 구현하고, 서비스 인증에 `MODEL_SERVICE_TOKEN`을 사용합니다. 처리기는 공유 저장소의 격리 파일 참조를 받고 같은 호스트에서 검사·추출합니다. OCR 임시자료의 정리는 로컬 처리기가 맡습니다. 실제 OCR·VLM은 별도로 배포하며, 이 저장소의 통합 테스트는 모의 HTTP 응답으로 검증합니다.

### 24-1. 업로드·상태 조회·삭제

1. **API-053** `POST /api/v1/contracts/documents`의 `file`에 가림 처리한 PDF·PNG·JPEG를 올리고, `consent`에 `{"accepted":true,"version":"v1"}`를 입력합니다. 파일은 10 MiB 이하입니다. 추천 결과를 연결하는 경우 본인의 `item_id`를 사용합니다. `202 CHECK_QUEUED` 응답의 `document_id`를 기록합니다.
2. **API-054** `GET /api/v1/contracts/documents/{document_id}/status`로 문서 버전, 상태, 검토 만료와 파일 삭제 기한을 확인합니다.
3. **API-075** `DELETE /api/v1/contracts/documents/{document_id}`를 별도 테스트 문서에 호출하면 `204`와 빈 본문을 반환하고 격리 파일이 삭제됩니다. 다른 사용자에게는 `404`를 반환합니다. 같은 문서를 새로 올릴 때 API-053에 `replace_document_id`를 지정하면 새 파일 접수 후 이전 파일을 정리합니다.

### 24-2. 검사·승인

1. **API-057** `POST /contracts/documents/{document_id}/mask`를 호출합니다. 업로드에서 이미 접수된 검사라면 `202`를 반환하고 같은 검사를 추가하지 않습니다.
2. **API-058** `GET /contracts/documents/{document_id}/mask`에서 `check_version`을 확인합니다. `REVIEW_REQUIRED`이면 검출 종류와 페이지·정규화 좌표만 나옵니다. 번호 잔존이나 읽기 실패는 `REJECTED_DELETED`로 처리합니다.
3. **API-059** `POST /contracts/documents/{document_id}/mask/approve`에 현재 `check_version`, `approved: true`, 모든 오탐 항목의 `{"finding_id":"<ID>","decision":"NOT_PERSONAL_INFO"}`를 담은 `decisions`를 보냅니다. 검출 0건이면 `decisions: []`입니다. 통과만 하고 승인하지 않은 문서로 추출을 요청하면 `409`입니다.

### 24-3. 추출·조회·확인

1. **API-060** `POST /contracts/documents/{document_id}/extract`에 승인한 `check_version`을 보내 `202 EXTRACT_QUEUED`를 확인합니다. **API-061** `GET /contracts/documents/{document_id}/fields`는 작업이 끝나면 구조화된 금액·날짜·계약 유형·비식별 특약과 근거 위치를 반환합니다. 처음에는 `confirmed: false`입니다.
2. **API-062** `PUT /contracts/documents/{document_id}/fields`에 API-061에서 받은 `version`, 확인한 전체 `fields`, `confirmed: true`를 보냅니다. 이전 버전을 다시 보내면 `409 FIELD_VERSION_CONFLICT`입니다. 수정한 필드는 이전 추출 근거가 제거됩니다.

검토 기한은 검토 필요 판정부터 최대 1시간이며, 원본 보관 기한은 접수부터 24시간입니다. 만료된 파일로 검사·승인·추출을 진행할 수 없으며, 워커가 정리를 재시도합니다. 파일 만료로 검증을 마친 구조화 결과가 지워지지는 않습니다. API-075로 문서를 삭제하면 문서의 검사·추출 결과도 제거합니다. **API-055·056의 OCR 원문 경로는 1차 제외**입니다.

## 25. 회원 계약 관리·특약 분석 (#188)

계약 관리 모델과 v08의 호환성을 먼저 확인한 뒤 격리 시험 DB에서 Swagger의 **Authorize**에 회원 JWT를 입력합니다. 아래 경로의 공통 접두사는 `/api/v1`입니다. 문서 기반 시나리오는 24절의 API-062까지 진행합니다. 분석 워커는 루프백 `CONTRACT_PROCESSOR_URL`의 M-011 `POST /internal/v1/contracts/review`와 `MODEL_SERVICE_TOKEN`을 사용합니다.

### 25-1. 계약 등록 전 문서 특약 분석

1. **TBD-DOC-ANALYZE** `POST /contracts/documents/{document_id}/clause-analysis`를 본문 없이 호출하고 `202`와 `CLAUSE_ANALYSIS` 작업을 확인합니다. 필드 확인 전에는 `409`입니다. 같은 버전의 요청을 반복하면 진행 중이거나 완료된 작업을 재사용합니다.
2. **TBD-DOC-ANALYSIS-GET** 같은 경로의 `GET`으로 작업 진행 중 `409`, 완료 후 `200`을 확인합니다. `document_version`, `analysis_version`, `warnings`, `clauses`가 나옵니다. API-062로 필드를 다시 확정하면 이전 결과는 `stale: true`가 됩니다. 타인 문서는 `404`입니다.

### 25-2. 계약 정보 등록·목록·변경·삭제

1. **API-071** `POST /contracts`에 `{"document_id":"<확정 문서 UUID>"}` 또는 `{"fields":{"lease_type":"MONTHLY","deposit":10000000,"monthly_rent":650000,"end_date":"2027-12-31"}}`를 보내 `201`과 `version: 1`을 확인합니다. 특약 분석 전에도 등록할 수 있습니다.
2. **API-072** `GET /contracts?limit=1`의 `next_cursor`로 다음 페이지를 조회합니다. 잘못된 커서는 `400`입니다. 목록 요약에는 직접 입력한 특약 자유문을 제외합니다.
3. **API-073** `PATCH /contracts/{contract_id}`에 `{"version":1,"fields":{"end_date":"2028-01-01"},"notification_opt_in":true}`를 보내 `200`과 증가한 버전을 확인합니다. 끝 날짜에 대한 일정 규칙이 생성됩니다. 이전 버전은 `409`, 동의 철회는 일정 규칙 제거로 처리합니다.
4. **API-074** `DELETE /contracts/{contract_id}`에서 `204` 및 빈 본문을 확인합니다. 저장한 분석과 일정 규칙은 함께 제거되며, 연결된 업로드 문서는 API-075로 별도 삭제합니다.

### 25-3. 등록 계약 특약 분석·표준 비교

1. **API-063** `POST /contracts/{contract_id}/clause-analysis`에 `{"version":1}`처럼 현재 버전을 보내 `202`를 확인합니다. 이전 버전은 `409`입니다. 모델에는 확정된 구조화 필드와 서버에 등록된 근거를 보냅니다.
2. **API-064** 같은 경로의 `GET`으로 `contract_version`과 근거를 확인합니다. 검증된 ID가 없는 항목은 `NOT_VERIFIED`로 표시됩니다. 계약 수정 후 이전 결과는 `stale: true`가 됩니다. 모델 작업이 실패하면 조회는 `503`을 반환하며 다시 요청할 수 있습니다.
3. **API-065** `GET /contracts/{contract_id}/standard-comparison`에서 버전, 근거, `MATCH`, `DIFFERENT`, `MISSING`을 확인합니다. 이 경로는 저장한 계약과 서버 기준을 비교합니다. `CONTRACT_STANDARD_CATALOG`에는 검증한 표준 문서의 `standard_version`, 각 `rules[].field_name`, `expected_fields`, `evidence`의 ID·제목·HTTPS URL·발췌를 설정합니다. 설정이 빠지거나 유효하지 않으면 `503 STANDARD_UNAVAILABLE`입니다.

Swagger 스키마에서 9개 경로·메서드의 회원 인증을 검증했습니다. PostgreSQL 테스트에는 합성 표준 기준과 HTTP Mock을 사용했습니다. 실제 M-011·OCR·VLM, 운영 표준 데이터와 알림 발송은 별도 확인이 필요합니다. API-055·056은 1차 제외입니다.

## 26. 회원 알림 규칙·알림함·푸시 기기 (#192)

격리 DB에 Alembic `0018_notifications`까지 적용하고 Swagger에서 회원 JWT로 **Authorize**합니다. 아래 경로의 접두사는 `/api/v1`이며, 발생 건 처리를 확인할 때 `python -m backend.app.worker`를 실행합니다.

### 26-1. 규칙과 발생 건

1. **API-088** `POST /notification-rules`에 `{"rule_type":"RENT_DUE","scheduled_at":"2030-01-31T09:00:00+09:00","title":"월세 납부","enabled":true,"recurrence":"MONTHLY","day_of_month":31,"lead_days":1}`을 보내 `201`을 확인합니다. 월말이 31일보다 이르면 말일로 조정합니다. 워커 검증 시 테스트 시각으로 발생 시점을 넘겨 확인합니다.
2. **API-087** `GET /notification-rules?limit=1`에서 본인 규칙과 `next_cursor`를 확인합니다. **API-089** `PATCH /notification-rules/{rule_id}`에 `{"version":1,"enabled":false}`를 보내고, 이전 버전을 반복하면 `409`인지 확인합니다. **API-090** 같은 경로의 `DELETE`는 `204`이고 대기 발송은 차단됩니다.
3. `MOVE_IN` 일정 하나를 등록하면 7일 전·1일 전 규칙이 생깁니다. 어느 한 규칙에서 날짜를 변경하거나 삭제하면 두 규칙에 반영됩니다. #188 계약 종료일이나 알림 동의가 바뀌면 연동된 종료일 규칙도 갱신됩니다.
4. **API-096** `POST /notification-rules/price-watch`에 `admin_dong_id`, `threshold_pct`, 선택적으로 `housing_types`를 보냅니다. 합의된 비교 기간·변동 방향·최소 표본 수와 버전이 있는 데이터가 필요합니다. 조건을 충족하는 시세 자료가 없으면 `503 PRICE_DATA_UNAVAILABLE`을 반환합니다. 같은 버전으로 워커를 반복 실행해도 발생 건은 한 번만 생성됩니다.
5. **API-097** `POST /notification-rules/policy-deadline`에 공개 `policy_id`와 `lead_days`를 보냅니다. 검증된 마감일과 정책 버전을 사용하며, 기한이 지났거나 신청 상태가 유효하지 않으면 등록을 거부합니다.

`NOTIFICATION_SOURCES_FILE`에는 운영에서 검증한 데이터의 JSON 스냅샷을 지정합니다. 상위 `period_days`, `min_samples`, `direction`(`UP`, `DOWN`, `EITHER`)은 시세 기준 협의 결과로 설정합니다. `prices`의 각 항목은 `version`, `admin_dong_id`, `housing_types`, `period_days`, `previous`, `current`, `previous_samples`, `current_samples`를 사용합니다. `policies`의 각 항목은 `policy_id`, `version`, `deadline`(`YYYY-MM-DD`), `status`를 사용합니다. 통합 테스트는 합성 스냅샷을 사용합니다.

### 26-2. 알림함·읽음·납부 확인

1. **API-084** `GET /notifications?unread_only=true`에서 발생 건과 미읽음 수를 확인합니다. **API-085** `PATCH /notifications/{notification_id}/read`로 개별 읽음을 처리합니다. 같은 알림을 다시 읽어도 `read_at`은 유지됩니다.
2. **TBD-NOTI-READ-BATCH** `POST /notifications/read-batch`에 `{"notification_ids":["<본인 알림 UUID>"]}`를 보냅니다. 타인 또는 존재하지 않는 ID를 섞으면 `404`이며 이전 상태가 유지됩니다. **API-086** `POST /notifications/read-all`은 전체 읽음 처리 수와 남은 미읽음 수를 반환합니다.
3. **TBD-RENT-PAYMENT** `PATCH /notifications/{notification_id}/payment`에 `{"confirmed":true}`로 확인하고 `false`로 취소합니다. 읽음 시각과 다른 월의 납입 상태가 유지되며, 월세 외 알림은 `422`입니다.

### 26-3. 푸시 기기와 발송

1. 알림 동의가 기록된 테스트 회원으로 **API-116** `POST /users/me/devices`에 `platform`과 `push_token`을 보냅니다. 동일 토큰을 반복 등록해도 기기 ID는 같고 토큰은 응답에 표시되지 않습니다. 동의가 없으면 `403`입니다.
2. **API-117** `DELETE /users/me/devices/{device_id}`로 수신을 해제합니다. 본인 기기의 반복 해제는 `204`, 타인 기기는 `404`입니다. 계정 전환 후 재등록하면 이전 사용자의 대기 발송을 차단합니다.
3. 실제 발송은 `NOTIFICATION_PUSH_GATEWAY_URL`과 `NOTIFICATION_PUSH_GATEWAY_TOKEN` 설정이 필요합니다. 게이트웨이는 HTTPS 요청의 `Idempotency-Key`로 중복을 방지하고, 본문의 `push_token`, `platform`, `notification_id`, `title`, `message`를 받아 전달합니다. 공급자와 테스트 기기를 사용한 실제 수신은 별도 확인이 필요합니다.

## 27. #200 V08 DB 전환 검증

V08 통합에서는 `DATABASE_SCHEMA_VERSION=v08`을 사용합니다. `DATABASE_URL`은 회원 API 역할(`eh_r3_api`), `DATABASE_IDENTITY_URL`은 인증 역할(`eh_v08_identity`)의 별도 서비스 로그인으로 설정합니다. `DATABASE_AUTH_STATE_KEY`는 인증 중간 상태를 암호화하는 Fernet 키입니다. 기기를 등록할 때는 별도의 `DATABASE_PUSH_TOKEN_KEY`를 설정합니다. 공용 DB의 관리자 계정이나 개발 확인용 계정을 애플리케이션에 넣지 않습니다.

1. 사용자 A로 카카오 로그인 후 `GET /api/v1/users/me`, `PATCH /api/v1/users/me`에서 본인 정보와 변경값을 확인합니다. 한 번 소비한 카카오 인증 흐름 및 이미 회전된 갱신 토큰의 재사용은 `401`입니다.
2. A로 `POST /api/v1/designs`에 제목, 자산, 월 소득을 보내고 `201` 응답의 ID로 `GET /api/v1/designs/{design_id}`를 호출합니다. 다른 사용자 B는 같은 ID에서 `404`, 자신의 목록에서는 A의 설계가 보이지 않아야 합니다. `PATCH`와 지출 저장 뒤에는 설계 버전이 증가하며, 이전 버전은 `409`입니다.
3. `GET /api/v1/policies`는 V08의 `policy.published`를 읽습니다. 게시된 정책이 없는 격리 DB의 정상 응답은 `200`과 빈 목록입니다.
4. 해당 회원의 합성 월세 알림으로 목록·읽음·납부 상태를 확인합니다. 선택 읽음에 없는 ID를 섞으면 `404`이며 일부만 읽음으로 바뀌면 안 됩니다. 납부 확인만 수행하면 미읽음 수가 유지됩니다.
5. 알림 동의가 없는 회원의 기기 등록은 `403`입니다. 동의를 기록한 테스트 회원으로 기기를 등록·재등록하고 토큰이 응답에 표시되지 않는지 확인합니다. 다른 계정의 기기 해제는 `404`, 본인 해제는 `204`입니다. 이 검증에는 실제 푸시 발송이 포함되지 않습니다.

격리 PostgreSQL 16에 V08 스키마와 정책 SQL을 적용한 뒤, 설치·적재를 대체하는 테스트 전용 합성 기준 데이터 `backend/tests/integration/v08_reference_fixture.sql`을 적용합니다. 테스트 접속 문자열을 `V08_TEST_API_URL`, `V08_TEST_IDENTITY_URL`에 설정하고 `python -m pytest backend/tests/integration/test_v08_cutover.py -q`를 실행합니다. 이 테스트는 분리된 역할과 트랜잭션 단위 회원 격리를 사용합니다. 카카오 서버는 Mock을 사용합니다. 검증 환경에는 PostGIS·pgvector가 없어 확장 SQL과 공간·벡터 조회는 검증하지 못했습니다. 전체 API의 전환 상태와 남은 워커는 [V08 DB 전환 점검표](V08_DB_전환_점검표.md)를 참조합니다.

### 27-1. 설계 확정·채팅·계약·알림 규칙 후속 검증

격리 DB에서 `database/migrations/0001_design_api_snapshot.sql`부터 `0003_notification_schedule_anchor.sql`까지 순서대로 적용합니다. 직접 입력한 계약 특약을 테스트할 때는 별도의 Fernet 키를 `DATABASE_CONTRACT_FIELDS_KEY`에 설정합니다.

1. 설계에 생활비·주거조건·목적지를 입력한 뒤 `POST /designs/{design_id}/calculate`를 같은 버전으로 반복해 같은 계산 ID를 확인합니다. `POST /designs/{design_id}/revisions`로 확정하고 상세·이력에서 저장한 응답을 확인합니다. 다른 회원의 이력 조회는 `404`입니다.
2. `POST /chats`에서 본인 설계를 연결해 추천 대화 세션을 만듭니다. 컨텍스트를 수정하고 다른 회원의 접근이 차단되는지 확인합니다. 메시지 조회에는 V08 안전 본문이 사용됩니다. 메시지 전송과 이전 도우미 인용 메타데이터의 호환은 별도 범위입니다.
3. `POST /contracts`를 직접 입력으로 호출하고 자유문 특약은 본인 등록 응답에 표시되며 목록에서는 제외되는지 확인합니다. 종료일 알림에 동의한 계약이 생성한 규칙은 계약 삭제와 함께 제거됩니다.
4. `POST /notification-rules`로 이사 규칙을 생성해 7일·1일 전 규칙을 확인합니다. 갱신 시 이전 버전은 `409`이며 삭제하면 같은 이벤트의 규칙이 함께 제거됩니다. 합성 공개 정책은 마감 규칙을 만들 수 있고 미공개 정책은 `404`입니다.
5. 갱신한 토큰으로 `POST /auth/logout`에 본인 `device_id`를 함께 보내 세션과 기기 연결을 해제합니다. 기존 JWT로 설계에 접근하면 `401`입니다.

공용 DB에서는 읽기 전용으로 카탈로그만 확인했습니다. 이 변경 SQL과 테스트 데이터는 격리 환경에서만 적용했습니다. V08 발송·문서·추천 워커는 이 검증 범위에 들어 있지 않습니다.

### 27-2. 메시지·문서 조회·탈퇴 접수와 시장 비교

격리 V08 PostgreSQL에 `0004_chat_api_turn_metadata.sql`과 `0005_market_published_read.sql`을 순서대로 적용합니다.

1. 추천 대화에 같은 `client_message_id`와 본문을 두 번 전송하고 같은 메시지 ID를 받는지 확인합니다. 같은 ID의 본문을 바꾸면 `409`, 다른 회원의 세션이면 `404`입니다. 도우미 모델의 근거 부족 응답은 Mock으로 만들고, 이력 재조회 시 같은 `answer_status`를 확인합니다.
2. 본인 테스트 문서의 상태와 검사 결과를 조회합니다. 미추출 문서의 필드 조회는 `409`, 다른 회원의 문서 조회는 `404`입니다. 응답에는 파일 키나 OCR 원문이 나오지 않습니다.
3. 카카오 Mock으로 탈퇴 본인 확인을 시작합니다. 완료한 인증 코드를 재사용하면 `401`입니다. 새 인증에서 받은 토큰으로 탈퇴를 요청하면 `202`, 기존 액세스 토큰으로 재접근하면 `401`입니다. 이 검증은 접수까지이며, 격리 환경에서도 실제 외부 연결 해제나 최종 파기 워커를 실행하지 않았습니다.
4. 승인된 활성 거래가 없는 격리 DB에서는 시장 데이터 접근 시 `MARKET_DATA_UNAVAILABLE`을 확인합니다. 서비스 API 역할로 `core.active_trades`를 조회하고 빈 표본을 확인합니다. 실제 승인 판본·통근 제공자 조합은 별도 검증 대상입니다.

`backend/tests/integration/test_v08_cutover.py`를 격리 PostgreSQL에서 실행한 결과 5개 통과했습니다. 전체 백엔드 회귀 테스트는 883개 통과, 9개 건너뜀입니다. 공용 DB에는 변경 SQL과 테스트 데이터를 적용하지 않았습니다.
