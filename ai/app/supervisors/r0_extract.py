"""R0는 말에서 후보만 찾는다. 저장·합산·계산은 이 모듈에서 하지 않는다."""
import re
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# 웹에서 원 단위 정수가 손실되지 않도록 합산 전 입력 범위를 제한한다.
Won = Annotated[int, Field(strict=True, ge=0, le=(2**53 - 1) // 2)]
FieldName = Literal[
    "monthly_income", "monthly_expenses_won", "savings_goal_won",
    "monthly_support_won", "one_time_support_won", "support",
    "assets", "initial_cost_won", "emergency_reserve_won",
]
LABELS = {
    "monthly_income": "월 실수령액",
    "monthly_expenses_won": "월 생활비",
    "savings_goal_won": "독립 후 월 저축",
    "monthly_support_won": "매월 지원",
    "one_time_support_won": "일시 지원",
    "assets": "가용 자산",
    "initial_cost_won": "초기 비용",
    "emergency_reserve_won": "비상금",
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Proposal(StrictModel):
    values: dict[FieldName, Won] = Field(default_factory=dict)
    clarify: str | None = None


# '월세'와 '월급', 독립 전 준비 저축과 독립 후 목표 저축을 섞지 않는다.
ALIASES = {
    "monthly_income": r"실수령액?|월급|월소득|월수입|소득|수입",
    "monthly_expenses_won": r"생활비|월지출|지출",
    "savings_goal_won": r"저축|적금",
    "assets": r"모은돈|가용자산|자산|목돈",
    "initial_cost_won": r"초기비용|이사비용",
    "emergency_reserve_won": r"예비비|비상금",
    "support": r"부모님|지원금?|용돈",
}
KEYWORDS = re.compile("|".join(f"(?P<{k}>{v})" for k, v in ALIASES.items()))
AMOUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,4}))?(만원|만|원)?(?![\d.,]\d)")
NONE = re.compile(r"없(?:어|다|음|습니다)|안받|안해|안할")
REGULAR = re.compile(r"매달|매월|정기|월지원|달마다")
ONCE = re.compile(r"한번|일시|이사할때|처음만")


def read_amount(match: re.Match[str]) -> int | None:
    """‘250’은 단위를 다시 묻고 ‘250만’이나 ‘2,500,000원’은 원으로 바꾼다."""
    whole, fraction, unit = match.groups()
    amount = Decimal(whole.replace(",", "") + "." + (fraction or "0"))
    if unit is None and amount != 0:
        return None
    won = amount * (10_000 if unit in ("만", "만원") else 1)
    if won != int(won) or won > (2**53 - 1) // 2:
        return None
    return int(won)


def extract(text: str, question: str | None, pending: int | None) -> Proposal:
    """같은 항목을 두 번 적었거나 지원 주기가 모호하면 확정하지 않는다."""
    line = re.sub(r"\s+", "", text)
    if "[가림]" in line or not line or re.search(r"\d+\.\d{5,}|\d+만\d|월급날", line):
        return Proposal(clarify="개인정보를 빼고 금액을 원 또는 만 원 단위로 다시 알려 주세요.")
    if re.search(r"세전|연봉|개월|입주전|독립전|마이너스|[-~]\d|[억천백]만?|(?:원|만)에서\d", line):
        return Proposal(clarify="세후 월 기준으로 항목과 금액을 하나씩 적어 주세요. 예를 들어 ‘월급 250만 원’처럼요. 한시 지원은 아직 계산에 넣지 않아요.")
    # 같은 뜻을 가진 연속 표현을 먼저 묶는다.
    line = re.sub(r"월급(?:은|이)?실수령액?|월실수령액?", "월급", line)
    line = re.sub(r"부모님(?:께서|이)?(매달|매월|일시|한번)?(\d+(?:만)?원?)(?:씩)?지원금?", r"\1지원\2", line)
    line = re.sub(r"부모님(?:께서|이)?(?=지원)", "", line)
    line = re.sub(r"^(매달|매월|일시|한번)?(\d+(?:만)?원)(?:씩)?지원금?", r"\1지원\2", line)
    if question == "monthly_support_won" and not KEYWORDS.search(line):
        # “매월 지원이 있나요?”의 답이 '없어요'여도 일시 지원을 지우면 안 된다.
        if ONCE.search(line):
            question = "one_time_support_won"
    keys = list(KEYWORDS.finditer(line))
    values = {}
    amounts = list(AMOUNT.finditer(line))
    # “매달이요. 저축은 50만 원”처럼 직전 질문과 새 항목에 함께 답할 수 있다.
    if question == "support" and pending is not None and keys and keys[0].lastgroup != "support":
        prefix = line[:keys[0].start()]
        regular, once = bool(REGULAR.search(prefix)), bool(ONCE.search(prefix))
        if regular != once and not AMOUNT.search(prefix) and not NONE.search(prefix):
            values["monthly_support_won" if regular else "one_time_support_won"] = pending
            line = line[keys[0].start():]
            keys = list(KEYWORDS.finditer(line))
    if len(amounts) == 1 and len(keys) > 1 and all(k.lastgroup == "support" for k in keys):
        keys = keys[:1]
    if not keys and question is None:
        return Proposal(clarify="어떤 항목인지 함께 적어 주세요. 예를 들어 ‘생활비 140만 원’처럼요.")
    if re.search(r"월세|보증금|관리비|교통비|보험료|통근|분간|퍼센트|%", line):
        return Proposal(clarify="지금은 예산을 확인하고 있어요. 월세를 제외한 월 생활비 총액 등 한 항목씩 알려 주세요.")
    if len(amounts) > max(len(keys), 1):
        return Proposal(clarify="금액이 여러 개라 구분하기 어려워요. 항목마다 금액을 한 번씩 알려 주세요.")
    for i in range(max(len(keys), 1)):
        key = keys[i].lastgroup if keys else question
        start = keys[i].start() if keys and i else 0
        stop = keys[i + 1].start() if i + 1 < len(keys) else len(line)
        part = line[start:stop]
        if key == "support" and i and line[:start].endswith(("매달", "매월", "일시", "정기", "한번")):
            part = line[start - 2:stop]
        if i + 1 < len(keys) and keys[i + 1].lastgroup == "support":
            part = re.sub(r"(매달|매월|일시|정기|한번)$", "", part)
        numbers = list(AMOUNT.finditer(part))
        if len(numbers) > 1:
            return Proposal(clarify="수정할 항목과 최종 금액 한 가지만 입력해 주세요.")
        if numbers:
            value = read_amount(numbers[0])
            if value is None or NONE.search(part):
                return Proposal(clarify="금액과 단위를 확인해 주세요. ‘50만 원’, ‘500,000원’, ‘0원’처럼 적어 주세요.")
        elif NONE.search(part):
            value = 0
        elif key == "support" and pending is not None:
            value = pending
        else:
            return Proposal(clarify="항목과 금액을 다시 알려 주세요. 금액이 없으면 0원이라고 적어 주세요.")
        if key == "support":
            regular, once = bool(REGULAR.search(part)), bool(ONCE.search(part))
            if regular and once:
                return Proposal(clarify="매월 지원과 일시 지원을 구분해 각각 금액을 적어 주세요.")
            if not value and not regular and not once:
                values.update(monthly_support_won=0, one_time_support_won=0)
                continue
            if regular != once:
                key = "monthly_support_won" if regular else "one_time_support_won"
        if key in values:
            return Proposal(clarify="같은 항목이 여러 번 나왔어요. 최종 금액만 알려 주세요.")
        values[key] = value
    return Proposal(values=values)
