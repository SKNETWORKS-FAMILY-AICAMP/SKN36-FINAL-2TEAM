"""회원 R0. 현재 단계의 입력 후보만 제시하고 확정과 계산은 서버에 맡긴다."""
import re

from app.schemas.r0_workflow import (
    WorkflowSupervisorRequest, WorkflowSupervisorResponse,
)
from app.supervisors.r0_extract import extract

FINANCE = {
    "monthly_income": "monthly_income_won",
    "monthly_expenses_won": "monthly_living_cost_won",
    "savings_goal_won": "monthly_target_savings_won",
    "monthly_support_won": "monthly_support_won",
    "one_time_support_won": "one_time_support_won",
    "assets": "available_assets_won",
    "emergency_reserve_won": "emergency_reserve_won",
}
GUIDANCE = {
    3: "주거비, 통근, 생활을 중요한 순서대로 선택해 주세요.",
    4: "생활 습관을 설명하는 키워드와 방금 말씀하신 내용을 확인해 주세요.",
    5: "입력한 조건과 생활 습관을 확인해 주세요.",
    6: "생활 유형을 확인한 뒤 본인에게 맞는 유형을 선택해 주세요.",
    7: "추천을 시작하거나 진행 중인 작업의 결과를 확인해 주세요.",
}


def finance(text: str, request: WorkflowSupervisorRequest) -> tuple[str, dict, list]:
    # 미확인 지원을 임의로 월급에 더하지 않는다. 대화 이력은 서버가 보낸 범위만 쓴다.
    previous = request.user_context.get("finance") or {}
    if not isinstance(previous, dict):
        previous = {}
    needed = [k for k in request.required_fields if k in FINANCE
              and previous.get(FINANCE[k]) is None]
    pending = None
    if request.messages and request.messages[-1].role == "assistant":
        last = request.messages[-1].text
        match = re.fullmatch(r"지원금 ([0-9,]+)원은 매달 받으시나요, 한 번만 받으시나요\?", last)
        if match:
            pending = int(match[1].replace(",", ""))
    key = "support" if pending is not None else next(iter(needed), None)
    answer = extract(text, key, pending)
    if answer.clarify:
        return answer.clarify, {}, []
    if "support" in answer.values:
        amount = answer.values["support"]
        message = f"지원금 {amount:,}원은 매달 받으시나요, 한 번만 받으시나요?"
    else:
        message = "입력한 금액을 확인해 주세요."
    values = {FINANCE[k]: v for k, v in answer.values.items() if k in FINANCE}
    questions = {"monthly_income": "월 실수령액은 얼마인가요?",
                 "monthly_expenses_won": "월세와 저축을 제외한 월 생활비는 얼마인가요?",
                 "savings_goal_won": "한 달 저축 목표는 얼마인가요?"}
    if "support" not in answer.values:
        for name in needed:
            if name in questions and FINANCE[name] not in values:
                message = questions[name]
                break
    if not values and "support" not in answer.values:
        return "월 실수령액, 생활비, 저축 목표를 금액과 함께 적어 주세요.", {}, []
    return message, {"finance": values} if values else {}, list(values)


def housing(text: str, request: WorkflowSupervisorRequest) -> tuple[str, dict, list]:
    # 같은 항목의 금액이 여러 개면 임의로 첫 금액을 채택하지 않는다.
    line = re.sub(r"\s+", "", text)
    # "70만 원을 60만 원으로 변경"은 이전 값이 대화에 있을 때만 수정 후보로 낸다.
    change = re.fullmatch(r"월세(?:상한)?(\d{1,7})만원을(\d{1,7})만원으로(?:변경|바꿔|수정)(?:할게요|해주세요|줘|요)?[.!]?", line)
    if change:
        saved = request.user_context.get("housing")
        if not isinstance(saved, dict) or saved.get("desired_rent_won") != int(change[1])*10000:
            return "기존 월세와 일치하지 않아요. 희망 월세만 다시 알려 주세요.", {}, []
        amount = int(change[2])*10000
        return (f"월세 상한을 {amount:,}원으로 바꿀까요?",
                {"housing": {"desired_rent_won": amount}}, ["desired_rent_won"])
    label = {"월세": "desired_rent_won", "보증금": "max_deposit_won"}
    matches = re.findall(r"(월세|보증금)(?:은|이|는|상한)?(\d{1,7})(만원|만|원)", line)
    values = {label[k]: int(v) * (1 if unit == "원" else 10000) for k, v, unit in matches}
    if len(values) != len(matches) or len(re.findall(r"\d+", line)) != len(matches):
        return "금액을 하나씩 적거나 주거 조건 입력란에서 확인해 주세요.", {}, []
    if not values:
        return "희망 보증금과 월세를 알려 주세요. 통근 목적지와 최대 허용 통근 시간은 주거 조건 입력란에서 직접 선택해 주세요.", {}, []
    return "희망 금액을 확인해 주세요.", {"housing": values}, list(values)


def reply(request: WorkflowSupervisorRequest) -> WorkflowSupervisorResponse:
    # 서버가 개인정보를 가린 대화만 넘긴다. 이미 가린 문장이나 연락처는 재입력을 요청한다.
    text = request.user_message
    if "[가림]" in text or re.search(r"@|계좌|주민번호|0\d{1,2}[- ]\d{3,4}[- ]\d{4}|\d{6}-?\d{7}", text):
        return WorkflowSupervisorResponse(
            message="개인정보를 빼고 조건만 다시 적어 주세요.",
            extracted_values={}, missing_fields=request.required_fields[:32],
            updated_fields=[], actions=[], requested_tool_calls=[],
            next_step_proposal=None, requires_confirmation=False,
        )
    step = request.current_step
    if step == 1:
        message, values, fields = finance(text, request)
    elif step == 2:
        message, values, fields = housing(text, request)
    else:
        message, values, fields = GUIDANCE[step], {}, []
    # 사용자가 직접 누르는 버튼은 공개 API의 available_actions를 따른다.
    aliases = {**FINANCE, "housing.max_deposit": "max_deposit_won",
               "housing.rent_limit_won": "desired_rent_won"}
    missing = [key for key in request.required_fields if aliases.get(key, key) not in fields]
    public_names = {v: k for k, v in aliases.items()}
    return WorkflowSupervisorResponse(
        message=message, extracted_values=values,
        missing_fields=missing[:32],
        updated_fields=[public_names.get(f, f) for f in fields],
        actions=[], requested_tool_calls=[],
        next_step_proposal=None, requires_confirmation=bool(values),
    )
