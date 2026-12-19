# data/preprocessing

## 폴더 설명

데이터 전처리 및 핸들링를 관리하는 디렉터리입니다.

## WBS-045 피해예방 사례 / WBS-047 청년 생활비 전처리 (Issue #80)

| 파일 | 역할 |
|---|---|
| `prevention_living_common.py` | 원천 읽기(수집기 manifest·ZIP·폴더), 추적 컬럼, 개인정보·인증정보 점검, 실행 격리 저장(`finalize_run`) |
| `preprocess_prevention_precedents.py` | 판례 목록·본문 → 판례 레코드 + 【】 구간 |
| `preprocess_prevention_lifelaw.py` | 생활법령 분류 트리·규정 개요·연결 판례 |
| `preprocess_prevention_qa.py` | 백문백답 (질문·답변 분리) |
| `preprocess_prevention_pdfs.py` | 공식 PDF (metadata/pages/blocks/tables) |
| `prevention_pdf_page_reviews.json` | 위 PDF의 시각 검토 기록 (팀원 `pdf_page_reviews.json`과 별도 파일) |
| `preprocess_prevention_cases.py` | 위 4개를 한 실행으로 묶는 진입점 |
| `preprocess_youth_life_survey_2024.py` | 청년 삶 실태조사 2024 (MDIS, 제한 데이터) |

### 실행

```bash
# 수집기 최신 성공 실행을 입력으로 (권장)
python -m data.preprocessing.preprocess_prevention_cases \
    --precedents data/storage/raw/legal/prevention_cases/precedents \
    --lifelaw    data/storage/raw/legal/prevention_cases/life_law \
    --qa         data/storage/raw/legal/prevention_cases/qa \
    --pdfs       data/storage/raw/legal/prevention_cases/pdfs

# 기존 스냅샷 ZIP (비교·검증용, 출력에 LEGACY_SNAPSHOT으로 표시됨)
python -m data.preprocessing.preprocess_prevention_cases --legacy-zip <ZIP 경로> --pdfs <수집기 pdfs 경로>

# 청년 삶 실태조사 2024: 결과는 레포 밖 제한 위치에만 저장 (레포 안 경로는 거부)
python -m data.preprocessing.preprocess_youth_life_survey_2024 --input <MDIS CSV> --output-dir <레포 밖 폴더>
```

입력 경로는 인자로만 받습니다. 원천 파일은 수정하지 않습니다.
수집 manifest가 없는 입력(ZIP·폴더)은 `--legacy`(또는 `--legacy-zip`)로 표시해야 실행됩니다.

### 출력 구조 (handling 연계 명세)

```
data/storage/interim/legal/prevention_cases/
├── latest_success.json            # 수집기 원천만 사용한 최신 성공 실행 {run_id, manifest, manifest_sha256, finished_at}
├── latest_legacy_success.json     # 기존 스냅샷(LEGACY) 입력이 하나라도 섞인 성공 실행 (같은 형식)
└── runs/{run_id}/
    ├── precedent_records_cleaned.jsonl
    ├── precedent_text_sections_cleaned.jsonl
    ├── lifelaw_rule_nodes_cleaned.jsonl
    ├── lifelaw_rule_summaries_cleaned.jsonl
    ├── lifelaw_precedent_links_cleaned.jsonl
    ├── lifelaw_qa_cleaned.jsonl
    ├── prevention_document_{metadata,pages,blocks,tables}_cleaned.jsonl
    ├── schema.json                # 파일별 관측 필드·타입·NULL 건수·설명 (값 미포함)
    ├── validation_report.json     # 건수 대조, 무결성, 재현성
    └── manifest.json              # 입력 원천·SHA256·통계·files 목록
data/storage/rejected/legal/prevention_cases/runs/{run_id}/rejected_records.jsonl  # 식별자·사유만
```

- 읽는 쪽은 `data.common.manifest.load_latest_success(base_dir)`로 manifest를 얻고
  `verify_files(base_dir, manifest["files"])`로 SHA256을 확인한 뒤 `runs/{run_id}/` 파일을 읽습니다.
  고정 경로 사본은 만들지 않습니다.
- 검증 실패 실행은 `runs/{run_id}/`에 status=failed로 남고 포인터는 바뀌지 않습니다.
- 포인터 분리: 입력 중 하나라도 `LEGACY_SNAPSHOT`이면 `latest_legacy_success.json`만 갱신하고
  `latest_success.json`은 건드리지 않습니다. handling은 `latest_success.json`만 읽어야 합니다.
  (manifest의 `pointer_name`, `pointer_scope`에 기록. 공통 모듈은 수정하지 않고 이 모듈에서 처리)
- 포인터·수집 manifest를 읽을 때 경로 이탈(절대경로·`..`), 중복 경로, 빈 files 목록, status, SHA256,
  run_id와 폴더명 일치를 검사합니다. 기존 legacy 실행은 삭제하지 않습니다.
- 모든 레코드는 `pii_review_status=HUMAN_REVIEW_PENDING`, `service_use_status=BLOCKED_PENDING_PII_REVIEW`
  (PDF 계열은 `BLOCKED_PENDING_LICENSE_AND_PII_REVIEW`)입니다. 파생 레코드(판례 구간, PDF 페이지·블록·표)는
  `parent_record_id`와 부모의 상태를 그대로 물려받습니다. 사람 검토 전에는 공유·서비스 사용 가능으로 간주하지 않습니다.

### 완전성 검증 (하나라도 FAIL이면 실행 실패, 포인터 유지)

| 검사 | 내용 |
|---|---|
| `*_required_input` | 입력 상태를 `INPUT_MISSING` / `OFFICIAL_ZERO` / `PRESENT`로 구분. 필수 원천은 PRESENT여야 함 |
| `*_source_id` | 수집 manifest의 source_id가 기대값과 일치 (legacy 입력은 NOT_APPLICABLE로 기록) |
| `*_target_ids` | 수집기 입력: 목록 ID = 상세 파일 = manifest target_ids |
| `precedent_detail_completeness` | 목록의 모든 판례일련번호에 상세가 있고 상세 거부 0건 |
| `precedent_conflicting_duplicates` | 같은 ID에 서로 다른 내용이 있으면 FAIL |
| `lifelaw_required_responses` | `data/configs/sources.yaml`의 csm_seqs(1171·1406·1972·566·666) 각각 rule_class·summary 존재, prec_list는 응답 존재(공식 0건 허용) |
| `qa_request_category` / `qa_required_input` | 요청 파라미터 84/459와 항목의 중분류 일치, 0건·누락은 FAIL |
| `pdf_required_documents` | 필수 문서 2종 존재 + SHA256 일치 |
| `*_residual_pii` | 정제 결과의 모든 문자열에 확정 패턴 잔존 0건 |
| `*_restriction_inherited`, `pdf_license_propagated` | 파생 레코드의 상태·이용조건 필드 상속 |

### 공통 추적 컬럼

`record_id`(SHA256: source_dataset_id + 원천 고유 키), `source_dataset_id`, `source_record_id`,
`source_file_name`(원천 내부 상대 경로), `source_row_number`, `source_locator`, `source_version`(원천 파일 SHA256),
`preprocessing_version`, `quality_status`(PASS/WARNING/FAIL), `quality_warnings`, `source_collection_type`

### 주요 규칙

- 판례: 판례일련번호 기준 1건 1레코드 (목록 행 번호는 ID로 쓰지 않음). HTML 원문과 정제 텍스트 분리,
  `<br>`은 줄바꿈. 【】 표지로 기계적 분할하고 오프셋 기록. 참조조문은 원문 + 줄 목록만 (법령 연결 없음).
  법원명은 공식 매핑표가 없어 표준화하지 않음. 판례상세링크에서 OC 파라미터 제거.
- 생활법령: CSM→CCF→CCI→CNPCLS 트리의 부모 누락·단계 불일치·순환 검사. 개요의 (ccfNo, cciNo, cnpClsNo)는
  후보 키로 유일성만 검증. 연결 판례는 중첩 배열을 평탄화하고 totalCount와 대조.
- 백문백답: 중분류 459는 요청 파라미터 값이며 근거(수집 manifest 요청 또는 기존 스냅샷 파일명)를 함께 기록.
  답변일은 시간대를 붙이지 않음.
- PDF: PyMuPDF 실제 페이지 수, PDF 쪽번호와 인쇄 쪽번호 분리, 펼침면은 좌/우 절반 순서로 읽기.
  표는 자동 탐지 결과만 기록(AUTO_DETECTED_UNVERIFIED), OCR 미수행(ocr_status=NOT_PERFORMED).
  발행일·게시일·수집일 분리. 표 21건은 자동 탐지 결과이며 검증된 표가 아님.
- PDF 이용조건: "이용조건 확인"과 "서비스 사용 허용"을 분리 기록
  (`license_status`, `license_type`, `license_terms_url`, `license_conditions`, `service_use_permission_status`,
  `rag_promotion_status`). 전세사기 A to Z는 공공누리 제4유형(출처표시·상업적 이용금지·변경금지) 표시 확인,
  서비스·가공 범위는 `REVIEW_REQUIRED`. HUG 사례집은 `UNCONFIRMED`. 두 문서 모두 `NOT_PROMOTED`.
  이 필드는 pages/blocks/tables에도 전파됨.
- 개인정보(`REGEX_PATTERN_V2`): 확정 패턴(주민등록번호·휴대전화·이메일)을 판례·생활법령·백문백답·PDF의
  모든 문자열 필드(보존 원문 필드, 중첩 dict/list, HTML 엔티티로 가려진 값 포함)에서 `[MASKED_종류]`로 마스킹.
  `pii_detected_counts`(탐지)와 `pii_masked_counts`(마스킹)를 분리 기록하고 `pii_residual_count`=0을 검증.
  실명 후보는 건수(`pii_candidate_count`)만 기록하고 검토 필요 표시 (후보 문자열은 출력·기록하지 않음).
  법률 용어·법관명은 삭제하지 않음. 원천 파일은 수정하지 않음.
- 청년 삶 실태조사: 만원 원값 보존 + `*_krw`(×10000), 0은 지출 없음, 99는 결측 코드 아님, 세부 합계와 총생활비
  일치를 강제하지 않음(초과 행은 WARNING), 동일 행 보존(중복 후보 표시), 가중치 2종 원문 문자열 + float64,
  조사 지역 코드는 `sido_cd`가 아님. 설정: `data/configs/youth_life_survey_2024.yaml`.
  원천 0행 또는 거부 행이 1건이라도 있으면 실패(포인터 유지). Parquet은 저장 후 전체 스키마와 모든 열 값을 재확인.
  출력은 사용자가 지정한 레포 밖 로컬 제한 폴더에만 저장 (Google Drive·S3·GitHub 등 공유 경로 사용 금지).
  공식 가중치는 확정하지 않으며 서비스용 평균은 산출하지 않음.
- 범위 밖 (handling): 위험 유형 선별, 법령 판본 연결, RAG·DB 적재, 1인가구 필터, 가중평균 산출.

### 전처리 버전

| 모듈 | VERSION |
|---|---|
| 판례 / 생활법령 / 백문백답 | 1.1.0 (PII V2·완전성 검증으로 출력 필드 변경) |
| PDF | 1.2.0 (이용조건·상태 전파 필드 추가) |
| 청년 삶 실태조사 | 1.0.0 (검증만 추가, 출력 데이터 동일) |

### 사용 패키지 (Issue #80 실행 환경: Python 3.12.16)

| 패키지 | 버전 | 사용처 |
|---|---|---|
| PyMuPDF (`pymupdf`) | 2.3 | PDF 전처리 |
| pyarrow | 26.0.1 | 청년 삶 실태조사 Parquet 저장 |
| PyYAML | 6.0.5 | 청년 삶 실태조사 설정 읽기 |
| pytest | 9.2.0 | 테스트 실행 (unittest 형식) |

판례·생활법령·백문백답 전처리는 표준 라이브러리만 사용합니다. 위 버전은 실행 확인 환경이며 최소 요구 버전이 아닙니다.
