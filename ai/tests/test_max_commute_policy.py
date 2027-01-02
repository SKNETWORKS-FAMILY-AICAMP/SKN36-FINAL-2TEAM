"""Max-only commute policy regression: existing R0 guidance and rank invariants."""
import pytest
from pydantic import ValidationError

from app.schemas.r0_workflow import WorkflowSupervisorRequest
from app.supervisors.r0_workflow import reply
from app.schemas.recommendation.results import RankedRegion
from test_r3_contracts import region, recommendation, pair, price


def test_r0_step_two_prompts_for_maximum_only():
    request = WorkflowSupervisorRequest(
        user_message="주거 조건 알려줘", messages=[], current_step=2,
        user_context={}, required_fields=["max_commute_minutes"],
        latest_tool_result=None, context_version=1,
    )
    result = reply(request)
    assert "최대 허용 통근 시간" in result.message
    assert "희망 통근 시간" not in result.message
    assert "max_commute_minutes" in result.missing_fields


@pytest.mark.parametrize("status", ["EXCEEDS", "UNKNOWN"])
def test_ranked_region_rejects_non_within_commute(status):
    record = region().model_dump()
    record.update(commute_condition_status=status, total_score=None, rank=1)
    with pytest.raises(ValidationError):
        RankedRegion(**record)


def test_low_cost_does_not_bypass_commute_exclusion():
    a, b = pair()
    over = region("1111051800", commute_condition_status="EXCEEDS", total_score=None)
    # A low price is not a substitute for an eligible overall-ranked record.
    excluded_price = price(a) | {"region_id": over.region_id}
    with pytest.raises(ValidationError):
        recommendation(a, b, low_cost_list=[excluded_price],
                       excluded_regions=[dict(region_id=over.region_id, reason="COMMUTE_EXCEEDS")])
