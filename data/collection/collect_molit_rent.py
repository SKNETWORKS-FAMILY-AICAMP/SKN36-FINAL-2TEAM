"""수도권 전월세 실거래가를 국토교통부 API 4종에서 수집한다."""

import argparse
import csv
import http.client
import json
import math
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from threading import Event
from pathlib import Path
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[2]
STORAGE = ROOT / "data" / "storage"
CODE_FILE = STORAGE / "interim" / "국토교통부_수도권_법정동_20260630.csv"
OUTPUT = STORAGE / "raw" / "전월세_실거래가"
KST = timezone(timedelta(hours=9))
HOST = "apis.data.go.kr"
SERVICES = {"Apt": "아파트", "RH": "연립·다세대", "SH": "단독·다가구", "Offi": "오피스텔"}
FIELDS = (
    "sggCd", "sggNm", "umdNm", "aptNm", "mhouseNm", "offiNm", "houseType",
    "jibun", "buildYear", "floor", "excluUseAr", "totalFloorAr", "dealYear",
    "dealMonth", "dealDay", "deposit", "monthlyRent", "contractTerm",
    "contractType", "useRRRight", "preDeposit", "preMonthlyRent",
)
HEADER = ("계약년월", "LAWD_CD", "주택유형", *FIELDS, "기타필드_JSON")


class CollectionError(Exception):
    """A diagnostic that can safely be printed without connection details."""


class DailyLimit(CollectionError):
    pass


class RetryableError(CollectionError):
    pass


class PageSizeError(CollectionError):
    pass


def load_key():
    try:
        lines = (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise CollectionError(".env 파일을 읽을 수 없습니다.") from None

    candidates = {}
    for line in lines:
        match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*", line)
        if not match:
            continue
        name, value = match.groups()
        value = re.split(r"\s+#", value, maxsplit=1)[0].strip().strip("\"'")
        if (
            re.search(r"MOLIT|DATA_?GO_?KR|RTMS|PUBLIC_?DATA|OPENDATA", name, re.I)
            and re.fullmatch(r"[A-Za-z0-9+/=_-]{24,200}", value)
        ):
            candidates[name.upper()] = value

    if "MOLIT_API_KEY" in candidates:
        return candidates["MOLIT_API_KEY"]
    decoded_keys = set(candidates.values())
    if len(decoded_keys) == 1:
        return decoded_keys.pop()
    raise CollectionError(".env의 MOLIT_API_KEY에 디코딩된 인증키를 설정해 주세요.")


def load_districts():
    districts = {}
    with CODE_FILE.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            code = row["법정동코드"]
            if re.fullmatch(r"(?:11|28|41)[0-9]{8}", code) and row["읍면동명"].strip():
                districts[code[:5]] = row["시군구명"]
    if {code[:2] for code in districts} != {"11", "28", "41"}:
        raise CollectionError("수도권 법정동코드에 서울·인천·경기의 조회 구역이 모두 있어야 합니다.")
    return dict(sorted(districts.items()))


class Client:
    def __init__(self, key, daily_limit):
        self.key = key
        self.daily_limit = daily_limit
        self.calls = Counter()
        self.last_request = None

    def get_page(self, month, district, service, page_no, page_size):
        for attempt in range(3):
            if self.last_request is not None:
                time.sleep(max(0, 0.35 - (time.monotonic() - self.last_request)))
            day = datetime.now(KST).date()
            if self.calls[day] >= self.daily_limit:
                raise DailyLimit(f"{SERVICES[service]}의 이번 실행 호출 상한에 도달했습니다.")
            self.calls[day] += 1
            self.last_request = time.monotonic()
            try:
                return self.request(month, district, service, page_no, page_size)
            except RetryableError:
                if attempt == 2:
                    raise
                time.sleep(2 ** (attempt + 1))

    def request(self, month, district, service, page_no, page_size):
        name = f"RTMSDataSvc{service}Rent"
        query = urlencode({
            "serviceKey": self.key, "LAWD_CD": district, "DEAL_YMD": month,
            "pageNo": page_no, "numOfRows": page_size,
        })
        connection = http.client.HTTPSConnection(HOST, timeout=35)
        try:
            connection.request("GET", f"/1613000/{name}/get{name}?{query}")
            response = connection.getresponse()
            status, raw = response.status, response.read()
        except (OSError, http.client.HTTPException):
            raise RetryableError("공식 API와 통신하지 못했습니다.") from None
        finally:
            connection.close()

        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            if status in (429, 500, 502, 503, 504):
                raise RetryableError(f"공식 API가 HTTP {status}를 반환했습니다.") from None
            raise CollectionError(f"공식 API 응답을 읽을 수 없습니다(HTTP {status}).") from None
        code = (root.findtext("header/resultCode") or root.findtext("cmmMsgHeader/returnReasonCode") or "").strip()
        if code == "22":
            raise DailyLimit(f"공식 API가 {SERVICES[service]}의 일일 호출 한도 초과(22)를 반환했습니다.")
        if code in ("01", "04", "05", "23") or status in (429, 500, 502, 503, 504):
            reason = code if code in ("01", "04", "05", "23") else f"HTTP {status}"
            raise RetryableError(f"공식 API의 일시적 오류가 반복되었습니다({reason}).")
        if status != 200 or code not in ("00", "000"):
            reason = code if re.fullmatch(r"[0-9]{1,3}", code) else f"HTTP {status}"
            raise CollectionError(f"공식 API가 요청을 처리하지 못했습니다({reason}).")

        try:
            total = int(root.findtext("body/totalCount", ""))
            actual_size = int(root.findtext("body/numOfRows", ""))
            actual_page = int(root.findtext("body/pageNo", ""))
        except ValueError:
            raise CollectionError("응답에서 페이지 정보를 확인할 수 없습니다.") from None
        if total < 0 or not 1 <= actual_size <= page_size or actual_page != page_no:
            raise CollectionError("요청과 응답의 페이지 정보가 일치하지 않습니다.")

        rows = [{field.tag: field.text or "" for field in item} for item in root.findall("body/items/item")]
        expected = min(actual_size, max(0, total - (page_no - 1) * actual_size))
        if len(rows) != expected:
            if page_no == 1 and page_size > 100 and len(rows) == 100:
                raise PageSizeError("페이지 크기를 100건으로 줄여 다시 요청합니다.")
            raise CollectionError("응답의 거래 행 수가 페이지 정보와 일치하지 않습니다.")
        for row in rows:
            if (
                row.get("sggCd", "").strip() != district
                or row.get("dealYear", "").strip() != month[:4]
                or row.get("dealMonth", "").strip().zfill(2) != month[4:]
            ):
                raise CollectionError("응답에 지정한 구 또는 계약월과 일치하지 않는 거래가 있습니다.")
        return total, actual_size, rows


def collect_partition(client, month, district, service, page_size):
    try:
        total, effective_size, rows = client.get_page(month, district, service, 1, page_size)
    except PageSizeError:
        total, effective_size, rows = client.get_page(month, district, service, 1, 100)

    for page_no in range(2, math.ceil(total / effective_size) + 1):
        reported_total, reported_size, page_rows = client.get_page(
            month, district, service, page_no, effective_size,
        )
        if (reported_total, reported_size) != (total, effective_size):
            raise CollectionError("수집 중 원본의 페이지 정보가 바뀌었습니다.")
        rows.extend(page_rows)
    return rows


def read_saved_rows(path, month, districts):
    rows_by_district = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        if tuple(next(reader, ())) != HEADER:
            raise CollectionError(f"CSV 헤더가 기존 형식과 다릅니다. {path.name}")
        for row in reader:
            if (
                len(row) != len(HEADER) or row[0] != month or row[1] not in districts
                or row[1] != row[3] or row[2] not in SERVICES.values()
            ):
                raise CollectionError(f"CSV에 지역이나 계약월이 일치하지 않는 행이 있습니다. {path.name}")
            rows_by_district.setdefault(row[1], []).append(row)
    return rows_by_district


def publish_csv(target, month, saved, results, finished, *, partial=False):
    with tempfile.NamedTemporaryFile(
        dir=OUTPUT, prefix=".rtms-", suffix=".tmp", delete=False,
        mode="w", encoding="utf-8-sig", newline="",
    ) as output:
        temp = Path(output.name)
        try:
            writer = csv.writer(output)
            writer.writerow(HEADER)
            count = 0
            for district in sorted(saved.keys() | finished):
                if district in saved:
                    writer.writerows(saved[district])
                    count += len(saved[district])
                    continue
                for service, label in SERVICES.items():
                    rows = results[service][district]
                    for row in rows:
                        extra = {name: value for name, value in row.items() if name not in FIELDS}
                        writer.writerow((
                            month, district, label, *(row.get(field, "") for field in FIELDS),
                            json.dumps(extra, ensure_ascii=False) if extra else "",
                        ))
                    count += len(rows)
            output.flush()
            os.fsync(output.fileno())
            output.close()

            if partial:
                temp.replace(target)
            elif os.name == "nt":
                temp.rename(target)
            else:
                os.link(temp, target)
        finally:
            output.close()
            temp.unlink(missing_ok=True)
    return count


def collect_service(client, service, month, districts, page_size, stop, results):
    for district in districts:
        if stop.is_set():
            break
        try:
            results[district] = collect_partition(client, month, district, service, page_size)
        except CollectionError as error:
            stop.set()
            raise CollectionError(f"{month} {district} {SERVICES[service]} | {error}") from None


def run(month, page_size, daily_limit):
    target = OUTPUT / f"수도권_전월세_실거래가_{month}.csv"
    if target.is_file():
        print(f"수도권 CSV는 이미 저장되었습니다 | {target.name}")
        return 0

    districts = load_districts()
    partial = OUTPUT / f"수도권_전월세_실거래가_{month}_부분.csv"
    legacy_seoul = OUTPUT / f"서울_전월세_실거래가_{month}.csv"
    saved = read_saved_rows(partial, month, districts) if partial.is_file() else {}
    completed = set(saved)
    if legacy_seoul.is_file():
        seoul = {code for code in districts if code.startswith("11")}
        old = read_saved_rows(legacy_seoul, month, seoul)
        if any(saved.get(code, rows) != rows for code, rows in old.items()):
            raise CollectionError("부분 CSV의 서울 거래가 기존 서울 CSV와 일치하지 않습니다.")
        saved.update(old)
        completed.update(seoul)

    todo = [code for code in districts if code not in completed]
    results = {service: {} for service in SERVICES}
    calls = 0
    error = None
    if todo:
        key = load_key()
        clients = {service: Client(key, daily_limit) for service in SERVICES}
        stop = Event()
        with ThreadPoolExecutor(max_workers=len(SERVICES)) as pool:
            jobs = [
                pool.submit(collect_service, client, service, month, todo, page_size, stop, results[service])
                for service, client in clients.items()
            ]
            try:
                for job in as_completed(jobs):
                    job.result()
            except CollectionError as exc:
                error = exc
                stop.set()
            except KeyboardInterrupt:
                error = CollectionError("중단 요청을 받았습니다.")
                stop.set()
        calls = sum(client.calls.total() for client in clients.values())

    finished = set.intersection(*(set(rows) for rows in results.values()))
    if len(finished) != len(todo):
        if finished or (saved and not partial.is_file()):
            count = publish_csv(partial, month, saved, results, finished, partial=True)
            print(f"완료한 구역의 부분 CSV 저장 | {partial.name} | {count:,}건")
        print(error or "일부 구역의 자료가 아직 완료되지 않았습니다.")
        print("같은 명령으로 수집을 이어갈 수 있습니다.")
        return 2

    count = publish_csv(target, month, saved, results, finished)
    legacy_seoul.unlink(missing_ok=True)
    partial.unlink(missing_ok=True)
    print(f"수도권 CSV 저장 완료 | {target.name} | {count:,}건 | 이번 실행 API 호출 {calls:,}회")
    return 0


@contextmanager
def collection_lock():
    if os.name == "nt":
        try:
            # Windows는 프로세스가 종료되면 임시 잠금 파일을 자동 삭제한다.
            lock = os.open(OUTPUT / ".rtms.lock", os.O_CREAT | os.O_EXCL | os.O_TEMPORARY)
        except FileExistsError:
            raise CollectionError("다른 전월세 수집 작업이 실행 중입니다.") from None
    else:
        import fcntl

        lock = os.open(OUTPUT, os.O_RDONLY)
    try:
        if os.name != "nt":
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise CollectionError("다른 전월세 수집 작업이 실행 중입니다.") from None
        yield
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description="서울·인천·경기의 전월세 실거래가 4종을 수집합니다.")
    parser.add_argument("--month", default="202610", help="계약년월 YYYYMM (기본값 202610)")
    parser.add_argument("--page-size", default=500, type=int, help="첫 페이지 요청 행 수 (기본값 500)")
    parser.add_argument("--daily-limit", default=10000, type=int, help="이번 실행의 서비스별 하루 호출 상한 (기본값 10000)")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", args.month):
        parser.error("--month에 유효한 계약년월 YYYYMM을 입력하세요.")
    if not 1 <= args.page_size <= 1000 or not 1 <= args.daily_limit <= 10000:
        parser.error("--page-size는 1~1000, --daily-limit은 1~10000 범위로 입력하세요.")

    try:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        with collection_lock():
            return run(args.month, args.page_size, args.daily_limit)
    except CollectionError as error:
        print(error, flush=True)
        return 2
    except Exception as error:
        print(f"수집 작업 중 오류가 발생했습니다({type(error).__name__}).", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
