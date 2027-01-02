# Issue #235 — 공용 공간 분석 Tool 데이터 계약

## 기준 및 범위

- 추천 챗봇 통합 입출력 명세서 V3.1 p.16–18, 이후 사용자 조건 간소화 및 사전 필터링 보류 결정.
- 기준 코드: 기존 #193/#233 + ai_v3_1_overwrite.zip.
- 기존 spatial.py 초안을 확장한다. 다른 Agent, Tool registry, WorkflowState, Backend API는 변경하지 않는다.
- 실행 코드, DB 조회, 교통 API, 알고리즘 비교, 사전 군집화, 캐시 구현은 후속 이슈 범위이다.
- 신규/수정 파일: ai/app/schemas/recommendation/spatial.py, ai/tests/test_spatial_contracts.py, docs/spatial_tool_contracts.md.

## 실행 연결

S-T01 후보 행정동 조회 → S-T02 행정동별 대표점 → S-T03 대표점별 실제 통근 지표
→ R1 시장 비교 / R3 추천 점수 및 통근 조건 판정.

초기 S-T01은 서울 427개 행정동을 기본 대상으로 반환하며 통근/가격 사전 필터를 하지 않는다.
427은 현재 버전의 데이터 기준이지 스키마 고정 개수는 아니다. 데이터 누락 등 제외 사유를 기록할 수 있으며,
향후 사전 필터링 여부는 별도 실험에서 결정한다. 실제 최대 통근 시간 초과 및 평가 불가 지역의 처리 기준은
S-T03 결과를 이용해 R1/R3에서 적용한다.

## 공통 규격

- 기존 BaseSchema, Coordinate, CommuteSettings, AdminDongId, Count, Won, Minutes, Weight 및 공통 Enum을 재사용.
- R: 키와 유효 값 필수. N: 키 필수, null 허용. O: 생략 가능. C: 모드/조건에 따른 필요값.
- 기존 RegionId는 일반 문자열이지만 공간 Tool은 #193 AdminDongId(10자리 숫자 문자열)을 사용한다.
  DB의 실제 코드 존재 여부와 공간 경계 검증은 DB/Engine에서 검증한다.
- 0과 null 구분. KRW 정수, 시간 분, 좌표 WGS84. 대표점 비중 합 1(허용오차 1e-6).
- 기존 RecommendationToolResult[T] envelope 사용 가능. 기존 tools.TOOL_CONTRACTS와 별도로
  SPATIAL_TOOL_CONTRACTS는 이 이슈 3개 계약만 표시하는 참조 매핑이며 Tool 실행 등록이 아니다.

## S-T01 select_candidate_regions

| 방향 | 필드 | 타입 및 필요 여부 |
|---|---|---|
| 입력 | target_scope | string R (예: SEOUL, 서버 승인 범위) |
| 입력 | execution_mode | MARKET_COMPARISON / RECOMMENDATION R |
| 입력 | data_version | string R |
| 출력 | candidate_region_ids | AdminDongId[] R |
| 출력 | candidate_count | integer R |
| 출력 | excluded_regions | ExcludedRegion[] R |
| 출력 | scope_status | COMPLETE / PARTIAL / UNKNOWN R |

ExcludedRegion: region_id, reason (비어 있지 않은 문자열). 내부 제안 하위 계약으로 정확한 사유 코드 집합은 연동 시 확정.
후보 수 일치, 중복 금지, 후보/제외 목록 상호 배타성을 검증한다.
희망 지역, 월세, 통근 시간, 사전 필터 활성화 여부를 사용자 입력으로 받지 않는다.

## S-T02 generate_representative_points

| 방향 | 필드 | 타입 및 필요 여부 |
|---|---|---|
| 입력 | region_id | AdminDongId R |
| 입력 | housing_types | string[] R, 비어 있거나 중복 불가 |
| 입력 | max_deposit_won | integer C, 현재 미확정값 null/생략 가능 |
| 입력 | min_area_sqm, max_area_sqm | number N |
| 입력 | desired_rent_won | integer C, 시장 모드 null/생략 |
| 입력 | execution_mode | enum R |
| 입력 | method_config | JSON object R, 서버 승인 설정 |
| 입력 | data_version | string R |
| 출력 | region_id | AdminDongId R |
| 출력 | points | Point[] R, 개수 가변 |
| 출력 | matching_trade_count | integer R |
| 출력 | point_status | OK / INSUFFICIENT / UNKNOWN R |
| 출력 | condition_key, method_version | string R |
| 출력 | warnings | string[] R |

Point: point_id:string R, point_no:positive integer R(1부터 연속), latitude/longitude:number R,
weight:number R(0~1), source_trade_count:integer N.
표본 비중과 사용자 우선순위 50/30/20은 다른 값이다. 소군집 K, 최종 K, 격자 크기 등을 고정하지 않는다.
OK에는 점이 필요하며 UNKNOWN에는 점이 없어야 한다. INSUFFICIENT는 빈 목록 또는 후속 승인된 대체점 표현에 사용 가능.
개별 point의 source_trade_count는 확인된 매칭 거래 수를 넘지 않는다. 원본 거래 중복/대체점 산정은 Engine 구체 계약에서 확인한다.

시장 모드에는 사용자 희망 월세 및 계산된 월세 상한이 거래 필터로 들어가지 않는다.
from_context는 시장 모드에서 desired_rent_won을 null로 투영한다. method_config에서는 알려진 월세 상한 키도 거부한다.
단, 임의 JSON 설정에 대한 방어 검증일 뿐 실제 시장 표본이 월세에 의해 제한되지 않았음을 증명하지는 않는다.
후속 Engine 테스트에서 월세만 바꿨을 때 동일 거래 ID, 대표점, 통근 평가 범위, Q1~Q3가 유지되는지 확인한다.
추천 모드에서 희망 월세를 실제 거래 필터에 반영할지는 승인된 알고리즘/추천 정책에 따른다.

condition_key는 호출자가 조건 및 모드 구분과 입력 버전을 고려하여 생성하며 method_version은 선정된 방식의 판본이다.
캐시 키의 생성/검증, 표본 조건 및 데이터 버전 일치 여부는 후속 구현이다.

## S-T03 calculate_commute_metrics

| 방향 | 필드 | 타입 및 필요 여부 |
|---|---|---|
| 입력 | region_id | AdminDongId R |
| 입력 | points | Point[] R, 1개 이상 |
| 입력 | destination | 기존 Coordinate R |
| 입력 | departure_local | HH:MM string R, 서버 설정 |
| 입력 | routing_mode | string R, 승인 경로 모드 |
| 입력 | network_version | string R |
| 입력 | fare_rule_version | string C (요금 계산 시 필요 여부는 연동 계약에서 확인) |
| 출력 | region_id | AdminDongId R |
| 출력 | point_results | CommutePointResult[] R |
| 출력 | average_minutes, min_minutes, max_minutes | number N |
| 출력 | average_fare_won, average_transfers | number N |
| 출력 | coverage_ratio | number R, 정상 경로 확보 대표점 비중 |
| 출력 | commute_data_status | OK / PARTIAL / UNKNOWN R |
| 출력 | network_version | string R |

CommutePointResult: point_id:string R, duration_minutes:number N, fare_won:integer N,
transfer_count:integer N, route_status:string R.
내부 성공 상태는 기존 OK, 그 외 경로 상태는 실패/미평가로 취급해 null을 유지한다.
외부 API 상태 코드는 Adapter에서 내부 상태로 변환하고 정확한 실패 Enum은 연동 시 결정한다.
성공한 경로의 요금/환승값은 미확인 시 null 허용. 정상 경로가 없거나 가중 커버리지가 0이면 UNKNOWN 및 집계값 null.
OK는 전체 route coverage를 요구한다. PARTIAL은 일부 경로/정보 확보 상태로, 최종 추천 eligibility와 구별.
통근 허용 시간이나 요금/환승의 사용자 상한을 경로 API 입력에 추가하지 않는다.
출발 시각은 기존 CommuteSettings에서 받으며 사용자 질문 대상이 아니다.
교통비 편도/왕복/월 기준 및 통근 시간 집계/판정 기준은 후속 Engine/API 이슈에서 확정.
최소 커버리지(현재 설정 파일의 개발값) 미달 시 평가 불가 정책은 R1/R3에서 적용하고 실제 통근 초과와 구분한다.

## Tool 간 참조 검증 및 사용법

각 DTO의 단일 객체 검증은 Pydantic이 자동 수행한다. 아래 교차 객체 검사는 Backend/Tool 호출부가 명시적으로 호출해야 한다.

```python
from app.schemas.recommendation.spatial import (
    GenerateRepresentativePointsInput, CalculateCommuteMetricsInput
)
# candidates, housing, commute, settings, rep_result, metrics는 검증된 DTO
point_request = GenerateRepresentativePointsInput.from_context(
    region_id=candidates.candidate_region_ids[0],
    housing=housing, execution_mode="MARKET_COMPARISON",
    method_config={}, data_version="trade-v1",
)
point_request.check_against_candidates(candidates)
# Tool 실행 후:
rep_result.check_against(point_request)
route_request = CalculateCommuteMetricsInput.from_representative_points(
    representative=rep_result, commute=commute, settings=settings,
    routing_mode="transit", network_version="network-v1",
)
# Tool 실행 후:
metrics.check_against(route_request)
```

교차 검증은 후보 지역 포함 여부, 응답 행정동 일치, 요청/응답 대표점 ID 일치,
교통 버전 일치 및 성공 경로 대표점의 가중 비중과 coverage_ratio 일치를 확인한다.
후보 결과와 입력 데이터 버전/모드의 실행 추적은 호출부에서 보존해야 한다.
이 예시에는 실제 Tool 실행/DB/API/군집화가 포함되지 않는다.

## 테스트

프로젝트 루트 기준:
```bash
cd ai
uv run pytest tests/test_spatial_contracts.py -q
uv run pytest -q
```

기존 ai_v3_1_overwrite.zip에 포함된 다른 Agent와 독립 가중치 검증 Tool 초안 등은 #235에서 변경하지 않는다.
전체 Tool 수를 이 모듈에서 변경하지 않으며 R2 통합 등은 해당 후속 이슈에서 처리한다.
