# 공공임대 모집공고 (C09 → DP-034 → DH-034)

국토교통부 마이홈포털 공공임대주택 모집공고 API를 받아 서울 공고를 공고 표와 단지별 공급 표로 정리합니다.

- 출처: https://www.data.go.kr/data/15108420/openapi.do
- 인증키: 레포 루트 `.env`의 `PUBLIC_DATA_API_KEY` (출력·저장하지 않음)
- 필요 패키지: requests, python-dotenv, pyarrow, openpyxl, pytest

## 실행 (레포 루트에서)

```bash
# 1) 수집: data/storage/raw/policy/public_rental_notices/runs/<run_id>/ 에 새로 저장
python -m data.collection.collect_public_rental_notices
# 기간을 정하려면 --begin 202611 --end 202612 (모집공고월)

# 2) 전처리 → 핸들링 → 검증 → 승인 대기 (같은 명령을 두 번, 두 번째는 첫 실행 ID를 넣음)
python -m data.handling.policy.run_public_rental_handling --actor <이름> --run-tests
python -m data.handling.policy.run_public_rental_handling --actor <이름> --run-tests --previous-run <첫 실행 ID>
```

- 수집은 모든 쪽을 받은 실행만 `latest_success.json`으로 가리킵니다. 실패하면 이전 정상 수집이 그대로 쓰입니다.
- 지난 정상 수집과 내용이 같으면 새 파일을 만들지 않습니다.
- 핸들링은 `latest_success.json`이 가리키는 수집분 하나만 읽습니다. 두 번 실행하는 사이에 다시 수집하면 재현성 비교가 멈춥니다.

## 단계별 파일

| 단계 | 경로 (`data/` 기준) | 깃 |
|---|---|---|
| 원본 | `storage/raw/policy/public_rental_notices/runs/<run_id>/public_rental_notices.json` | 올리지 않음(구글드라이브) |
| 전처리 | `storage/interim/policy/public_rental_notices_cleaned.parquet` | 올리지 않음 |
| 핸들링(승인 대기) | `storage/processed/.staging/public_rental_notices/runs/<run_id>/` | 올리지 않음 |
| 실행 기록 | `validation/public_rental_notices/` | 마지막 실행 폴더와 `service_eligibility.json`만 올림 |

## 결과 표

| 파일 | 한 행 | 기본키 | DB 표 (V19 DBD-067) |
|---|---|---|---|
| `public_rental_notices.parquet` | 공고 1건 | `notice_id` | `policy.public_rental_notices` |
| `public_rental_supplies.parquet` | 공고 1건의 공급 1줄 | `notice_id`, `complex_no` | `policy.public_rental_supplies` (설계안) |

2026-12-21 첫 수집(전국 209행, 공고 67건)에서 확인한 원천 모양:

- 단지 번호(`houseSn`)가 1 이상이면 단지 1곳(`supply_level=COMPLEX`), 0이면 단지 없이 시군구별로 묶인 공급(`AREA`, 매입임대·전세임대)입니다. 서울 16행은 모두 `AREA`였습니다.
- `AREA` 줄은 같은 공고 안에서 시군구가 비어 있는 줄이 여러 개일 수 있어, 전처리 키에 행 내용 해시를 붙입니다.
- `sttusNm`은 모집 상태가 아니라 공고 구분(일반공고·정정공고)이라 `notice_kind`로 둡니다.
- 마이홈 주소(`pcUrl`)는 단지마다 달라 공급 표의 `myhome_url`에 둡니다. 공고 링크는 `url`(`official_url`)입니다.
- 전세임대 공급 호수(`suplyHoCo`)는 "7,000호 + 설명" 같은 글자로 옵니다. 숫자는 `jeonse_lease_supply_count`, 설명은 `jeonse_lease_supply_note`에 둡니다.
- 시도 이름이 서울이 아니면 범위 밖입니다(예: 새 이름 `전남광주통합특별시`).

DB에 넣을 때 확인할 점 (김재훈):

- `status`: 저장하지 않습니다. 모집 중 여부는 날짜가 지나면 바뀌므로 조회할 때 `start_date`·`end_date`로 계산합니다.
- `eligibility_text`: API가 주지 않아 모두 NULL입니다(V19에서 NULL 허용).
- `complex_no`: 단지 줄은 `houseSn`, 시군구별 줄은 `0:<시군구>`(시군구가 없으면 `0:전체`). 같은 공고에서 겹치면 해시 6자리를 덧붙입니다.
- `deposit_won`·`rent_won`: 단지 줄은 원천 값 그대로(원, `amount_basis=SOURCE_LISTED`). 시군구별 줄은 원천이 0을 주므로 0원으로 안내하지 않게 NULL(`NOT_PROVIDED`)입니다.
- 그 밖의 칸(`supply_type`, `notice_kind`, `published_date`, `winner_announcement_date`, `supply_level` 등)은 지침 이름 그대로입니다. 적재할 때 DB 칸에 맞춥니다.

## 제외 기준

| 처리 | 기준 | 보관 위치 |
|---|---|---|
| OUT_OF_SCOPE | 공급 줄의 시도가 서울 밖 | `storage/rejected/public_rental_notices/handling/<run_id>/excluded_records.jsonl` |
| PENDING_REVIEW | 시도가 비어 있음, 공고명·주택 유형·공고 주소 없음, 공급 줄마다 공고 값이 다름 | 같은 파일 |
| DUPLICATE / REJECTED | 똑같은 행 반복 / 공고 ID 없음, 같은 공고·단지 번호인데 내용이 다름 | `storage/rejected/public_rental_notices/preprocessing/rejected_records.jsonl` |
