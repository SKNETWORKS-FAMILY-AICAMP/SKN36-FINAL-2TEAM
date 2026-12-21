from xml.etree import ElementTree as ET
from unittest.mock import Mock

import pytest

from data.validation.legal_rag import verify_law_editions as v


def article(number, text):
    return ET.fromstring(f"""
        <조문단위>
            <조문여부>조문</조문여부>
            <조문번호>{number}</조문번호>
            <조문가지번호>0</조문가지번호>
            <조문내용>{text}</조문내용>
        </조문단위>
    """)


def record(number, text):
    return {
        "article_code": f"{number:04d}00",
        "article_text": text,
    }


def test_api_date():
    assert v.api_date("20261221") == "2026-12-21"


def test_invalid_date():
    with pytest.raises(ValueError):
        v.api_date("20261301")


def test_article_match():
    result = v.compare_articles(
        [record(1, "테스트  조문")],
        [article(1, "테스트 조문")],
    )

    assert result["status"] == "MATCH"
    assert result["matched"] == 1


def test_article_changes():
    result = v.compare_articles(
        [record(1, "기존"), record(2, "제외")],
        [article(1, "변경"), article(3, "추가")],
    )

    assert result["status"] == "MISMATCH"
    assert result["changed"] == ["000100"]
    assert result["removed"] == ["000200"]
    assert result["added"] == ["000300"]


def test_duplicate_articles():
    with pytest.raises(ValueError):
        v.compare_articles(
            [record(1, "조문"), record(1, "중복")],
            [article(1, "조문")],
        )


def test_empty_articles():
    with pytest.raises(ValueError):
        v.compare_articles([], [])


def test_invalid_article_text():
    with pytest.raises(ValueError):
        v.compare_articles(
            [record(1, None)],
            [article(1, "조문")],
        )


@pytest.mark.parametrize("edition,body,articles,expected", [
    ("CURRENT_METADATA_MATCH", "MATCH", "MATCH",
     "DETAILED_REVIEW_REQUIRED"),

    ("EDITION_MISMATCH", "MATCH", "MATCH",
     "RECOLLECT_REQUIRED"),

    ("CURRENT_METADATA_MATCH", "MATCH", "MISMATCH",
     "RECOLLECT_REQUIRED"),

    ("EDITION_MISMATCH", "MATCH", "MISMATCH",
     "RECOLLECT_REQUIRED"),

    ("API_ERROR", "NOT_RUN", "NOT_RUN",
     "VERIFICATION_REQUIRED"),

    ("UNKNOWN", "NOT_RUN", "NOT_RUN",
     "VERIFICATION_REQUIRED"),

    ("CURRENT_METADATA_MATCH", "API_ERROR", "NOT_RUN",
     "VERIFICATION_REQUIRED"),

    ("CURRENT_METADATA_MATCH", "MISMATCH", "NOT_RUN",
     "VERIFICATION_REQUIRED"),

    ("CURRENT_METADATA_MATCH", "MATCH", "UNVERIFIABLE",
     "VERIFICATION_REQUIRED"),
])
def test_next_action(edition, body, articles, expected):
    assert v.next_action(edition, {
        "body_metadata_status": body,
        "article_comparison": {"status": articles},
    }) == expected


def test_api_permission_error(monkeypatch):
    monkeypatch.setattr(v, "API_OC", "test-secret")

    session = Mock()
    response = session.get.return_value
    response.content = b"<invalid"
    response.text = "미신청된 API test-secret"
    response.status_code = 200
    response.headers = {"Content-Type": "text/html"}

    with pytest.raises(ValueError) as exc:
        v.fetch_body(session, {
            "법령일련번호": "123",
            "법령ID": "456",
            "시행일자": "20261221",
        })

    assert "test-secret" not in str(exc.value)
    assert session.get.call_count == 1