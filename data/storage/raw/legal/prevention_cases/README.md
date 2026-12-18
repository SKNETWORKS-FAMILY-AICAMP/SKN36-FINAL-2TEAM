# prevention_cases

## 데이터 분야
전세사기 피해예방 사례 (WBS-045) — 판례, 생활법령정보, 백문백답, 공식 PDF

## 처리 단계
원천 데이터 (로컬 작업용)

실제 데이터 파일(JSON, PDF)과 manifest는 GitHub에 업로드하지 않습니다.
이 폴더에서 Git에 등록되는 파일은 이 README뿐입니다 (`.gitignore`의 `data/storage/**` 규칙).

---

## 1. 수집 방법

수집 코드: `data/collection/collect_law_prevention_cases.py`
(공식 PDF는 별도 코드 `data/collection/collect_prevention_pdfs.py`, [7절](#7-공식-pdf-자료-피해예방-pdf) 참고)
수집 조건: `data/configs/sources.yaml`의 `params` (분야번호, 검색 조건 등은 코드에 중복 작성하지 않음)

### 준비

`.env` (레포 루트, Git 미등록)

```
LAW_API_OC=            # 국가법령정보 공동활용 OC (판례)
PUBLIC_DATA_API_KEY=   # 공공데이터포털 일반 인증키 Decoding 값 (생활법령, 백문백답)
```

- 공공데이터포털 키는 **Decoding** 값을 넣습니다. requests가 인코딩하므로 Encoding 값을 넣으면 이중 인코딩됩니다.
- 공공데이터포털에서 생활법령 API 3종과 백문백답 API의 활용신청이 승인된 키여야 합니다.

필요 패키지: `requests`, `python-dotenv`, `PyYAML` (레포에 의존성 파일이 없어 명령에서 지정)

### 실행 (레포 루트에서)

```bash
# uv 사용 시
uv run --with requests --with python-dotenv --with pyyaml python -m data.collection.collect_law_prevention_cases check

# 또는 가상환경에 설치 후
pip install requests python-dotenv pyyaml
python -m data.collection.collect_law_prevention_cases check       # 원천별 1회 호출, 저장 안 함
python -m data.collection.collect_law_prevention_cases prec        # 판례 (정상 파일 재사용, 나머지만 요청)
python -m data.collection.collect_law_prevention_cases prec --refresh-all  # 판례 본문 전체 재수집
python -m data.collection.collect_law_prevention_cases lifelaw     # 생활법령 5개 분야
python -m data.collection.collect_law_prevention_cases qa          # 백문백답 84/459
python -m data.collection.collect_law_prevention_cases all
python -m data.collection.collect_law_prevention_cases prec --max-requests 500   # 요청 상한 지정
```

종료 코드: `0` success / `1` failed / `2` partial

`check` 결과는 검사별 `PASS` / `FAIL` / `SKIP`(키 미설정으로 생략, 검증하지 않음)으로 출력됩니다.
모든 검사가 실행되어 통과해야 success이며, `SKIP`이 하나라도 있으면 partial입니다.
판례 본문 ID 불일치·필수 필드 누락, 마스킹 후 인증값 잔존은 `FAIL`입니다. 출력 값은 마스킹 후 표시합니다.

판례 전체 수집은 본문 요청이 판례 수만큼 발생하고 호출 간격 0.5초를 지키므로 수 분 이상 걸립니다.

**동시 실행 미지원**: 같은 출력 경로에 대해 수집기를 동시에 두 개 이상 실행하지 않습니다.
(잠금 기능 없음. 실행 폴더는 run_id로 분리되지만 `latest_success.json` 교체 순서가 보장되지 않음)

---

## 2. 수집 대상 및 요청 규격

기존 개인 수집 스크립트(`api_quickstart.py`, 2026-12-14)에서 실제 전송한 조건을 그대로 유지합니다.

| 원천 | 요청 | 주요 조건 | 인증 |
|---|---|---|---|
| 판례 목록 | `https://www.law.go.kr/DRF/lawSearch.do` | `target=prec`, `type=JSON`, `search=1`, `JO=주택임대차보호법`, `datSrcNm=대법원`, `display=100`, `page` (`query` 미사용) | `OC` |
| 판례 본문 | `https://www.law.go.kr/DRF/lawService.do` | `target=prec`, `ID={판례일련번호}`, `type=JSON` | `OC` |
| 생활법령 규정분류 | `apis.data.go.kr/1170000/LifeInterrestRuleAreaClassListService/getLifeInterrestRuleAreaClassList` | `csmSeq` | `serviceKey` |
| 생활법령 개요(본문) | `.../LifeInterrestRuleSummaryItemService/getLifeInterrestRuleSummaryItem` | `getGbn=1`, `csmSeq`, `pageNo`, `numOfRows=100` | `serviceKey` |
| 생활법령 관련 판례 | `.../LifeSuperMePrecedentListService/getLifeSuperMePrecedentList` | `getGbn=1`, `csmSeq`, `numOfRows=100` | `serviceKey` |
| 백문백답 | `.../MaskMAnswerAreaListService/getMaskMAnswerAreaList` | `getGbn=1`, `onhunqnaAstSeq=84`(대분류), `onhunqueAstSeq=459`(중분류), `numOfRows=100` | `serviceKey` |

- 생활분야(csmSeq): 1171, 1406, 1972, 566, 666
- `datSrcNm=대법원`은 "법원 판례" 출처 구분이며 하급심 판례도 포함됩니다 (세금 판례 등 다른 출처 제외 용도).
- 공식 명세: [판례 목록](https://open.law.go.kr/LSO/openApi/guideResult.do?htmlName=precListGuide), [판례 본문](https://open.law.go.kr/LSO/openApi/guideResult.do?htmlName=precInfoGuide), 공공데이터포털 [15170854](https://www.data.go.kr/data/15170854/openapi.do) · [15170852](https://www.data.go.kr/data/15170852/openapi.do) · [15170878](https://www.data.go.kr/data/15170878/openapi.do) · [15170958](https://www.data.go.kr/data/15170958/openapi.do)
- 판례 변경 여부를 알려주는 공식 응답 필드는 확인되지 않았습니다. 필요하면 `--refresh-all`로 전체 본문을 다시 받습니다.

### 판례 검색 결과 건수 (수집 시점별)

| 시점 | 방법 | totalCnt | 비고 |
|---|---|---|---|
| 2026-12-14 | `api_quickstart.py` 전체 수집 | 434 | 고유 판례 434건, 본문 434건 (기존 자료) |
| 2026-12-18 | 소규모 API 검증 (`display=1`) | 425 | 같은 검색 조건 |

- 9건 차이의 원인은 **확인되지 않았습니다.** 판례가 삭제됐다고 단정하지 않습니다
  (검색 색인·분류 변경 등 다른 가능성 포함).
- 건수는 성공 기준으로 하드코딩하지 않습니다. 실행마다 API가 반환한 `totalCnt`를 예상 건수로 씁니다.
- 전체 수집 시 manifest에 이전 success 실행 대비 `added_ids_vs_previous`, `missing_ids_vs_previous`가 기록됩니다.
  기존 434건과의 ID 비교는 기존 목록 파일(개인 보관 ZIP)과 신규 실행의 `target_ids`로 수행합니다.
- 같은 검증에서 조건별 건수: `JO` 제외 93,200 / `datSrcNm` 제외 433 → 두 조건 모두 서버에서 적용됨을 확인.

### 호출 정책

- 요청 간격 0.5초 (기존 스크립트와 동일)
- 재시도: 연결 오류, 타임아웃, HTTP 5xx/429, HTTP 200의 API 오류 본문 → 요청당 최대 3회 (대기 1초, 2초)
- HTTP 4xx(429 제외): 재시도하지 않음
- HTTP 429 + `Retry-After`: 값이 60초 이하이면 그만큼 기다린 뒤 재시도, 60초 초과이면 재시도하지 않음,
  해석할 수 없으면 기본 대기 사용. (60초는 코드 안전장치이며 원천의 공식 정책이 아님)
- `--max-requests N`: 이번 명령 실행의 실제 HTTP 요청 수 상한 (재시도 포함, `all`은 세 원천 합계).
  도달하면 남은 대상을 실패로 기록하고 success로 처리하지 않습니다. 기본값은 상한 없음.
- manifest 요청 수 기록:
  - `request_count`: **해당 원천 실행**에서 보낸 HTTP 요청 수 (재시도 포함)
  - `request_count_cumulative`: 같은 명령 실행에서 이 원천이 끝날 때까지의 **누적** 요청 수
    (`all`이면 prec → lifelaw → qa 순서로 누적, 단일 원천 명령이면 `request_count`와 같음)
  - `max_requests`: 명령 전체에 적용된 상한 (없으면 null)
- 원천별 공식 호출 한도: 공식 명세 페이지에서 확인하지 못함 (확인 필요).
  참고로 기존 정리 엑셀에 공공데이터포털 키가 "개발계정 일 1,000회"로 기록되어 있으나 공식 명세로 확인한 값은 아닙니다.

---

## 3. 저장 구조

실행마다 독립된 데이터셋을 만들고, 이전 실행의 파일은 수정하지 않습니다.

```
prevention_cases/
├── precedents/
│   ├── latest_success.json                # 마지막 success 실행 포인터
│   └── runs/{run_id}/
│       ├── manifest.json
│       ├── lists/page_001.json ...        # 이 실행에서 받은 목록 원문
│       └── details/{판례일련번호}.json      # 이 실행의 전체 대상 본문 (재사용분은 검증 후 복사)
├── life_law/
│   ├── latest_success.json
│   └── runs/{run_id}/
│       ├── manifest.json
│       └── {csmSeq}/rule_class.json, summary_p1.json, prec_list.json
├── qa/
│   ├── latest_success.json
│   └── runs/{run_id}/
│       ├── manifest.json
│       └── 84/sub_459.json
└── pdfs/                                  # 공식 PDF (7절)
    ├── latest_success.json
    ├── files/{doc_id}/{sha256 앞 12자리}_{filename}.pdf   # 내용별 1개, 실행 간 공유
    └── runs/{run_id}/manifest.json
```

- `pdfs/`만 구조가 다릅니다. PDF는 수 MB 단위이고 판이 바뀌는 일이 드물어
  실행 폴더마다 복사하지 않고, SHA256 기반 파일명으로 `files/`에 한 번만 저장한 뒤 manifest가 가리킵니다.
  파일명에 내용 해시가 들어가므로 이전 판 파일이 덮어써지지 않습니다.

- `run_id` 예: `20261218T153012_a1b2` (KST 시각 + 4자리)
- 폴더는 수집 실행 시 필요한 경우에만 생성됩니다.
- 실행마다 판례 본문 전체(현재 약 425건, 수 MB)가 복사되므로 오래된 실행 폴더는 필요 시 수동 정리합니다.
  `latest_success.json`이 가리키는 실행 폴더는 삭제하지 않습니다.

### latest_success.json

```json
{"run_id": "...", "manifest": "runs/{run_id}/manifest.json", "manifest_sha256": "...", "finished_at": "..."}
```

- success 실행에서만, **manifest의 모든 파일 SHA256을 다시 검증한 뒤** 이 파일 하나만 원자적으로 교체합니다.
  교체 도중 장애가 나도 이전 포인터 또는 새 포인터 중 하나만 유효합니다.
- 검증에 실패하면 실행을 `failed`로 기록하고 포인터는 바꾸지 않습니다.
- 읽을 때 `manifest_sha256`, `run_id`, `status`가 맞지 않으면 포인터를 신뢰하지 않습니다.

---

## 4. 재수집 및 실패 처리

### 판례

1. 목록 전체 조회 → `totalCnt`, 페이지별 건수, 페이지 번호, 판례일련번호 중복을 검증
   - 목록 검증에 실패하면 본문 수집을 하지 않고 실행을 `failed`로 기록
   - 결과 0건(`totalCnt=0`, `prec` 키 없음)은 정상 빈 결과로 처리
2. 본문 수집 (기본: 증분)
   - 재사용 후보: 이전 실행 manifest의 `files`에 기록된 본문. 최근 success 실행을 우선하고, 그다음 다른 실행(partial 포함)을 최신순으로 봄
   - 재사용 조건 (모두 통과해야 함): 이전 manifest의 SHA256과 실제 파일 일치, JSON 파싱, `PrecService` 존재,
     `판례정보일련번호`와 요청 ID 일치, 필수 필드(사건명·사건번호·선고일자·법원명·판례내용), 인증값 미포함
   - 통과한 파일은 이번 실행 경로로 **복사**(복사본 SHA256 재확인)하며, 원본은 읽기만 함
   - 통과하지 못한 판례, 신규 판례, 이전 실패 판례만 API로 요청
   - `--refresh-all`: 재사용 없이 모든 본문을 요청 (이전 실행 파일은 그대로 유지)
   - **주의**: `--refresh-all`이 partial/failed로 끝난 뒤 일반(증분) 실행으로 success가 되어도 **전체 갱신을 완료한 것이 아닙니다.**
     증분 실행은 이전 success 실행의 본문을 우선 재사용하므로, 갱신되지 않은 본문이 포함될 수 있습니다.
     전체 갱신이 필요하면 `--refresh-all`을 다시 실행해 success가 될 때까지 진행합니다.
     manifest의 `mode`가 `refresh_all`이고 `status`가 success인 실행만 전체 갱신 완료로 봅니다
     (증분 실행의 `reused_from_runs`로 어느 실행의 본문을 재사용했는지 확인 가능).
3. 연속 5건 실패 시 남은 판례는 시도하지 않고 실패로 기록 (인증 만료 등에서 불필요한 호출 방지)
4. 전체 대상 본문이 확보되고 검증되면 success → `latest_success.json` 교체

partial 실행의 정상 파일도 manifest에 SHA256과 함께 기록되므로, 다음 실행에서 위 조건을 통과하면 재사용됩니다.

### 생활법령 / 백문백답

- 매 실행마다 전체를 다시 받습니다 (호출 수: 생활법령 약 15회, 백문백답 1회).
- 분야(csmSeq) 단위로 세 API 응답이 모두 검증된 뒤에만 이번 실행 경로에 저장합니다.
- 일부 분야가 실패하면 partial이며 `latest_success.json`은 이전 success 실행을 계속 가리킵니다.
- 규정분류: `totalCount` = 항목 수, 관련 판례: `totalCount` = 판례 배열 길이 = `lifeSuperMePrecedentPrecListCount`
- 개요(페이지 요청): 응답 `pageNo` = 요청 `pageNo`, 페이지별 항목 수, `totalCount` 불변·0 이상,
  이전 페이지와 **내용이 완전히 같은 항목**이 다시 나오면 실패.
  `csmSeq`·`ccfNo`·`cciNo`·`cnpClsNo` 조합은 기존 자료에서 고유했지만 공식 식별자인지 확인되지 않아 고유성 제약으로 쓰지 않습니다.
- 백문백답은 기존과 같이 `pageNo` 없이 1회 요청하며, `totalCount`가 `numOfRows`보다 크면 누락이므로 실패 처리

---

## 5. manifest와 후속 전처리 주의사항

`runs/{run_id}/manifest.json` 주요 항목:
`run_id`, `source_id`, `started_at`, `finished_at`, `status`, `mode`, `request`(인증값 제거된 URL·파라미터),
`expected_count`, `collected_count`, `reused_count`, `reused_from_runs`, `fetched_count`, `failed_count`,
`target_ids`, `failed_ids`, `failures`(사유), `previous_success_run_id`, `added_ids_vs_previous`, `missing_ids_vs_previous`,
`files`(경로·SHA256·크기), `request_count`, `request_count_cumulative`, `max_requests`, `git_commit`(확인 불가 시 null), `redaction`(applied/verified)

| status | 의미 |
|---|---|
| success | 예상 건수 전체를 실패 없이 확보하고 파일 검증 통과 |
| partial | 일부만 확보. **완전한 데이터셋으로 사용 금지** |
| failed | 확보 데이터 없음, 목록 검증 실패, 또는 데이터셋 검증 실패 |

**후속 전처리 규칙**
- `latest_success.json` → 해당 manifest → `files`에 기록된 파일만 사용합니다.
- 사용 전에 `files`의 SHA256을 확인합니다 (`data.common.manifest.verify_files`).
- `runs/` 아래 다른 실행 폴더를 직접 읽지 않습니다. partial/failed 실행 폴더는 진단·재사용 후보 용도입니다.

---

## 6. 기존(legacy) 수집 자료

2026-12-14에 `api_quickstart.py`로 수집한 자료(판례 434건 등)는 개인 로컬/공유 ZIP에 있으며 이 폴더로 복사하지 않았습니다.
새 수집기로 수집한 것처럼 manifest를 만들지 않습니다.

과거 자료를 별도 등록해야 할 경우의 제안 (구현하지 않음):
- `runs/legacy_20261214/` 아래에 두고 manifest에 `"legacy": true`, `"collector": "api_quickstart.py"`, `"status": "legacy_unverified"`로 기록
- 수집 시각·요청 조건은 당시 기록으로 확인되는 값만 적고, 확인 불가 항목은 null
- `status`가 success가 아니므로 `latest_success.json` 대상이 되지 않으며, 재사용 후보로만 쓰일 수 있음 (SHA256·내용 검증 동일 적용)
- 기존 원본 목록 JSON 일부에는 `판례상세링크`에 실제 OC 값이 남아 있으므로 마스킹 전 원본은 공유·등록하지 않습니다.

---

## 7. 공식 PDF 자료 (피해예방 PDF)

수집 코드: `data/collection/collect_prevention_pdfs.py` (인증 불필요, 필요 패키지 `requests`, `pyyaml`)
대상 설정: `data/configs/sources.yaml` → `prevention_official_pdfs.params.documents`

```bash
python -m data.collection.collect_prevention_pdfs                         # 기본 경로 (이 폴더의 pdfs/)
python -m data.collection.collect_prevention_pdfs --output-dir <임시 경로>  # 다른 경로에 받아 확인
```

PDF 파일과 manifest는 로컬에만 두고 GitHub에 올리지 않습니다.

### 수집 대상 (기본 대상: 2025년판)

| doc_id | 문서명 | 제공 기관 | 발행일 | 게시일 | 원천 페이지 / 다운로드 주소 | 이용 조건 |
|---|---|---|---|---|---|---|
| `seoul_jeonse_atoz_2025` | 「전세 계약, 두렵지 않아요 - 전세사기 예방 A to Z」 (원본 해상도) | 서울특별시 주택실 주택정책과 | 2025-09-24 (PDF 판권면) | 확인 필요 (서울주거포털 게시일 표기 없음) | [서울주거포털 전세사기 피해 예방](https://housing.seoul.go.kr/site/main/content/sh05_070200) / 같은 도메인 PDF 직접 주소 (`sources.yaml`) | 확인 필요 |
| `hug_jeonse_casebook_2025` | 2025 전세피해지원 사례집 | 주택도시보증공사(HUG) 전세피해지원센터 | 확인 필요 | 2026-01-05 (HUG 전세피해지원센터) | [게시글](https://www.khug.or.kr/jeonse/web/s05/s050101.jsp?articleId=37074&currentPage=1&mode=S) 첨부 `download.jsp` | 확인 필요 |

- 발행일(자료 자체), 게시일(공식 게시글), 수집일(manifest `collected_at`)은 서로 다른 필드로 기록합니다.
- A to Z 원본: 20,295,882 bytes, SHA256 `b5c25e5f2b9b6a3e…`. 기존 수동 수집 원본(2026-12-14 공유 ZIP)과 **SHA256 동일**합니다.
  - 판권면 기재: 발행인 서울특별시장, 발행일 2025년 9월 24일, 발행부서 서울특별시 주택실 주택정책과.
  - 원천 페이지(서울주거포털)는 전자책 뷰어만 연결하며, PDF 직접 주소는 화면에 링크되어 있지 않습니다.
- HUG 2025: 640,917 bytes. PDF 메타데이터 생성일 2025-12-10 (공식 발행일 아님).
- 쪽수 추정값(PDF 페이지 객체 수, 분석 라이브러리 미설치로 확정 아님): A to Z 83, HUG 2025 21.
- 내용: A to Z는 계약 전·체결 시·체결 후·잔금/이사 후 4단계 체크리스트, 전세가율·선순위 계산 예시,
  등기부 갑구/을구, 신탁, 위반건축물, 특약 예시. HUG 사례집은 피해 이후 지원 제도와 상담 사례.

### 과거 판본 및 다른 사본 (자동 수집 대상 아님)

| 문서 | 출처 | 기록 | 비고 |
|---|---|---|---|
| (HUG) 전세피해지원 상담 사례집 | [HUG 공식 PDF](https://www.khug.or.kr/hug/homepage_file_upload/hug_support_241204.pdf) | 1,542,850 bytes, 쪽수 추정 44 (엑셀 기록 43), PDF 생성일 2024-12-04 | 2024년판 추정 (발행일 확인 필요). 이용 조건 확인 필요 |
| A to Z 저용량본 | [서울청년몽땅정보통 게시글](https://soco.seoul.go.kr/youth/bbs/BMSR00013/view.do?boardId=6336&menuNo=400018) 첨부 (게시 2025-10-13) | 2,965,497 bytes, 쪽수 추정 83 | 원본을 재압축한 사본 (Producer iLovePDF, 수정일 2025-10-13). 원본과 SHA256 다름 |

- 기존 공유 ZIP의 HUG 상담 사례집(1,544,566 bytes)은 위 공식 파일과 앞부분 1,542,850 bytes가 동일하고,
  뒤에 증분 저장분 1,716 bytes가 덧붙은 파일입니다 (PDF 뷰어 등에서 다시 저장된 것으로 보임). 출처 기록은 공식 파일 기준입니다.
- 기존 수동 수집본은 공유 ZIP(2026-12-14)에만 있으며 레포나 `pdfs/`로 옮기지 않습니다. 해시는 `sources.yaml`의 `docs`에 기록했습니다.
- 엑셀에 기록됐으나 공유 패키지에서 제외된 자료: 서울시 주택임대차 상담사례집(2019, 법정 금액이 현재와 다를 수 있음), 국토부 전세사기 예방교육 영상 안내(1쪽)

### 저장·재수집 규칙

- 응답이 HTTP 200이 아니거나, Content-Type이 HTML이거나, `%PDF-`로 시작하지 않거나, 끝에 `%%EOF`가 없거나,
  Content-Length와 받은 크기가 다르면 저장하지 않습니다. (100 MiB 상한)
- 다운로드는 같은 폴더의 임시 파일(`.download.*.tmp`)에 받은 뒤 검증을 통과해야 최종 이름으로 옮깁니다.
  실패하면 임시 파일만 지우므로 **기존 파일은 그대로** 남습니다.
- 연결 오류와 HTTP 429/5xx만 최대 3회 시도합니다. 검증 실패는 재시도하지 않습니다.
- manifest `documents[].result`
  - `new`: 이전 성공 실행에 없던 문서
  - `unchanged`: 이전 성공 실행과 SHA256 동일, 파일을 다시 쓰지 않음 (`file_written: false`)
  - `new_edition`: SHA256이 바뀜. 새 파일을 추가하고 이전 파일은 유지 (`previous_sha256` 기록)
  - `failed`: 다운로드·검증 실패 (`error` 기록)
- 모든 문서가 성공해야 success이며 이때만 `pdfs/latest_success.json`을 교체합니다. 하나라도 실패하면 partial/failed로 기록하고 포인터는 바꾸지 않습니다.
- 원천 게시글의 첨부 주소가 바뀌면 `download_url`을 공식 게시글에서 다시 확인해 `sources.yaml`만 수정합니다.

> ⚠️ **AI 파생 문서 주의**
> "HUG 반환보증 가입요건" 정리 PDF는 Claude(AI)가 정리한 문서이며 **공식 원천이 아닙니다.**
> 공식 제도 판정(가입 가능 여부 등)의 근거로 사용하지 않으며 `sources.yaml`에 원천으로 등록하지 않습니다.
> 가입요건은 HUG 공식 안내에서 직접 확인해야 합니다.
