import os
import json
import time
from pathlib import Path
from datetime import datetime

import requests
from dotenv import load_dotenv

from data.common.manifest import (
    new_run_id, now_kst, file_entry,
    write_json_atomic, write_manifest,
)
from data.common.redaction import assert_no_secret, safe_error

ROOT_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT_DIR / "data"
OUTPUT_DIR = DATA_DIR / "storage/raw/legal/rental_laws/runs"

load_dotenv(ROOT_DIR / ".env")

API_OC = os.getenv("LAW_API_OC", "").strip()
BASE_URL = "https://www.law.go.kr/DRF"
VERSION = "2.0.0"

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

    if "text/html" in response.headers.get("Content-Type", "").lower():
        raise ValueError(f"HTML 오류 응답: {endpoint} | {target}")

    result = response.json()

    if not isinstance(result, dict):
        raise ValueError("잘못된 API 응답 구조")

    return result


def as_list(value):
    return value if isinstance(value, list) else [value] if value else []


def parse_date(value):
    text = str(value)

    if len(text) != 8 or not text.isdigit():
        raise ValueError("잘못된 날짜 형식")

    return datetime.strptime(text, "%Y%m%d").date()


def collect_law(session, name, reference_date=None):
    today = reference_date or now_kst()[:10].replace("-", "")
    today = parse_date(today)

    # 시행일 기준 현행 법령 검색
    result = request_api(
        session, "lawSearch.do", "eflaw",
        query=name, display=100, nw=3,
    )["LawSearch"]

    laws = as_list(result.get("law"))

    if int(result["totalCnt"]) != len(laws):
        raise ValueError(f"검색 결과 누락: {name}")

    matched = [
        law for law in laws
        if law["법령명한글"] == name
        and law["현행연혁코드"] == "현행"
        and parse_date(law["시행일자"]) <= today
    ]

    if len(matched) != 1:
        raise ValueError(f"현행 판본 확정 불가: {name}")

    law = matched[0]
    mst = str(law["법령일련번호"])
    effective = str(law["시행일자"])

    # 동일 MST라도 시행일에 따라 본문이 달라질 수 있음
    root = request_api(
        session, "lawService.do", "eflaw",
        MST=mst, efYd=effective,
    )["법령"]

    meta = root["기본정보"]

    if meta["법령명_한글"] != name:
        raise ValueError(f"법령명 불일치: {name}")

    for key in ("법령ID", "공포번호", "공포일자", "시행일자"):
        if int(meta[key]) != int(law[key]):
            raise ValueError(f"{key} 불일치: {name}")

    articles = [
        a for a in as_list(root["조문"]["조문단위"])
        if a.get("조문여부") == "조문"
    ]

    if not articles or any(
        not isinstance(a.get("조문내용"), str)
        or not a["조문내용"].strip()
        for a in articles
    ):
        raise ValueError(f"조문 누락: {name}")

    if not root.get("법령키"):
        raise ValueError(f"법령키 누락: {name}")

    # 시행 예정 조문 혼입 방지
    for article in articles:
        article_date = article.get("조문시행일자")

        if article_date and parse_date(article_date) > today:
            raise ValueError(f"미래 시행 조문 발견: {name}")

    print(f"PASS | {name} | {effective} | ARTICLES={len(articles)}")

    return {
        "source": "국가법령정보센터",
        "source_url": f"https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq={mst}",
        "source_request": {
            "target": "eflaw",
            "MST": mst,
            "efYd": effective,
        },
        "collected_at": now_kst(),
        "법령": root,
    }


def main():
    if not API_OC:
        raise SystemExit("LAW_API_OC 설정 필요")

    run_id = new_run_id()
    started_at = now_kst()
    reference_date = started_at[:10]
    output = OUTPUT_DIR / run_id

    try:
        records = []

        with requests.Session() as session:
            for name in TARGETS:
                records.append(
                    collect_law(
                        session, name,
                        reference_date.replace("-", ""),
                    )
                )
                time.sleep(0.3)

        if len(records) != len(TARGETS):
            raise ValueError("수집 건수 불일치")

        assert_no_secret(
            json.dumps(records, ensure_ascii=False),
            [API_OC],
        )

        # 기존 원천 데이터 보존
        output.mkdir(parents=True, exist_ok=False)
        path = output / "rental_laws.json"

        write_json_atomic(path, records)

        write_manifest(
            output / "manifest.json",
            {
                "dataset_id": "rental_laws",
                "run_id": run_id,
                "status": "success",
                "collection_version": VERSION,
                "reference_date": reference_date,
                "started_at": started_at,
                "finished_at": now_kst(),
                "expected_count": len(TARGETS),
                "collected_count": len(records),
                "failed_count": 0,
                "files": [file_entry(path, DATA_DIR)],
            },
            secrets=[API_OC],
        )

        print("\n=== COLLECTION COMPLETE ===")
        print("COLLECTION: PASS")
        print("TOTAL LAWS:", len(records))
        print("RUN ID:", run_id)
        print("OUTPUT:", output)

    except (
        requests.RequestException,
        ValueError, KeyError, TypeError, OSError,
    ) as exc:
        print("COLLECTION: FAIL", safe_error(exc, [API_OC]))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()