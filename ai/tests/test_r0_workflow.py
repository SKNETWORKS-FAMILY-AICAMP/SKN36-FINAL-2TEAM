"""가상 문장으로만 검사한다. AI 서버나 사용자 DB에 연결하지 않는다."""
import pytest
from pydantic import ValidationError

from app.schemas.r0_workflow import WorkflowSupervisorRequest
from app.supervisors.r0_workflow import reply


def ask(text, step=1, history=None, context=None, required=None):
    request = WorkflowSupervisorRequest(
        user_message=text, messages=history or [], current_step=step,
        user_context=context or {}, context_version=1,
        required_fields=required or [], latest_tool_result=None,
    )
    result = reply(request)
    assert not result.requested_tool_calls
    assert result.next_step_proposal is None
    return result


def test_finance_candidates():
    answer = ask("월급 250만원 생활비 130만원 저축 50만원", required=["monthly_income"])
    assert answer.extracted_values["finance"] == {
        "monthly_income_won": 2500000,
        "monthly_living_cost_won": 1300000,
        "monthly_target_savings_won": 500000,
    }
    assert answer.requires_confirmation and not answer.missing_fields


@pytest.mark.parametrize("text, field", [("매달이요", "monthly_support_won"), ("한번만", "one_time_support_won")])
def test_support(text, field):
    question = ask("부모님이 30만원 지원")
    assert "한 번" in question.message
    followup = ask(text, history=[dict(role="assistant", id="1", text=question.message)])
    assert followup.extracted_values["finance"] == {field: 300000}


def test_change():
    text = "월세 상한 70만 원을 60만 원으로 변경할게요."
    assert not ask(text, 2).extracted_values
    result = ask(text, 2, context={"housing": {"desired_rent_won": 700000}})
    assert result.extracted_values == {"housing": {"desired_rent_won": 600000}}
    assert result.updated_fields == ["housing.rent_limit_won"]


@pytest.mark.parametrize("text", ["월급 250", "월급 200만원 300만원", "[가림] 월급 250만원"])
def test_ambiguous(text):
    assert not ask(text).extracted_values


@pytest.mark.parametrize("step", range(3, 8))
def test_guidance_only(step):
    assert not ask("월세 80만원", step).extracted_values


def test_step_boundary():
    with pytest.raises(ValidationError):
        ask("월세 80만원", 8)
