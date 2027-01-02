# #239 R4 추천 설명 및 보고서 생성 Agent 입출력 계약

기준: 추천 챗봇 V3.1, #233/#235/#236/#237/#238 및 최대 허용 통근 시간 단일화 패치.
이번 범위는 내부 Pydantic DTO와 검증/조립 함수만 포함한다. 실제 LLM 호출, Tool 등록·실행, DB 조회, Backend API 변경, PDF 렌더링/저장/전달은 후속 작업이다.

## 1. 호출 순서 및 책임

1. Backend가 현재 revision과 완료된 추천 job의 확정 snapshot을 조회한다.
2. R4 입력(ReportAgentInput)에는 확정 조건, R1 예산/시장/독립 계획, R2 확정 생활 유형, R3 추천 결과 및 정량 근거를 전달한다. R1/R2/R3의 원본 결과와 `check_sources()`로 대조한다.
3. `explanation_request(region_id)`는 R3의 사용자 노출 추천 목록(종합/예산 충족/최저가)의 합집합에 대해서만 R4-T01 요청을 만든다. 동일 행정동은 한 번만 설명한다. 전체 순위에 있더라도 노출 목록 밖의 지역이나 EXCEEDS/UNKNOWN 지역은 추천 설명 대상이 아니다.
4. R4-T01 외부 LLM은 제공된 근거 ID를 사용해 지역별 설명을 작성한다. `ExplainRecommendationOutput.check_against()` 호출로 지역 ID와 허용 근거를 대조한다. 실제 LLM에 전달할 근거 metrics는 Backend가 해당 ID로 조회/투영한다.
5. R4 Agent의 `report_request()`가 R4-T02 요청을 조립한다. R4-T02 `check_current()`는 실제 현재 revision ID와 완료 job ID로 요청을 확인한다. 동시 조건 변경 및 권한 확인은 Backend에서 원자적으로 수행한다.
6. `GenerateReportOutput.from_snapshot()`으로 수치·추천 순위·목록을 원본에서 복사하고, LLM이 생성한 종합 설명과 한계만 추가한다. `check_against()`로 원본 및 버전을 대조한다.
7. `ReportAgentOutput.check_against()` 호출 후 Backend가 구조화 보고서를 렌더링한다. `renderable=False`는 성공 Agent 출력으로 반환하지 않는다. 실패/재시도 상태는 기존 ToolResult/Backend 작업 상태를 사용한다.

자동 model_validator는 객체 내부의 유효성을 검사한다. 서로 다른 요청·응답 간 검증 메서드는 실행 계층에서 **명시적으로 호출해야 한다**. 이 코드 자체는 Snapshot을 승인하거나 작업을 실행하지 않는다.

## 2. 데이터 타입

R = 필수 및 null 불가; N = 필수지만 null 허용; O = 생략 가능(default 포함).
기존 V3.1의 R4 외부 필드명은 유지한다. 이전에 object로만 선언했던 **내부** 구조는 강화했으므로 빈 dict나 임의 JSON은 더 이상 유효하지 않다. Backend 연동팀과 nested JSON 형식을 합의해야 한다.

### R4 — ReportAgentInput

| 필드 | 유형 | 필수 | 내용 |
|---|---|---|---|
| confirmed_input_snapshot | ConfirmedReportInput | R | 현재 확정 snapshot 참조 및 사용자 조건 |
| budget_result | BudgetResult | R | R1 경제성 결과 |
| market_result | MarketResult | N | R1 시장 비교 |
| independence_plan | IndependencePlan | N | 선택 독립 계획 |
| lifestyle_result | ReportLifestyle | R | R2 확정 유형 및 초기 추론 정보 |
| recommendation_result | RecommendationResult | R | R3 최종 추천/제외/미산출 목록 |
| evidence | ReportEvidence[] | R | 허용 근거 |

ConfirmedReportInput: confirmed_input_snapshot_id(Text/R), conditions(ReportConditions/R), priority(ReportPriority/R), finance_context(FinanceProjection/O, null 가능). 원본 개별 소득 및 지원금 항목이나 대화 원문을 추가로 전달하지 않는다.

ReportConditions: housing_context(HousingContext/R), commute_context(CommuteContext/R). 두 조건은 확정되어야 한다. 최대 허용 통근 시간 정책 유지, 희망 통근 시간 제거.

ReportPriority: priority_order(PriorityOrder/R), upper_weights(Upper/R), infra_group_weights(GroupWeights/R), facility_weights(FacilityWeights/O, null 가능). 우선순위별 50/30/20 고정, 7개 인프라 그룹 가중치 검증.

ReportLifestyle: final_lifestyle_type(LifestyleType/R), description(Text/R), inferred_lifestyle_type(LifestyleType/O), rationale(Text/O), user_overridden(bool/O, 기본 false), inference_method(InferenceMethod/O), model_id(Text/O), model_version(Text/O), prompt_version(Text/O). O 필드는 user_overridden을 제외하고 null 가능. 실제 추론이 있으면 근거 및 모델 버전 필수; PROMPT_BASED에는 prompt_version 필수. 사용자 유형 변경 시 초기 추론 이유를 최종 유형 선택 이유인 것처럼 취급하지 않는다. LifestyleContext에서 from_context로 투영한다.

ReportEvidence: 공용 Evidence의 evidence_id, category, source_ref, data_version, metrics, limitations 필드를 유지하며 region_id(AdminDongId/O, null 가능)를 추가. null은 공통 근거, 행정동 근거는 해당 코드로 명시. metrics에 region_id가 있다면 명시 scope와 일치해야 한다. Backend가 근거의 실제 출처, 지역, 수치, 권한을 검증한다.

### R4 — ReportAgentOutput

| 필드 | 유형 | 필수 |
|---|---|---|
| recommendation_summary | Text | R |
| region_explanations | ExplainRecommendationOutput[] | R |
| report_content | ReportContent | R |
| limitations | Text[] | R |

요약/한계가 report_content와 일치하고 지역별 설명 중복이 없어야 한다.

### R4-T01 — ExplainRecommendationInput / Output

| 방향 | 필드 | 유형 | 필수 |
|---|---|---|---|
| In | ranked_item | RankedRegion | R |
| In | priority_order | PriorityOrder | R |
| In | final_lifestyle_type | LifestyleType | R |
| In | evidence_ids | Text[] | R |
| In | conditions | ReportConditions | R |
| Out | region_id | AdminDongId | R |
| Out | summary | Text | R |
| Out | reasons | RecommendationReason[] | R |
| Out | advantages | Text[] | R |
| Out | trade_offs | Text[] | R |
| Out | limitations | Text[] | R |

RecommendationReason: category(Text/R), description(Text/R), evidence_ids(Text[]/R, 1개 이상, 중복 금지).
근거가 없으면 이유를 만들어내지 않고 limitations에 부족함을 기록한다. 추천 지역에서만 설명하고 타 지역 근거는 허용하지 않는다. 실거래 기반 월세 통계는 개별 현재 매물 존재를 보장하지 않는다.

### R4-T02 — GenerateReportInput / Output

| 방향 | 필드 | 유형 | 필수 |
|---|---|---|---|
| In | revision_id | Text | R |
| In | job_id | Text | R |
| In | report_snapshot | ReportSnapshot | R |
| In | region_explanations | ExplainRecommendationOutput[] | R |
| In | evidence | ReportEvidence[] | R |
| Out | report_content | ReportContent | R |
| Out | data_versions | ReportVersions | R |
| Out | renderable | StrictBool | R |

ReportSnapshot: ReportAnalysis(R4 입력의 evidence를 제외한 6개 분석 필드) + revision_id + job_id + data_versions. ID가 외부 요청과 동일해야 하고, 현재 완료된 작업의 권한 검증은 Backend 책임이다.
ReportVersions: data_versions(dict[Text,Text]/R), model_versions(dict[Text,Text]/R), formula_version(Text/R), weight_version(Text/R). 버전 맵은 비어 있으면 안 되며, 근거별 data_version은 데이터 버전 맵에 포함되어야 한다. 실제 Backend가 확정한 버전 맵을 전달한다; 표시용 버전을 임의 생성하지 않는다.

### ReportContent

| 필드 | 유형 | 필수 | 원본 |
|---|---|---|---|
| user_summary | ConfirmedReportInput | R | 확정 조건 |
| financial_analysis | BudgetResult | R | R1 |
| market_comparison | MarketResult | N | R1 |
| independence_plan | IndependencePlan | N | R1 |
| lifestyle_analysis | ReportLifestyle | R | R2 |
| priority_analysis | ReportPriority | R | 확정 우선순위/가중치 |
| recommended_regions | RankedRegion[] | R | 노출 3개 목록 합집합, 종합 순위순 |
| region_comparison | ReportRegionComparison | R | R3 목록/제외/미산출 + R4-T01 지역 설명 그대로 |
| overall_recommendation | Text | R | LLM 종합 서술 |
| limitations | Text[] | R | 근거 및 지역별 한계 보존 |
| data_sources | ReportEvidenceSource[] | R | 근거 출처 및 버전 |

ReportRegionComparison: default_list(RankedRegion[]), within_budget_list(RankedRegion[]), low_cost_list(LowCostRegion[]/N), unscored_regions(JsonObject[]), excluded_regions(JsonObject[]), region_explanations(ExplainRecommendationOutput[]). 원래 순서와 값 및 R4-T01 지역 설명 유지. 최저가 목록 미요청(null)과 요청했지만 결과가 없음([])을 구분한다.
ReportEvidenceSource: ReportEvidence에서 metrics만 제외한 출처/버전/한계 필드. region_id는 nullable이며 출력에서 필수.

## 3. 사용 예시(실행 계층에서 호출)

```python
# agent_input: ReportAgentInput, r1_output, lifestyle_context, r3_request, r3_result,
# versions: ReportVersions, revision_id, completed_job_id 는 Backend가 제공.
agent_input.check_sources(r1=r1_output, lifestyle=lifestyle_context,
                          r3_request=r3_request, r3_result=r3_result)

# each selected region:
explain_input = agent_input.explanation_request(region_id)
# explain_output = 실제 R4-T01 LLM 실행 결과 (후속 구현)
explain_output.check_against(explain_input)

report_request = agent_input.report_request(
    revision_id=revision_id, job_id=completed_job_id, versions=versions,
    region_explanations=validated_explanations,
)
report_request.check_current(current_revision_id=revision_id,
                             completed_job_id=completed_job_id)

report_output = GenerateReportOutput.from_snapshot(
    report_request,
    overall_recommendation=generated_summary,
    limitations=verified_limitations,
    renderable=True,  # 실제 렌더 준비 상태는 실행 계층에서 결정
)
report_output.check_against(report_request)

agent_output = ReportAgentOutput(
    recommendation_summary=report_output.report_content.overall_recommendation,
    region_explanations=validated_explanations,
    report_content=report_output.report_content,
    limitations=report_output.report_content.limitations,
)
agent_output.check_against(agent_input, report_request=report_request,
                           report_result=report_output)
```

## 4. 검증·예외 정책

- 추천 지역 불일치, 근거 ID 누락/중복/타 지역 참조, 임의 금액 변경, 원본 점수/순위/목록 변경, 버전 불일치 및 구 snapshot을 오류 처리한다.
- 구조화 수치에는 LLM이 새 값을 쓰지 않도록 복사 경로 사용. 원본에 null인 선택 결과는 null로 유지. 0과 null을 바꾸지 않음.
- 설명 없는 지역, 근거 미확인, 시장 비교 미산출, 추천 미산출 등은 분석 한계에 기록. 근거 및 지역별 한계는 보고서에 그대로 보존.
- 자유 서술(요약, 장점, 단점, 이유 텍스트)에 숨어 있는 허위 숫자·과장 및 근거의 의미적 일치 여부는 본 스키마만으로 검증할 수 없다. 실제 LLM 구현에서 구조화 수치의 결정론적 렌더링, 프롬프트 제한, 서술 검증 및 평가 데이터를 추가한다.
- Backend의 현재 revision/완료 job/권한 검증과 실제 렌더 가능 여부는 이 계약을 통과한다고 자동 보장되지 않는다.
- 최대 허용 통근 시간 단일화와 인프라 결측 처리 정책 변경 없음. 미확인 지역을 추천 목록에 추가하지 않는다. 인프라 그룹 내 일부 시설 점수 결측 개선 검토는 max_commute_only_policy.md의 후속 사항 유지.
- 서비스 Agent 5개, Tool id 17개 유지. R4 전문 Tool은 R4-T01, R4-T02 두 개.

## 5. 테스트

기존 #238 + 최대 통근 시간 패치 테스트 686개, 신규 R4 검증 36개, 합계 722개 통과(라이브러리 deprecation 경고 2개). 사용자의 실제 로컬 저장소에 있는 추가 테스트와 Backend/Frontend 통합 테스트는 별도 실행 필요.
