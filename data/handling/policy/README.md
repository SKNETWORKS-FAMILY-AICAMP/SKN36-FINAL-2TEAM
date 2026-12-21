# policy

청년정책과 대출 상품 핸들링입니다. 자격을 판단하는 규칙(`policy_eligibility`, DH-043)은 여기서 만들지 않습니다.

## 파일

| 파일 | 역할 |
|---|---|
| `data/preprocessing/preprocess_youth_policies.py` | 원본 JSON → 정책당 한 줄. PC 경로·확인자 이름·개인 연락처 제거 |
| `handle_youth_policy.py` | 정책 마스터, 적용 지역 (DH-032) |
| `handle_loan_products.py` | 대출·이자지원 상품 (DH-033) |
| `run_policy_handling.py` | 전처리부터 승인 대기까지 한 번에 실행 |
| `data/configs/policy_review_confirmations.json` | 사람이 확인을 마친 정책과 보여 줄 위치를 정한 정책 기록 |

## 실행

원본 `mvp_policies_37_v0.5.2_corrected.json`을 `data/storage/raw/policy/`에 둡니다(GitHub에 올리지 않음).
v0.5.0에서 `FHI_NAT_003`·`005`·`007`·`008`·`010`·`016`의 틀리거나 빠진 내용만 고친 사본입니다. 고친 칸의 앞뒤 값과 근거는 각 정책의 `corrections_v051`에 있습니다. v0.5.2는 여기서 `FHI_NAT_016` 한 건만 더 고친 사본입니다(원문에 있던 금융소득종합과세 제외 조건 추가, 틀린 메모 삭제). 근거는 `corrections_v052`에 있습니다.
필요 패키지: pyarrow, openpyxl, pytest. 확인한 환경: Python 3.14.7, pyarrow 26.0.1, openpyxl 3.1.5, pytest 9.2.0.

```bash
python -m data.handling.policy.run_policy_handling youth_policy --actor <이름> --run-tests
python -m data.handling.policy.run_policy_handling youth_policy --actor <이름> --run-tests --previous-run <앞 실행 ID>
```

`loan_products`도 같은 방법으로 두 번 실행합니다. 두 번째 실행이 앞 결과와 같아야 승인할 수 있습니다.
두 데이터셋이 같은 전처리 파일을 쓰므로 동시에 실행하지 않습니다.
승인 뒤 승격할 때 분야(domain)는 `policy`입니다.

## 결과

| dataset_id | 파일 | 한 줄의 뜻 |
|---|---|---|
| `youth_policy` | `policy_master.jsonl` | 정책 하나 |
| `youth_policy` | `policy_region_mapping.parquet` | 정책 하나의 적용 지역 |
| `loan_products` | `loan_products.parquet` | 대출 상품 하나 |

저장 위치: `data/storage/processed/.staging/<dataset_id>/runs/<run_id>/`

결과에서 뺀 자료: `data/storage/rejected/<dataset_id>/handling/<run_id>/`

- `excluded_records.jsonl`: 뺀 정책과 사유 (`OUT_OF_SCOPE`, `PENDING_REVIEW`, `NOT_APPLICABLE`)
- `pending_<결과 파일명>`: 사람 확인을 기다리는 정책. 결과와 같은 모양
- `rejected_records.jsonl`: 품질 문제로 격리한 자료

건수는 `data/validation/<dataset_id>/handling/runs/<run_id>/handling_counts.json`에 있습니다.

## 사람 확인

원본에 `needs_human_check: true`인 정책은 확인 기록이나 위치 결정이 있어야 결과에 들어갑니다.
자격을 다른 정책에서 그대로 가져오는 정책(`inherits_from`)도 그 정책이 확인될 때까지 함께 기다립니다.

공식 원문을 직접 본 사람만 아래처럼 적습니다. `source_version`은 `excluded_records.jsonl`을 만든 원본의 SHA-256이며
`preprocessing_report.json`의 `input.sha256`에 있습니다. 원본이 바뀌면 기존 확인은 쓸 수 없습니다.

```json
{
  "source_version": "<원본 SHA-256>",
  "confirmed": [
    {"policy_id": "FHI_...", "confirmed_by": "<확인한 사람>", "confirmed_at": "YYYY-MM-DD", "note": "<무엇을 어디서 확인했는지>"}
  ],
  "placements": [
    {"policy_id": "FHI_...", "placement": "HELP_CARD", "decided_by": "<정한 사람>", "decided_at": "YYYY-MM-DD", "note": "<어떻게 보여 줄지>"}
  ]
}
```

확인하다 값이 틀린 것을 찾으면 기록하지 말고 원본부터 고칩니다.

`placements`는 남은 일이 "화면 어디에 보여 줄지"뿐인 정책에 씁니다. 결과의 `human_check_status`는 `CONFIRMED`가 아니라 `PLACEMENT_DECIDED`가 됩니다.
내용을 원문과 비교했다는 뜻이 아니므로 금액·비율을 화면에 쓰기 전에 확인해야 합니다.

| `display_placement` | 보여 주는 곳 |
|---|---|
| `UNDER_PARENT` | `inherits_from` 정책의 안내 안. 따로 추천하지 않음 |
| `HELP_CARD` | 정책 추천 목록과 떨어진 도움 카드. 자격을 판정하지 않음 |
| NULL | 따로 정하지 않음 |

## 값을 읽는 법

- 원문(`eligibility_text`, `benefit_text`)에는 옛 기준이나 틀린 내용이 있을 수 있습니다. `source_corrections`를 함께 봅니다.
- `source_conditions`는 원본 파일이 정리해 둔 조건을 그대로 옮긴 것입니다. 확정된 판정 규칙이 아닙니다.
- `age_basis`가 `birth_year_of_application_year`이면 만 나이가 아니라 `source_conditions.age`의 `birth_year_min`·`birth_year_max`로 봅니다(국토부 청년월세 2026년: 1991~2007년생).
- `min_age`·`max_age`가 NULL이어도 유형별 나이 조건은 있을 수 있습니다. `source_conditions.tracks`의 `age_between`을 봅니다(보증료 지원은 청년 유형만 만 19~39세).
- 보증 정책의 `guarantee_pct_by_region`은 지역별 보증비율입니다. 보증금 중 빌려주는 비율(대출비율)이 아닙니다. 서울은 80%입니다.
- 모집 중인지는 저장하지 않고 조회하는 날짜로 계산합니다.

| `recruitment_type` | 조회할 때 |
|---|---|
| `FIXED_PERIOD` | 시작 전 `UPCOMING`, 기간 안 `OPEN`, 마감 뒤 `CLOSED` |
| `ALWAYS_OPEN` | `ALWAYS_OPEN` |
| `PER_NOTICE` | 공고별 확인 |
| `LINKED` | 함께 신청하는 대출을 따름 |
| `ANNUAL_TAX` | 연말정산 기간에 신청 |

- `application_end_time`이 NULL이면 원본에 마감 시각이 없는 것입니다.
- 전국 정책은 지역 코드가 모두 NULL이고 `mapping_status`가 `NOT_APPLICABLE`입니다.
- 금리는 비율입니다(3.5% → 0.035). `rate_min`·`rate_max`는 우대 전 금리표의 범위, `rate_floor`는 우대를 다 받은 뒤의 최저 금리입니다.
- `rate_type`이 `VARIABLE`이면 숫자 금리가 없고 `rate_formula`에 산식이 있습니다.
- `loan_limit_type`이 `CONDITIONAL`이면 나이 등에 따라 한도가 다릅니다. 조건은 `benefit_conditions`에 있습니다.
- `effective_date`와 `program_start_date`는 원본에 없어 NULL입니다.

## 정해야 할 것

- DB `loan_products.effective_date`의 NULL 허용 (원본에 시행일이 없음)
- 모집 상태에 "공고별 확인" 값 추가
- DB `policy_regions`에서 전국을 나타내는 값
- 변동금리 상품의 산식·최저 금리를 담을 DB 칸

## 정책·대출·공공임대 자격조건 핸들링 (DH-043, #56)

### 실행 이력

- 청년정책: 20261221T101221_ca7f
- 대출 상품: 20261221T101333_df9e
- 공공임대: 20261221T111233_ddcb
- 재현성 비교 기준: 20261221T125028_9ef4
- 최종 실행: 20261221T125032_e2d9

### 처리 결과

- 청년정책: 26건
- 대출 상품: 5건
- 공공임대 공고: 6건
- 전체 자격 규칙: 37건
- 조건 유형 분기: 47개
- Lineage: 75건

### 품질 검증

- 파일 무결성: PASS
- 데이터 재현성: PASS
- Lineage 무결성: PASS
- Lineage 재현성: PASS
- 신규 단위 테스트: 27 passed
- 전체 회귀 테스트: 478 passed
- 서브테스트: 4 passed

### 활용 제한

- 공식 자격조건 검토: BLOCKED
- 서비스 활용 승인: PENDING
- 자동 자격 판정 허용: 0건
- 공식 근거 검증 완료: 0건
- 공공임대 상세 자격조건 미제공: 6건
- 미확인 조건은 UNKNOWN으로 유지한다.
- 상류 데이터 활용 승인을 상속하거나 자동 부여하지 않는다.
- 실제 사용자별 자격 판정 API는 구현 범위에서 제외한다.

상세 처리 기준 및 실행 방법은 policy_eligibility.md를 참고한다.