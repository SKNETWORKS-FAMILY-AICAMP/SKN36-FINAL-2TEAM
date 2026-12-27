import re


EMAIL = re.compile(r"(?<![\w.+-])[\w.!#$%&'*+/=?^`{|}~-]{1,64}@[a-z0-9.-]{1,253}\.[a-z]{2,63}", re.IGNORECASE)
PERSONAL_NUMBER = re.compile(r"(?<!\d)\d{6}[ -]?[1-8]\d{6}(?!\d)")
PHONE = re.compile(r"(?<!\d)(?:\+82[- ]?|0)(?:1[016789]|2|[3-6][1-5]|70)[- ]?\d{3,4}[- ]?\d{4}(?!\d)")
LABELED_ACCOUNT = re.compile(r"(계좌(?:\s*번호)?\s*[:=]?\s*)(?=\d)(?:\d[ -]?){7,}\d")


def mask_personal_text(value: str) -> str:
    value = LABELED_ACCOUNT.sub(r"\1[가림]", value)
    for pattern in (EMAIL, PERSONAL_NUMBER, PHONE):
        value = pattern.sub("[가림]", value)
    return value
