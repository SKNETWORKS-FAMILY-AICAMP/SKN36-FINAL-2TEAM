
import os
import json
import time
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")

API_OC = os.getenv("LAW_API_OC", "").strip()
BASE_URL = "https://www.law.go.kr/DRF"
OUTPUT_PATH = ROOT_DIR / "data/storage/raw/rental_laws.json"

KST = ZoneInfo("Asia/Seoul")
TODAY = datetime.now(KST).strftime("%Y%m%d")

TARGETS = [
    "주택임대차보호법",
    "주택임대차보호법 시행령",
    "민법",
    "부동산등기법",
    "부동산등기규칙",
    "부동산 거래신고 등에 관한 법률",
    "부동산 거래신고 등에 관한 법률 시행령",
    "부동산 거래신고 등에 관한 법률 시행규칙",
    "민간임대주택에 관한 특별법",
    "민간임대주택에 관한 특별법 시행령",
    "민간임대주택에 관한 특별법 시행규칙",
    "공인중개사법",
    "공인중개사법 시행령",
    "공인중개사법 시행규칙",
    "건축법",
    "건축법 시행령",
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

    response.raise_for_status()

    if "text/html" in response.headers.get(
        "Content-Type", ""
    ).lower():
        raise ValueError(f"HTML 오류 응답: {endpoint}")

    return response.json()


def as_list(value):
    return value if isinstance(value, list) else [value] if value else []


def collect_law(session, name):
    # 1. 현행 법령 검색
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
    mst = law["법령일련번호"]

    # 2. 법령 전문 조회
    result = request_api(
        session, "lawService.do", "law",
        MST=mst,
    )

    root = result["법령"]
    metadata = root["기본정보"]
    articles = as_list(root["조문"]["조문단위"])

    # 3. 법령명 및 법령 ID 검증
    if (
        metadata["법령명_한글"] != name
        or int(metadata["법령ID"]) != int(law["법령ID"])
    ):
        raise ValueError(f"법령 정보 불일치: {name}")

    # 4. 동일한 공포 판본인지 검증
    for field in ("공포번호", "공포일자"):
        search_value = law.get(field)
        body_value = metadata.get(field)

        if search_value and body_value:
            if str(search_value).lstrip("0") != str(body_value).lstrip("0"):
                raise ValueError(f"{field} 불일치: {name}")

    # 5. 시행일 차이는 경고만 출력
    search_date = str(law.get("시행일자") or "")
    body_date = str(metadata.get("시행일자") or "")

    try:
        if len(body_date) != 8 or not body_date.isdigit():
            raise ValueError

        datetime.strptime(body_date, "%Y%m%d")

        if search_date != body_date:
            print(
                f"WARNING: 시행일 차이 | {name} | "
                f"SEARCH={search_date} | BODY={body_date}"
            )

        if body_date > TODAY:
            print(
                f"WARNING: 시행 예정 법령 | "
                f"{name} | DATE={body_date}"
            )

    except ValueError:
        print(
            f"WARNING: 시행일 형식 확인 필요 | "
            f"{name} | DATE={body_date}"
        )

    # 6. 조문 수집 결과 검증
    count = sum(
        1 for article in articles
        if article.get("조문여부") == "조문"
        and article.get("조문내용")
    )

    if count == 0:
        raise ValueError(f"조문 누락: {name}")

    print(f"COLLECT: PASS | {name} | ARTICLES={count}")

    return {
        "source": "국가법령정보센터",
        "source_url": (
            f"https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={mst}"
        ),
        "collected_at": datetime.now(KST).isoformat(),
        "법령": root,
    }


def main():
    try:
        if not API_OC:
            raise ValueError("LAW_API_OC 설정 필요")

        print("=== API KEY CHECK ===")
        print("KEY LOADED: PASS")
        print("\n=== DATA COLLECTION ===")

        records = []

        with requests.Session() as session:
            for index, name in enumerate(TARGETS, 1):
                records.append(collect_law(session, name))

                print(f"PROGRESS: {index}/{len(TARGETS)}")
                time.sleep(0.3)

        content = json.dumps(
            records,
            ensure_ascii=False,
            indent=2,
        )

        if API_OC in content:
            raise ValueError("인증값 노출 위험")

        OUTPUT_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        # 전체 수집 성공 시 기존 파일 교체
        temp_path = OUTPUT_PATH.with_suffix(".tmp")

        try:
            temp_path.write_text(content, encoding="utf-8")
            temp_path.replace(OUTPUT_PATH)
        finally:
            temp_path.unlink(missing_ok=True)

        print("\n=== SAVE COMPLETE ===")
        print(f"FILE: {OUTPUT_PATH}")
        print(f"TOTAL LAWS: {len(records)}")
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
