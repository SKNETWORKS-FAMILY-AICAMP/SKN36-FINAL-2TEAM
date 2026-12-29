# frontend

본가탈출의 화면. 웹·안드로이드·iOS를 Flutter 코드 한 벌로 만든다(2026-12-23 확정).

## 실행

Flutter 3.50.4 이상이 필요하다. 아래 명령은 모두 `frontend/`에서 실행한다.

```powershell
flutter pub get
flutter run -d chrome
```

이렇게 켜면 서버 없이 가짜 데이터로 움직인다. 서버를 붙이려면 주소를 함께 준다.
지금은 비회원 추천만 서버를 쓰고, 나머지는 가짜 데이터다.

```powershell
flutter run -d chrome --dart-define=API_BASE_URL=http://localhost:8000
```

## 구조

```text
frontend/
├─ lib/
│  ├─ main.dart   # 시작점. 여기서 데이터 창구를 골라 끼운다
│  ├─ app/        # 화면 주소(라우터), 테마, 로그인 상태
│  ├─ screens/    # 화면 번호별 폴더
│  ├─ widgets/    # 두 화면 이상이 쓰는 부품
│  ├─ data/       # 화면이 쓰는 데이터
│  │  ├─ repositories.dart  # 화면이 부르는 유일한 창구
│  │  ├─ models/            # 화면이 쓰는 값의 모양
│  │  ├─ api/               # 서버 응답을 models로 바꾸는 곳
│  │  └─ fake/              # 가짜 데이터
│  └─ platform/   # 웹과 앱이 다르게 움직이는 부분
├─ assets/        # 그림, 영상, 글꼴, 지도
└─ test/          # 테스트
```

## 코드 읽는 순서

처음 보거나 리뷰할 때는 이 순서가 빠르다.

1. `lib/app/router.dart` — 화면 4개의 주소와, 주소마다 여는 화면
2. `lib/data/repositories.dart` — 화면이 받는 데이터와 부르는 이름
3. 보려는 화면의 `*_screen.dart` — 화면의 큰 배치
4. 같은 폴더의 `*_controller.dart` — 상태와 흐름(추천·도우미 챗봇, 알림)
5. 나머지 파일 — 화면에 놓는 카드와 창

파일이 맡은 일은 대부분 파일 안의 `///` 설명에 적혀 있다.

### 화면별로 먼저 볼 파일

| 화면 | 폴더 (`lib/screens/`) | 순서 |
|---|---|---|
| 랜딩 | `ui_001_home` | `home_screen` → `home_hero`(위 화면) → `home_choice`(아래 화면) |
| 추천 챗봇 | `ui_041_chat` | `recommend_chat_screen` → `recommend_chat_controller` → `chat_log` → `review_card` → `results_section` |
| 도우미 챗봇 | `ui_033_assistant` | `assistant_screen` → `assistant_controller` → 아래 다섯 가지 일 |
| 마이페이지 | `ui_004_mypage` | `mypage_screen` → `region_analysis`(지역 분석), `alerts_page`(알림·일정), `profile_page`(내 정보) |

**추천 챗봇**은 `질문과 답 → 확인 카드 → 추천 결과` 차례로 흐른다.
`recommend_chat_controller`가 길어서, 안의 구분선(시작과 끝, 대화, 확인 카드, 생활유형, 추천, 결과, 회원)을 따라 필요한 곳만 본다.

- 대화: `chat_log`, `chat_composer`, `chat_texts`(챗봇이 하는 말), `manual_card`(직접 입력)
- 확인 카드: `review_card`, `review_finance`(예산), `review_weights`(비중), `life_type_card`(생활유형)
- 결과: `results_section`, `region_card`(동네 카드), `region_reason`(순위 이유), `excluded_regions`(뺀 동네)

**도우미 챗봇**은 일마다 `*_flow`(상태)와 `*_card`(화면)가 짝을 이룬다.

| 일 | 상태 | 화면 |
|---|---|---|
| 정책 찾기 | `policy_flow` | `policy_card` |
| 신청 서류 준비 | `policy_flow` | `documents_card` |
| 계약서 확인 | `contract_flow` | `contract_card` |
| 집 점검표 | `visit_flow` | `visit_card` |
| 법률 질문 | `assistant_controller` | `legal_card` |

## 리뷰할 때

- **자세히 볼 것:** `lib/data/api`, `*_controller.dart`, `*_flow.dart`, `lib/data/guest_session.dart`(비회원 1시간 보관)
- **가볍게 볼 것:** `lib/data/fake`(실제 API로 바꾸면 없어질 데이터), `android/`·`ios/`의 자동 생성 파일
- 화면이 `lib/data/api`나 `lib/data/fake`를 바로 부르지 않는지 본다. `repositories.dart`를 거쳐야 서버로 바꿀 때 화면을 고치지 않는다.
- 값을 모를 때 0이나 "아님"으로 바꾸지 않고 "확인 필요"로 보여 주는지 본다.
- PR은 기능 하나씩 올린다. 화면이 바뀌었으면 사진을 붙인다.

## 규칙

- 화면 폴더 이름은 화면설계서의 화면 ID와 맞춘다. 화면 URL도 화면설계서와 같게 쓴다.
- 웹과 앱이 다른 부분은 `lib/platform`에만 둔다. `이름.dart`가 `이름_web.dart`와 `이름_app.dart` 가운데 하나를 고른다.
- API 키나 비밀값을 코드에 넣지 않는다. `--dart-define`으로 준 값은 앱 안에 그대로 들어가므로 공개해도 되는 값만 쓴다.
- 서명 파일(`*.jks`, `key.properties`, `*.p8`, `*.p12`)은 Git에 올리지 않는다.

## 올리기 전 검사

```powershell
dart format --output=none --set-exit-if-changed lib test
flutter analyze
flutter test
```

화면을 바꿨으면 크롬에서 넓은 화면(1440)과 좁은 화면(390)을 직접 눌러 본다.
