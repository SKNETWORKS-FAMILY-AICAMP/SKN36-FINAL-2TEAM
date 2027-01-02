# Issue #233 — 추천 챗봇 공통 Context 및 데이터 계약 (V3.1)

## 적용 범위
기존 #193의 app/core/types.py, enums.py, app/schemas/common.py, conditions.py,
finance.py, message.py, weights.py, 설정 YAML 및 API 계약을 그대로 활용한다.
본 이슈는 신규 파일만 추가한다. R0, WorkflowState, 공용 대화 Tool, 공간 Tool,
R1~R4 Request/Response, 실제 계산/추천, LLM 호출은 구현하지 않는다.

| 파일 | 책임 |
|---|---|
| app/schemas/recommendation/__init__.py | 신규 계약 패키지 |
| app/schemas/recommendation/contexts.py | Finance/Housing/Commute/Priority/Lifestyle/Analysis/UserContext |
| app/schemas/recommendation/shared.py | 공통 타입/Enum, Action, Evidence, 확장 응답 envelope |
| app/schemas/recommendation/results.py | AnalysisContext에 필요한 BudgetResult, MarketResult, IndependencePlan, RecommendationResult 및 RegionScore 계열 |
| app/schemas/recommendation/adapters.py | 기존 FinanceSnapshot, FinalConditions, WeightSnapshot 변환 |
| tests/test_recommendation_contexts.py | 신규 테스트 |

## 데이터 계약
- 명세 p.4–7: Context 7개. 필요한 필드만 각 Agent에 전달. UserContext는 부분 수집 가능하며 Backend가 원본 및 revision을 관리한다.
- R: 키 및 값 필수, N: 키 필수/값 null 허용, O: 키 생략 가능, C: 소비자 실행 시 조건부 필수.
- 예: FinanceContext의 monthly_income_won은 필수, monthly_support_won은 키 필수이며 null 가능.
  0은 확인된 실제 값, null은 미확인 값. UserContext의 개별 Context는 필요에 따라 생략 가능.
- 금액 원화 정수, 통근 분, 좌표 WGS84, 평가 점수 0–100, 가중치 0–1.
  시장 사분위수 등 통계값은 명세에 따라 실수 허용.
- 확인된 월소득+외부 정기 지원, 자산+일시 지원의 합은 검증만 수행; Backend가 합산한다.
- 월세 계산 상한과 희망 월세를 분리한다. 시장 부족(SHORT)과 개인 독립 불가를 동일시하지 않는다.
- 상위 우선순위 3개 각 1회, 50/30/20 고정. 확인된 순서와 저장 상위 가중치 불일치 거부.
  하위 7개 그룹 및 시설 가중치의 합계를 검사한다. 승인 프리셋, 활성 시설 코드, 그룹 내 균등 배분과
  추천 실행 게이트(weight_version, recommendation_ready) 검증은 R2 후속 이슈에서 구현한다.
- 생활 유형 10개 기존 Enum을 재사용. PROMPT_BASED/FINE_TUNED 모두 동일 Context.
  추론 근거 ID는 실제 전달된 사용자 메시지여야 한다. 모델/프롬프트 버전 관리 필드는 명세 제안에 따라 저장하며 Backend 연동 전에 확인한다.
- RegionScore의 monthly_rent_q2_won/sample_count는 V3.1 p.27 조건부 필드.
  통근 초과·평가 불가 지역은 정상 순위에 들어갈 수 없다. 추가 저가 목록의 조건별 필드 검사 및 정렬은 R3 후속 구현.
- RuntimeContext, ToolError, ToolMeta, ToolResult는 기존 DTO를 재사용한다.
  RecommendationToolResult[T]는 기존 envelope를 상속하고 execution_time_ms(선택)를 포함한 내부 메타를 추가한다.
  외부 API 응답을 교체하지 않는다.
- Action의 key/label은 내부 버튼 계약. 사용자 선택 처리 및 상태 전이는 Supervisor가 담당한다.
- 교통비 편도/왕복/월 기준 및 출발시각 포맷은 미합의로 보존하고 경로 Tool 실행 계약에서 결정한다.
- 지역 식별자는 명세 string으로 유지하며 실제 DB 행정동 정합성은 공간 조회에서 검증한다.
- 실제 프론트엔드/백엔드 운영 API 정합성, 인증/저장, 모델 연동 검증은 별도이다.

## 적용 예시

```python
from app.schemas.recommendation.contexts import UserContext, PriorityContext

context = UserContext(
    context_version=0,
    priority=PriorityContext(
        priority_order=["housing", "commute", "life"],
        priority_confirmed=True,
    ),
)
assert context.finance is None
assert UserContext.model_validate_json(context.model_dump_json()) == context
```

## Adapter 유의 사항
- to_legacy_finance: 확인된 Backend 합계만 전달. 합계가 없으면 오류 또는 null 상태 유지.
- from_legacy_finance: 기존 소득·자산은 총합이므로 구성 항목을 추측하지 않는다.
  별도 확인한 소득, 지원, 자산 구성값을 전달해야 하며 희망 주거 조건은 원본에서 별도 관리한다.
- from_legacy_conditions: R_max/D_max가 최종 선택 사용자 조건이라는 전제에서만 변환한다.
  기존 최대 통근 시간을 희망 통근 시간으로 복제하지 않는다. 목적지 이름은 호출자가 전달한다.
  기존 schema가 표현하지 않는 선호/분석 정보는 별도 보존한다.
- with_legacy_weights: ready인 구조화된 snapshot만 신규 AnalysisContext 복사본에 반영한다.
  이전 시설 가중치와 추천 결과는 복사본에서 제거하며 원본을 변경하지 않는다.
  snapshot의 버전 provenance는 호출자가 보존하고 R2의 실행 게이트에서 대조해야 한다.
- 외부 API를 교체하지 않으며, Adapter는 DB 저장이나 workflow 전이를 수행하지 않는다.

## 테스트
레포지토리 루트에 ZIP의 ai/ 하위 신규 파일만 합친 후:
```bash
cd ai
uv run pytest tests/test_recommendation_contexts.py -q
uv run pytest -q
```

이전 Phase 2 전체 ZIP은 아직 적용하지 않는다. 신규 전문 Agent/Tool 계약은 후속 이슈에서만 추가한다.
