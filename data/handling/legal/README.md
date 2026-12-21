# legal

## 폴더 설명

법령 및 계약 관련 데이터

## fraud_cases (Issue #89)

전세사기 피해예방 근거 자료를 내부 검토용 후보로 정리한다. 서비스 승인·promote는 하지 않는다.

- 실행: `python -m data.handling.legal.run_fraud_cases_handling --root <레포 밖 제한 폴더> --actor <실행자> [--contract-data-zip ... --legal-data-zip ... --contract-meta-zip ... --legal-meta-zip ...] [--previous-run <run>] [--run-tests]`
- 설정: `data/configs/fraud_cases.yaml` (상류 실행 ID, 범위 신호, 위험 유형 키워드)
- 입력: 전처리 `latest_success.json`이 가리키는 실행 (legacy 포인터 사용 안 함), 계약 위험 실행과 그 실행이 참조한 법령 실행. 필요한 파일만 제한 root로 복사하고 SHA256을 대조한다. 같은 위치에 다른 파일이 있으면 덮어쓰지 않는다.
- 출력 (제한 root의 staging): `precedent_master`, `precedent_law_links`, `precedent_reference_links`, `prevention_case_master`, `contract_case_links`, `contract_precedent_links`, `contract_rule_case_evidence`, `fraud_case_documents` (.jsonl), `lineage.parquet`
- 원칙
  - 판례 425건을 모두 유지하고 전세사기 판례로 단정하지 않는다 (`scope_fit_status`는 후보 신호).
  - 참조판례는 법원 + 선고일 + 사건번호로만 대조한다. 후보가 여럿이면 임의로 고르지 않는다.
  - 법령 링크는 법령명·조문·적용 판본을 구분한다. 판결 당시 판본은 확인할 수 없으므로 `legal_basis_verified=false`.
  - 위험 유형은 효원 님 CR-001..016만 재사용하고 모든 연결은 CANDIDATE. 규칙 상태·승인은 바꾸지 않는다.
  - 본문은 복사하지 않고 ID와 위치로만 참조한다. RAG·임베딩 대상이 아니며 개인정보·이용조건 상태를 승계한다.
  - `prevention_case_master`는 공식 QA이며 실제 피해 사례가 아니다. HUG 시나리오 추출은 이용조건 확인 전까지 보류한다.
  - `contract_rule_case_evidence`의 행 수(예: 772행)는 서로 다른 피해 사례 수가 아니다. 위험 유형 후보 연결 1건(판례 또는 QA의 매칭 필드 단위)마다 같은 유형의 규칙을 붙인 조인 행이며, 한 판례가 여러 유형·필드로 여러 행이 될 수 있다.
- 참조조문 링크 (1.1.0)
  - 같은 의미의 인용만 합친다: 쟁점 + 인용 문맥(본문 / 괄호 안 현행 주석) + 법령 + 구법 표시 + 부칙 여부 + 조문·가지번호. 합친 경우에도 `citation_locations`(줄·구간·문자 위치·파싱 근거·항호목)와 `sub_unit_refs`를 남긴다. 원문 문장은 복제하지 않는다.
  - 법령명은 명시된 경우, "같은 법·동법", 구분자만 있는 단순 연속 나열일 때만 정한다. 해석하지 못한 표현 뒤의 조문은 앞 법령을 승계하지 않고 `UNRESOLVED_PARSE`로 남긴다. 법령명만 있고 조문이 없는 인용, 해석하지 못한 구간도 위치와 사유를 기록한다.
  - 법령명을 파싱했지만 말뭉치에 없으면 `LAW_NOT_IN_CORPUS`, 법령명 자체를 파싱하지 못하면 `NOT_EVALUATED_LAW_UNRESOLVED`로 구분한다.
  - 판결일이 법령 판본 시행일 또는 조문 시행일보다 앞서면 적용 판본으로 보지 않는다.
- 운영 실행은 설정의 `approved_restricted_roots`에 등록된 경로만 허용하고, 동기화·공유 폴더로 보이면 중단한다.
- `--previous-run`을 주면 데이터 파일 재현성과 lineage 재현성(자기 실행 staging 경로만 정규화)을 따로 판정해 `reproducibility_check.json`에 남긴다.

## 판례·법령·계약 위험 통합 검증 (Issue #112)

### 실행 이력

- 통합 전처리: 20261221T122237_122e
- 법령: 20261221T114037_829c
- 계약 위험: 20261221T120415_de53
- 재현성 비교 기준: 20261221T122348_54e3
- 최종 핸들링: 20261221T122353_e428

### 작업 내용

- 개별 수집 원본 기반 통합 전처리 실행
- 신규 법령 및 계약 위험 실행 ID 반영
- 판례 및 피해예방 자료 재연결
- 법령 판본과 판결 시점 비교
- 위험 유형 및 위험 규칙 연결 검증
- 개인정보 및 이용조건 제한 상태 유지
- 참조 무결성 및 재현성 검증

### 검증 결과

- 전처리 레코드: 5433건
- 핸들링 레코드: 4965건
- 판례: 425건
- 판례·법령 연결: 1522건
- 판례 간 참조: 664건
- 위험 규칙 근거 후보: 772건
- Lineage: 7798건
- JSONL 8종 재현성: PASS
- Lineage 재현성: PASS
- 전체 회귀 테스트: 451 passed
- 서브테스트: 4 passed

### 활용 제한

- 법적 근거 연결은 후보 상태로 유지한다.
- 과거 판결에 현행 법령을 자동 적용하지 않는다.
- CR-007, CR-014의 판례 및 QA 근거 후보는 미확보 상태다.
- 실명 후보 30건은 사람 검토가 필요하다.
- PDF 이용조건 및 서비스 가공 허용 범위는 별도 검토한다.
- 제한 데이터 및 실제 처리 산출물은 GitHub에 업로드하지 않는다.
- 서비스 활용 승인 상태는 PENDING으로 유지한다.