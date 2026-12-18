"""data/common/redaction.py 단위 테스트 (가짜 인증값만 사용)."""

import json
import unittest
from urllib.parse import quote, quote_plus

import requests

from data.common.redaction import (
    MASK,
    assert_no_secret,
    contains_secret,
    redact,
    redact_params,
    redact_text,
    safe_error,
)

FAKE_OC = "FAKEOC9876"
FAKE_KEY = "fake+Key/With=Chars=="
SECRETS = [FAKE_OC, FAKE_KEY]


class RedactionTest(unittest.TestCase):
    def test_nested_dict_list_and_keys(self):
        data = {
            "PrecSearch": {
                "prec": [
                    {"판례상세링크": f"/DRF/lawService.do?OC={FAKE_OC}&target=prec&ID=1"},
                    {"메모": ["정상 문자열", {"deep": f"키={FAKE_KEY}"}]},
                ],
                f"key_{FAKE_OC}": 1,
            },
            "count": 3,
            "flag": None,
        }

        result = redact(data, SECRETS)
        text = json.dumps(result, ensure_ascii=False)

        self.assertFalse(contains_secret(text, SECRETS))
        self.assertEqual(result["count"], 3)
        self.assertIsNone(result["flag"])
        self.assertEqual(result["PrecSearch"]["prec"][1]["메모"][0], "정상 문자열")
        self.assertIn(f"key_{MASK}", result["PrecSearch"])
        # 원본 객체는 바뀌지 않는다
        self.assertIn(FAKE_OC, data["PrecSearch"]["prec"][0]["판례상세링크"])

    def test_relative_and_absolute_url_params_masked_without_known_secret(self):
        relative = "/DRF/lawService.do?OC=unknownvalue&target=prec&ID=625903&type=HTML&mobileYn="
        absolute = "https://apis.data.go.kr/1170000/X/getY?serviceKey=abc%2Bdef&type=json"

        self.assertEqual(
            redact_text(relative),
            f"/DRF/lawService.do?OC={MASK}&target=prec&ID=625903&type=HTML&mobileYn=",
        )
        self.assertEqual(
            redact_text(absolute),
            f"https://apis.data.go.kr/1170000/X/getY?serviceKey={MASK}&type=json",
        )

    def test_url_encoded_secret_variants(self):
        for encoded in (quote(FAKE_KEY, safe=""), quote_plus(FAKE_KEY, safe="")):
            text = f"https://example.org/api?other=1&k={encoded}&x=2"

            self.assertTrue(contains_secret(text, SECRETS))
            self.assertFalse(contains_secret(redact_text(text, SECRETS), SECRETS))

    def test_similar_param_name_is_not_masked(self):
        text = "https://example.org/x?DOC=keep&pageNo=1"
        self.assertEqual(redact_text(text), text)

    def test_redact_params(self):
        params = {"OC": FAKE_OC, "serviceKey": FAKE_KEY, "target": "prec", "page": 1}
        result = redact_params(params, SECRETS)

        self.assertEqual(result["OC"], MASK)
        self.assertEqual(result["serviceKey"], MASK)
        self.assertEqual(result["target"], "prec")
        self.assertEqual(result["page"], 1)

    def test_safe_error_removes_secret_from_exception(self):
        exc = requests.ConnectionError(
            f"Max retries exceeded with url: /DRF/lawSearch.do?OC={FAKE_OC}&target=prec"
            f" serviceKey={quote(FAKE_KEY, safe='')}"
        )
        message = safe_error(exc, SECRETS)

        self.assertTrue(message.startswith("ConnectionError: "))
        self.assertFalse(contains_secret(message, SECRETS))

    def test_assert_no_secret_does_not_echo_value(self):
        with self.assertRaises(ValueError) as ctx:
            assert_no_secret(f"leak {FAKE_OC}", SECRETS)

        self.assertNotIn(FAKE_OC, str(ctx.exception))
        assert_no_secret("clean text", SECRETS)

    def test_empty_secrets_are_ignored(self):
        self.assertEqual(redact_text("abc", ["", None, "  "]), "abc")
        self.assertFalse(contains_secret("abc", ["", None]))


if __name__ == "__main__":
    unittest.main()
