# Swagger 기능 테스트

[Swagger UI](http://localhost:8000/docs)의 **account** 섹션에서 **Try it out → 입력 → Execute**로 실행하고 **Server response**를 확인합니다. 이메일 가입·로그인 경로는 제거됐습니다.

## 준비

- [카카오디벨로퍼스](https://developers.kakao.com/docs/ko/kakaologin/rest-api)에서 카카오 로그인, OpenID Connect, 클라이언트 시크릿을 활성화하고 테스트용 리다이렉트 URI를 등록합니다. 가입·탈퇴에 모두 쓸 수 있는 테스트 카카오 계정으로 진행합니다.
- 프로젝트 루트의 `.env`에 `KAKAO_REST_API_KEY`, `KAKAO_CLIENT_SECRET`, `KAKAO_ADMIN_KEY`, `KAKAO_REDIRECT_URIS`를 설정합니다. 여러 콜백 주소는 쉼표로 구분합니다. 아래 URI는 예시이므로 카카오 콘솔에 실제로 등록한 값으로 바꿉니다. 어드민 키는 서버와 워커의 환경변수에만 넣습니다.
- 기존 PostgreSQL을 켜 둔 채 마이그레이션을 적용하고 FastAPI를 실행합니다. 카카오 전환 마이그레이션(`0005_kakao_accounts`)을 처음 적용하는 DB에만 기존 이메일 테스트 계정을 비활성화하고 삭제 대기열에 등록하는 작업이 실행됩니다.
- 1~9번의 Swagger 테스트에서는 `X-Refresh-Transport`를 비워 두고 아래 예시대로 JSON 본문을 보냅니다.

```powershell
uv pip install --python .\.venv\Scripts\python.exe -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -m alembic -c database/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m backend.app.main
```

## 1. 카카오 인증 시작 · `POST /api/v1/auth/kakao/start`

```json
{
  "redirect_uri": "http://localhost:3000/auth/kakao/callback"
}
```

기대 결과는 **`200`**과 `data.authorization_url`, `data.flow_token`입니다. Swagger 탭을 유지한 채 새 브라우저 탭에서 `authorization_url`을 열고 카카오 로그인을 마칩니다. 돌아온 콜백의 URL에서 `code`와 `state`를 복사하고, `flow_token`은 Swagger 시작 응답에서 복사해 둡니다. 프론트 콜백을 연결해 둔 경우에는 개발자 도구나 해당 콜백의 처리를 통해 값을 확인하세요. 콜백이 이미 API를 자동 호출했다면 같은 코드를 Swagger에서 다시 쓰지 말고 새 인증을 시작합니다.

| 행동 | 기대 결과 |
|---|---|
| 등록하지 않은 콜백 주소로 시작 | `422 INVALID_REDIRECT_URI` |
| 카카오 화면에서 인증 취소 | 가입·로그인 미완료. 새 인증부터 시작 |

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
| 가입 이력이 없는 카카오 계정으로 위 요청 실행 | `409 CONSENT_REQUIRED`, `data.signup_token`과 `data.consent_version` 반환 |
| 가입된 같은 카카오 계정으로 새 인증을 시작해 다시 요청 | `200`, `data.is_new_user: false`. 최초 가입과 같은 `data.user.user_id` |
| 이미 사용한 코드·상태를 그대로 다시 전송 | `401 INVALID_KAKAO_FLOW` |

최초 가입이라면 서비스 이용약관과 개인정보 처리방침을 확인하고, **같은 API-115**에 아래처럼 동의와 가입 토큰을 보냅니다. `version`에는 서버가 반환한 `data.consent_version` 값을 사용하세요.

```json
{
  "signup_token": "<409 응답에서 받은 signup_token>",
  "flow_token": "<같은 인증 시작 응답의 flow_token>",
  "consent": {
    "accepted": true,
    "version": "2026-12+2026-12"
  }
}
```

기대 결과는 **`200`**, `data.is_new_user: true`, `data.user`, `data.tokens`입니다. `user_id`를 기록하고 `access_token`은 Swagger 상단 **Authorize**에 따옴표나 `Bearer` 접두사 없이 붙여 넣습니다. `refresh_token`은 재발급과 로그아웃의 본문에 넣으므로 따로 복사해 두세요.

최초 가입과 재로그인 모두 `data.tokens.expires_in: 1800`을 반환합니다. 액세스 토큰의 유효기간은 발급 시점부터 30분입니다.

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

기존 PostgreSQL을 켜 둔 채 `alembic upgrade head`를 적용합니다. 1~2번 절차로 서로 다른 테스트 카카오 계정 A와 B에 로그인하고, 두 계정의 `user_id`와 액세스 토큰을 각각 기록합니다. 이후 새 섹션 **designs**에서 테스트합니다. 계정을 바꿀 때는 Swagger **Authorize → Logout**으로 기존 토큰을 지우고 해당 계정의 새 토큰을 등록합니다.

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
.\.venv\Scripts\python.exe -m alembic -c database/alembic.ini upgrade head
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

HTTPS 웹 프런트엔드에서 아래 순서대로 확인합니다. 프런트와 API는 같은 사이트에 두고, 프런트 출처가 API와 다르면 `AUTH_ALLOWED_ORIGINS`에 해당 출처를 넣으세요. 브라우저 요청에는 `credentials: "include"`와 `X-Refresh-Transport: cookie`를 사용합니다. Swagger에서 1~6번의 JSON 방식도 계속 테스트할 수 있습니다.

| 행동 | 기대 결과 |
|---|---|
| API-115로 카카오 가입·로그인 완료 | `200`, `data.tokens.access_token`과 `HttpOnly`, `Secure`, `SameSite=Strict` 속성이 있는 `Set-Cookie` 반환. JSON에 갱신 토큰은 생략됨 |
| 본문 없이 API-003 호출 | `200`, 새 액세스 토큰과 `data.tokens.expires_in: 1800` 반환, 갱신 쿠키 교체 |
| 본문 없이 API-004 호출 | `200`, `data.logged_out: true`와 쿠키 만료. 같은 요청을 다시 보내도 `200` |
| 로그아웃한 뒤 본문 없이 API-003 호출 | `401 INVALID_REFRESH_TOKEN` |

## 11. 지출 누락 확인과 예산 계산 · API-016·017

기존 PostgreSQL에 `0010_design_confirmation`까지 적용한 뒤 Swagger를 새로고침합니다. 아직 적용하지 않았다면 아래 명령을 실행하세요. **Authorize**에 테스트 계정 토큰을 등록하고, API-008로 제목만 입력한 새 설계를 만든 뒤 `design_id`를 기록하세요.

```powershell
.\.venv\Scripts\python.exe -m alembic -c database/alembic.ini upgrade head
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
.\.venv\Scripts\python.exe -m alembic -c database/alembic.ini upgrade head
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
.\.venv\Scripts\python.exe -m alembic -c database/alembic.ini upgrade head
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
