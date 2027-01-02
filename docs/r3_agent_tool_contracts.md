# #238 R3 주거지 추천 Agent 입출력 계약

기준: 추천 챗봇 통합 입출력 명세서 V3.1 pp.23–27 및 전달/검증 규칙. 선행 #193/#233/#235/#236/#237.
이번 작업은 기존 스키마를 보완한 데이터 계약·유효성 검증이다. 실제 DB 조회, 대표점 ML, 통근 API,
H/C/F 엔진, 정렬 엔진, Supervisor 실행 및 저장은 후속 이슈 범위다.

## 1. 변경 파일 및 호환성

- `ai/app/schemas/recommendation/agents.py`: 확정 스냅샷 및 R2 검증 결과 연계, R3 게이트.
- `ai/app/schemas/recommendation/tools.py`: R3-T01~04 요청 및 요청-응답 검증.
- `ai/app/schemas/recommendation/results.py`: H/C/F 결과 및 RegionScore/RankedRegion/RecommendationResult 검증, LowCostRegion.
- `ai/tests/test_r3_contracts.py`: 신규 테스트 76개.
- 본 문서는 저장소 루트 `docs/`.

기존 공통 Context, R0/R1/R2/R4 계약, 공간 DTO, 설정 YAML 및 17개 Tool registry 유지.
다만 R3 지역 ID는 공용 공간 Tool과 동일한 10자리 AdminDongId로 강화했다.
V3.1 p.24의 전달 요구를 위해 RegionScore에 선택적 sample_scope를 추가했다.
가격 표본 출처를 확인할 선택적 price_sample_rent_filtered 필드를 HousingScoreResult 및 RegionScore에 추가했다.
저가 목록은 V3.1의 object[]에 맞춰 최소 필드가 정의된 LowCostRegion[]로 구체화했다(Backend와 연동 확인 필요).
기존 null/빈 저가 목록 및 기존 회귀 데이터는 호환된다. 비어 있지 않은 저가 목록을 생성하는 소비자는 새 필드를 사용한다.
기존 코드의 sample_scope 문자열은 유지한다. 표본 범위 enum 값은 아직 합의되지 않았으므로 임의 제한하지 않는다.

## 2. R3 Agent

R=필수 nonnull, N=필수 nullable, C=조건부, O=생략 가능.

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| Input | confirmed_input_snapshot_id | string | R |
| Input | housing_context | HousingContext | R |
| Input | commute_context | CommuteContext | R |
| Input | upper_weights | Upper | R |
| Input | infra_group_weights | GroupWeights | R |
| Input | facility_weights | FacilityWeights 또는 null | C |
| Input | final_lifestyle_type | LifestyleType | R |
| Input | low_cost_search_requested | bool | R |
| Input | cached_analysis_refs | object | O |
| Input | data_version | string | R |
| Output | default_list | RankedRegion[] | R |
| Output | within_budget_list | RankedRegion[] | R |
| Output | low_cost_list | LowCostRegion[] 또는 null | N |
| Output | ranked_all | RankedRegion[] | R |
| Output | unscored_regions | object[] | R |
| Output | excluded_regions | object[] | R |

`RecommendationAgentInput.from_confirmed_weights(...)`는 확인된 주거/통근 Context 및 R2 결과로 R3 요청을 구성한다.
`check_ready(current_snapshot_id=..., snapshot_confirmed=..., weight_request=..., weight_result=...,
expected_weight_version=..., presets=..., catalog=...)`는 Backend가 제공하는 현재 확정 스냅샷 참조와
R2-T02 recommendation_ready=true, 예상 가중치 버전, 승인된 가중치 설정/카탈로그, 최종 생활 유형의 일치를 검증한다.
현재 스냅샷의 실제 소유권·최신 버전·Context 내용과 R2 요청 간 연결은 Backend에서 확인해야 한다.
이 메서드는 전달값만 검사한다. 사용자가 가중치를 직접 제시하여 임의 확정하는 구조가 아니다.
R3의 원래 요청 필드는 유지하고 weight_version은 R2 결과와 R3-T04의 요청 필드를 통해 전달한다.
`check_rank_request`는 R3 상위 가중치, 선택한 저가 목록 플래그, weight_version 일치를 검사한다.
`check_candidate_coverage`는 S-T01 후보 및 최초 제외 지역이 최종 Agent 결과에 반영됐는지 검증한다.
추천 요청의 가격 제한은 R1 계산 상한을 무조건 적용하는 것이 아니라 사용자가 최종 선택한 HousingContext를 이용한다.
R1 시장 결과는 동일 조건/목적/데이터 버전 조건에서만 참조로 재사용하며 실제 캐시 검증은 후속 실행 계층에서 수행한다.

## 3. 공용 공간 분석 연결

- S-T01 기본 서울 모든 후보 동 탐색(사전 통근/가격 필터링 구조 미도입).
- S-T02 RECOMMENDATION 모드의 개인화 대표점. 시장 모드와 추천 모드의 조건·캐시 구분은 #235 계약 유지.
- S-T03 실제 통근 지표. 통근 점수 계산에는 희망/최대 통근 시간을 적용하고 시간 조건만 바뀌면 기존 지표 재사용 가능.
- R3-T03는 S-T02가 반환한 같은 행정동의 정확한 대표점 목록을 사용해야 한다.
- 대표점/경로의 cache condition_key, mode, 목적지, 네트워크 및 데이터 버전 대조는 후속 런타임이 책임진다.
- 동일 입력 조건에서 재사용 가능 여부 검증과 실제 ML 모델 비교·최적화는 후속 이슈.

## 4. R3-T01 calculate_budget_fit (H)

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| In | region_id | AdminDongId | R |
| In | housing_types | string[] | R |
| In | desired_rent_won | Won | R |
| In | max_deposit_won | Won | R |
| In | min_area_sqm / max_area_sqm | AreaSquareMeters | N |
| In | as_of_date | YYYY-MM-DD | R |
| In | housing_score_config | object | R |
| In | data_version | string | R |
| Out | region_id | AdminDongId | R |
| Out | housing_score | Score | N |
| Out | sample_count / matching_count | Count | R |
| Out | dong_sample_count / dong_matching_count | Count | R |
| Out | monthly_rent_q1_won / q2 / q3 | NonnegativeNumber | N |
| Out | deposit_q2_won | NonnegativeNumber | N |
| Out | sample_scope | string | N |
| Out | within_budget | bool | N |
| Out | data_status | DataStatus | R |
| Out | price_sample_rent_filtered | bool 또는 null | O |

Won은 strict nonnegative int, Score는 finite 0~100, Count는 nonnegative strict int,
NonnegativeNumber는 finite nonnegative float.
`CalculateBudgetFitInput.from_context`는 확정 HousingContext를 투영한다.
`check_result`는 region_id를 대조한다.
HousingScoreResult는 표본/충족 건수 범위, 사분위수 순서, 표본 0건 시 점수·가격·판정 null,
UNKNOWN 시 점수 및 판정 null, 표본 존재 시 scope 기록을 검사한다.
실제 지역 내부/인접 지역 확장·시간 가중치·표본 신뢰도·최소 표본 기준은 산식 엔진 구현에서 확정한다.
가격 불충족만으로 기본 추천을 제외하지 않는다.

price_sample_rent_filtered=false는 기록된 비교 Q2가 월세 상한으로 제한되지 않은 비교 가능 표본에서 왔다는
실행 계층의 증빙 플래그다. true/null이면 저가 목록에서 사용할 수 없다.
실제 표본 거래 ID와 조회 SQL이 정확한지 스키마만으로 증명되지 않으므로 후속 실데이터 테스트 필요.
시장 전체 Q2와 지역별 Q2를 혼동하지 않는다.

## 5. R3-T02 calculate_commute_score (C)

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| In | region_id | AdminDongId | R |
| In | commute_metrics | CommuteMetrics | R |
| In | desired_commute_minutes | Minutes | N |
| In | max_commute_minutes | PositiveMinutes | R |
| In | commute_score_config | object | R |
| Out | commute_score | Score | N |
| Out | average_commute_minutes | Minutes | N |
| Out | average_transport_cost_won | NonnegativeNumber | N |
| Out | within_desired_ratio | Weight | N |
| Out | commute_coverage_ratio | Weight | R |
| Out | commute_condition_status | WITHIN / EXCEEDS / UNKNOWN | R |
| Out | penalty_details | object | R |

`CalculateCommuteScoreInput.from_context`는 S-T03 결과와 확정 통근 조건을 전달한다.
`check_result(..., min_coverage=...)`는 원본 시간/교통비/coverage를 유지하는지 검증한다.
평가 불가 또는 coverage 기준 미달은 UNKNOWN, 평가 가능하고 평균 시간이 최대 허용 시간을 초과하면 EXCEEDS,
최대 시간 이내이면 WITHIN 또는 산식 평가 실패 UNKNOWN.
희망 시간 초과만으로 EXCEEDS가 되지 않는다. 희망 시간 미확인 시 within_desired_ratio는 null.
실제 희망 시간 이내 대표점 가중 비율 및 감점 산식은 이후 구현.
coverage 기준은 서버 설정에서 주입하며 0.8은 가상 테스트 예시일 뿐 운영 고정값이 아니다.
평가 불가와 실제 무료(교통비 0), 시설 확인된 부재(점수 0)를 구분한다.

## 6. R3-T03 calculate_facility_score (F)

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| In | region_id | AdminDongId | R |
| In | points | NonemptyPoints | R |
| In | infra_group_weights | GroupWeights | R |
| In | facility_weights | FacilityWeights | N |
| In | active_facility_codes | string[] | R |
| In | facility_score_config | object | R |
| In | facility_data_version | string | R |
| In | facility_catalog_version | string | R |
| Out | facility_score | Score | N |
| Out | infra_group_scores | dict[AmenityGroup, Score 또는 null] | R |
| Out | facility_scores | dict[string, Score 또는 null] | R |
| Out | facility_details | object[] | R |
| Out | coverage_by_facility | dict[string, Weight 또는 null] | R |
| Out | weighted_contributions | object | R |
| Out | unavailable_facilities | string[] | R |
| Out | data_status | DataStatus | R |

`check_against_spatial`: 같은 행정동의 대표점 목록 동일 여부 확인.
`check_catalog`: 승인 카탈로그 버전 및 활성 시설 코드 확인(현재 14개, SHOPPING 비활성).
시설 단위 가중치가 전달되면 w_g/N_g와 일치해야 한다.
`check_result(..., catalog=..., tolerance=...)`: 시설 코드/coverage와 누락 목록이 일치하는지,
7개 그룹의 평균과 가중합 검증. 실제 새 점수 생성은 하지 않는다.

- 전역 비활성 시설: 평가 제외, 그룹 비중 유지.
- 지역별 확인된 시설 부재: 실제 0점 가능.
- 지역별 미확인 활성 시설: null; 평균에서 임의 제거하거나 나머지 시설에 비중 재배분하지 않음.
- 양의 가중치 그룹이 null이면 F도 null.
- 기존 산식 G_g=sum(A_f)/N_g, F=sum(w_g*G_g)에 결과값이 맞는지 검사. 이중 가중치 금지.
- facility_details, weighted_contributions의 구체 내부 필드는 실제 접근성 엔진 구현 단계에서 확정.
- 계산값 검증에 사용하는 기본 수치 허용오차 1e-6은 기존 가중치 허용오차와 동일하게 사용;
  실제 출력 반올림 정책 확정 시 호출자가 승인 오차를 제공할 수 있다.

## 7. R3-T04 rank_regions

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| In | region_scores | RegionScore[] | R |
| In | upper_weights | Upper | R |
| In | low_cost_search_requested | bool | R |
| In | ranking_config | object | R |
| In | limit | PositiveInt | R |
| In | weight_version | string | R |
| In | formula_version | string | R |
| Out | recommendation 결과 6개 목록 | RecommendationResult | R |

RegionScore 필드: region_id(AdminDongId), region_name(string), total_score(Score 또는 null),
scores(DimensionScores: housing/commute/life 각각 Score 또는 null), upper_weights(Upper 또는 null),
within_budget(bool 또는 null), commute_condition_status(enum), monthly_rent_q2_won(number 또는 null),
sample_count(Count 또는 null), sample_scope(string 또는 null), price_sample_rent_filtered(bool 또는 null).
RankedRegion은 rank(양의 정수)를 추가하고 모든 차원/종합 점수, WITHIN 통근, 사용 상위 가중치를 요구한다.
`RegionScore.from_component_results`는 실제 계산된 H/C/F 및 가격 근거를 전달하는 함수다.
C/F 출력에 지역 ID가 없는 기존 계약을 유지하므로 호출자는 같은 지역의 Tool 요청과 응답을 묶어 전달해야 한다.

### 리스트 처리
- ranked_all: 모든 정상 평가 지역의 종합 순위. 종합 점수 내림차순, 연속 순위 1..N.
- default_list: ranked_all 상위 limit개. 예산 초과 포함 가능.
- within_budget_list: ranked_all 중 within_budget=true인 상위 limit개(기본 전체 순위 유지).
- low_cost_list: 사용자 요청 없으면 null, 요청했으나 대상 없으면 []. 지역 월세 중앙값 오름차순.
- unscored_regions: 평가 불가(UNKNOWN 또는 H/C/F 결측) 지역. region_id와 비공백 reason 필수.
- excluded_regions: 조건 초과 지역(EXCEEDS) 등. region_id와 비공백 reason 필수.
- ranked/unscored/excluded는 서로 겹치지 않는다. rank Tool 입력 행정동을 모두 반영해야 한다.
  S-T01 자체 제외 동은 Agent 단계에서 병합하고 check_candidate_coverage()로 대조한다.
- 저가 목록은 정상 순위에 포함된 지역의 비교 가능한 가격 근거를 재사용하도록 이번 계약에서 구체화했다.
  다른 가격 목록 후보 집합을 쓰거나 자체 순위 번호를 부여할 필요가 생기면 Backend 협의 필요.

LowCostRegion 최소 계약: region_id, region_name, monthly_rent_q2_won(유한 비음수),
sample_count(양의 정수), sample_scope(문자열), within_budget(bool 또는 null), total_score(Score).
기본 전체 순위와 저가 배열 순서는 별개이다. 해당 source의 price_sample_rent_filtered=false 필수,
Q2/표본 수/표본 범위 및 종합 점수와 일치해야 한다.
저가 목록 상한 초과 지역 허용 정책, 최저 표본 건수, 가격 비교 가능 여부의 실제 DB 검증, 동점 규칙은
후속 정책/Engine에서 확정한다. 검증 함수는 임의의 정책을 생성하지 않고 목록 순서, 요청 여부 및 limit만 검증한다.

`check_result`는 입력과 목록의 데이터 일치, 전체 분류의 완전성, 점수와 가중합 S=wH*H+wC*C+wF*F,
기본/예산 충족 목록의 상위 limit개, 저가 요청 및 list limit을 확인한다.
동점 정렬의 세부 기준은 새로운 정책으로 고정하지 않는다. 새로 점수나 순위를 만들어 반환하는 엔진은 구현하지 않는다.
모든 check_* 메서드는 명시적으로 호출해야 한다.

## 8. 테스트 및 범위

```bash
cd ai
uv run pytest tests/test_r3_contracts.py -q
uv run pytest -q
```

신규 76개 통과. 이전 작업 환경 604개 + 신규 76개 = 680개 통과.
사용자 로컬 #237 검증 617개와 동일한 파일 기준이라면 693개 예상(실제 로컬 결과 사용).
기존 테스트 파일은 변경하지 않았다.

테스트는 mock 스냅샷, R2 가중치/버전, #235 대표점 및 통근 결과, 가격 결측·표본 수,
시설 0점과 null 차이, 가중합, 개별 목록의 차이 및 분류 완전성, DTO/ToolResult JSON round trip을 검증한다.
실제 성능·정확도·DB/API·LLM·통합 사용자 흐름은 후속 작업이다.
