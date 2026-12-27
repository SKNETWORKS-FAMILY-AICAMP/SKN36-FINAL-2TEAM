import re
from functools import lru_cache
from pathlib import Path

from .lifestyle_schemas import ExtractedConditions
from .schemas import MAX_WON, HousingType


AMOUNT = r"(?:(?:[0-9][0-9,]*)\s*(?:억|천만|백만|십만|만|천)|(?:[0-9][0-9,]*)\s*원)"
AMOUNT_PARTS = re.compile(r"([0-9][0-9,]*)\s*(억|천만|백만|십만|만|천|원)")
AMBIGUOUS_AMOUNT_END = re.compile(
    r"\s*(?:[~～–—-]|대(?:였|일|이면|이고|라고)|대(?:는|에|로|가|면|예요|입니다)?(?![가-힣])|"
    r"정도|쯤|내외|전후|안팎|가량|언저리|또는|이나|에서|이상|초과|부터|넘어야)"
)
REJECTED_AMOUNT_END = re.compile(
    r"\s*(?:이하|이내|까지)?\s*(?:이라면|이면|으로는|로는|은|는|이|가|도|을|를)?\s*,?\s*"
    r"(?:(?:좀|조금|너무|아예|절대)\s*)*"
    r"(?:아니|아닌|아닙|말고|빼고|제외|싫|불가|어렵|어려|비싸|부담(?:스럽|스러|돼|되|이\s*(?:돼|되|커))|"
    r"안\s*(?:되|돼|맞|가능|할|받|낼)|"
    r"못\s*(?:내|해|받|하|쓰)|(?:가능하|괜찮)지\s*않)"
)
UNITS = {"억": 100_000_000, "천만": 10_000_000, "백만": 1_000_000, "십만": 100_000,
         "만": 10_000, "천": 1_000, "원": 1}
HOUSING: dict[str, HousingType] = {
    "아파트": "APARTMENT", "빌라": "MULTI_FAMILY", "다세대": "MULTI_FAMILY",
    "연립": "MULTI_FAMILY", "오피스텔": "OFFICETEL", "단독주택": "DETACHED",
}


def extract_conditions(message: str) -> ExtractedConditions:
    # Use only explicitly labeled amounts and region/type phrases from the user's text.
    fields = {
        "region_names": _desired_regions(message),
        "deposit_won": _amount(message, "보증금"),
        "monthly_rent_won": _amount(message, "월세"),
        "commute_limit_min": _commute_limit(message),
        "housing_types": _housing_types(message),
    }
    missing = [name for name, value in fields.items() if value is None or value == []]
    return ExtractedConditions(**fields, missing_fields=missing)


def _amount(message: str, label: str) -> int | None:
    values = set()
    for match in re.finditer(
        rf"{label}(?:은|는|이|가)?\s*[:=]?\s*(?:최대\s*)?((?:{AMOUNT}\s*)+)(?:원)?", message,
    ):
        before, after = message[max(0, match.start() - 12):match.start()], message[match.end():]
        if (before.rstrip().endswith(("기존", "현재")) or AMBIGUOUS_AMOUNT_END.match(after)
                or REJECTED_AMOUNT_END.match(after)):
            continue
        parts = AMOUNT_PARTS.findall(match[1])
        multipliers = [UNITS[unit] for _, unit in parts]
        if any(a <= b for a, b in zip(multipliers, multipliers[1:])):
            continue
        digits = [(number.replace(",", "").lstrip("0") or "0", unit) for number, unit in parts]
        if any(len(number) > len(str(MAX_WON)) for number, _ in digits):
            values.add(MAX_WON + 1)
            continue
        values.add(sum(int(number) * UNITS[unit] for number, unit in digits))
    return next(iter(values)) if len(values) == 1 and max(values) <= MAX_WON else None


def _commute_limit(message: str) -> int | None:
    values = {int(value) for value in re.findall(r"통근(?:\s*시간)?(?:은|는)?\s*[:=]?\s*(?:최대\s*)?(\d{1,3})\s*분\s*(?:이내|이하|까지)", message)}
    return next(iter(values)) if len(values) == 1 and 1 <= min(values) <= 180 else None


def _desired_regions(message: str) -> list[str]:
    candidates = _section(message, r"희망(?:하는)?\s*지역|원하는\s*지역|살고\s*싶은\s*(?:지역|동네|곳)")
    if not candidates:
        return []
    names = [match.group() for match in _region_pattern().finditer(candidates)]
    return list(dict.fromkeys(names))


def _housing_types(message: str) -> list[HousingType]:
    candidates = _section(message, r"희망\s*주택\s*유형|주택\s*유형")
    if not candidates:
        return []
    return list(dict.fromkeys(HOUSING[match] for match in re.findall("|".join(HOUSING), candidates)))


def _section(message: str, labels: str) -> str:
    match = re.search(rf"(?:{labels})(?:은|는)?\s*[:=]?\s*([^.;\n]+)", message)
    if match is None:
        return ""
    value = re.split(r"보증금|월세|통근|직장|주택\s*유형|희망\s*지역", match[1], maxsplit=1)[0]
    return "" if re.search(r"말고|제외|아니|빼고", value) else value


@lru_cache(maxsize=1)
def _region_pattern() -> re.Pattern[str]:
    path = Path(__file__).resolve().parent.parent / "regions" / "seoul_region_names.txt"
    names = [line for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    alternatives = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alternatives})(?=(?:이나|나|와|과|에서|으로|로|은|는|도)?(?:[^\w]|$))")
