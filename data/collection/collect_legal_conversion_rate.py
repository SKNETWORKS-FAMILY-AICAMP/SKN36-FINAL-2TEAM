import os
import json
import re
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")

API_OC = os.getenv("LAW_API_OC", "").strip()
BASE_URL = "https://www.law.go.kr/DRF"
OUTPUT_PATH = ROOT_DIR / "data/storage/raw/legal_conversion_articles.json"

TARGETS = [
    ("주택임대차보호법", "001248", "000702"),
    ("주택임대차보호법 시행령", "004950", "000900"),
]


def request_api(session, endpoint, target, **params):
    response = session.get(
        f"{BASE_URL}/{endpoint}",
        params={
            "OC": API_OC,
            "target": target,
            "type": "JSON",
            **params,
        },
        timeout=(10, 60),
    )

    print(f"HTTP={response.status_code} | SIZE={len(response.content)}")
    response.raise_for_status()

    if "text/html" in response.headers.get("Content-Type", ""):
        message = re.sub(r"<[^>]+>", " ", response.text)
        raise ValueError(message[-500:].strip())

    return response.json()


def collect_article(session, name, law_id, jo):
    # 현재 시행 중인 법령 검색
    result = request_api(
        session, "lawSearch.do", "eflaw",
        query=name, display=100, nw=3,
    )

    laws = result["LawSearch"]["law"]
    laws = laws if isinstance(laws, list) else [laws]

    today = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")

    matched = [
        law for law in laws
        if str(law["법령ID"]).zfill(6) == law_id
        and law["현행연혁코드"] == "현행"
        and str(law["시행일자"]) <= today
    ]

    if not matched:
        raise ValueError(f"현행 법령 없음: {name}")

    law = max(matched, key=lambda x: str(x["시행일자"]))
    mst = law["법령일련번호"]

    print(f"LAW SEARCH: PASS | {name} | MST={mst}")

    # 본문 조회: law + MST + JO
    result = request_api(
        session, "lawService.do", "law",
        MST=mst, JO=jo,
    )

    root = result["법령"]
    metadata = root["기본정보"]

    if str(metadata["법령ID"]).zfill(6) != law_id:
        raise ValueError("법령 ID 불일치")

    if str(metadata["시행일자"]) != str(law["시행일자"]):
        raise ValueError("법령 시행일 불일치")

    articles = root["조문"]["조문단위"]
    articles = articles if isinstance(articles, list) else [articles]

    for article in articles:
        number = str(article["조문번호"]).zfill(4)
        branch = str(article.get("조문가지번호") or 0).zfill(2)

        if number + branch == jo and article.get("조문내용"):
            print(f"ARTICLE: PASS | {article.get('조문제목')}")

            return {
                "source": "국가법령정보센터",
                "기본정보": metadata,
                "조문단위": article,
            }

    raise ValueError(f"대상 조문 없음: {name}")


def main():
    try:
        if not API_OC:
            raise ValueError("LAW_API_OC 설정 필요")

        print("API KEY: PASS")

        with requests.Session() as session:
            records = [
                collect_article(session, *target)
                for target in TARGETS
            ]

        content = json.dumps(records, ensure_ascii=False, indent=2)

        if API_OC in content:
            raise ValueError("인증값 노출 위험")

        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

        temp_path = OUTPUT_PATH.with_suffix(".tmp")
        temp_path.write_text(content, encoding="utf-8")
        temp_path.replace(OUTPUT_PATH)

        print(f"SAVED: {OUTPUT_PATH}")
        print(f"TOTAL ARTICLES: {len(records)}")
        print("COLLECTION: PASS")

    except requests.RequestException as exc:
        print(f"COLLECTION: FAIL - {type(exc).__name__}")
        raise SystemExit(1) from None

    except (ValueError, KeyError, TypeError, OSError) as exc:
        message = str(exc)
        if API_OC:
            message = message.replace(API_OC, "***")
        print(f"COLLECTION: FAIL - {message}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()