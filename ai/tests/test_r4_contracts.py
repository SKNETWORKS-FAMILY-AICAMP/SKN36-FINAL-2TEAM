"""#239: verified report contracts, not actual LLM/PDF rendering."""
from copy import deepcopy
import pytest
from pydantic import ValidationError
from app.schemas.recommendation.agents import (
    ReportAgentInput, ReportAgentOutput, BudgetAgentOutput, RecommendationAgentInput,
)
from app.schemas.recommendation.contexts import LifestyleContext
from app.schemas.recommendation.results import RecommendationResult
from app.schemas.recommendation.tools import (
    ExplainRecommendationInput, ExplainRecommendationOutput, GenerateReportInput, GenerateReportOutput,
    ReportContent, ReportEvidence, ReportLifestyle, ReportSnapshot,
)
from test_recommendation_contracts import example_pairs, LIFESTYLE
from test_r3_contracts import pair, price, recommendation, ranked, region


@pytest.fixture
def agent():
    return ReportAgentInput(**example_pairs()["R4"][0])


@pytest.fixture
def versions():
    return GenerateReportInput(**example_pairs()["R4-T02"][0]).report_snapshot.data_versions


def explanations(agent):
    selected = agent.recommendation_result.default_list + agent.recommendation_result.within_budget_list
    ids = {item.region_id for item in selected}
    ids.update(item.region_id for item in agent.recommendation_result.low_cost_list or [])
    result = []
    for item in agent.recommendation_result.ranked_all:
        if item.region_id not in ids:
            continue
        req = agent.explanation_request(item.region_id)
        reasons = ([dict(category="housing", description="주거비 근거", evidence_ids=req.evidence_ids)]
                   if req.evidence_ids else [])
        output = ExplainRecommendationOutput(region_id=item.region_id, summary="추천", reasons=reasons,
            advantages=[], trade_offs=[], limitations=[] if reasons else ["지역 근거 미확인"])
        output.check_against(req)
        result.append(output)
    return result


def request(agent, versions, **changes):
    return agent.report_request(revision_id="rev1", job_id="job1", versions=versions,
                               region_explanations=explanations(agent), **changes)


def generated(req, limitations=None, renderable=True):
    return GenerateReportOutput.from_snapshot(req, overall_recommendation="추천 요약",
        limitations=limitations or [], renderable=renderable)


def agent_output(req, out):
    return ReportAgentOutput(recommendation_summary=out.report_content.overall_recommendation,
        region_explanations=req.region_explanations, report_content=out.report_content,
        limitations=out.report_content.limitations)


def test_chain_and_roundtrip(agent, versions):
    req = request(agent, versions)
    req.check_current(current_revision_id="rev1", completed_job_id="job1")
    out = generated(req)
    out.check_against(req)
    result = agent_output(req, out)
    result.check_against(agent, report_request=req, report_result=out)
    for obj in (agent, req, out, result):
        assert type(obj).model_validate_json(obj.model_dump_json()) == obj


def test_previous_agent_sources(agent):
    samples = example_pairs()
    r1 = BudgetAgentOutput(**samples["R1"][1])
    r3 = RecommendationAgentInput(**samples["R3"][0])
    result = RecommendationResult(**samples["R3"][1])
    life = LifestyleContext(**LIFESTYLE)
    agent.check_sources(r1=r1, lifestyle=life, r3_request=r3, r3_result=result)
    for patch in (
        dict(r1=r1.model_copy(update={"market_result":None})),
        dict(r3_request=r3.model_copy(update={"confirmed_input_snapshot_id":"old"})),
        dict(r3_result=result.model_copy(update={"default_list":[]})),
        dict(lifestyle=life.model_copy(update={"description":"변경"})),
    ):
        with pytest.raises(ValueError):
            agent.check_sources(**(dict(r1=r1,lifestyle=life,r3_request=r3,r3_result=result)|patch))


@pytest.mark.parametrize("key", ["housing_context", "commute_context"])
def test_unconfirmed_conditions_rejected(agent, key):
    data = agent.model_dump()
    ctx = data["confirmed_input_snapshot"]["conditions"][key]
    ctx[key.replace("_context","_confirmed")] = False
    with pytest.raises(ValidationError):
        ReportAgentInput(**data)


def test_desired_commute_not_returned(agent):
    conditions = agent.confirmed_input_snapshot.conditions
    assert "desired_commute_minutes" not in conditions.commute_context.model_dump()
    data = conditions.model_dump()
    data["commute_context"]["desired_commute_minutes"] = 20
    with pytest.raises(ValidationError):
        type(conditions)(**data)


def test_report_rejects_wrong_priority(agent):
    data = agent.model_dump()
    data["confirmed_input_snapshot"]["priority"]["priority_order"] = ["commute","housing","life"]
    with pytest.raises(ValidationError):
        ReportAgentInput(**data)


def test_preserve_initial_inference_and_user_override():
    life = LifestyleContext(**LIFESTYLE)
    projection = ReportLifestyle.from_context(life)
    assert "messages" not in projection.model_dump()
    life = life.model_copy(update={"final_lifestyle_type":"growth","user_overridden":True})
    projection = ReportLifestyle.from_context(life)
    assert projection.final_lifestyle_type == "growth"
    assert projection.inferred_lifestyle_type == "health"
    with pytest.raises(ValidationError):
        ReportLifestyle(**(projection.model_dump() | {"user_overridden":False}))


def test_duplicate_evidence_rejected(agent):
    data = agent.model_dump()
    data["evidence"] *= 2
    with pytest.raises(ValidationError):
        ReportAgentInput(**data)


@pytest.mark.parametrize("change", [
    {"region_id":"1111051600"}, {"reasons":[dict(category="housing",description="근거",evidence_ids=["unknown"])]},
])
def test_wrong_explanation_target_or_evidence(agent, change):
    item = explanations(agent)[0]
    bad = ExplainRecommendationOutput(**(item.model_dump() | change))
    with pytest.raises(ValueError):
        bad.check_against(agent.explanation_request(item.region_id))


def test_no_uncited_reason(agent):
    item = explanations(agent)[0].model_dump()
    item["reasons"][0]["evidence_ids"] = []
    with pytest.raises(ValidationError):
        ExplainRecommendationOutput(**item)
    item["reasons"] = []
    with pytest.raises(ValidationError):
        ExplainRecommendationOutput(**item)
    assert ExplainRecommendationOutput(**(item|dict(limitations=["근거 없음"]))).limitations


def test_evidence_scope_consistency(agent):
    data = agent.evidence[0].model_dump()
    data.update(region_id="1111051500",metrics={"region_id":"1111051600"})
    with pytest.raises(ValidationError):
        ReportEvidence(**data)


def test_displayed_union_and_scoped_evidence(agent, versions):
    a,b = pair()
    hidden = region("1111051700",total_score=60,scores=dict(housing=60,commute=60,life=60))
    data = agent.model_dump()
    data["recommendation_result"] = recommendation(a,b,default_list=[ranked(a,1)],
          ranked_all=[ranked(a,1),ranked(b,2),ranked(hidden,3)],
          low_cost_list=[price(b)]).model_dump()
    data["evidence"] = [data["evidence"][0] | dict(region_id=a.region_id)]
    scoped = ReportAgentInput(**data)
    assert scoped.explanation_request(a.region_id).evidence_ids == ["h1"]
    assert scoped.explanation_request(b.region_id).evidence_ids == []
    with pytest.raises(ValueError):
        scoped.explanation_request(hidden.region_id)
    req = request(scoped,versions)
    assert len(req.region_explanations)==2
    out=generated(req, ["지역 근거 미확인"])
    assert [x.region_id for x in out.report_content.recommended_regions] == [a.region_id,b.region_id]
    assert out.report_content.region_comparison.low_cost_list[0].region_id == b.region_id
    bad = req.model_dump()
    bad["region_explanations"][1]["reasons"]=[dict(category="housing",description="타 지역 근거",evidence_ids=["h1"])]
    with pytest.raises(ValidationError):
        GenerateReportInput(**bad)


@pytest.mark.parametrize("operation", ["missing","duplicate","unknown"])
def test_invalid_explanation_set(agent, versions, operation):
    data=request(agent,versions).model_dump()
    items=data["region_explanations"]
    if operation=="missing":
        items.clear()
    elif operation=="duplicate":
        items.append(deepcopy(items[0]))
    else:
        items[0]["region_id"]="1111051600"
    with pytest.raises(ValidationError):
        GenerateReportInput(**data)


@pytest.mark.parametrize("key", ["revision_id","job_id"])
def test_mismatched_or_stale_snapshot(agent,versions,key):
    req=request(agent,versions)
    data=req.model_dump() | {key:"old"}
    with pytest.raises(ValidationError):
        GenerateReportInput(**data)
    with pytest.raises(ValueError):
        req.check_current(current_revision_id="old" if key=="revision_id" else "rev1",
                          completed_job_id="old" if key=="job_id" else "job1")


def test_missing_evidence_version(agent,versions):
    data=request(agent,versions).model_dump()
    data["report_snapshot"]["data_versions"]["data_versions"]={"other":"d2"}
    with pytest.raises(ValidationError):
        GenerateReportInput(**data)


@pytest.mark.parametrize("section,field,value",[
    ("financial_analysis","calculated_deposit_limit_won",13_000_000),
    ("market_comparison","monthly_rent_q2_won",760_000),
    ("lifestyle_analysis","description","변경된 설명"),
    ("user_summary","confirmed_input_snapshot_id","other"),
    ("recommended_regions","rank",2),
    ("recommended_regions","total_score",81),
    ("data_sources","source_ref","other"),
    ("data_sources","data_version","d2"),
])
def test_report_changed_facts_rejected(agent,versions,section,field,value):
    req=request(agent,versions)
    data=generated(req).model_dump()
    target=data["report_content"][section]
    if isinstance(target,list):
        target=target[0]
    target[field]=value
    with pytest.raises(ValueError):
        GenerateReportOutput(**data).check_against(req)


def test_changed_report_version(agent,versions):
    req=request(agent,versions)
    data=generated(req).model_dump()
    data["data_versions"]["formula_version"]="other"
    with pytest.raises(ValueError):
        GenerateReportOutput(**data).check_against(req)


def test_output_does_not_alias_snapshot(agent,versions):
    req=request(agent,versions)
    out=generated(req)
    out.report_content.financial_analysis.calculated_deposit_limit_won=1
    assert req.report_snapshot.budget_result.calculated_deposit_limit_won != 1
    with pytest.raises(ValueError):
        out.check_against(req)


def test_optional_market_null_must_remain_null_and_disclosed(agent,versions):
    data=agent.model_dump() | {"market_result":None}
    item=ReportAgentInput(**data)
    req=request(item,versions)
    with pytest.raises(ValueError):
        generated(req)
    out=generated(req, ["시세 비교 미확인"])
    assert out.report_content.market_comparison is None
    assert out.report_content.independence_plan is None


def test_evidence_limitations_preserved(agent,versions):
    data=agent.model_dump()
    data["evidence"][0]["limitations"]=["표본 한계"]
    item=ReportAgentInput(**data)
    req=request(item,versions)
    with pytest.raises(ValueError):
        generated(req)
    assert generated(req,["표본 한계"]).report_content.limitations == ["표본 한계"]


def test_empty_recommendation_no_fabricated_region(agent,versions):
    data=agent.model_dump()
    data["recommendation_result"]=dict(default_list=[],within_budget_list=[],low_cost_list=None,
                                      ranked_all=[],unscored_regions=[],excluded_regions=[])
    req=request(ReportAgentInput(**data),versions)
    with pytest.raises(ValueError):
        generated(req)
    assert generated(req,["추천 가능한 지역 없음"]).report_content.recommended_regions==[]


def test_nonrenderable_not_successful_agent(agent,versions):
    req=request(agent,versions)
    out=generated(req,renderable=False)
    with pytest.raises(ValueError):
        agent_output(req,out).check_against(agent,report_request=req,report_result=out)


def test_region_limitations_preserved(agent,versions):
    data=request(agent,versions).model_dump()
    data["region_explanations"][0]["limitations"]=["실제 매물 확인 필요"]
    req=GenerateReportInput(**data)
    with pytest.raises(ValueError):
        generated(req)
    assert generated(req,["실제 매물 확인 필요"]).renderable


def test_report_low_cost_list_removed_rejected(agent,versions):
    a,b=pair()
    item=ReportAgentInput(**(agent.model_dump() | {"recommendation_result":
        recommendation(a,b,low_cost_list=[price(b),price(a)]).model_dump()}))
    req=request(item,versions)
    data=generated(req).model_dump()
    data["report_content"]["region_comparison"]["low_cost_list"]=None
    with pytest.raises(ValueError):
        GenerateReportOutput(**data).check_against(req)


def test_report_contains_original_explanations(agent, versions):
    req=request(agent,versions)
    out=generated(req)
    assert out.report_content.region_comparison.region_explanations == req.region_explanations
    data=out.model_dump()
    data["report_content"]["region_comparison"]["region_explanations"][0]["summary"]="변경된 지역 설명"
    with pytest.raises(ValueError):
        GenerateReportOutput(**data).check_against(req)
