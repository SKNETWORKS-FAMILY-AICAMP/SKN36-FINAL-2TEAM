# 본가탈출 AI 서버 (Escape Home AI API)

SKN36 Escape Home / First Home Intelligence의 AI 서버 개발 디렉터리입니다.
LLM/RAG, 멀티에이전트, Tool, 결정론적 계산 엔진을 이곳에서 관리합니다.

## 1. 프로젝트 영역 구분

| 영역 | 역할 |
| --- | --- |
| `ai/` | FastAPI 서비스, 공용 스키마, Agent·Supervisor, Tool, 계산 엔진, AI 설정 |
| `ml/` | 학습·평가·실험 코드 및 모델 학습 파이프라인을 위한 별도 영역(향후 구현) |

`ml/`의 구현은 이슈 #193의 범위에 포함하지 않습니다.
Backend, Frontend 및 기존 데이터 처리 영역은 별도 담당 영역입니다.

## 2. 개발 환경

- Python 3.12.x (프로젝트 제약: `>=3.12,<3.13`)
- uv (Python 의존성 및 가상환경 관리)
- FastAPI, Pydantic, PyYAML, pytest
- `pyproject.toml`과 `uv.lock`의 버전 정의 사용

레포지토리 루트에서:

```bash
cd ai
uv sync --locked
```

`uv sync --locked`는 기존 lockfile 기준 설치입니다.
의존성을 의도적으로 변경하려면 별도 작업에서 lockfile도 함께 업데이트합니다.

### 환경변수

기존에 팀에서 설정한 `.env`를 사용합니다. 실제 API 키, DB URL, 토큰은
Git에 커밋하거나 README·테스트 로그에 기록하지 않습니다.
`.gitignore`는 `.env`, `.env.*`, `.venv/`, 캐시 및 로그를 제외합니다.
공개 가능한 예시 파일을 공유할 경우 실제 값은 제거해야 합니다.

현재 `/health` 및 카탈로그 진단 실행에는 외부 API 키나 DB 접속이 필요하지 않습니다.
이 README는 `.env`가 자동 로드된다고 가정하지 않으며, 서비스별 환경변수 로딩은
해당 기능 연동 단계에서 명시적으로 구현합니다.

## 3. AI 서버 실행

`ai/` 디렉터리에서:

```bash
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

- Health Check: http://127.0.0.1:8000/health
- Swagger UI: http://127.0.0.1:8000/docs
- Health Check 정상 응답:

```json
{"status":"ok","service":"escape-home-ai"}
```

브라우저로 위 주소를 열거나 다른 터미널에서
`curl http://127.0.0.1:8000/health`로 확인합니다.
8000번 포트가 이미 사용 중이면 다른 로컬 포트를 선택합니다.

## 4. 디렉터리와 책임

```text
ai/
├── app/
│   ├── main.py       # FastAPI 진입점
│   ├── api/          # API 라우터 (추후 구현)
│   ├── supervisors/  # 단계 제어 및 Agent 라우팅 (추후 구현)
│   ├── agents/       # 분야별 Agent (추후 구현)
│   ├── tools/        # 입력 전달, Engine 호출, 표준 응답 변환
│   ├── engines/      # 독립적으로 호출할 수 있는 결정론적 계산
│   ├── schemas/      # 공용 Pydantic 데이터 계약
│   ├── clients/      # 외부 API/데이터 접근 adapter (추후 구현)
│   └── core/         # 공용 Enum, 자료형 및 설정 로딩
├── configs/         # 인프라 카탈로그, 고정 가중치, 산식 파라미터
├── tests/           # 단위·계약 및 실행 구조 테스트
├── pyproject.toml
└── uv.lock
```

### Agent / Tool / Engine 책임

- Supervisor/Agent는 호출·라우팅을 제안하고 입력·실행 결과를 연결합니다.
- Tool은 검증된 입력을 Engine으로 전달하고 공용 `ToolResult`를 반환합니다.
- Engine은 외부 요청·상태 관리·Tool·Agent에 의존하지 않고 결정론적으로 계산합니다.
- 사용자 상태, 권한, 승인, 영속 저장은 Backend 책임입니다.

```text
Agent (호출 결정) → Tool (호출/응답 adapter) → Engine (계산)
                    ← ToolResult ← 검증된 결과 DTO
```

## 5. Tool–Engine 독립 실행 검증

개발 구조 확인용 카탈로그 진단을 실행합니다.

```bash
uv run python -m app.tools.catalog_diagnostics
```

현재 설정 기준 진단 결과의 핵심 값:

- `status`: OK
- `group_count`: 7
- `mapped_facility_count`: 15
- `active_facility_count`: 14
- `inactive_facility_codes`: [SHOPPING]

Engine의 `summarize_catalog()`는 입력 카탈로그만 받아 순수 집계를 수행합니다.
Tool의 `inspect_catalog()`는 Engine을 호출하고 결과를 `ToolResult`로 감쌉니다.
개발 진단용이므로 서비스의 18개 업무 Tool 목록이나 API에는 등록하지 않습니다.
실제 경제성·추천 산식 구현은 별도 이슈에서 진행합니다.

## 6. 테스트

```bash
uv run pytest -q
uv run pytest tests/test_catalog_diagnostics.py -q
```

테스트 범위:
- FastAPI Health Check, 공용 자료형·Enum, Pydantic 스키마/nullable 검증
- YAML 로딩과 시설/그룹 검증, 50/30/20 가중치, 프리셋 검증
- Engine 독립 실행, 입력 불변성, Tool 호출·공통 응답 및 JSON 직렬화, 진단 CLI

Phase 1의 113개 테스트에 #193 마무리 검증 7개를 추가해 120개를 실행합니다.
Phase 2 입출력 스키마 패키지를 이후 병합하면 추가 테스트가 함께 실행됩니다.

## 7. 설정 파일 및 오류 처리

- `configs/amenity_catalog.yaml`: 7개 그룹, 활성 시설 14종, 쇼핑 비활성.
- `configs/weight_presets.yaml`: 10개 생활유형별 프리셋, 상위 50/30/20 고정.
- `configs/model_settings.yaml`: 기존 승인값 및 임시 개발 파라미터. 미확정 값은 별도 검토.
- `app/schemas/common.py`: `ToolResult`의 명시적 OK/PARTIAL/NO_DATA/NEEDS_INPUT/REJECTED/ERROR
  상태와 nullable 데이터 및 오류 구조. 성공은 null 데이터와 오류를 허용하지 않습니다.
- 미입력(null)과 실제 값 0은 구분합니다. 진단의 설정 오류는 조용히 성공 처리하지 않으며,
  예외와 실패 종료 상태를 유지합니다.

## 8. 이슈 #193 범위

개발 환경, 디렉터리 역할, 공통 계약 및 설정, Health Check와 기본 실행/테스트 기반을
구축합니다. 실제 산식, 공간 분석, LLM, Agent, 운영 배포 및 전체 시스템 통합은 이후 이슈입니다.
PR 전에는 전체 레포지토리의 변경 파일과 기존 Backend/Frontend/데이터 처리 테스트를
별도로 확인해야 합니다.
