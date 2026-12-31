# 법률 용어 사전 0.1.2-draft (오프라인)

- 설정: `data/configs/legal_dictionary/` (JSON 호환 YAML, 표준 라이브러리로 파싱)
- 입력 코퍼스 기준: `20261221T114037_829c`, 원본과 승인 상태 변경 없음
- 사용자 로컬 보고: 15,667 레코드, 용어 100 / 별칭 500 / 쟁점 30, 원문 표기 88개, Kiwi 일치 65개, 정규화된 동일 별칭의 모호성 0건. 미매칭 12개 중 추가 표현 후보 8개, 동시 출현만 2개, 후보 없음 2개(배당요구·배당요구종기). 원문 의미·법적 근거 검토는 아직 미완료이며 검색 Recall로 해석하지 않는다.
- 기존 17개 테스트 및 개발용 Smoke Test 기반 회귀 테스트 17개 추가 (총 34개 테스트 메서드).
- `.gitattributes`는 설정 파일의 LF를 고정한다. Manifest는 파일 바이트 SHA-256을 검증한다.

## 0.1.2 변경 사항

- 검색 힌트 별칭 `월세 → 차임`, `수리비 → 수선` 추가: 100개 용어 / 502개 별칭 / 30개 쟁점.
- 계약기간 잔여 + 이사 의향, 전입신고 + 확정일자, 갱신 요구 + 거절 표현의 쟁점 후보 탐지 보강.
- 근거 및 법적 적용 여부는 판단하지 않는다. 개발용 질의에서 수정했으므로 해당 결과를 독립 평가로 집계하지 않는다.

## 실행 (레포 루트)

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s data/tests -p test_legal_dictionary.py -v
.\.venv\Scripts\python.exe -X utf8 -m data.handling.legal.dictionary.query_dictionary --query "보일러가 고장났는데 집주인이 안 고쳐줘요"
$corpus = "data/storage/processed/.staging/legal_rag/runs/20261221T114037_829c/legal_rag_corpus.jsonl"
.\.venv\Scripts\python.exe -X utf8 -m data.handling.legal.dictionary.audit_dictionary --corpus $corpus
.\.venv\Scripts\python.exe -X utf8 -m data.handling.legal.dictionary.audit_variants --corpus $corpus
```

## 제한 및 후속 작업

검색 힌트 전용이다. 부정·문맥·부분 문자열 오탐, 쟁점별 법률 원문 검토 및 다중 질의 예산 제어, 독립 DEV/HOLDOUT 평가, 개인정보 통제, 필수 근거 매핑은 별도 수행한다. `production_enabled`와 `coverage_gate_enabled`는 false 유지. 실제 원문, 임시 감사 산출물, 후보 파일, 사용자 입력 로그는 커밋하지 않는다. DB/서버 연결 및 자료 공개는 수행하지 않는다.

## 오프라인 후보 추출 재현 (extraction 1.0.0)

추출 설정은 `extraction_config.yaml`, `stopwords.yaml`에서 관리한다. 기존 사전 manifest의 설정 파일 집합과 분리하며, 결과 JSON에 입력 코퍼스와 추출 설정 SHA-256, 실행 ID, 추출기 버전 및 검토 상태를 기록한다. 실행 ID는 경로와 대조하지만 원천 수집 manifest의 승인 검증을 대체하지 않는다.

```powershell
.\.venv\Scripts\python.exe -m pip install -r data/configs/requirements_legal_dictionary.txt
$run = '20261221T114037_829c'
$corpus = "data/storage/processed/.staging/legal_rag/runs/$run/legal_rag_corpus.jsonl"
$out = Join-Path $env:TEMP "legal_extraction_$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $out | Out-Null
.\.venv\Scripts\python.exe -X utf8 -m data.handling.legal.dictionary.extract_seed_terms --corpus $corpus --run-id $run --out "$out/seed.json"
.\.venv\Scripts\python.exe -X utf8 -m data.handling.legal.dictionary.extract_kiwi_terms --corpus $corpus --run-id $run --out "$out/kiwi.json"
.\.venv\Scripts\python.exe -X utf8 -m data.handling.legal.dictionary.audit_dictionary --corpus $corpus --kiwi "$out/kiwi.json" --out "$out/audit.json"
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s data/tests -p 'test_legal_*dictionary.py' -v
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s data/tests -p 'test_legal_term_extraction.py' -v
```

- Seed는 기존 조문 단위 문자열 검색을 재현한다. Kiwi는 기본 법률 및 도메인 표현으로 조문을 선별하고 하위 항·호·목을 함께 분석한다. NNG/NNP 단일 명사와 2~4개 연속 명사 후보를 추출하며, 품사·구두점·줄바꿈 경계를 넘지 않는다.
- DF는 조문 ID별로 중복 집계하지 않는다. 같은 법률의 여러 판본은 별도 조문 ID로 집계될 수 있다. 상위 조문에 연결되지 않는 레코드는 별도로 집계한다. 부분 문자열 매칭과 일반 명사·불완전 복합어 후보는 후속 검토가 필요하다.
- 이전 로컬 기준선: Seed 40개 중 35개 조문 직접 일치, Kiwi 선별 조문 398개 / 처리 레코드 2,870개 / 고유 후보 6,443개. 동일 입력 및 버전으로 재실행하여 차이를 기록한다. 후보 추출 결과를 사전에 자동 추가하지 않는다.
- 모든 후보는 PENDING으로 유지한다. 승인·공개·근거 매핑·DB 적재·사용자 로그 분석은 수행하지 않는다. 생성 결과는 임시 디렉터리에서 검토하며 커밋하지 않는다. 추출기 테스트는 합성 자료를 사용하고 Kiwi 미설치 환경에서는 실제 모델 smoke test만 건너뛴다.

## 법률 용어 사전 저장 및 운영 정책

### 1. 저장 방식
- YAML/JSON 파일을 법률 용어 사전의 단일 기준 데이터(SSOT)로 관리한다.
- GitHub를 통해 사전의 버전 및 변경 이력을 관리한다.
- 별도의 PostgreSQL 테이블이나 Redis 인프라를 추가하지 않는다.
- 자동 추출 결과는 S3에 실행 및 버전 단위로 저장하도록 구성한다.

### 2. 서비스 활용 방식
- AI 모델 서버 시작 시 검증된 사전을 메모리에 로딩하도록 구성한다.
- 프로세스별 사전 인스턴스를 재사용한다.
- 사용자 질의 분석 시 별도의 DB 조회 없이 용어 매칭을 수행한다.
- 청킹 문맥 보강 및 검색 결과에 사용된 사전 버전을 기록한다.

### 3. 사전 확장 및 품질 관리
- 신규 법률 데이터 추가 시 자동 용어 추출 파이프라인을 실행한다.
- 기존 사전과 신규 용어 후보를 비교하여 중복 및 누락을 확인한다.
- 자동 추출된 후보는 검토 없이 사전에 등록하지 않는다.
- 법률적 의미, 일상어 매핑 및 원문 근거를 검토한다.
- 사전 변경 시 무결성 검증 및 단위 테스트를 수행한다.
- 독립 평가 데이터셋을 활용하여 검색 성능을 검증한다.

### 4. 사전 확장 목표

| 구분 | V0.1.2 | V0.2 | V0.5 | V1.0 |
|---|---:|---:|---:|---:|
| 법률 전문 용어 | 100 | 200 | 300 | 500 |
| 일상어 및 유사 표현 | 502 | 1,000 | 2,000 | 3,000 |
| 법적 쟁점 | 30 | 40 | 60 | 80 |
| 합계 | 632 | 1,240 | 2,360 | 3,580 |

※ 확장 목표는 실제 검색 성능 평가 결과에 따라 조정한다.

### 5. 운영 제한사항
- 법률적 검토 및 승인 전까지 운영 환경 사용을 비활성화한다.
- 필수 법적 근거 매핑 검증 전까지 Evidence Coverage Gate를 비활성화한다.
- 기존 법률 코퍼스의 원문 및 서비스 승인 상태를 변경하지 않는다.
- HOLDOUT 평가 데이터를 사전 구축 및 개선에 사용하지 않는다.
- 메모리 캐시 기반 모델 서버 연동 및 S3 저장 자동화는 후속 단계에서 구현한다.
