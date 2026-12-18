import os
import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")

API_OC = os.getenv("LAW_API_OC", "").strip()
BASE_URL = "https://www.law.go.kr/DRF"
OUTPUT_PATH = ROOT_DIR / "data/storage/raw/brokerage_laws.json"

TODAY = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d")

TARGETS = [
    ("공인중개사법", "003200"),
    ("공인중개사법 시행령", "002702"),
    ("공인중개사법 시행규칙", "002000"),
]

ORDINANCE = "서울특별시 주택 중개보수 등에 관한 조례"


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

    response.raise_for_status()

    if "text/html" in response.headers.get("Content-Type", "").lower():
        raise ValueError(f"HTML 오류 응답: {target}/{endpoint}")

    return response.json()


def as_list(value):
    return value if isinstance(value, list) else [value] if value else []


def collect_law(session, name, jo):
    result = request_api(
        session, "lawSearch.do", "eflaw",
        query=name, display=100, nw=3,
    )

    laws = as_list(result["LawSearch"].get("law"))

    matched = [
        law for law in laws
        if law["법령명한글"] == name
        and law["현행연혁코드"] == "현행"
        and "19000101" <= str(law["시행일자"]) <= TODAY
    ]

    if not matched:
        raise ValueError(f"현행 법령 없음: {name}")

    law = max(matched, key=lambda x: str(x["시행일자"]))

    result = request_api(
        session, "lawService.do", "law",
        MST=law["법령일련번호"], JO=jo,
    )

    root = result["법령"]
    metadata = root["기본정보"]

    if (
        metadata["법령명_한글"] != name
        or str(metadata["시행일자"]) != str(law["시행일자"])
    ):
        raise ValueError(f"법령 정보 불일치: {name}")

    for article in as_list(root["조문"]["조문단위"]):
        number = str(article["조문번호"]).zfill(4)
        branch = str(article.get("조문가지번호") or 0).zfill(2)

        if number + branch == jo and article.get("조문내용"):
            print(f"COLLECT: PASS | {name} | {article['조문제목']}")

            return {
                "source": "국가법령정보센터",
                "기본정보": metadata,
                "조문단위": article,
            }

    raise ValueError(f"대상 조문 없음: {name}")


def collect_ordinance(session):
    result = request_api(
        session, "lawSearch.do", "ordin",
        query="중개보수",
        org="6110000",
        nw=1,
        display=100,
    )

    laws = as_list(result["OrdinSearch"].get("law"))

    matched = [
        law for law in laws
        if law["자치법규명"].replace(" ", "") == ORDINANCE.replace(" ", "")
        and "19000101" <= str(law["시행일자"]) <= TODAY
    ]

    if not matched:
        raise ValueError("서울특별시 중개보수 조례 검색 실패")

    law = max(matched, key=lambda x: str(x["시행일자"]))

    result = request_api(
        session, "lawService.do", "ordin",
        MST=law["자치법규일련번호"],
    )

    root = result["LawService"]

    if not root.get("조문"):
        raise ValueError("조례 본문 누락")

    print(f"COLLECT: PASS | {ORDINANCE}")

    return {
        "source": "국가법령정보센터",
        "자치법규": root,
    }


def main():
    try:
        if not API_OC:
            raise ValueError("LAW_API_OC 설정 필요")

        print("=== API KEY CHECK ===")
        print("KEY LOADED: PASS")

        print("\n=== DATA COLLECTION ===")

        with requests.Session() as session:
            records = [
                collect_law(session, *target)
                for target in TARGETS
            ]

            records.append(collect_ordinance(session))

        content = json.dumps(records, ensure_ascii=False, indent=2)

        if API_OC in content:
            raise ValueError("인증값 노출 위험")

        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

        temp_path = OUTPUT_PATH.with_suffix(".tmp")
        temp_path.write_text(content, encoding="utf-8")
        temp_path.replace(OUTPUT_PATH)

        print("\n=== SAVE COMPLETE ===")
        print(f"FILE: {OUTPUT_PATH}")
        print(f"TOTAL: {len(records)}")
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