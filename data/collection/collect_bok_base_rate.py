
import csv
import os
import time
import tempfile
from pathlib import Path
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv


# =========================
# 1. 환경 설정
# =========================

ROOT_DIR = Path(__file__).resolve().parents[2]

load_dotenv(ROOT_DIR / ".env")

API_KEY = os.getenv("ECOS_API_KEY", "").strip()
BASE_URL = "https://ecos.bok.or.kr/api/StatisticSearch"

STAT_CODE = "722Y001"
ITEM_CODE = "0101000"
CYCLE = "D"

START_DATE = "19990506"
END_DATE = datetime.now(
    ZoneInfo("Asia/Seoul")
).strftime("%Y%m%d")

PAGE_SIZE = 1000
MAX_RETRIES = 4

STORAGE = Path(
    os.getenv("ESCAPEHOME_DATA_STORAGE")
    or ROOT_DIR / "data" / "storage"
).expanduser().resolve()

OUTPUT_PATH = STORAGE / "raw" / "finance" / "bok_base_rate.csv"

# =========================
# 2. API 요청
# =========================

def fetch_page(session, start, end, start_date, end_date):
    url = (
        f"{BASE_URL}/{API_KEY}/json/kr/"
        f"{start}/{end}/{STAT_CODE}/{CYCLE}/"
        f"{start_date}/{end_date}/{ITEM_CODE}/"
    )

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = session.get(
                url,
                timeout=(10, 60),
            )
            response.raise_for_status()
            payload = response.json()

        except (requests.RequestException, ValueError) as exc:
            print(
                f"RETRY {attempt}/{MAX_RETRIES} "
                f"error={type(exc).__name__}"
            )

            if attempt == MAX_RETRIES:
                raise RuntimeError("API 요청 실패") from None

            time.sleep(2 ** (attempt - 1))
            continue

        if "StatisticSearch" not in payload:
            result = payload.get("RESULT", {})

            raise RuntimeError(
                f"ECOS API 오류: "
                f"{result.get('CODE', 'UNKNOWN')}"
            )

        return payload["StatisticSearch"]

    raise RuntimeError("최대 재시도 횟수 초과")


# =========================
# 3. API 연결 테스트
# =========================

def test_connection(session):
    print("=== API KEY CHECK ===")

    if not API_KEY:
        raise ValueError("ECOS_API_KEY가 설정되지 않았습니다.")

    print("KEY LOADED: PASS")
    print(f"KEY LENGTH: {len(API_KEY)}")
    print("KEY NAME: ECOS_API_KEY")

    print("\n=== API CONNECTION TEST ===")

    result = fetch_page(
        session,
        1,
        1,
        "20240101",
        "20240131",
    )

    rows = result.get("row", [])

    if not rows:
        raise RuntimeError("테스트 데이터가 없습니다.")

    print("CONNECTION: PASS")
    print(f"SAMPLE: {rows[0]}")


# =========================
# 4. 전체 데이터 수집
# =========================

def collect_data(session):
    print("\n=== DATA COLLECTION ===")
    print(f"PERIOD: {START_DATE} ~ {END_DATE}")

    records = []
    start = 1
    total_count = None

    while total_count is None or start <= total_count:
        end = start + PAGE_SIZE - 1

        if total_count is not None:
            end = min(end, total_count)

        result = fetch_page(
            session,
            start,
            end,
            START_DATE,
            END_DATE,
        )

        current_total = int(result["list_total_count"])
        rows = result.get("row", [])

        if total_count is None:
            total_count = current_total
            print(f"TOTAL COUNT: {total_count:,}")

        elif total_count != current_total:
            raise RuntimeError("수집 중 전체 건수 변경")

        expected_count = min(end, total_count) - start + 1

        if not rows or len(rows) != expected_count:
            raise RuntimeError(
                f"페이지 데이터 누락: "
                f"expected={expected_count}, "
                f"actual={len(rows)}"
            )

        records.extend(rows)

        print(
            f"COLLECTED: "
            f"{len(records):,}/{total_count:,}"
        )

        start += len(rows)
        time.sleep(0.3)

    return records, total_count


# =========================
# 5. 원천 데이터 무결성 확인
# =========================

def validate_data(records, total_count):
    print("\n=== DATA VALIDATION ===")

    if not records or len(records) != total_count:
        raise ValueError("전체 데이터 건수 불일치")

    dates = set()

    for row in records:
        date = row.get("TIME")
        value = row.get("DATA_VALUE")

        if not date or value in (None, ""):
            raise ValueError("필수값 누락")

        datetime.strptime(date, "%Y%m%d")

        if not START_DATE <= date <= END_DATE:
            raise ValueError(f"수집 기간 오류: {date}")

        try:
            rate = Decimal(str(value))

            if not rate.is_finite():
                raise ValueError("유효하지 않은 금리값")

        except InvalidOperation:
            raise ValueError(f"금리 데이터 오류: {value}") from None

        if date in dates:
            raise ValueError(f"중복 날짜: {date}")

        if row.get("STAT_CODE") != STAT_CODE:
            raise ValueError("통계표 코드 불일치")

        if row.get("ITEM_CODE1") != ITEM_CODE:
            raise ValueError("항목 코드 불일치")

        dates.add(date)

    print("ROW COUNT: PASS")
    print("REQUIRED FIELDS: PASS")
    print("DATE FORMAT: PASS")
    print("RATE VALUE: PASS")
    print("DUPLICATE DATE: PASS")
    print("STATISTIC CODE: PASS")


# =========================
# 6. 원천 CSV 저장
# =========================

def save_data(records):
    OUTPUT_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8-sig",
            newline="",
            dir=OUTPUT_PATH.parent,
            suffix=".tmp",
            delete=False,
        ) as file:
            temp_path = Path(file.name)

            writer = csv.DictWriter(
                file,
                fieldnames=list(records[0].keys()),
            )

            writer.writeheader()
            writer.writerows(records)

        # 수집 및 저장 성공 시에만 기존 파일 교체
        temp_path.replace(OUTPUT_PATH)

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    print("\n=== SAVE COMPLETE ===")
    print(f"FILE: {OUTPUT_PATH}")
    print(f"ROWS: {len(records):,}")


# =========================
# 7. 실행
# ========================= 

def main():
    try:
        with requests.Session() as session:
            test_connection(session)
            records, total_count = collect_data(session)

        validate_data(records, total_count)
        save_data(records)

        latest = max(
            records,
            key=lambda row: row["TIME"],
        )

        print("\n=== LATEST BASE RATE ===")
        print(f"DATE: {latest['TIME']}")
        print(f"RATE: {latest['DATA_VALUE']}%")

        print("\nCOLLECTION: PASS")

    except (RuntimeError, ValueError, OSError, KeyError) as exc:
        print(f"\nCOLLECTION: FAIL - {exc}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
