# #236 R1 생활비·독립 설계 Agent 입출력 스키마

기준: 추천 챗봇 통합 입출력 명세서 V3.1 pp.11–15, 33, 35–36 / 선행 #193, #233, #235.
이번 작업은 Pydantic 데이터 계약과 검증이며, 실제 계산·LLM·DB·Supervisor 실행을 포함하지 않는다.

## 1. 구조 및 파일

- `ai/app/schemas/recommendation/agents.py`: R1 `BudgetAgentInput`, `BudgetAgentOutput`.
- `ai/app/schemas/recommendation/tools.py`: R1-T01~04 입력 및 R1-T03 출력, 전달 검증 메서드.
- `ai/app/schemas/recommendation/results.py`: 기존 공통 `BudgetResult`, `MarketResult`, `IndependencePlan` 재사용 및 검증.
- `ai/tests/test_r1_contracts.py`: 신규 계약, JSON round-trip, #235 참조 및 공통 Context 저장 검증.
- 본 문서는 저장소 루트의 `docs/`에 둔다.

기존 `AGENT_CONTRACTS["R1"]` 및 `TOOL_CONTRACTS["R1-T01".."R1-T04"]` 매핑과 기존 필드명을 유지한다.
R0/R2/R3/R4, #235 공간 DTO, 기존 REST API, 설정, 가중치 프리셋, Registry의 나머지 항목은 변경하지 않는다.
기존 DTO 기본 설정(`extra="forbid"`)을 유지한다. 새로운 전송 필드는 추가하지 않는다.
단, R1의 enum·행정동 ID·Action·결측/결과 일관성 검증이 강화되어 이전에 허용되던 잘못된 값은 거절된다.
Backend에서 호출할 때 #235의 10자리 AdminDongId 및 내부 상태 코드를 사용해야 한다.

## 2. Agent 입출력

R = 필수/nonnull, N = 필수/nullable, C = 조건부, O = 생략 가능. 원화 `Won`은 0 이상의 strict int,
`SignedWon`은 음수 허용 strict int, number는 finite float (통계량은 소수 허용), bool은 strict bool,
Count는 0 이상의 strict int. null은 미확인/평가 불가이며 0 또는 False와 다르다.

### BudgetAgentInput

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| finance_context | FinanceProjection | R | Backend 합산값만 노출; 개별 소득/지원/자산 원천 정보 미전달 |
| housing_context | HousingContext 또는 null | C | 시장/최종 예산/독립 준비 모드에 필요 |
| commute_context | CommuteContext 또는 null | C | 시장 비교에 필요 |
| execution_mode | BudgetExecutionMode | R | BUDGET_PREVIEW, MARKET_COMPARISON, FINAL_BUDGET_CHECK, INDEPENDENCE_PLAN |

부분 Context는 정보 수집 단계에서 허용한다. 실행 전 필요한 조건 확정, 결측 확인 및 재호출은
Supervisor/Backend와 실제 Agent의 책임이다. PREVIEW는 주거 및 통근 Context 없이도 가능하다.

### BudgetAgentOutput

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| budget_result | BudgetResult 또는 null | N | R1-T01 |
| market_result | MarketResult 또는 null | N | R1-T02 |
| independence_plan | IndependencePlan 또는 null | N | R1-T04 |
| suggested_actions | BudgetAction[] | R | 승인된 코드의 제안 목록, 중복 불가 |
| missing_fields | string[] | R | 미확인 필드, 중복 불가 |

`output.check_against(request)`는 정상/정보 부족 업무 응답에서 모드에 대응하는 결과 또는 미확인 필드가 있는지 확인한다.
툴 실행 오류는 기존 ToolResult의 status/error를 활용한다. 상태 전환 자체를 수행하지 않는다.

## 3. R1-T01 calculate_housing_budget

| 방향 | 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|---|
| In | monthly_available_income_won | Won | N | 월 소득 및 정기 지원 합산 |
| In | monthly_living_cost_won | Won | N | 주거비 제외 생활비 |
| In | monthly_target_savings_won | Won | N | 독립 후 목표 월 저축 |
| In | total_available_assets_won | Won | N | 현재 자산 및 일시 지원 합산 |
| In | initial_cost_won | Won | N | 보증금 제외 초기 비용 |
| In | emergency_reserve_won | Won | N | 비상금 |
| In | desired_rent_won | Won | N | 희망 월세 |
| In | max_deposit_won | Won | N | 희망 보증금 |
| Out | raw_monthly_surplus_won | SignedWon | N | 생활비·저축 차감 후 월 잔액 |
| Out | calculated_rent_limit_won | Won | N | 월세 상한 |
| Out | calculated_deposit_limit_won | Won | N | 보증금 상한 |
| Out | rent_shortfall_won | Won | N | 희망 월세 초과액 |
| Out | deposit_shortfall_won | Won | N | 희망 보증금 초과액 |
| Out | remaining_cashflow_won | SignedWon | N | 희망 월세 지출 후 월 잔액 |
| Out | has_available_rent_budget | bool | N | 양수의 월세 예산 존재 |
| Out | is_monthly_budget_feasible | bool | N | 월 단위 감당 가능 여부 |
| Out | is_initial_budget_feasible | bool | N | 초기 자금 감당 가능 여부 |
| Out | missing_fields | string[] | R | 미확인 입력 |

`CalculateHousingBudgetInput.from_contexts(finance, housing)`는 Backend 합산값 및 희망 조건만
투영한다. 기존 `from_legacy(FinanceSnapshot)`도 유지한다.
`BudgetResult`는 raw surplus 음수 보존, 상한과 가용 여부의 일관성, 부족액과 가능 여부의
모순을 검증한다. `request.check_result(result)`는 입력 결측이 결과 0/False로 위조되지 않았는지 검사한다.
결과의 숫자를 산출하는 산식 엔진 구현은 포함하지 않는다.

가용 예산 없음(raw<=0), 월별 감당 여부, 초기 자금 감당 여부, 시장 대비 SHORT는 서로 다른 판단이다.

## 4. R1-T02 compare_budget_to_market

| 방향 | 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|---|
| In | calculated_rent_limit_won | Won | N | T01 결과, Q2 비교용 |
| In | housing_types | string[] | R | 비어 있거나 중복이면 거절 |
| In | max_deposit_won | Won 또는 null | C | 희망 보증금 상한 |
| In | min_area_sqm / max_area_sqm | AreaSquareMeters | N | 면적 범위 |
| In | eligible_region_ids | AdminDongId[] 또는 null | C | 검증 통과 동 |
| In | commute_evaluation_status | ScopeStatus | R | COMPLETE / PARTIAL / UNKNOWN |
| In | commute_result_ref | string | N | 통근 분석 결과 참조 |
| In | as_of_date | YYYY-MM-DD | R | 조회 기준일 |
| In | data_version | string | R | 실거래 데이터 버전 |
| Out | monthly_rent_q1_won / q2 / q3 | number | N | 거래 월세 사분위수 |
| Out | market_budget_gap_won | signed number | N | 월세 상한 - Q2 |
| Out | budget_status | MarketComparisonStatus | N | SHORT / SUFFICIENT |
| Out | sample_count | Count | R | 유효 거래 표본 수 |
| Out | eligible_region_count | Count | R | 통근 조건 충족 지역 수 |
| Out | period_start / period_end | YYYY-MM-DD | R | 조회 기간 |
| Out | coverage | object | R | 통근 평가/표본 확보 범위 |
| Out | market_scope_status | ScopeStatus | R | COMPLETE / PARTIAL / UNKNOWN |

### #235 공간 계약과 연결

1. S-T01: 기본 서울 전체 행정동 후보 선정. 본 이슈에서 사전 가격/통근 필터링 미구현.
2. S-T02: MARKET_COMPARISON 모드, 주택 유형·희망 보증금·면적을 반영한 대표점.
   희망 월세와 계산 월세 상한은 대표점 표본 제한에 사용하지 않는다.
3. S-T03: 대표점과 목적지로 실제 통근 지표 계산(내부 출발 시간 설정 사용).
4. R1의 후속 분석 로직: CommuteContext의 최대 허용 통근 시간 및 설정된 coverage 기준으로
   평가 가능한 지역을 판별한다. 희망 통근 시간은 Context에 유지하며
   희망 시간을 초과했다는 이유만으로 최대 허용 시간 이내인 동을 탈락시키지 않는다.
5. 검증된 행정동 목록을 R1-T02로 전달하고 실제 거래를 조회한 뒤 Q1~Q3 산출.
   Q2 산출 후 월세 상한과 비교한다.

이번 이슈에서 `CompareBudgetToMarketInput.from_contexts()`는 이 전달 데이터를 구성한다.
`request.check_against_spatial(candidates=..., metrics=..., commute=..., min_coverage=...)`는
이미 선택된 지역의 참조가 올바른지 검사한다. UNKNOWN/경로 결과 없음/coverage 부족/평균 통근 시간 초과
지역이 목록에 포함되면 거절한다. COMPLETE에서는 모든 후보가 평가되어야 하며 최대 시간 이내인 동이 누락되면 거절한다.
min_coverage는 외부에서 승인된 정책을 주입한다(0.8은 개발 테스트 예시, 운영 고정값 아님).
실제 통근 판정 규칙·coverage 임계치·기간·표본 최솟값은 후속 엔진 이슈에서 확정한다.
V3.1의 commute_evaluation_status enum에는 구체 코드 표가 없으므로 기존 ScopeStatus를 재사용했다.
UNKNOWN은 eligible_region_ids=null, 완료된 평가에서 조건 충족 지역이 없는 경우 []로 구분.
PARTIAL은 확인된 목록(빈 목록 가능)을 사용한다.

`request.check_result(result)`는 지역 수, 기준일, 시장 범위, 비교 차액을 검증한다.
표본이 0이면 Q1/Q2/Q3 및 차액/판정은 null이다. Q2가 없거나 예산 상한이 없으면 차액/판정은 null이다.
PARTIAL 판단 허용 기준은 후속 정책이며, UNKNOWN은 판정 불가이다.
시장 결과는 V3.1의 개인화 시장 집계 DTO를 유지한다. 지역별 raw commute 결과는 #235 DTO와 ref로 전달하고
새로운 동별 가격 리스트/서울 전체 비교 서비스는 추가하지 않는다.
coverage 객체 내부 수치 정의는 실제 조회/coverage 정책 확정 시 협의한다.

월세만 변경하면 S-T02 시장 요청 및 T02의 비교 기준 외 입력이 같음을 테스트한다.
실제 거래 ID, 시장 통계, 대표점 및 통근 결과 불변성의 실데이터 테스트는 Engine 구현 후 수행한다.
캐시 ref에서 데이터/알고리즘/목적지/네트워크 버전 조회 및 검증은 후속 실행 계층에서 수행한다.

## 5. R1-T03 suggest_budget_conditions

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| In | budget_result | BudgetResult | R |
| In | market_result | MarketResult | N |
| In | housing_context | HousingContext | R |
| In | commute_context | CommuteContext | R |
| In | previous_actions | string[] | O |
| Out | message | string | R |
| Out | actions | BudgetAction[] | R |
| Out | requires_confirmation | bool | R |

Action은 `key: BudgetActionCode`, `label: string`이다.
동일 코드 중복 금지, 선택지 제공 시 사용자 확인 필요. 제안만으로 기존 Context·가중치 수정 안 함.

| key | 사용자가 선택한 이후 처리 (Supervisor/Backend) |
|---|---|
| SEARCH_LOW_COST | 저가 중심 추가 목록 요청: low_cost_search_requested |
| PRIORITIZE_HOUSING | 주거비를 우선순위 1순위로 선택할지 확인: economy_first_requested; 1/2/3순위 가중치 50/30/20 고정 |
| RELAX_CONDITIONS | 사용자가 주거/통근 조건을 수정하면 재비교 |
| ADD_SUPPORT | 지원 조건 변경을 확인한 후 Backend 합산 및 재계산 |
| PLAN_INDEPENDENCE | 독립 준비 계획 T04 요청 |
| KEEP_CONDITIONS | 위험을 안내하고 동의 받은 뒤 기존 조건 유지 |

가용 예산 없음: 지원/지출·저축 수정 가능 여부를 확인한 뒤 준비 계획 또는 탐색 모드를 제안할 수 있다.
시장 SHORT: 승인된 선택지로 안내한다. SUFFICIENT: 희망 월세·보증금 재확인 및 초기 자금 검토.
시장 평가 불가: 데이터 한계 안내. 실제 메시지 및 선택지 생성, 동의 기반 분기, 상태 업데이트는 후속 이슈 범위.
`BudgetAgentOutput.suggested_actions`도 동일 enum을 사용한다(임의 가중치 변경 액션 거절).

## 6. R1-T04 plan_independence

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| In | desired_deposit_won | Won | R |
| In | initial_cost_won | Won | N |
| In | emergency_reserve_won | Won | N |
| In | total_available_assets_won | Won | N |
| In | monthly_preparation_savings_won | Won | N |
| In | budget_result | BudgetResult | R |
| Out | required_initial_funding_won | Won | N |
| Out | total_funding_with_reserve_won | Won | N |
| Out | initial_funding_shortfall_won | Won | N |
| Out | preparation_months | Count | N |
| Out | is_initial_funding_sufficient | bool | N |
| Out | is_monthly_budget_feasible | bool | N |
| Out | assumption_notes | string[] | R |

`PlanIndependenceInput.from_contexts()`: HousingContext.max_deposit_won 매핑.
독립 준비 단계 월저축은 독립 후 목표 저축과 다른 값이므로 별도 입력(미확인 null).
부족액 0: 준비 기간 0. 부족액 양수 + 월 준비 저축액 0/null: 기간 null.
부족액 양수 + 월 준비 저축액 양수: 양의 기간 필요. 부족액 미확인: 기간/초기 자금 충분 여부 null.
`request.check_result(result)`는 결측 전파 및 독립 후 월 경제성의 T01 결과 일치를 검사한다.
실제 부족액·ceil 기반 준비 기간 계산은 후속 Engine에서 구현한다.

## 7. 전달 예시 (mock 결과)

```python
from app.schemas.recommendation.agents import BudgetAgentInput, BudgetAgentOutput
from app.schemas.recommendation.tools import CalculateHousingBudgetInput, CompareBudgetToMarketInput
from app.schemas.recommendation.contexts import FinanceProjection

# finance는 Backend의 FinanceContext, housing/commute는 해당 Context 객체.
request = BudgetAgentInput(
    finance_context=FinanceProjection.from_context(finance),
    housing_context=housing, commute_context=commute,
    execution_mode="MARKET_COMPARISON",
)
budget_input = CalculateHousingBudgetInput.from_contexts(
    request.finance_context, request.housing_context
)
# budget_result: 향후 R1-T01 Engine 출력; 여기서는 기존 mock DTO 사용.
budget_input.check_result(budget_result)

market_input = CompareBudgetToMarketInput.from_contexts(
    housing=housing, budget=budget_result,
    eligible_region_ids=eligible_ids, commute_evaluation_status="COMPLETE",
    commute_result_ref=commute_ref, as_of_date="2026-12-31", data_version="trade-v1",
)
market_input.check_against_spatial(
    candidates=candidate_output, metrics=commute_metrics, commute=commute,
    min_coverage=configured_threshold,
)
# market_result: 향후 R1-T02 Engine 출력.
market_input.check_result(market_result)
output = BudgetAgentOutput(
    budget_result=budget_result, market_result=market_result,
    independence_plan=None, suggested_actions=[], missing_fields=[],
)
output.check_against(request)
# Backend는 context_version 및 동의를 확인한 후 AnalysisContext에 저장.
```

상기 check_* 메서드는 호출되는 계약 검증 함수이며, Pydantic 생성만으로
서로 다른 요청과 응답 간 검증이 자동 수행되는 것은 아니다. 향후 실행 계층에서 명시적으로 호출한다.
Envelope는 기존 `ToolResult[T]` (status/data/warnings/error/meta)로 유지하며
data에는 위 업무 DTO만 들어간다. 실행 버전/산식 메타는 기존 envelope 에서 관리한다.

## 8. 테스트

저장소 루트에서:

```bash
cd ai
uv run pytest tests/test_r1_contracts.py -q
uv run pytest -q
```

검증 항목: strict 원화 타입, 음수 raw와 0/결측 구분, 예산 판단 일관성,
시장 enum과 행정동 ID, Q1~Q3 정합성, 공용 공간 분석 결과 참조 및 coverage,
월세 변경 시 시장용 요청 불변, 허용 Action 6개 및 임의 가중치 거절,
독립 준비 기간 nullable, R1 전체 DTO/ToolResult JSON round-trip 및 AnalysisContext 저장.
테스트는 가상 입력의 계약 검증만 수행하고 실제 시장 데이터·API 통합·ML 성능을 검증하지 않는다.
