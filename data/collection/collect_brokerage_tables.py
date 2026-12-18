import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT_PATH = ROOT_DIR / "data/storage/raw/brokerage_tables.json"

URL = "https://land.seoul.go.kr/land/broker/brokerageCommission.do"

TARGETS = {
    "housing": ["거래내용", "거래금액", "상한요율", "한도액"],
    "officetel": ["적용대상", "거래내용", "상한요율"],
    "other": ["거래내용", "상한요율"],
}


def collect_tables():
    response = requests.get(
        URL,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=(10, 60),
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.content, "html.parser")
    records = {}

    for table in soup.find_all("table"):
        rows = [
            [
                {
                    "text": cell.get_text(" ", strip=True),
                    "rowspan": int(cell.get("rowspan", 1)),
                    "colspan": int(cell.get("colspan", 1)),
                }
                for cell in tr.find_all(["th", "td"], recursive=False)
            ]
            for tr in table.find_all("tr")
            if tr.find_parent("table") is table
        ]

        rows = [row for row in rows if row]

        for index, row in enumerate(rows):
            headers = [
                "".join(cell["text"].split())
                for cell in row
            ]

            for category, expected in TARGETS.items():
                if headers == expected and category not in records:
                    data = rows[index + 1:]

                    if not data:
                        continue

                    records[category] = {
                        "columns": headers,
                        "rows": data,
                    }

                    print(
                        f"COLLECT: PASS | "
                        f"{category} | ROWS={len(data)}"
                    )

    if set(records) != set(TARGETS):
        missing = set(TARGETS) - set(records)
        raise ValueError(f"요율표 수집 누락: {missing}")

    return {
        "source": "서울부동산정보광장",
        "source_url": URL,
        "region": "서울특별시",
        "collected_at": datetime.now(
            ZoneInfo("Asia/Seoul")
        ).isoformat(),
        "tables": records,
    }


def main():
    try:
        data = collect_tables()

        OUTPUT_PATH.parent.mkdir(
            parents=True, exist_ok=True
        )

        temp_path = OUTPUT_PATH.with_suffix(".tmp")
        temp_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp_path.replace(OUTPUT_PATH)

        print(f"SAVED: {OUTPUT_PATH}")
        print(f"TOTAL TABLES: {len(data['tables'])}")
        print("COLLECTION: PASS")

    except (requests.RequestException, ValueError, OSError) as exc:
        print(f"COLLECTION: FAIL - {exc}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()