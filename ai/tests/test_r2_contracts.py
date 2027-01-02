"""#237: synthetic contract checks, not classification accuracy or a runtime engine."""
from collections import Counter
from itertools import permutations
import pytest
from pydantic import ValidationError

from app.core.config import load_amenity_catalog, load_weight_presets
from app.core.enums import AmenityGroup, LifestyleType
from app.schemas.common import ToolResult
from app.schemas.recommendation.agents import LifestyleAgentInput, LifestyleAgentOutput
from app.schemas.recommendation.contexts import LifestyleContext, PriorityContext
from app.schemas.recommendation.tools import (
    TOOL_CONTRACTS, ClassifyLifestyleTypeInput, ClassifyLifestyleTypeOutput,
    SuggestWeightsInput, SuggestWeightsOutput, ValidateWeightsOutput,
)

PRESETS = load_weight_presets()
CATALOG = load_amenity_catalog()
MESSAGES = [dict(id="u1", role="user", text="퇴근 후 운동을 해요."),
            dict(id="a1", role="assistant", text="운동을 좋아하시는군요.")]
CLASSIFY = dict(messages=MESSAGES, lifestyle_keywords=["운동"], evidence_message_ids=["u1"])
CLASSIFIED = dict(inferred_lifestyle_type="health", rationale="운동을 한다는 발화",
                  description="운동 시설을 선호하는 유형", evidence_message_ids=["u1"],
                  inference_method="PROMPT_BASED", model_id="mock-llm", model_version="v1",
                  prompt_version="p1")
VERSIONS = dict(weight_rule_version=PRESETS.weight_rule_version, preset_version=PRESETS.preset_version,
                facility_catalog_version=CATALOG.catalog_version)


def context(final="health", confirmed=True, **changes):
    return LifestyleContext(**(CLASSIFY | {k:v for k,v in CLASSIFIED.items() if k!="evidence_message_ids"}
        | dict(final_lifestyle_type=final, user_overridden=final not in (None,"health"),
               lifestyle_confirmed=confirmed) | changes))


def request(order=("housing","commute","life"), final="health", **changes):
    return SuggestWeightsInput(**(dict(priority_order=list(order), final_lifestyle_type=final,
        priority_confirmed=True, lifestyle_confirmed=True) | VERSIONS | changes))


def payload(req, facility=False):
    groups = PRESETS.group_presets[req.final_lifestyle_type]
    counts = Counter(CATALOG.facility_to_group[code] for code in CATALOG.active_facility_codes)
    return dict(upper_weights=dict(zip(req.priority_order, (.5,.3,.2))),
                infra_group_weights=groups,
                facility_weights={code: groups[CATALOG.facility_to_group[code]] /
                    counts[CATALOG.facility_to_group[code]] for code in CATALOG.active_facility_codes}
                    if facility else None,
                is_valid=True, recommendation_ready=True, validation_errors=[], weight_version="w1", **VERSIONS)


def check(result, req, **changes):
    result.check_against(req, **(dict(presets=PRESETS, catalog=CATALOG, snapshot_confirmed=True,
                                    expected_weight_version="w1") | changes))


def agent_payload(**changes):
    return {k:v for k,v in CLASSIFIED.items() if k!="evidence_message_ids"} | dict(
        upper_weights=None, infra_group_weights=None, facility_weights=None,
        recommendation_ready=False) | changes


def blocked(**changes):
    return dict(is_valid=False, recommendation_ready=False, validation_errors=["INVALID_WEIGHTS"],
        weight_version=None, upper_weights=None, infra_group_weights=None, facility_weights=None,
        **VERSIONS) | changes


def test_two_r2_tools_and_total():
    assert {key for key in TOOL_CONTRACTS if key.startswith("R2")} == {"R2-T01","R2-T02"}
    assert len(TOOL_CONTRACTS)==17


@pytest.mark.parametrize("kind", list(LifestyleType))
@pytest.mark.parametrize("method,prompt", [("PROMPT_BASED","p1"),("FINE_TUNED",None)])
def test_model_independent_single_type(kind,method,prompt):
    req = ClassifyLifestyleTypeInput(**CLASSIFY)
    result = ClassifyLifestyleTypeOutput(**(CLASSIFIED | dict(inferred_lifestyle_type=kind,
                                               inference_method=method,prompt_version=prompt)))
    result.check_against(req)
    assert ClassifyLifestyleTypeOutput.model_validate_json(result.model_dump_json())==result


@pytest.mark.parametrize("changes", [
    dict(inferred_lifestyle_type="TYPE_02"),dict(inferred_lifestyle_type=["health","growth"]),
    dict(rationale=" "),dict(description=" "),dict(model_id=" "),dict(model_version=" "),
    dict(prompt_version=None),dict(prompt_version=" "),dict(evidence_message_ids=[]),
])
def test_invalid_classification(changes):
    with pytest.raises(ValidationError):
        ClassifyLifestyleTypeOutput(**(CLASSIFIED | changes))


@pytest.mark.parametrize("ids", [["a1"],["missing"],["u1","u1"]])
def test_invalid_source_evidence(ids):
    with pytest.raises(ValidationError):
        ClassifyLifestyleTypeInput(**(CLASSIFY | {"evidence_message_ids":ids}))


def test_context_mapping_and_information_shortage():
    assert ClassifyLifestyleTypeInput.from_context(context()) == ClassifyLifestyleTypeInput(**CLASSIFY)
    empty=ClassifyLifestyleTypeInput(messages=[],lifestyle_keywords=[],evidence_message_ids=[])
    with pytest.raises(ValueError):
        ClassifyLifestyleTypeOutput(**CLASSIFIED).check_against(empty)
    envelope=ToolResult[ClassifyLifestyleTypeOutput](status="NEEDS_INPUT",data=None,warnings=[],
        error=None,meta=dict(request_id="req",trace_id="trace",contract_version="2.0",
        model_version="v1",data_version="v1"))
    assert envelope.data is None and envelope.status=="NEEDS_INPUT"


def test_blank_evidence_and_keywords_rejected():
    with pytest.raises(ValidationError):
        ClassifyLifestyleTypeInput(**(CLASSIFY | {"lifestyle_keywords":[" "]}))
    req=ClassifyLifestyleTypeInput(**(CLASSIFY | {"messages":[dict(id="u1",role="user",text=" ")]}))
    with pytest.raises(ValueError):
        ClassifyLifestyleTypeOutput(**CLASSIFIED).check_against(req)


@pytest.mark.parametrize("order", list(permutations(("housing","commute","life"))))
@pytest.mark.parametrize("kind", list(LifestyleType))
def test_all_confirmed_orders_and_presets(order,kind):
    req=request(order,kind)
    out=SuggestWeightsOutput(**payload(req,facility=True))
    check(out,req)
    assert set(out.facility_weights)==set(CATALOG.active_facility_codes)
    assert "SHOPPING" not in out.facility_weights
    assert len(out.facility_weights)==14
    assert sum(out.facility_weights.values())==pytest.approx(1)
    assert out.infra_group_weights==PRESETS.group_presets[kind]


@pytest.mark.parametrize("changes", [
    dict(priority_order=["housing","housing","life"]),dict(priority_order=["housing","life"]),
    dict(final_lifestyle_type="TYPE_02"),dict(priority_confirmed="true"),dict(upper_weights={"housing":.7}),
])
def test_invalid_weight_request(changes):
    with pytest.raises(ValidationError):
        request(**changes)


@pytest.mark.parametrize("changes", [
    dict(priority_confirmed=False),dict(lifestyle_confirmed=False),
    dict(weight_rule_version="old"),dict(preset_version="old"),dict(facility_catalog_version="old"),
])
def test_unconfirmed_or_stale_request_not_ready(changes):
    req=request(**changes)
    with pytest.raises(ValueError):
        check(SuggestWeightsOutput(**payload(req)),req)


@pytest.mark.parametrize("changes", [
    dict(is_valid=False),dict(validation_errors=["bad"]),dict(weight_version=None),
    dict(upper_weights=None),dict(infra_group_weights=None),
    dict(upper_weights=dict(housing=.45,commute=.35,life=.2)),dict(recommendation_ready=False),
])
def test_invalid_ready_payload(changes):
    with pytest.raises(ValidationError):
        SuggestWeightsOutput(**(payload(request()) | changes))


@pytest.mark.parametrize("changes", [
    dict(upper_weights=dict(housing=.3,commute=.5,life=.2)),
    dict(infra_group_weights=PRESETS.group_presets[LifestyleType.GROWTH]),
    dict(weight_rule_version="old"),dict(preset_version="old"),dict(facility_catalog_version="old"),
    dict(weight_version="other"),
])
def test_valid_shape_but_wrong_policy(changes):
    req=request()
    with pytest.raises(ValueError):
        check(SuggestWeightsOutput(**(payload(req) | changes)),req)


def test_snapshot_not_confirmed():
    req=request()
    with pytest.raises(ValueError):
        check(SuggestWeightsOutput(**payload(req)),req,snapshot_confirmed=False)


@pytest.mark.parametrize("kind",["inactive","unequal","missing"])
def test_facility_policy(kind):
    req=request()
    data=payload(req,facility=True)
    facility=data["facility_weights"]
    if kind=="inactive":
        facility["SHOPPING"]=facility.pop("ENTERTAINMENT")
    elif kind=="unequal":
        facility["FITNESS"]+=.01
        facility["HOSPITAL"]-=.01
    else:
        facility["HOSPITAL"]+=facility.pop("FITNESS")
    with pytest.raises(ValueError):
        check(SuggestWeightsOutput(**data),req)


@pytest.mark.parametrize("changes", [
    dict(validation_errors=[]),dict(weight_version="w1"),dict(validation_errors=["bad","bad"]),
    dict(upper_weights=dict(housing=.5,commute=.3,life=.2)),
])
def test_blocked_payload_cannot_commit(changes):
    with pytest.raises(ValidationError):
        SuggestWeightsOutput(**blocked(**changes))


def test_blocked_and_internal_result():
    out=SuggestWeightsOutput(**blocked())
    assert not out.recommendation_ready and out.weight_version is None
    check(out,request(priority_confirmed=False))
    assert ValidateWeightsOutput(is_valid=True,recommendation_ready=False,validation_errors=["UNCONFIRMED"]).weight_version is None
    assert SuggestWeightsOutput.model_validate_json(out.model_dump_json())==out


def test_context_projection_and_override():
    lifestyle=context("growth")
    priority=PriorityContext(priority_order=["life","housing","commute"],priority_confirmed=True)
    agent=LifestyleAgentInput.from_contexts(lifestyle=lifestyle,priority=priority)
    req=SuggestWeightsInput.from_contexts(priority=priority,lifestyle=lifestyle,presets=PRESETS,catalog=CATALOG)
    weights=SuggestWeightsOutput(**payload(req,facility=True))
    check(weights,req)
    assert lifestyle.inferred_lifestyle_type=="health" and req.final_lifestyle_type=="growth"
    output=LifestyleAgentOutput(**agent_payload(description="학습 환경 선호",
        upper_weights=weights.upper_weights,infra_group_weights=weights.infra_group_weights,
        facility_weights=weights.facility_weights,recommendation_ready=True))
    output.check_against(agent,classification=ClassifyLifestyleTypeOutput(**CLASSIFIED),
                         weight_request=req,weight_result=weights)
    assert LifestyleAgentOutput.model_validate_json(output.model_dump_json())==output
    assert SuggestWeightsInput.model_validate_json(req.model_dump_json())==req
    assert SuggestWeightsOutput.model_validate_json(weights.model_dump_json())==weights
    assert weights.infra_group_weights==PRESETS.group_presets[LifestyleType.GROWTH]


def test_unconfirmed_context_projection_does_not_expose_final():
    lifestyle=context("health",confirmed=False)
    priority=PriorityContext(priority_order=["housing","life","commute"],priority_confirmed=False)
    agent=LifestyleAgentInput.from_contexts(lifestyle=lifestyle,priority=priority)
    assert agent.priority_order is None and agent.final_lifestyle_type is None


def test_agent_cannot_fake_inference_metadata():
    for changes in [dict(rationale=None),dict(model_version=None),dict(prompt_version=None),
                    dict(inferred_lifestyle_type=None)]:
        with pytest.raises(ValidationError):
            LifestyleAgentOutput(**agent_payload(**changes))


def test_agent_initial_classification_only():
    out=LifestyleAgentOutput(**agent_payload())
    req=LifestyleAgentInput(**CLASSIFY)
    out.check_against(req,classification=ClassifyLifestyleTypeOutput(**CLASSIFIED))
    with pytest.raises(ValueError):
        out.check_against(req)
    with pytest.raises(ValueError):
        LifestyleAgentOutput(**agent_payload(rationale="changed")).check_against(req,
            classification=ClassifyLifestyleTypeOutput(**CLASSIFIED))


def test_agent_cannot_commit_unready_weights():
    with pytest.raises(ValidationError):
        LifestyleAgentOutput(**agent_payload(upper_weights=dict(housing=.5,commute=.3,life=.2)))


def test_agent_ready_requires_confirmed_matching_tool_result():
    req=request()
    weights=SuggestWeightsOutput(**payload(req))
    output=LifestyleAgentOutput(**agent_payload(upper_weights=weights.upper_weights,
        infra_group_weights=weights.infra_group_weights,recommendation_ready=True))
    classification=ClassifyLifestyleTypeOutput(**CLASSIFIED)
    agent=LifestyleAgentInput(**CLASSIFY,priority_order=req.priority_order,final_lifestyle_type="health")
    output.check_against(agent,classification=classification,weight_request=req,weight_result=weights)
    with pytest.raises(ValueError):
        output.check_against(agent,classification=classification)
    with pytest.raises(ValueError):
        output.check_against(agent,classification=classification,weight_request=request(final="growth"),weight_result=weights)
    with pytest.raises(ValueError):
        output.check_against(LifestyleAgentInput(**CLASSIFY),classification=classification,
                             weight_request=req,weight_result=weights)
