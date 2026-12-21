"""마이홈포털 공공임대주택 모집공고(C09)를 받아 원본으로 저장한다.

출처: https://www.data.go.kr/data/15108420/openapi.do (국토교통부, 실시간)
실행(레포 루트에서): python -m data.collection.collect_public_rental_notices [--begin YYYYMM --end YYYYMM]

- 인증키는 .env의 PUBLIC_DATA_API_KEY에서 읽는다. 키는 출력·저장하지 않는다.
- 실행마다 data/storage/raw/policy/public_rental_notices/runs/<run_id>/에 새로 저장하고,
  모든 쪽을 받은 실행만 latest_success.json으로 가리킨다. 실패하면 이전 정상 결과가 그대로 남는다.
- 지난 정상 수집과 내용이 같으면 새 파일을 만들지 않는다(같은 날 다시 실행해도 중복 없음).
"""

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import unquote

import requests
from dotenv import load_dotenv

from data.common.manifest import (
    decide_status, file_entry, load_latest_success, new_run_id, now_kst,
    publish_latest_success, write_json_atomic, write_manifest,
)
from data.common.redaction import assert_no_secret, redact_params

DATASET_ID = "public_rental_notices"
ENDPOINT = "https://apis.data.go.kr/1613000/HWSPR02/rsdtRcritNtcList"
SOURCE_URL = "https://www.data.go.kr/data/15108420/openapi.do"
KEY_NAME = "PUBLIC_DATA_API_KEY"

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
RAW_DIR = Path("storage/raw/policy") / DATASET_ID  # data 폴더 기준
SNAPSHOT = f"{DATASET_ID}.json"

PAGE_SIZE = 100
MAX_PAGES = 300  # 개발계정 하루 호출 한도 1,000회를 넘지 않게 막는다
MAX_RETRIES = 4
MAX_PASSES = 3  # 받는 도중 공고가 늘어 전체 건수가 바뀌면 처음부터 다시 받는 횟수


class CollectionError(Exception):
    """인증키가 들어 있지 않아 그대로 출력해도 되는 오류."""


class RetryableError(CollectionError):
    pass


class TotalChanged(CollectionError):
    pass


def load_key():
    load_dotenv(ROOT / ".env")
    key = os.getenv(KEY_NAME, "").strip()
    if not key:
        raise CollectionError(f".env에 {KEY_NAME}가 없습니다.")
    # 포털은 인코딩 키와 디코딩 키를 함께 준다. requests가 다시 인코딩하므로 디코딩 키로 맞춘다.
    return unquote(key) if "%" in key else key


def parse_payload(response):
    """정상 응답이면 (items, total_count). 오류는 키가 없는 짧은 문구로만 알린다."""
    if response.status_code == 429 or response.status_code >= 500:
        raise RetryableError(f"HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        # 인증키 오류 등은 JSON이 아니라 XML이나 짧은 글로 온다. 본문 대신 오류 코드만 꺼낸다.
        codes = re.findall(r"\b(?:[A-Z]+_)+(?:ERROR|EXCEPTION|KEY|EXPIRED|REGISTERED|EXCEEDS)\w*\b", response.text)
        detail = codes[0] if codes else "JSON이 아닌 응답"
        if detail.startswith("SERVICE_TIME_OUT") or (not codes and response.ok):
            raise RetryableError(detail) from None
        raise CollectionError(f"API 오류: {detail} (HTTP {response.status_code})") from None
    if not response.ok:
        raise CollectionError(f"HTTP {response.status_code}")

    root = payload.get("response", payload) if isinstance(payload, dict) else {}
    header, body = root.get("header") or {}, root.get("body") or {}
    code = re.sub(r"\W", "", str(header.get("resultCode", "")))[:10]
    if code == "03":  # 데이터 없음
        return [], 0
    if code == "02":  # 데이터베이스 에러
        raise RetryableError("API 결과코드 02")
    if code != "00":
        raise CollectionError(f"API 결과코드 {code or '없음'}")

    items = body.get("item", body.get("items"))
    if isinstance(items, dict) and set(items) == {"item"}:
        items = items["item"]
    if isinstance(items, dict):
        items = [items]
    items = items or []
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise CollectionError("응답의 item 구조가 예상과 다릅니다.")
    try:
        return items, int(body["totalCount"])
    except (KeyError, TypeError, ValueError):
        raise CollectionError("응답에 totalCount가 없습니다.") from None


def fetch_page(session, key, params, page_no, sleep=time.sleep):
    query = {"serviceKey": key, **params, "pageNo": page_no, "numOfRows": PAGE_SIZE, "_type": "json"}
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            try:
                response = session.get(ENDPOINT, params=query, timeout=(10, 60))
            except requests.RequestException as exc:
                # 예외 문구에는 키가 든 주소가 들어갈 수 있어 종류만 남긴다.
                raise RetryableError(type(exc).__name__) from None
            return parse_payload(response)
        except RetryableError as exc:
            print(f"RETRY {attempt}/{MAX_RETRIES} page={page_no} error={exc}")
            if attempt == MAX_RETRIES:
                raise CollectionError(f"{page_no}쪽 요청 실패: {exc}") from None
            sleep(2 ** (attempt - 1))


def collect_once(session, key, params, sleep=time.sleep):
    items, total, page_no = [], None, 0
    while total is None or len(items) < total:
        page_no += 1
        if page_no > MAX_PAGES:
            raise CollectionError(f"{MAX_PAGES}쪽을 넘었습니다. --begin, --end로 기간을 줄여 주세요.")
        rows, current = fetch_page(session, key, params, page_no, sleep)
        if total is not None and current != total:
            raise TotalChanged(f"전체 건수 변경: {total:,} -> {current:,}")
        total = current
        if not rows and len(items) < total:
            raise CollectionError(f"{page_no}쪽이 비어 있습니다: {len(items):,}/{total:,}")
        items.extend(rows)
        print(f"COLLECTED: {len(items):,}/{total:,}")
        sleep(0.3)
    if len(items) != total:
        raise CollectionError(f"건수 불일치: 받은 {len(items):,} != 전체 {total:,}")
    if not items:
        raise CollectionError("공고가 0건입니다. 조회 조건을 확인해 주세요.")
    return items, total, page_no


def collect(session, key, params, sleep=time.sleep):
    for attempt in range(1, MAX_PASSES + 1):
        try:
            return collect_once(session, key, params, sleep)
        except TotalChanged as exc:
            print(f"RESTART {attempt}/{MAX_PASSES} {exc}")
    raise CollectionError("받는 도중 전체 건수가 계속 바뀝니다. 잠시 뒤 다시 실행해 주세요.")


def items_digest(items):
    text = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def save(items, total, pages, params, key, *, root=DATA, started_at=None):
    """새 실행 폴더에 저장하고 latest_success를 옮긴다. 지난 정상 수집과 같으면 저장하지 않고 None."""
    base = Path(root).resolve() / RAW_DIR
    digest = items_digest(items)
    latest = load_latest_success(base)
    if latest and latest.get("items_sha256") == digest:
        return None

    run_id = new_run_id()
    folder = base / "runs" / run_id
    folder.mkdir(parents=True, exist_ok=False)
    collected_at = now_kst()
    snapshot = {
        "dataset_id": DATASET_ID,
        "source_provider": "국토교통부 마이홈포털",
        "source_url": SOURCE_URL,
        "endpoint": ENDPOINT,
        "request_params": redact_params({**params, "numOfRows": PAGE_SIZE}, [key]),
        "collected_at": collected_at,
        "total_count": total,
        "page_count": pages,
        "items_sha256": digest,
        "items": items,
    }
    assert_no_secret(json.dumps(snapshot, ensure_ascii=False), [key])
    write_json_atomic(folder / SNAPSHOT, snapshot)

    manifest = {
        "dataset_id": DATASET_ID,
        "run_id": run_id,
        "status": decide_status(total, len(items), 0),
        "started_at": started_at or collected_at,
        "finished_at": now_kst(),
        "collected_at": collected_at,
        "source_url": SOURCE_URL,
        "request_params": snapshot["request_params"],
        "total_count": total,
        "page_count": pages,
        "items_sha256": digest,
        "files": [file_entry(folder / SNAPSHOT, base)],
    }
    write_manifest(folder / "manifest.json", manifest, [key])
    publish_latest_success(base, folder / "manifest.json", manifest)
    return folder / SNAPSHOT


def yyyymm(value):
    if not re.fullmatch(r"20\d{2}(0[1-9]|1[0-2])", value):
        raise argparse.ArgumentTypeError("YYYYMM 형식으로 적어 주세요.")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--begin", type=yyyymm, help="모집공고월 시작(YYYYMM). 없으면 API 기본값")
    parser.add_argument("--end", type=yyyymm, help="모집공고월 종료(YYYYMM). 없으면 API 기본값")
    args = parser.parse_args()
    # 서울 밖 공고도 원본으로 남기므로 지역 조건은 걸지 않는다. 서울만 고르는 일은 전처리가 한다.
    params = {k: v for k, v in (("yearMtBegin", args.begin), ("yearMtEnd", args.end)) if v}

    started_at = now_kst()
    try:
        key = load_key()
        print("KEY LOADED: PASS")
        with requests.Session() as session:
            items, total, pages = collect(session, key, params)
        output = save(items, total, pages, params, key, started_at=started_at)
    except (CollectionError, OSError, ValueError) as exc:
        message = str(exc) if isinstance(exc, CollectionError) else type(exc).__name__
        print(f"COLLECTION: FAIL - {message}")
        raise SystemExit(1) from None

    print(f"\nROWS: {total:,}")
    print(f"FIELDS: {', '.join(sorted({name for item in items for name in item}))}")
    if output is None:
        print("지난 정상 수집과 내용이 같아 새 파일을 만들지 않았습니다.")
    else:
        print(f"FILE: data/{output.relative_to(DATA).as_posix()}")
    print("COLLECTION: PASS")


if __name__ == "__main__":
    main()
