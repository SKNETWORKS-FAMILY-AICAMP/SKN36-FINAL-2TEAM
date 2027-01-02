# #237 R2 생활 유형 분류 및 가중치 적용 Agent 입출력 계약

기준: 추천 챗봇 통합 입출력 명세서 V3.1 pp.6, 19–22, 33, 35, 37–38.
선행 #193, #233, #235, #236. 실제 LLM/학습, 가중치 생성 Engine, 저장/상태 전환 및 API 구현은 후속 작업.

## 1. 변경 범위

- `ai/app/schemas/recommendation/agents.py`: R2 Agent Context 투영 및 입출력 검증.
- `ai/app/schemas/recommendation/tools.py`: R2-T01 추론 DTO 및 R2-T02 검증 결과 통합, Tool registry 정리.
- `ai/tests/test_recommendation_contracts.py`: V3.1 서비스 Tool 개수(18→17) 및 R2-T02 응답 fixture 수정. 독립 R2-T03의 registry 기반 테스트 2개 제거.
- `ai/tests/test_r2_contracts.py`: 신규 R2 테스트 133개.
- 이 문서는 저장소 루트 `docs/`.

공통 Context, 기존 10개 LifestyleType DB 코드, #193의 WeightPresets/Upper/AmenityGroupCatalog, 설정 YAML,
R0/R1/R3/R4 및 공간 DTO는 변경하지 않는다.
V3.1 문서의 TYPE_01~10은 연동 제안 코드이며 실제 DTO 계약은 기존 DB 코드 유지
(`growth, health, convenience, leisure, food, pet, vehicle, balanced, home, rest`).
별칭 변환이 필요한 경우 Backend/model adapter에서 명시적으로 수행한다. 현재 승인 코드 외의 입력은 거절한다.

## 2. R2 Agent

R=필수 nonnull, N=필수 nullable, C=조건부, O=생략 가능.

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| Input | messages | Message[] | R |
| Input | lifestyle_keywords | string[] | R |
| Input | evidence_message_ids | string[] | R |
| Input | priority_order | PriorityOrder (3개) 또는 null | C |
| Input | final_lifestyle_type | LifestyleType 또는 null | C |
| Output | inferred_lifestyle_type | LifestyleType | N |
| Output | rationale | string | N |
| Output | description | string | N |
| Output | upper_weights | Upper | N |
| Output | infra_group_weights | GroupWeights | N |
| Output | facility_weights | FacilityWeights | N |
| Output | recommendation_ready | bool | R |
| Output | inference_method | InferenceMethod | N |
| Output | model_id | string | N |
| Output | model_version | string | N |
| Output | prompt_version | string | N |

`LifestyleAgentInput.from_contexts(lifestyle=..., priority=...)`는 확인된 순위/유형만 투영한다.
분류 단계에서는 두 조건이 없어도 된다. 사용자 확정 없이 추천 준비 상태가 되어서는 안 된다.
최초 AI 추론 타입과 rationale 및 원본 분류 metadata는 보존하고, 사용자가 다른 유형을 선택한 경우
그 확정 유형의 프리셋을 사용한다. description은 최종 유형에 맞게 설명을 생성할 수 있다.
실제 설명 생성과 초기 설명 저장(원본 T01 결과 참조)은 후속 실행 계층의 책임이다.
수동 선택으로 최초 추론이 없는 경우 추론 메타는 null이고 최종 유형 설명은 제공할 수 있다.

`LifestyleAgentOutput.check_against(request, classification=..., weight_request=..., weight_result=...)`:
- 초기 분류 유형/근거/모델 버전/추론 방법이 원본 분류 결과와 일치해야 한다.
- 사용자가 유형을 변경하지 않았다면 원본 description을 유지한다.
- recommendation_ready=true이면 최종 확정 유형과 순위, 검증 완료한 T02 결과가 있어야 한다.
- T02의 요청 순위/유형 및 결과 가중치가 Agent 입출력과 일치해야 한다.
- Agent에는 V3.1의 기존 필드만 사용하므로 weight_version과 검증 오류는 T02 결과/서버 스냅샷에서 관리한다.
- 설명의 실제 의미 정확성, 확정 버전의 재조회, 현재 스냅샷의 유효 여부는 런타임에서 추가 검증한다.

## 3. R2-T01 classify_lifestyle_type

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| Input | messages | Message[] | R |
| Input | lifestyle_keywords | string[] | R |
| Input | evidence_message_ids | string[] | R |
| Output | inferred_lifestyle_type | LifestyleType | R |
| Output | rationale | string | R |
| Output | description | string | R |
| Output | evidence_message_ids | string[] | R |
| Output | inference_method | PROMPT_BASED / FINE_TUNED | R |
| Output | model_id | string | R |
| Output | model_version | string | R |
| Output | prompt_version | string | N |

`ClassifyLifestyleTypeInput.from_context(lifestyle)`는 원래 사용자 대화/키워드/근거 ID를 투영한다.
`ClassifyLifestyleTypeOutput.check_against(request)`는 실제 요청에 포함된 사용자 발화 및 비공백 근거를 확인한다.
중복 메시지/근거 ID, 존재하지 않는 ID 및 assistant 발화를 근거로 사용하는 것은 거절한다.
분류 코드 단일 값, 비공백 설명/모델 메타를 강제한다. PROMPT_BASED는 prompt_version 필수,
FINE_TUNED는 프롬프트를 사용하지 않을 경우 null 허용.
출력 근거 ID는 입력 메시지 중 실제 사용자 발화여야 하며, 추출 키워드의 근거 ID와 반드시 동일할 필요는 없다.
의미적 근거 적절성과 분류 모델 정확도는 추론 평가에서 검증한다.

수집 중에는 빈 배열 허용. 정상 추론 결과는 실제 사용자 근거를 요구한다.
정보 부족 시 `ToolResult[ClassifyLifestyleTypeOutput](status="NEEDS_INPUT", data=None, ...)` 등 공통 envelope 사용;
임의의 유형으로 자동 대체하지 않는다. 추가 대화, 재시도, 수동 선택, 저장 및 학습은 후속 작업.

## 4. R2-T02 suggest_weights

| 방향 | 필드 | 타입 | 필수 |
|---|---|---|---|
| Input | priority_order | PriorityOrder | R |
| Input | final_lifestyle_type | LifestyleType | R |
| Input | priority_confirmed | bool | R |
| Input | lifestyle_confirmed | bool | R |
| Input | weight_rule_version | string | R |
| Input | preset_version | string | R |
| Input | facility_catalog_version | string | R |
| Output | upper_weights | Upper 또는 null | C |
| Output | infra_group_weights | GroupWeights 또는 null | C |
| Output | facility_weights | FacilityWeights | N |
| Output | weight_rule_version | string | R |
| Output | preset_version | string | R |
| Output | facility_catalog_version | string | R |
| Output | is_valid | bool | R |
| Output | recommendation_ready | bool | R |
| Output | validation_errors | string[] | R |
| Output | weight_version | string 또는 null | C |

`SuggestWeightsInput.from_contexts(priority=..., lifestyle=..., presets=..., catalog=...)`:
순위/최종 생활 유형/확인 플래그와 서버 승인 설정 버전을 그대로 전달.
최종 유형 미선택 시 요청 생성 불가. 미확인 플래그 false는 허용하지만 성공/추천 준비 주장은 허용하지 않는다.

기존 `SuggestWeightsOutput`에 `ValidateWeightsOutput`의 내부 검증 결과 4개 필드를 통합한다.
성공: is_valid=true, recommendation_ready=true, validation_errors=[], weight_version=확정값,
상위/그룹 가중치 필수, 시설 가중치는 필요한 경우만 제공.
차단: recommendation_ready=false, 사유 목록 필수, weight_version=null,
상위/그룹/시설 가중치 모두 null (미검증 가중치를 확정 값처럼 전달하지 않는다).
수치 자체가 유효하더라도 사용자 미확정이면 is_valid=true, recommendation_ready=false 가능.

`SuggestWeightsOutput.check_against(request, presets=..., catalog=..., snapshot_confirmed=..., expected_weight_version=...)`
정상 성공을 주장하는 결과에 대해:
1. 입력 스냅샷, 순위, 생활 유형 확인 완료.
2. 요청 및 응답 규칙/프리셋/카탈로그 버전이 모두 서버 승인 버전과 동일.
3. 외부에서 기대 weight_version을 제공한 경우 정확히 일치.
4. 상위 가중치는 확정 순위별 0.50/0.30/0.20. 단순 비율 집합이 아니라 순서와도 일치.
5. 하위 그룹 가중치는 최종 유형의 승인 YAML 프리셋(7개 그룹) 값과 동일(기존 절대 허용오차 1e-6).
6. 시설 가중치를 제공할 경우 활성 시설 코드만 정확히 포함하고 각 시설은 해당 그룹의 승인값 / 활성 시설 수.
   현재 카탈로그는 14개 활성 시설, SHOPPING 비활성. 균형형은 1/7 의미 유지.
7. 기존 GroupWeights / FacilityWeights / Upper 검증으로 유한, 범위, 합계 및 고정 비율 확인.

상기 검증은 호출된 결과를 대조할 뿐 가중치를 생성하거나 실패 상태를 저장하지 않는다.
실패 시 실행 계층에서 예외를 처리하고 차단 응답을 반환해야 한다.
최종 확정 상태 및 weight_version 생성/재사용 검증은 Backend/Engine 담당.
이번 이슈는 신규 weight_version 생성 규칙을 결정하지 않는다.

## 5. Registry 변경 및 호환성

`TOOL_CONTRACTS`에서 R2-T03만 제거한다.
R2의 공개 서비스 계약은 R2-T01/R2-T02 두 개, 전체 17개.
기존 `ValidateWeightsInput` / `ValidateWeightsOutput` 클래스는 import 호환 및 내부 검증 DTO로 유지하되,
독립 Tool로 등록하지 않는다. `SuggestWeightsOutput`은 V3.1의 필수 검증 필드가 추가된 계약이므로
기존 초안 응답(검증 필드 없음)은 더 이상 허용하지 않는다. Backend/Frontend에서 새 응답 스키마를 적용한다.
실제 실행 API를 추가하지 않는다.

## 6. 데이터 전달 흐름

R0/Backend 생활 대화 → R2-T01 추론 → 최초 유형/설명/근거 표시 → 사용자 확인 또는 수정 →
Backend 최종 유형·순위 확정 → R2-T02 고정 프리셋 적용 및 내부 검증 → 검증 완료 가중치와 버전 저장 →
R3 추천 실행 조건 확인.

예시 (이미 계산된 mock Tool 결과를 검증하는 코드):

```python
from app.core.config import load_amenity_catalog, load_weight_presets
from app.schemas.recommendation.tools import SuggestWeightsInput, SuggestWeightsOutput
from app.schemas.recommendation.agents import LifestyleAgentInput

presets, catalog = load_weight_presets(), load_amenity_catalog()
agent_request = LifestyleAgentInput.from_contexts(lifestyle=lifestyle, priority=priority)
weight_request = SuggestWeightsInput.from_contexts(
    priority=priority, lifestyle=lifestyle, presets=presets, catalog=catalog,
)
# raw_result는 향후 Engine의 출력. 이슈 범위에서 산출하지 않는다.
result = SuggestWeightsOutput.model_validate(raw_result)
result.check_against(weight_request, presets=presets, catalog=catalog,
                     snapshot_confirmed=confirmed_snapshot, expected_weight_version=expected_version)
# 정상 성공 여부를 확인한 후 Backend 저장 및 R3 호출.
```

모든 check_against()는 명시 호출이 필요하다. DTO 생성만으로 서버 설정과의 대조가 자동 실행되지 않는다.
R2는 순위/최종 유형을 스스로 확정하지 않고 상태 변경, 모델 학습, 가중치 산출 Engine을 구현하지 않는다.

## 7. 테스트

```bash
cd ai
uv run pytest tests/test_r2_contracts.py -q
uv run pytest -q
```

신규 133개 통과. 기존 473개 중 R2-T03 독립 registry 관련 2개를 제거하여 남은 471개와 함께 604개 통과.
6개 순위 순열 × 10개 승인 유형의 60개 조합, 프롬프트/파인튜닝 공통 출력, 발화 근거,
미확정/버전 불일치/잘못된 비율 및 시설 코드, 실패 응답 차단, 사용자 유형 변경, JSON round-trip을 검증한다.
실제 LLM 정확도, 사용자 확인 트랜잭션, DB 저장, Tool 실행 및 추천 성능은 검증 범위 밖이다.
