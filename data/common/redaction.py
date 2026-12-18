"""API 인증값 마스킹 공통 함수.

API 응답, manifest, 로그 메시지를 디스크나 콘솔에 쓰기 전에
실제 인증값(LAW_API_OC, PUBLIC_DATA_API_KEY 등)을 제거한다.

- 인증값 원문과 URL 인코딩 형태(%xx, +)를 모두 치환한다.
- URL 쿼리의 OC=, serviceKey= 값은 인증값을 몰라도 치환한다.
  (절대 URL, 판례상세링크 같은 상대 URL 모두 해당)
- dict 키·값, list 내부까지 재귀적으로 처리한다.
"""

import re
from urllib.parse import quote, quote_plus, unquote, unquote_plus

MASK = "REMOVED"

# 인증값이 들어가는 쿼리 파라미터 이름 (law.go.kr: OC, data.go.kr: serviceKey)
SECRET_PARAMS = ("OC", "serviceKey")

_PARAM_PATTERN = re.compile(
    r"(?i)((?:^|[?&;])(?:" + "|".join(SECRET_PARAMS) + r")=)[^&#\"'\s<>]*"
)


def _variants(secret):
    """인증값 원문과 URL 인코딩된 형태 목록 (긴 것부터)."""
    values = {secret, quote(secret, safe=""), quote_plus(secret, safe="")}
    return sorted((v for v in values if v), key=len, reverse=True)


def _secret_list(secrets):
    return [s for s in (str(x).strip() for x in secrets or () if x) if s]


def redact_text(text, secrets=()):
    """문자열에서 인증값과 OC=/serviceKey= 쿼리 값을 MASK로 치환한다."""
    if not isinstance(text, str):
        return text

    for secret in _secret_list(secrets):
        for value in _variants(secret):
            text = text.replace(value, MASK)

    return _PARAM_PATTERN.sub(lambda m: m.group(1) + MASK, text)


def redact(value, secrets=()):
    """중첩 dict/list/str 구조를 복사하면서 인증값을 제거한다."""
    if isinstance(value, str):
        return redact_text(value, secrets)

    if isinstance(value, dict):
        return {
            redact_text(k, secrets) if isinstance(k, str) else k:
            redact(v, secrets)
            for k, v in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [redact(v, secrets) for v in value]

    return value


def redact_params(params, secrets=()):
    """요청 파라미터 dict에서 인증 파라미터 값을 MASK로 바꾼 복사본."""
    names = {name.lower() for name in SECRET_PARAMS}

    return {
        key: MASK if key.lower() in names else redact(value, secrets)
        for key, value in params.items()
    }


def contains_secret(text, secrets=()):
    """문자열(또는 그 URL 디코딩 결과)에 인증값이 남아 있는지 확인한다."""
    if not isinstance(text, str):
        return False

    candidates = {text, unquote(text), unquote_plus(text)}

    for secret in _secret_list(secrets):
        for value in _variants(secret):
            if any(value in candidate for candidate in candidates):
                return True

    return False


def assert_no_secret(text, secrets=()):
    """인증값이 남아 있으면 값을 노출하지 않고 ValueError를 발생시킨다."""
    if contains_secret(text, secrets):
        raise ValueError("인증값 노출 위험: 저장 또는 출력 중단")


def safe_error(exc, secrets=()):
    """예외를 로그용 문자열로 변환한다.

    requests 예외 메시지에는 인증값이 포함된 요청 URL이 들어갈 수 있으므로
    반드시 이 함수를 거쳐 출력한다.
    """
    return f"{type(exc).__name__}: {redact_text(str(exc), secrets)}"
