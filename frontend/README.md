# frontend

프론트엔드 애플리케이션

웹·안드로이드·iOS 화면을 Flutter 코드 한 벌로 관리하는 디렉터리입니다.
(앱 도구 Flutter는 프런트 담당 결정이며, 팀 합의 전입니다.)

## 구조

```text
frontend/
├─ lib/
│  ├─ app/        # 앱 시작점, 라우터, 테마, 환경 설정
│  ├─ screens/    # 화면 ID별 폴더 (ui_001_home, ui_041_chat …)
│  ├─ widgets/    # 공통 위젯
│  ├─ data/       # API 연결 코드(OpenAPI 생성), repository, 모델
│  └─ platform/   # 카메라·알림·보안 저장소 (웹/앱 차이는 여기만)
├─ assets/
│  ├─ images/
│  └─ animations/ # Rive·Lottie
└─ test/          # 화면·위젯 테스트
```

`android/`, `ios/`, `web/`, `pubspec.yaml`은 Flutter 설치 뒤 이 폴더에서 `flutter create`로 만든다.
그 전에 앱 이름과 패키지 ID(예: `com.<팀>.<앱>`)를 정해야 한다.

## 규칙

- 화면 폴더 이름은 화면설계서의 화면 ID와 맞춘다. 화면 URL도 화면설계서와 같게 쓴다.
- API 키나 비밀값을 코드에 넣지 않는다. 앱 빌드 설정에는 공개해도 되는 값만 둔다.
- 서명 파일(`*.jks`, `key.properties`, `*.p8`, `*.p12`)은 Git에 올리지 않는다.
