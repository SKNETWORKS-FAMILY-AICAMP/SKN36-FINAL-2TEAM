<div align="center">

# 🏠 본가탈출 | ESCAPE HOME

### 첫 독립, 막막함 대신 데이터로.

**청년 맞춤형 독립생활 설계 및 AI 주거지 추천 서비스**

<img src="https://img.shields.io/badge/SKN_Family_AI_Camp-36기_2팀-2563EB?style=flat-square" alt="SKN36 2팀" />
<img src="https://img.shields.io/badge/Project-Final-2563EB?style=flat-square" alt="Final project" />
<img src="https://img.shields.io/badge/Status-In_Development-F59E0B?style=flat-square" alt="In development" />
<img src="https://img.shields.io/badge/Coverage-Seoul-2563EB?style=flat-square" alt="Seoul" />

[프로젝트 소개](#01-프로젝트-소개) · [주요 기능](#03-주요-기능) · [기술 스택](#05-기술-스택) · [아키텍처](#06-시스템-아키텍처) · [실행 방법](#10-개발-환경-및-실행) · [팀 소개](#12-팀-소개)

</div>

---

## 01. 프로젝트 소개

**본가탈출(ESCAPE HOME)**은 독립을 준비하는 청년이 자신의 경제 상황과 생활 패턴에 맞춰 독립 가능성을 판단하고, 적합한 주거지역을 탐색하며, 임대차 계약을 준비할 수 있도록 돕는 AI 기반 서비스입니다.

공공데이터, 공간정보, 전월세 실거래가, 금융·주거 정책, 임대차 법령을 연결하여 독립 준비 과정의 의사결정을 지원합니다.

| 구분 | 내용 |
| :--- | :--- |
| 프로젝트 | SKN Family AI Camp 36기 최종 프로젝트 |
| 팀명 | ESCAPE HOME (2팀) |
| 개발 기간 | 8주 |
| 주요 대상 | 독립을 준비하는 청년 및 사회초년생 |
| 서비스 범위 | 서울특별시 |
| 핵심 기술 | 데이터 엔지니어링, GIS, 개인화 추천, LLM, RAG |
| 개발 상태 | 개발 진행 중 |

## 02. 기획 배경 및 목표

처음 독립하는 청년은 단순히 저렴한 집을 찾는 것 이상의 문제를 마주합니다. 초기 자금과 월 고정비를 얼마나 감당할 수 있는지, 통근과 생활환경을 고려하면 어느 동네가 적합한지, 계약 과정에서 어떤 위험을 확인해야 하는지 판단하기 어렵습니다.

| 문제점 | 본가탈출의 해결 방향 |
| :--- | :--- |
| 독립에 필요한 자금과 생활비 파악의 어려움 | 소득·자산·지출 기반 맞춤형 예산 시뮬레이션 |
| 주거비 중심의 단편적인 지역 탐색 | 시세·통근·치안·생활 인프라를 결합한 지역 추천 |
| 사용자별 생활환경 선호도의 차이 | AI 대화를 통한 생활유형 및 개인별 가중치 설정 |
| 복잡한 임대차 계약과 법률 용어 | 근거 자료 기반 계약 안내 및 위험요소 확인 |
| 분산된 청년 지원 정책 정보 | 사용자 조건에 맞는 정책 및 지원제도 탐색 |

> 매물을 찾기 전에 **어디에서, 어떤 예산으로, 어떻게 독립할 것인가**를 설계하는 서비스입니다.

## 03. 주요 기능

### 3.1. 독립생활 설계

- 보유 자산, 월 실수령액 또는 예상 소득, 고정지출 입력
- 보증금·월세·생활비·교통비 등을 고려한 독립 예산 산정
- 초기 필요 자금 및 월 예상 지출 시뮬레이션
- 사용자 조건 기반 금융·청년 주거 지원 정책 안내
- 사용자 입력 변경에 따른 독립 계획 재계산

### 3.2. AI 맞춤형 주거지역 추천

- 직장·학교 위치, 최대 통근시간, 희망 지역, 주거유형, 예산 조건 설정
- 서울 전월세 신규 계약 시세 및 건축물 정보 활용
- 통근시간, 환승, 치안, 생활 인프라 등을 종합적으로 평가
- AI 챗봇을 통한 생활 패턴 분석 및 선호도 가중치 산정
- 사용자 직접 가중치 수정 및 추천 결과 재산출
- 행정동 단위 추천 결과와 지도 기반 비교, 추천 근거 제공

**생활 인프라 평가 분류**

| 분류 | 주요 평가 대상 |
| :--- | :--- |
| 교육 및 자기계발 | 스터디카페, 서점, 학원 |
| 의료 및 건강 | 병원, 약국, 운동시설 |
| 생활편의 | 마트, 세탁시설, 편의점 |
| 여가 및 문화 | 쇼핑시설, 영화관, 오락시설 |
| 음식점 및 카페 | 음식점, 카페 |
| 반려동물 | 동물병원 |
| 차량 | 주유소 |

### 3.3. AI 임대차 계약 도우미

- 임대차 계약 절차 및 필수 확인 사항 안내
- 계약서, 관련 법령 및 표준계약서 기반 정보 제공
- 전세사기 피해예방 사례와 계약 위험요소 안내
- RAG 기반 질의응답 및 출처·기준일 제공
- 계약 전·후 확인해야 할 체크리스트 제공

> 계약 도우미는 참고 정보를 제공하며, 계약의 안전성이나 법률적 판단을 보증하지 않습니다.

## 04. 서비스 이용 흐름

```mermaid
flowchart TD
    A[사용자 정보 및 독립 조건 입력] --> B[독립생활 예산 설계]
    B --> C[AI 생활 패턴 분석]
    C --> D[생활유형 및 선호도 가중치 설정]
    D --> E[예산·통근 조건 기반 후보지역 필터링]
    E --> F[시세·치안·인프라 종합 평가]
    F --> G[행정동별 맞춤형 추천]
    G --> H[지도 및 추천 근거 확인]
    H --> I[임대차 계약 준비]
    I --> J[AI 계약 상담 및 체크리스트]
    H -->|조건 변경| E
```

## 05. 기술 스택

> 아래는 현재 프로젝트 설계 및 저장소 설정에 반영된 기술 구성입니다. 세부 버전 및 배포 구성은 개발 과정에서 확정됩니다.

| 영역 | 기술 | 활용 목적 |
| :--- | :--- | :--- |
| Frontend | ![Flutter](https://img.shields.io/badge/Flutter-02569B?style=flat-square&logo=flutter&logoColor=white) ![Dart](https://img.shields.io/badge/Dart-0175C2?style=flat-square&logo=dart&logoColor=white) | 웹·모바일 UI 개발 검토 (팀 합의 전) |
| Backend | ![Python](https://img.shields.io/badge/Python_3.12-3776AB?style=flat-square&logo=python&logoColor=white) · OpenAPI 3.1 | API 및 비즈니스 로직, 인터페이스 명세 |
| AI / LLM | ![OpenAI](https://img.shields.io/badge/OpenAI-412991?style=flat-square&logo=openai&logoColor=white) · RAG | 대화형 조건 수집, 근거 기반 질의응답 |
| Recommendation | Rule-based · Hybrid Retrieval · Weighted Scoring | 조건 필터링 및 개인화 추천 설계 |
| Data Engineering | Python · CSV · Parquet · JSONL | 공공데이터 수집, 전처리, 핸들링 및 통합 |
| Spatial Data | PostGIS · WGS84 | 공간 연산, 위치 매핑 및 지역 분석 |
| Database | ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white) | 정형 데이터 및 서비스 정보 관리 |
| Vector Database | ![Qdrant](https://img.shields.io/badge/Qdrant-DC244C?style=flat-square) | 문서 임베딩 및 유사도 검색 |
| Cache | ![Redis](https://img.shields.io/badge/Redis-DC382D?style=flat-square&logo=redis&logoColor=white) | 조회 결과 캐싱 및 상태 관리 |
| External API | Kakao API · 공공데이터 OpenAPI | 위치·교통 및 공공정보 활용 |
| Infrastructure | AWS · Docker · Nginx · Terraform | 배포 및 인프라 구성 예정 |
| Collaboration | Git · GitHub · Issues · Pull Requests | 형상관리 및 협업 |
| Testing | pytest | 데이터 처리 및 품질 검증 |

## 06. 시스템 아키텍처

아래는 목표 아키텍처의 논리적 구성으로, 실제 배포 완료 상태를 의미하지 않습니다.

```mermaid
flowchart TB
    subgraph U[01. 사용자 계층]
        USER[청년 사용자]
    end
    subgraph N[02. 네트워크 계층]
        NET[HTTPS / Reverse Proxy]
    end
    subgraph P[03. 프레젠테이션 계층]
        UI[웹 및 모바일 UI]
        MAP[지도 / 리포트 / 챗봇 UI]
    end
    subgraph A[04. 애플리케이션 계층]
        API[Backend API]
        BUDGET[독립생활 설계]
        REC[주거지역 추천]
        CONTRACT[계약 도우미]
    end
    subgraph M[05. AI 모델 계층]
        LLM[LLM / 대화 처리]
        RAG[RAG / 근거 검색]
        SCORE[추천 필터링 / 점수 산정]
    end
    subgraph D[06. 데이터 계층]
        PG[(PostgreSQL / PostGIS)]
        QD[(Qdrant)]
        REDIS[(Redis)]
        ETL[수집 / 전처리 / 핸들링 / 통합]
        EXT[공공데이터 / 외부 API]
    end
    subgraph O[07. 운영관리 계층]
        CICD[형상관리 / CI-CD]
        MON[로그 / 모니터링]
        SEC[비밀정보 관리 / 품질 승인]
    end
    USER --> NET --> UI --> API
    UI --> MAP
    MAP --> API
    API --> BUDGET & REC & CONTRACT
    REC --> SCORE
    CONTRACT --> RAG --> LLM
    API --> LLM
    BUDGET --> PG
    SCORE --> PG
    REC --> REDIS
    RAG --> QD
    RAG --> PG
    EXT --> ETL --> PG
    ETL -->|승인된 문서| QD
    O -. 운영 지원 .-> A
    O -. 운영 지원 .-> D
```

## 07. 데이터 구성 및 처리 전략

### 7.1. 주요 데이터

| 데이터 영역 | 주요 데이터 | 활용 기능 |
| :--- | :--- | :--- |
| 지역·공간 | 행정동·법정동 코드, 행정구역 경계, 건축물 위치 | 공간 매핑 및 지역 추천 |
| 주택·시세 | 건축물대장, 전월세 실거래가 | 주거 유형 분석, 예산 및 지역 시세 산정 |
| 교통 | 버스·지하철 정류장, 노선, 요금, 환승 기준 | 통근 및 교통비 분석 |
| 생활 인프라 | 상가, 병원, 약국, 문화시설 등 | 생활유형별 지역 평가 |
| 치안 | 범죄 통계, CCTV, 비상벨, 보안등 등 | 지역 안전 관련 지표 산정 |
| 금융 | 기준금리, 전월세 전환율, 중개보수 | 독립 예산 및 계약 비용 계산 |
| 법령·계약 | 임대차 관련 법령, 표준계약서, 안내 자료 | 계약 RAG 및 위험요소 안내 |
| 피해예방 | 판례, 생활법령정보, 공식 예방 자료 | 전세사기 피해예방 안내 |
| 정책 | 청년 지원 정책, 공공임대 공고 | 조건 기반 정책 탐색 |
| 생활비 | 청년 생활 실태 및 지출 통계 | 생활비 추정 및 예산 설계 |

원천 데이터와 세부 수집 설정은 [data/configs/](data/configs/) 및 [sources.yaml](data/configs/sources.yaml)을 참고합니다.

### 7.2. 데이터 파이프라인

```mermaid
flowchart LR
    A[원천 데이터] --> B[Collection]
    B --> C[(Raw)]
    C --> D[Preprocessing]
    D --> E[(Interim)]
    E --> F[Handling]
    F --> G[Staging / Validation]
    G --> H{활용 승인}
    H -->|승인| I[(Processed)]
    H -->|보류 또는 반려| J[재검토 / 수정]
    J --> F
    I --> K[Integration]
    K --> L[Loading]
    L --> M[(PostgreSQL / PostGIS)]
    L --> N[(Qdrant)]
```

- **Collection**: API 및 파일 기반 원천 데이터 수집
- **Preprocessing**: 타입·단위·지역코드 표준화, 결측·중복·이상치 처리
- **Handling**: 규칙 구조화, 집계, 파생변수 및 추천 지표 생성
- **Validation / Approval**: 품질 검증, 실행 이력 기록, 독립 검토 및 활용 승인
- **Integration / Loading**: 승인 데이터의 연결·통합 및 서비스 저장소 적재

### 7.3. 데이터 품질 관리

| 관리 항목 | 적용 기준 |
| :--- | :--- |
| 표준화 | `snake_case`, 데이터 타입 및 단위 통일 |
| 공간정보 | WGS84(EPSG:4326) 기준 좌표 관리 및 거리 계산 시 적절한 좌표계·공간 함수 적용 |
| 지역 연결 | 행정동·법정동 코드와 공식 매핑 기준 사용, 명칭만으로 조인 금지 |
| 원천 추적 | 데이터셋 ID, 원본 파일, 원천 레코드, 버전 및 처리 이력 기록 |
| 품질 검증 | 결측·중복·범위·스키마·참조 무결성 검사 |
| 재현성 | 실행 ID, Git 커밋 및 SHA-256 파일 해시 관리 |
| 활용 승인 | 품질 검사와 서비스 활용 승인을 별도 관리 |
| 보안 | API 키 및 개인정보 비노출, 제한 데이터 재배포 금지 |

관리 산출물은 파이프라인 및 데이터셋별 규격에 따라 생성합니다.

| 산출물 | 목적 |
| :--- | :--- |
| `manifest.json` | 실행 정보, 입출력 파일 및 해시 추적 |
| `schema.json` | 데이터 구조와 컬럼 규격 |
| `validation_report.json` | 품질 검증 결과 및 제한 사항 |
| `service_eligibility.json` | 서비스 활용 가능 여부 및 승인 상태 |

## 08. AI 및 추천 시스템 설계

### 8.1. 개인화 지역 추천

```text
사용자 입력 → 필수 조건 필터링 → 후보지역 추출 → 지표 정규화
            → 개인별 가중치 적용 → 종합 점수 산정 → 추천 및 근거 제시
```

- 건물·시설·교통 거점 수준의 데이터를 처리하고, 최종 결과는 행정동 단위로 제공하도록 설계합니다.
- 예산 및 통근 조건을 우선 고려하고, 사용자별 생활 인프라 가중치를 평가에 반영합니다.
- 시세는 신규 계약을 기준으로 산정하며, 표본이 부족한 경우 정의된 공간 범위 확대 및 대체 기준을 적용합니다.
- 도로망 기반 거리와 직선거리를 구분하고, 경로 미확인 구간에는 별도의 처리 기준을 적용합니다.

### 8.2. RAG 기반 계약 도우미

```mermaid
flowchart LR
    A[법령 / 계약 / 피해예방 자료] --> B[정제 및 메타데이터 생성]
    B --> C[품질 검증 및 활용 승인]
    C --> D[Chunking / Embedding]
    D --> E[(Qdrant)]
    F[사용자 질문] --> G[검색 조건 구성]
    G --> E
    E --> H[관련 근거 추출]
    H --> I[LLM 답변 생성]
    I --> J[근거 및 출처 확인]
```

검색 후보 데이터와 서비스 활용 승인 데이터는 분리합니다. 검증 통과만으로 운영 RAG에 적재하지 않으며, 미승인·제한 데이터가 답변 근거로 노출되지 않도록 설계합니다. 법령의 시행일과 문서 버전을 확인하고 근거 부족 시 불확실성을 명시하는 방향을 적용합니다.

## 09. 프로젝트 구조

GitHub 기본 브랜치(`dev`)의 실제 디렉터리 구조를 기준으로 작성했습니다.

```text
SKN36-FINAL-2TEAM/
├── .github/                  # 이슈·PR 템플릿, CODEOWNERS, 워크플로
├── ai/                       # LLM, RAG, 에이전트
├── backend/                  # API 및 비즈니스 로직
├── data/                     # 데이터 엔지니어링
│   ├── collection/           # 원천 데이터 수집
│   ├── preprocessing/        # 데이터 정제 및 표준화
│   ├── handling/             # 계산, 집계 및 파생변수
│   ├── integration/          # 지역 매핑 및 데이터 통합
│   ├── loading/              # 저장소 적재
│   ├── common/               # 공통 모듈
│   ├── configs/              # 원천 정보 및 처리 설정
│   ├── pipelines/            # 파이프라인 실행
│   ├── storage/              # raw / interim / processed / rejected
│   ├── validation/           # 품질 검증 및 실행 산출물
│   └── tests/                # 데이터 테스트
├── database/                 # 스키마, 마이그레이션, 시드
├── docs/                     # API 명세, 아키텍처 및 가이드
├── frontend/                 # 프론트엔드 UI 및 에셋
├── infra/                    # Docker, Nginx, Terraform 등
├── ml/                       # 모델 학습, 추론, 평가 및 RAG 실험
├── scripts/                  # 유틸리티 스크립트
├── tests/                    # 통합 및 E2E 테스트
├── .env.example              # 환경변수 예시
└── README.md
```

## 10. 개발 환경 및 실행

### 10.1. 저장소 복제

```bash
git clone https://github.com/SKNETWORKS-FAMILY-AICAMP/SKN36-FINAL-2TEAM.git
cd SKN36-FINAL-2TEAM
git switch dev
```

### 10.2. Python 개발 환경 (Python 3.12)

```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
Copy-Item .env.example .env
```

```bash
# macOS / Linux
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
cp .env.example .env
```

### 10.3. 환경변수 설정

`.env.example`을 참고하여 필요한 값만 로컬 `.env`에 설정합니다.

| 환경변수 | 용도 |
| :--- | :--- |
| `DATABASE_URL` / `POSTGRES_*` | PostgreSQL / PostGIS 접속 |
| `QDRANT_URL`, `QDRANT_API_KEY` | 벡터 데이터베이스 |
| `REDIS_URL` | 캐시 |
| `OPENAI_API_KEY` | LLM API |
| `KAKAO_REST_API_KEY` | 카카오 API |
| `PUBLIC_DATA_API_KEY`, `MOLIT_API_KEY` | 공공데이터 및 전월세 실거래가 API |
| `LAW_API_OC` | 국가법령정보 API |
| `AWS_REGION`, `S3_BUCKET_NAME` | AWS 환경 설정 |

실제 인증값은 GitHub에 커밋하지 않습니다.

### 10.4. 데이터 테스트 및 핸들링

```bash
# pytest와 각 처리 영역의 의존성을 설치한 환경에서 실행
python -m pytest data/tests -q
```

데이터별 의존성 목록은 [data/configs/](data/configs/)에 있으며, 핸들링 실행 방법과 선행 조건은 [data/handling/README.md](data/handling/README.md)를 참고합니다.

```bash
# 실제 선행 실행 ID를 확인한 후 실행하는 예시
python -m data.handling.run_handling_pipeline finance_legal --previous PREVIOUS_RUN_ID
python -m data.handling.run_handling_pipeline legal_rag --previous PREVIOUS_RUN_ID --date YYYY-MM-DD
python -m data.handling.run_handling_pipeline contract_risk --previous PREVIOUS_RUN_ID --legal LEGAL_RUN_ID
```

> 현재 전체 서비스 실행을 위한 공통 의존성 파일, 완성된 API 실행 명령 및 배포 환경은 개발 중입니다. 프론트엔드 환경은 [frontend/README.md](frontend/README.md)를 참고합니다.

## 11. 협업 및 개발 규칙

| 항목 | 규칙 |
| :--- | :--- |
| 기본 브랜치 | `dev` |
| 작업 브랜치 | 이슈별 브랜치에서 작업 (예: `feature/123-region-recommendation`) |
| 코드 리뷰 | Pull Request 기반 검토 및 병합 |
| 커밋 | 작업 목적을 나타내는 명확한 메시지 작성 |
| 이슈 관리 | 기능, 데이터, 버그 유형별 템플릿 활용 |
| 테스트 | 변경 영역의 단위·통합 테스트 및 기존 기능 영향 확인 |
| 데이터 보안 | 원천별 이용조건 준수, 인증정보 및 개인정보 커밋 금지 |

커밋 메시지 예시:

```text
feat: 사용자별 주거지역 추천 기능 추가
fix: 행정동 코드 매핑 오류 수정
data: 전월세 실거래가 전처리 추가
refactor: 데이터 공통 검증 로직 개선
test: 계약 데이터 품질 검증 테스트 추가
docs: 프로젝트 README 작성
```

[이슈 템플릿](.github/ISSUE_TEMPLATE/) · [PR 템플릿](.github/PULL_REQUEST_TEMPLATE.md) · [CODEOWNERS](.github/CODEOWNERS)

## 12. 팀 소개

<div align="center">

**TEAM ESCAPE HOME**

| 안효원 | 김재훈 | 주민혁 | 장선아 | 장반석 |
| :---: | :---: | :---: | :---: | :---: |
| PM | Backend | Infrastructure | AI / Model | Frontend / APM |
| 기획 및 프로젝트 관리 | API·데이터 연계 | 인프라·배포 | 모델·추천 시스템 | UI·서비스 구현 |

</div>

## 13. 개발 로드맵

| 단계 | 주요 작업 | 상태 |
| :--- | :--- | :---: |
| 1 | 서비스 기획, 사용자 조사 및 요구사항 정의 | 진행 및 보완 |
| 2 | 공공데이터 수집 및 표준화 | 진행 중 |
| 3 | 데이터 핸들링 및 품질 검증 | 진행 중 |
| 4 | 데이터 활용 승인, 통합 및 DB 적재 | 진행 예정 / 일부 통합 코드 작성 |
| 5 | 개인화 추천 및 RAG 시스템 구축 | 진행 예정 |
| 6 | 프론트엔드·백엔드 기능 통합 | 진행 예정 |
| 7 | 통합 테스트, 성능 검증 및 배포 | 진행 예정 |

**2026.12.21 기준:** 저장소에는 수집·전처리·핸들링·검증 코드와 지역 매핑 관련 통합 코드가 포함되어 있습니다. 운영 서비스 활용 승인은 별도 절차이며, 추천·RAG·서비스 배포의 완료를 의미하지 않습니다.

## 14. 프로젝트 문서

| 문서 | 경로 |
| :--- | :--- |
| 데이터 처리 개요 | [data/README.md](data/README.md) |
| 데이터 공통 모듈 | [data/common/README.md](data/common/README.md) |
| 데이터 핸들링 | [data/handling/README.md](data/handling/README.md) |
| 데이터 통합 | [data/integration/README.md](data/integration/README.md) |
| 품질 검증 | [data/validation/README.md](data/validation/README.md) |
| API 초기 명세 | [docs/api/openapi.yaml](docs/api/openapi.yaml) |
| 시스템 아키텍처 | [docs/architecture/](docs/architecture/) |
| 데이터베이스 | [database/](database/) |
| AI 및 모델 | [ai/](ai/) · [ml/](ml/) |
| 인프라 및 배포 | [infra/](infra/) |

## 15. 데이터 이용 및 라이선스

이 프로젝트는 교육 목적의 팀 프로젝트입니다. 공공데이터 및 외부 API의 이용약관과 원천별 라이선스를 준수하며, 재배포가 제한된 자료는 저장소에 공개하지 않습니다. 프로젝트 코드의 별도 라이선스는 팀에서 확정 후 명시합니다.

---

<div align="center">

**나에게 맞는 첫 독립을 설계하다.**

본가탈출 · ESCAPE HOME<br/>
SKN Family AI Camp 36기 2팀

</div>
