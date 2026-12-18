"""전세사기 피해예방 사례 원천 데이터 수집 (WBS-045)

수집 대상 (조건은 data/configs/sources.yaml의 params에서 읽음)
  prec    : 국가법령정보 공동활용 판례 목록 + 판례 본문 (LAW_API_OC)
  lifelaw : 공공데이터포털 생활법령 관심규정 분류·개요·관련 판례 (PUBLIC_DATA_API_KEY)
  qa      : 공공데이터포털 백문백답 분류별 목록 (PUBLIC_DATA_API_KEY)

실행 (레포 루트에서)
  python -m data.collection.collect_law_prevention_cases prec
  python -m data.collection.collect_law_prevention_cases prec --refresh-all
  python -m data.collection.collect_law_prevention_cases lifelaw
  python -m data.collection.collect_law_prevention_cases qa
  python -m data.collection.collect_law_prevention_cases all
  python -m data.collection.collect_law_prevention_cases check   # 소규모 연결 확인, 저장 안 함
  python -m data.collection.collect_law_prevention_cases prec --max-requests 500

저장: 실행마다 {원천}/runs/{run_id}/ 아래 독립 데이터셋을 만들고,
전체 수집·검증이 성공한 실행만 {원천}/latest_success.json으로 가리킨다.
이전 실행의 파일은 수정하지 않는다. 같은 출력 경로의 동시 실행은 지원하지 않는다.

종료 코드: 0 success / 1 failed / 2 partial
기존 api_quickstart.py(개인 작업용)의 요청 규격을 유지하고,
재시도·응답 검증·인증값 마스킹·manifest 기록을 보완했다.
"""

import argparse
import json
import os
import shutil
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
import yaml
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]

# 스크립트 경로로 직접 실행해도 data.common을 import할 수 있게 한다.
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from data.common.manifest import (  # noqa: E402
    decide_status,
    file_entry,
    git_commit,
    load_latest_success,
    new_run_id,
    now_kst,
    publish_latest_success,
    read_json,
    sha256_file,
    write_json_atomic,
    write_manifest,
)
from data.common.redaction import (  # noqa: E402
    assert_no_secret,
    contains_secret,
    redact,
    redact_params,
    redact_text,
    safe_error,
)


# =========================
# 1. 환경 설정
# =========================

CONFIG_PATH = ROOT_DIR / "data/configs/sources.yaml"
OUTPUT_DIR = ROOT_DIR / "data/storage/raw/legal/prevention_cases"
COLLECTOR = "data/collection/collect_law_prevention_cases.py"

PREC_SOURCE = "law_precedent_housing_lease"
LIFELAW_SOURCE = "lifelaw_rules"
QA_SOURCE = "lifelaw_qa"

SECRET_ENVS = ("LAW_API_OC", "PUBLIC_DATA_API_KEY")

TIMEOUT = (10, 60)
MAX_RETRIES = 3
MAX_CONSECUTIVE_FAILURES = 5

# HTTP 429의 Retry-After는 이 시간(초) 이하일 때만 따른다.
# 더 길면 이번 실행에서는 재시도하지 않는다. (원천의 공식 호출 한도와 무관한 코드 안전장치)
MAX_RETRY_AFTER_SEC = 60

# 판례 본문 필수 필드 (기존 434건에서 모두 값이 있던 필드)
# 판시사항·판결요지·참조조문·참조판례는 원래 빈 값인 판례가 있어 제외
PREC_REQUIRED_FIELDS = (
    "판례정보일련번호",
    "사건명",
    "사건번호",
    "선고일자",
    "법원명",
    "판례내용",
)

EXIT_CODES = {"success": 0, "failed": 1, "partial": 2}


class ApiError(RuntimeError):
    """HTTP 응답은 받았지만 API 오류 본문이거나 예상한 구조가 아닌 경우."""


class CollectionError(RuntimeError):
    """건수 불일치, 페이지 누락, 중복 ID 등 수집 결과 검증 실패."""


class RequestLimitError(CollectionError):
    """--max-requests 상한 도달. 이후 요청은 보내지 않는다."""


class LimitedSession:
    """실제 HTTP 요청 수를 세고 상한에 도달하면 더 보내지 않는다.

    재시도 요청도 session.get을 거치므로 모두 횟수에 포함된다.
    """

    def __init__(self, session, max_requests=None):
        self.session = session
        self.max_requests = max_requests
        self.count = 0

    def get(self, *args, **kwargs):
        if self.max_requests is not None and self.count >= self.max_requests:
            raise RequestLimitError(f"요청 상한 도달 (max_requests={self.max_requests})")

        self.count += 1
        return self.session.get(*args, **kwargs)


def load_source(source_id, config_path=CONFIG_PATH):
    with Path(config_path).open(encoding="utf-8") as file:
        config = yaml.safe_load(file) or {}

    for source in config.get("sources", []):
        if source.get("source_id") == source_id:
            if not isinstance(source.get("params"), dict):
                raise ValueError(f"실행 설정(params) 없음: {source_id}")
            return source

    raise ValueError(f"원천 설정 없음: {source_id}")


def require_env(name):
    value = os.getenv(name, "").strip()

    if not value:
        raise ValueError(f"{name} 설정 필요")

    return value


def known_secrets():
    """마스킹 대상 인증값 (원천과 관계없이 모두 제거)."""
    return [
        value
        for value in (os.getenv(name, "").strip() for name in SECRET_ENVS)
        if value
    ]


def as_list(value):
    return value if isinstance(value, list) else [value] if value else []


def to_int(value, field):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ApiError(f"{field} 값 오류") from None


def to_count(value, field):
    """건수 필드: 정수이며 0 이상이어야 한다."""
    count = to_int(value, field)

    if count < 0:
        raise ApiError(f"{field} 음수: {count}")

    return count


def top_keys(payload):
    if isinstance(payload, dict):
        return list(payload.keys())[:5]
    return type(payload).__name__


# =========================
# 2. API 요청 및 응답 검증
# =========================

def request_json(session, url, params, check, secrets, interval):
    """GET 요청 후 JSON을 반환한다.

    연결 오류, 타임아웃, HTTP 5xx/429, HTTP 200의 API 오류 본문은
    MAX_RETRIES 회까지만 재시도한다. HTTP 4xx는 재시도하지 않는다.
    HTTP 429에 유효한 Retry-After가 있으면 MAX_RETRY_AFTER_SEC 이하일 때만 그만큼 기다린다.
    로그와 예외 메시지에는 요청 URL을 넣지 않는다 (인증값 포함 가능).
    """
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        wait = 2 ** (attempt - 1)

        try:
            response = session.get(url, params=params, timeout=TIMEOUT)
            time.sleep(interval)
            response.raise_for_status()

            content_type = response.headers.get("Content-Type", "").lower()

            if "text/html" in content_type:
                raise ApiError("HTML 오류 응답")

            try:
                payload = response.json()
            except ValueError:
                raise ApiError("JSON 아님 (XML 오류 응답 가능)") from None

            check(payload)
            return payload

        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)

            if status is not None and 400 <= status < 500 and status != 429:
                raise ApiError(f"HTTP {status} (재시도 안 함)") from None

            last_error = f"HTTP {status}"

            if status == 429:
                retry_after = parse_retry_after(exc.response.headers.get("Retry-After"))

                if retry_after is not None and retry_after > MAX_RETRY_AFTER_SEC:
                    raise ApiError(
                        f"HTTP 429 Retry-After {retry_after:.0f}초가 "
                        f"상한 {MAX_RETRY_AFTER_SEC}초 초과 (재시도 안 함)"
                    ) from None

                if retry_after is not None:
                    wait = retry_after

        except (requests.ConnectionError, requests.Timeout) as exc:
            last_error = type(exc).__name__

        except ApiError as exc:
            last_error = str(exc)

        print(
            f"RETRY {attempt}/{MAX_RETRIES} | "
            f"{redact_text(last_error, secrets)}"
        )

        if attempt < MAX_RETRIES:
            time.sleep(wait)

    raise ApiError(
        f"최대 재시도 초과: {redact_text(last_error, secrets)}"
    )


def parse_retry_after(value):
    """Retry-After 헤더(초 또는 HTTP 날짜)를 초로 변환. 해석할 수 없으면 None."""
    if value is None:
        return None

    value = str(value).strip()

    if value.isdigit():
        return float(value)

    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None

    if when is None:
        return None

    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)

    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def check_prec_list(payload):
    root = payload.get("PrecSearch") if isinstance(payload, dict) else None

    if not isinstance(root, dict) or "totalCnt" not in root:
        raise ApiError(f"판례 목록 응답 구조 오류: keys={top_keys(payload)}")


def check_prec_detail(payload):
    if not isinstance(payload, dict) or not isinstance(
        payload.get("PrecService"), dict
    ):
        raise ApiError(f"판례 본문 응답 구조 오류: keys={top_keys(payload)}")


def check_data_go_kr(payload):
    response = payload.get("response") if isinstance(payload, dict) else None
    header = response.get("header") if isinstance(response, dict) else None

    if not isinstance(header, dict):
        raise ApiError(f"공공데이터포털 응답 구조 오류: keys={top_keys(payload)}")

    code = str(header.get("resultCode", "")).strip()

    if code != "00":
        raise ApiError(
            f"API 오류 resultCode={code or 'UNKNOWN'} "
            f"resultMsg={header.get('resultMsg')}"
        )

    if not isinstance(response.get("body"), dict):
        raise ApiError("공공데이터포털 응답 body 없음")


def body_items(body):
    items = body.get("items")

    if isinstance(items, dict):
        return as_list(items.get("item"))

    if isinstance(items, list):
        return items

    return []


# =========================
# 3. 저장
# =========================

def save_json(path, payload, secrets):
    """인증값을 제거하고 잔존 여부를 확인한 뒤 원자적으로 저장한다."""
    data = redact(payload, secrets)
    assert_no_secret(json.dumps(data, ensure_ascii=False), secrets)
    return write_json_atomic(path, data)


def start_manifest(source, run_id, mode, request):
    return {
        "run_id": run_id,
        "source_id": source["source_id"],
        "collector": COLLECTOR,
        "mode": mode,
        "legacy": False,
        "started_at": now_kst(),
        "finished_at": None,
        "status": None,
        "request": request,
        "git_commit": git_commit(ROOT_DIR),
        "redaction": {"secret_envs": list(SECRET_ENVS)},
    }


def finish_manifest(manifest, base_dir, run_dir, files, secrets, session=None, request_start=0):
    """실행 manifest를 저장하고, success이면 검증 후 latest_success.json을 교체한다.

    이전 실행의 파일과 포인터는 partial/failed 실행에서 바뀌지 않는다.
    """
    manifest["finished_at"] = now_kst()
    manifest["files"] = [file_entry(path, base_dir) for path in files]
    # request_count: 이 원천 실행에서 보낸 HTTP 요청 수 (재시도 포함)
    # request_count_cumulative / max_requests: 같은 명령 실행(all 포함) 전체 누적값과 상한
    total_requests = getattr(session, "count", None)
    manifest["request_count"] = None if total_requests is None else total_requests - request_start
    manifest["request_count_cumulative"] = total_requests
    manifest["max_requests"] = getattr(session, "max_requests", None)

    manifest_path = write_manifest(run_dir / "manifest.json", manifest, secrets)

    if manifest["status"] == "success":
        try:
            publish_latest_success(base_dir, manifest_path, read_json(manifest_path))
            print(f"LATEST SUCCESS: {manifest['run_id']}")

        except (ValueError, OSError) as exc:
            manifest["status"] = "failed"
            manifest["error"] = f"데이터셋 검증 실패로 latest_success 미변경: {safe_error(exc, secrets)}"
            manifest_path = write_manifest(manifest_path, manifest, secrets)
            print(f"VERIFY FAIL: {manifest['error']}")
    else:
        print("LATEST SUCCESS: 변경 없음 (이번 실행은 success 아님)")

    print(f"MANIFEST: {manifest_path}")
    return manifest["status"]


def previous_ids(latest):
    return set(latest.get("target_ids", [])) if latest else set()


# =========================
# 4. 판례
# =========================

def prec_list_params(params, api_oc, page, display=None):
    # 기존 api_quickstart.py와 동일한 조건 (query 미사용)
    return {
        "OC": api_oc,
        "target": params["target"],
        "type": "JSON",
        "display": display or params["display"],
        "page": page,
        "search": params["search"],
        "datSrcNm": params["datSrcNm"],
        "JO": params["JO"],
    }


def prec_detail_params(params, api_oc, prec_id):
    return {
        "OC": api_oc,
        "target": params["target"],
        "ID": prec_id,
        "type": "JSON",
    }


def fetch_prec_list(session, params, api_oc, secrets, pages):
    """판례 목록 전체를 조회해 고유 판례일련번호 목록을 반환한다.

    받은 페이지 원문은 pages에 순서대로 추가한다 (실패해도 진단용으로 남김).
    """
    display = int(params["display"])
    interval = float(params["request_interval_sec"])

    ids = []
    total = None
    page = 1

    while True:
        payload = request_json(
            session,
            params["list_url"],
            prec_list_params(params, api_oc, page),
            check_prec_list,
            secrets,
            interval,
        )
        pages.append(payload)

        root = payload["PrecSearch"]
        current_total = to_count(root.get("totalCnt"), "totalCnt")

        if total is None:
            total = current_total
            print(f"TOTAL COUNT: {total:,}")

        elif current_total != total:
            raise CollectionError(
                f"수집 중 전체 건수 변경: {total} -> {current_total}"
            )

        if str(root.get("page")) != str(page):
            raise CollectionError(
                f"페이지 번호 불일치: request={page}, response={root.get('page')}"
            )

        # 정상 빈 결과는 totalCnt가 있고 prec 키가 없을 수 있다.
        items = as_list(root.get("prec"))
        expected = max(0, min(display, total - (page - 1) * display))

        if len(items) != expected:
            raise CollectionError(
                f"페이지 데이터 누락: page={page}, "
                f"expected={expected}, actual={len(items)}"
            )

        for item in items:
            prec_id = str(item.get("판례일련번호") or "").strip()

            if not prec_id.isdigit():
                raise CollectionError(f"판례일련번호 누락: page={page}")

            ids.append(prec_id)

        print(f"LIST: {len(ids):,}/{total:,}")

        if page * display >= total:
            break

        page += 1

    duplicates = sorted(i for i, n in Counter(ids).items() if n > 1)
    unique_ids = list(dict.fromkeys(ids))

    if len(unique_ids) != total:
        raise CollectionError(
            f"고유 판례 수 불일치: totalCnt={total}, "
            f"unique={len(unique_ids)}, duplicates={len(duplicates)}"
        )

    return {"total": total, "ids": unique_ids, "duplicates": duplicates}


def validate_prec_detail(payload, prec_id):
    """정상이면 None, 문제가 있으면 사유 문자열을 반환한다."""
    if not isinstance(payload, dict):
        return "JSON 객체 아님"

    body = payload.get("PrecService")

    if not isinstance(body, dict):
        return "PrecService 없음"

    if str(body.get("판례정보일련번호", "")).strip() != str(prec_id):
        return "판례정보일련번호 불일치"

    missing = [
        field for field in PREC_REQUIRED_FIELDS
        if not str(body.get(field) or "").strip()
    ]

    if missing:
        return f"필수 필드 누락: {','.join(missing)}"

    return None


def check_saved_detail(path, prec_id, secrets):
    """기존 저장 파일 재사용 가능 여부. 가능하면 None, 아니면 사유."""
    try:
        text = Path(path).read_text(encoding="utf-8")
        payload = json.loads(text)
    except (OSError, ValueError):
        return "JSON 파싱 실패"

    if contains_secret(text, secrets):
        return "인증값 포함"

    return validate_prec_detail(payload, prec_id)


def reuse_candidates(base_dir, latest):
    """재사용 후보: 판례 ID -> (파일 경로, manifest에 기록된 SHA256, run_id).

    최근 success 실행을 우선하고, 이후 다른 실행(partial 포함)을 최신순으로 본다.
    manifest의 files에 기록된 파일만 후보이며, 실제 재사용 전 SHA256과 내용을 다시 검증한다.
    """
    manifests = [latest] if latest else []

    for path in sorted((base_dir / "runs").glob("*/manifest.json"), reverse=True):
        try:
            manifest = read_json(path)
        except (OSError, ValueError):
            continue

        if latest and manifest.get("run_id") == latest.get("run_id"):
            continue

        manifests.append(manifest)

    candidates = {}

    for manifest in manifests:
        for entry in manifest.get("files", []):
            parts = str(entry.get("path", "")).split("/")

            if (
                len(parts) == 4
                and parts[0] == "runs"
                and parts[2] == "details"
                and parts[3].endswith(".json")
                and entry.get("sha256")
            ):
                candidates.setdefault(
                    parts[3][:-5],
                    (base_dir / entry["path"], entry["sha256"], parts[1]),
                )

    return candidates


def reuse_detail(candidate, prec_id, target, secrets):
    """이전 실행 파일을 검증 후 이번 실행 경로로 복사한다. 성공 시 None, 실패 시 사유.

    원본 파일은 읽기만 하며 수정하지 않는다.
    """
    source, expected_sha, _ = candidate

    try:
        if not source.is_file():
            return "이전 파일 없음"

        if sha256_file(source) != expected_sha:
            return "이전 manifest와 SHA256 불일치"

        reason = check_saved_detail(source, prec_id, secrets)

        if reason:
            return reason

        target.parent.mkdir(parents=True, exist_ok=True)
        temp_path = target.with_name(f".{target.name}.copy.tmp")

        try:
            shutil.copyfile(source, temp_path)

            if sha256_file(temp_path) != expected_sha:
                return "복사본 SHA256 불일치"

            temp_path.replace(target)
        finally:
            temp_path.unlink(missing_ok=True)

    except OSError as exc:
        return f"재사용 실패: {type(exc).__name__}"

    return None


def run_prec(session, api_oc, output_dir, refresh_all=False):
    """판례 목록·본문을 runs/{run_id}/ 아래 독립 데이터셋으로 수집한다.

    - 기본(증분): 이전 실행의 정상 파일을 검증 후 복사해 재사용하고 나머지만 요청
    - refresh_all: 재사용 없이 모든 본문을 요청
    - 전체 대상이 확보되고 검증된 경우에만 latest_success.json 교체
    """
    request_start = getattr(session, "count", 0)
    source = load_source(PREC_SOURCE)
    params = source["params"]
    secrets = known_secrets()
    interval = float(params["request_interval_sec"])

    base_dir = Path(output_dir) / "precedents"
    run_id = new_run_id()
    run_dir = base_dir / "runs" / run_id
    details_dir = run_dir / "details"

    latest = load_latest_success(base_dir)
    candidates = {} if refresh_all else reuse_candidates(base_dir, latest)

    manifest = start_manifest(
        source,
        run_id,
        "refresh_all" if refresh_all else "incremental",
        {
            "list_url": params["list_url"],
            "list_params": redact_params(
                prec_list_params(params, api_oc, "{page}")
            ),
            "detail_url": params["detail_url"],
            "detail_params": redact_params(
                prec_detail_params(params, api_oc, "{판례일련번호}")
            ),
        },
    )
    manifest["previous_success_run_id"] = latest["run_id"] if latest else None

    print("\n=== PRECEDENT COLLECTION ===")
    print(f"RUN ID: {run_id} | MODE: {manifest['mode']}")
    print(f"PREVIOUS SUCCESS: {manifest['previous_success_run_id']}")

    pages = []
    listing = None
    reused, fetched, failures = [], [], []
    reused_from = Counter()
    stopped_early = False
    error = None

    try:
        listing = fetch_prec_list(session, params, api_oc, secrets, pages)

        consecutive = 0

        for index, prec_id in enumerate(listing["ids"], 1):
            target = details_dir / f"{prec_id}.json"

            # 파일이 있다는 것만으로 정상 데이터로 보지 않는다 (SHA256 + 내용 검증)
            if prec_id in candidates:
                reason = reuse_detail(candidates[prec_id], prec_id, target, secrets)

                if reason is None:
                    reused.append(prec_id)
                    reused_from[candidates[prec_id][2]] += 1
                    continue

                print(f"REFETCH: {prec_id} | 재사용 불가 ({reason})")

            try:
                payload = request_json(
                    session,
                    params["detail_url"],
                    prec_detail_params(params, api_oc, prec_id),
                    check_prec_detail,
                    secrets,
                    interval,
                )

                reason = validate_prec_detail(payload, prec_id)

                if reason:
                    raise CollectionError(reason)

                save_json(target, payload, secrets)
                fetched.append(prec_id)
                consecutive = 0

            except RequestLimitError as exc:
                stopped_early = True
                failures.extend(
                    {"id": rest, "reason": str(exc)}
                    for rest in listing["ids"][index - 1:]
                )
                print(f"STOP: {exc}")
                break

            except (
                ApiError,
                CollectionError,
                requests.RequestException,
                ValueError,
                OSError,
            ) as exc:
                reason = safe_error(exc, secrets)
                failures.append({"id": prec_id, "reason": reason})
                consecutive += 1
                print(f"FAIL: {prec_id} | {reason}")

                if consecutive >= MAX_CONSECUTIVE_FAILURES:
                    stopped_early = True
                    failures.extend(
                        {"id": rest, "reason": "연속 실패로 중단되어 시도하지 않음"}
                        for rest in listing["ids"][index:]
                    )
                    print(f"STOP: 연속 실패 {consecutive}회")
                    break

            if index % 50 == 0:
                print(f"DETAIL: {index:,}/{len(listing['ids']):,}")

    except (ApiError, CollectionError, requests.RequestException, ValueError) as exc:
        error = safe_error(exc, secrets)
        print(f"LIST FAIL: {error}")

    files = []

    for number, payload in enumerate(pages, 1):
        files.append(
            save_json(run_dir / "lists" / f"page_{number:03d}.json", payload, secrets)
        )

    collected = reused + fetched
    files.extend(details_dir / f"{prec_id}.json" for prec_id in collected)

    expected = listing["total"] if listing else None
    target_ids = listing["ids"] if listing else []
    before = previous_ids(latest)

    manifest.update({
        "status": decide_status(
            expected, len(collected), len(failures), aborted=error is not None
        ),
        "expected_count": expected,
        "collected_count": len(collected),
        "reused_count": len(reused),
        "reused_from_runs": dict(reused_from),
        "fetched_count": len(fetched),
        "failed_count": len(failures),
        "duplicate_ids": listing["duplicates"] if listing else [],
        "target_ids": target_ids,
        "failed_ids": [item["id"] for item in failures],
        "failures": failures,
        # 이전 success 실행과 ID 기준 비교 (목록 확보 시에만)
        "added_ids_vs_previous": sorted(set(target_ids) - before) if listing and latest else None,
        "missing_ids_vs_previous": sorted(before - set(target_ids)) if listing and latest else None,
        "stopped_early": stopped_early,
        "error": error,
    })

    print(
        f"RESULT: expected={expected} collected={len(collected)} "
        f"(reused={len(reused)}, fetched={len(fetched)}) failed={len(failures)}"
    )

    return finish_manifest(manifest, base_dir, run_dir, files, secrets, session, request_start)


# =========================
# 5. 생활법령 / 백문백답 (공공데이터포털)
# =========================

def fetch_data_go_kr_pages(session, url, params, num_of_rows, secrets, interval, paged):
    """공공데이터포털 목록을 조회한다.

    paged=False는 기존 수집과 같이 pageNo 없이 1회만 요청하며,
    totalCount가 numOfRows보다 크면 누락이므로 실패 처리한다.

    paged=True 검증: 응답 pageNo = 요청 pageNo, 이전 페이지와 완전히 같은 항목이 다시 나오면 실패.
    (항목 고유 식별자는 공식 명세로 확인되지 않아 특정 필드 조합의 고유성은 가정하지 않고,
    항목 전체 내용이 같은 경우만 중복으로 본다)
    """
    pages = []
    collected = 0
    total = None
    page = 1
    seen = set()

    while True:
        query = {**params, "numOfRows": num_of_rows}

        if paged:
            query["pageNo"] = page

        payload = request_json(session, url, query, check_data_go_kr, secrets, interval)
        body = payload["response"]["body"]
        current_total = to_count(body.get("totalCount"), "totalCount")

        if total is None:
            total = current_total

        elif current_total != total:
            raise CollectionError(f"수집 중 전체 건수 변경: {total} -> {current_total}")

        if paged and str(body.get("pageNo")).strip() != str(page):
            raise CollectionError(
                f"페이지 번호 불일치: request={page}, response={body.get('pageNo')}"
            )

        items = body_items(body)
        expected = max(0, min(num_of_rows, total - collected))

        if len(items) != expected:
            raise CollectionError(
                f"페이지 데이터 누락: page={page}, expected={expected}, actual={len(items)}"
            )

        fingerprints = {
            json.dumps(item, ensure_ascii=False, sort_keys=True) for item in items
        }

        if fingerprints & seen:
            raise CollectionError(f"이전 페이지와 같은 항목 반복: page={page}")

        seen |= fingerprints
        pages.append(payload)
        collected += len(items)

        if collected >= total:
            return pages, total

        if not paged:
            raise CollectionError(
                f"totalCount({total})가 numOfRows({num_of_rows})보다 큼: 페이지 요청 규격 확인 필요"
            )

        page += 1


def validate_rule_class(payload):
    body = payload["response"]["body"]
    total = to_count(body.get("totalCount"), "totalCount")
    count = len(body_items(body))

    # 공식 명세: 계층 분류는 페이징 없이 전체를 한 번에 반환
    if count != total:
        raise CollectionError(f"규정분류 건수 불일치: totalCount={total}, items={count}")

    return total


def validate_lifelaw_prec_list(payload):
    """관련 판례 목록은 item 1개 안에 판례 배열과 건수 필드가 들어 있다."""
    body = payload["response"]["body"]
    total = to_count(body.get("totalCount"), "totalCount")
    items = body_items(body)

    if total == 0 and not items:
        return 0

    if len(items) != 1 or not isinstance(items[0], dict):
        raise CollectionError(f"관련 판례 응답 구조 오류: items={len(items)}")

    item = items[0]
    precs = as_list(item.get("LifeSuperMePrecedentPrecListItem"))
    count = to_count(item.get("lifeSuperMePrecedentPrecListCount", 0), "PrecListCount")

    if not (len(precs) == count == total):
        raise CollectionError(
            f"관련 판례 건수 불일치: totalCount={total}, count={count}, items={len(precs)}"
        )

    return total


def collect_lifelaw_area(session, params, key, csm_seq, secrets):
    """생활분야 1개의 응답을 모두 받아 검증한다 (저장은 호출한 쪽에서)."""
    base = params["base_url"]
    operations = params["operations"]
    interval = float(params["request_interval_sec"])
    num_of_rows = int(params["num_of_rows"])
    common = {"serviceKey": key, "type": "json"}

    files = {}

    rule_class = request_json(
        session,
        f"{base}/{operations['rule_class']}",
        {**common, "csmSeq": csm_seq},
        check_data_go_kr,
        secrets,
        interval,
    )
    counts = {"rule_class": validate_rule_class(rule_class)}
    files["rule_class.json"] = rule_class

    pages, total = fetch_data_go_kr_pages(
        session,
        f"{base}/{operations['rule_summary']}",
        {**common, "getGbn": params["get_gbn"], "csmSeq": csm_seq},
        num_of_rows,
        secrets,
        interval,
        paged=True,
    )
    counts["summary"] = total

    for number, payload in enumerate(pages, 1):
        files[f"summary_p{number}.json"] = payload

    prec_list = request_json(
        session,
        f"{base}/{operations['prec_list']}",
        {
            **common,
            "getGbn": params["get_gbn"],
            "csmSeq": csm_seq,
            "numOfRows": num_of_rows,
        },
        check_data_go_kr,
        secrets,
        interval,
    )
    counts["prec_list"] = validate_lifelaw_prec_list(prec_list)
    files["prec_list.json"] = prec_list

    return files, counts


def run_lifelaw(session, key, output_dir):
    request_start = getattr(session, "count", 0)
    source = load_source(LIFELAW_SOURCE)
    params = source["params"]
    secrets = known_secrets()

    base_dir = Path(output_dir) / "life_law"
    run_id = new_run_id()
    run_dir = base_dir / "runs" / run_id
    csm_seqs = [str(seq) for seq in params["csm_seqs"]]

    manifest = start_manifest(
        source,
        run_id,
        "full",
        {
            "base_url": params["base_url"],
            "operations": params["operations"],
            "params": redact_params({
                "serviceKey": key,
                "type": "json",
                "getGbn": params["get_gbn"],
                "csmSeq": "{csmSeq}",
                "numOfRows": params["num_of_rows"],
            }),
        },
    )

    print("\n=== LIFE LAW COLLECTION ===")
    print(f"RUN ID: {run_id}")

    files, succeeded, failures, counts = [], [], [], {}

    for csm_seq in csm_seqs:
        # 이번 실행 전용 경로. 이전 실행 파일은 수정하지 않는다.
        area_dir = run_dir / csm_seq

        try:
            responses, counts[csm_seq] = collect_lifelaw_area(
                session, params, key, csm_seq, secrets
            )

            # 분야 단위로 모든 응답이 검증된 뒤에만 저장
            for name, payload in responses.items():
                files.append(save_json(area_dir / name, payload, secrets))

            succeeded.append(csm_seq)
            print(f"COLLECT: PASS | csmSeq={csm_seq} | {counts[csm_seq]}")

        except (ApiError, CollectionError, requests.RequestException, ValueError, OSError) as exc:
            reason = safe_error(exc, secrets)
            failures.append({"id": csm_seq, "reason": reason})
            print(f"COLLECT: FAIL | csmSeq={csm_seq} | {reason}")

    manifest.update({
        "status": decide_status(len(csm_seqs), len(succeeded), len(failures)),
        "count_unit": "생활분야(csmSeq)",
        "expected_count": len(csm_seqs),
        "collected_count": len(succeeded),
        "failed_count": len(failures),
        "target_ids": csm_seqs,
        "failed_ids": [item["id"] for item in failures],
        "failures": failures,
        "item_counts": counts,
    })

    return finish_manifest(manifest, base_dir, run_dir, files, secrets, session, request_start)


def run_qa(session, key, output_dir):
    request_start = getattr(session, "count", 0)
    source = load_source(QA_SOURCE)
    params = source["params"]
    secrets = known_secrets()

    base_dir = Path(output_dir) / "qa"
    run_id = new_run_id()
    run_dir = base_dir / "runs" / run_id
    ast_seq = str(params["onhunqnaAstSeq"])
    sub_seq = str(params["onhunqueAstSeq"])
    target = f"{ast_seq}/{sub_seq}"

    # 기존 qa_sub 명령과 동일 (pageNo 미전송)
    query = {
        "serviceKey": key,
        "type": "json",
        "getGbn": params["get_gbn"],
        "onhunqnaAstSeq": ast_seq,
        "onhunqueAstSeq": sub_seq,
    }

    manifest = start_manifest(
        source,
        run_id,
        "full",
        {
            "url": f"{params['base_url']}/{params['operation']}",
            "params": redact_params({**query, "numOfRows": params["num_of_rows"]}),
        },
    )

    print("\n=== QA COLLECTION ===")
    print(f"RUN ID: {run_id} | 분류={target}")

    files, total, collected, failures, error = [], None, 0, [], None

    try:
        pages, total = fetch_data_go_kr_pages(
            session,
            f"{params['base_url']}/{params['operation']}",
            query,
            int(params["num_of_rows"]),
            secrets,
            float(params["request_interval_sec"]),
            paged=False,
        )

        path = run_dir / ast_seq / f"sub_{sub_seq}.json"
        files.append(save_json(path, pages[0], secrets))
        collected = total
        print(f"COLLECT: PASS | {target} | {total}건")

    except (ApiError, CollectionError, requests.RequestException, ValueError, OSError) as exc:
        error = safe_error(exc, secrets)
        failures.append({"id": target, "reason": error})
        print(f"COLLECT: FAIL | {target} | {error}")

    manifest.update({
        "status": decide_status(total, collected, len(failures), aborted=error is not None),
        "count_unit": "질문",
        "expected_count": total,
        "collected_count": collected,
        "failed_count": len(failures),
        "target_ids": [target],
        "failed_ids": [item["id"] for item in failures],
        "failures": failures,
        "error": error,
    })

    return finish_manifest(manifest, base_dir, run_dir, files, secrets, session, request_start)


# =========================
# 6. 소규모 연결 확인 (저장 안 함)
# =========================

def run_check(session, keys):
    """원천별 1회씩 호출해 인증·응답 구조·마스킹을 확인한다. 파일은 쓰지 않는다.

    결과는 검사별 PASS / FAIL / SKIP(키 미설정으로 생략)으로 구분한다.
    모든 검사가 실행되어 통과한 경우에만 success이며, 생략된 검사가 있으면 partial이다.
    """
    secrets = known_secrets()
    results = {}

    def verify_masking(payload):
        """저장 시와 같은 마스킹을 적용했을 때 인증값이 남지 않는지 확인."""
        if contains_secret(json.dumps(redact(payload, secrets), ensure_ascii=False), secrets):
            raise CollectionError("마스킹 검증 실패: 마스킹 후 인증값 잔존")

    def step(name, func):
        try:
            info = func()
        except (ApiError, CollectionError, requests.RequestException, ValueError, KeyError, TypeError) as exc:
            results[name] = "FAIL"
            print(f"CHECK: FAIL | {name} | {safe_error(exc, secrets)}")
            return

        results[name] = "PASS"
        # API 응답에서 읽은 값도 출력 전에 마스킹
        print(f"CHECK: PASS | {name} | {redact(info, secrets)}")

    def skip(names, reason):
        for name in names:
            results[name] = "SKIP"
            print(f"CHECK: SKIP | {name} | {reason} (검증하지 않음)")

    if keys.get(PREC_SOURCE):
        params = load_source(PREC_SOURCE)["params"]
        api_oc = keys[PREC_SOURCE]
        first = {}

        def prec_list():
            payload = request_json(
                session, params["list_url"],
                prec_list_params(params, api_oc, 1, display=1),
                check_prec_list, secrets, 0.5,
            )
            verify_masking(payload)
            root = payload["PrecSearch"]
            items = as_list(root.get("prec"))
            first.update(items[0] if items else {})
            return {
                "totalCnt": to_count(root.get("totalCnt"), "totalCnt"),
                "items": len(items),
                "데이터출처명": first.get("데이터출처명"),
                "masking": "PASS",
            }

        def prec_detail():
            prec_id = str(first.get("판례일련번호") or "")

            if not prec_id:
                raise CollectionError("목록 확인 실패로 본문 확인 불가")

            payload = request_json(
                session, params["detail_url"],
                prec_detail_params(params, api_oc, prec_id),
                check_prec_detail, secrets, 0.5,
            )
            verify_masking(payload)
            reason = validate_prec_detail(payload, prec_id)

            if reason:
                raise CollectionError(f"판례 본문 검증 실패: {reason}")

            return {"id": prec_id, "validation": "PASS", "masking": "PASS"}

        step("prec_list", prec_list)
        step("prec_detail", prec_detail)
    else:
        skip(["prec_list", "prec_detail"], "LAW_API_OC 미설정")

    lifelaw_steps = ["lifelaw_rule_class", "lifelaw_rule_summary", "lifelaw_prec_list"]

    if keys.get(LIFELAW_SOURCE):
        params = load_source(LIFELAW_SOURCE)["params"]
        key = keys[LIFELAW_SOURCE]
        csm_seq = str(params["csm_seqs"][0])
        base, ops = params["base_url"], params["operations"]
        common = {"serviceKey": key, "type": "json"}

        def call(operation, **extra):
            payload = request_json(
                session, f"{base}/{ops[operation]}", {**common, **extra},
                check_data_go_kr, secrets, 0.5,
            )
            verify_masking(payload)
            return payload, payload["response"]["body"]

        def rule_class():
            payload, _ = call("rule_class", csmSeq=csm_seq)
            return {"csmSeq": csm_seq, "totalCount": validate_rule_class(payload), "masking": "PASS"}

        def rule_summary():
            _, body = call("rule_summary", getGbn=params["get_gbn"], csmSeq=csm_seq, pageNo=1, numOfRows=1)
            return {
                "csmSeq": csm_seq,
                "totalCount": to_count(body.get("totalCount"), "totalCount"),
                "items": len(body_items(body)),
                "masking": "PASS",
            }

        def lifelaw_prec():
            payload, _ = call("prec_list", getGbn=params["get_gbn"], csmSeq=csm_seq, numOfRows=params["num_of_rows"])
            return {"csmSeq": csm_seq, "totalCount": validate_lifelaw_prec_list(payload), "masking": "PASS"}

        step("lifelaw_rule_class", rule_class)
        step("lifelaw_rule_summary", rule_summary)
        step("lifelaw_prec_list", lifelaw_prec)
    else:
        skip(lifelaw_steps, "PUBLIC_DATA_API_KEY 미설정")

    if keys.get(QA_SOURCE):
        params = load_source(QA_SOURCE)["params"]

        def qa():
            payload = request_json(
                session, f"{params['base_url']}/{params['operation']}",
                {
                    "serviceKey": keys[QA_SOURCE], "type": "json",
                    "getGbn": params["get_gbn"],
                    "onhunqnaAstSeq": params["onhunqnaAstSeq"],
                    "onhunqueAstSeq": params["onhunqueAstSeq"],
                    "numOfRows": params["num_of_rows"],
                },
                check_data_go_kr, secrets, 0.5,
            )
            verify_masking(payload)
            body = payload["response"]["body"]
            return {
                "totalCount": to_count(body.get("totalCount"), "totalCount"),
                "items": len(body_items(body)),
                "masking": "PASS",
            }

        step("qa", qa)
    else:
        skip(["qa"], "PUBLIC_DATA_API_KEY 미설정")

    counts = Counter(results.values())
    print(
        f"\nCHECK RESULT: PASS={counts['PASS']} FAIL={counts['FAIL']} SKIP={counts['SKIP']} "
        "| 저장한 파일 없음 (운영 데이터셋 아님)"
    )

    if counts["FAIL"] == 0 and counts["SKIP"] == 0:
        return "success"

    return "partial" if counts["PASS"] else "failed"


# =========================
# 7. 실행
# =========================

COMMAND_SOURCES = {
    "prec": [PREC_SOURCE],
    "lifelaw": [LIFELAW_SOURCE],
    "qa": [QA_SOURCE],
    "all": [PREC_SOURCE, LIFELAW_SOURCE, QA_SOURCE],
    "check": [PREC_SOURCE, LIFELAW_SOURCE, QA_SOURCE],
}


def worst(statuses):
    for status in ("failed", "partial"):
        if status in statuses:
            return status
    return "success"


def main(argv=None):
    parser = argparse.ArgumentParser(description="전세사기 피해예방 사례 원천 데이터를 수집합니다.")
    parser.add_argument("command", choices=sorted(COMMAND_SOURCES))
    parser.add_argument(
        "--refresh-all",
        action="store_true",
        help="판례: 저장된 본문도 모두 다시 받아 검증 (기본은 신규·실패·검증 실패분만)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=OUTPUT_DIR,
        help=f"저장 경로 (기본 {OUTPUT_DIR.relative_to(ROOT_DIR).as_posix()})",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=None,
        help="이번 실행의 실제 HTTP 요청 상한 (재시도 포함, 명령 전체 합계). "
             "도달하면 남은 대상은 실패로 기록하고 success로 처리하지 않음",
    )
    args = parser.parse_args(argv)

    if args.max_requests is not None and args.max_requests < 1:
        parser.error("--max-requests는 1 이상이어야 합니다")

    load_dotenv(ROOT_DIR / ".env")
    secrets = known_secrets()

    try:
        # 인증값 확인은 API 호출 전에 끝낸다.
        keys = {}

        for source_id in COMMAND_SOURCES[args.command]:
            env_name = load_source(source_id)["auth_env"]

            if args.command == "check":
                keys[source_id] = os.getenv(env_name, "").strip()
            else:
                keys[source_id] = require_env(env_name)

        if args.command == "check" and not any(keys.values()):
            raise ValueError("LAW_API_OC 또는 PUBLIC_DATA_API_KEY 설정 필요")

        print("=== API KEY CHECK ===")
        print("KEY LOADED: PASS")

        statuses = []

        with requests.Session() as http:
            session = LimitedSession(http, args.max_requests)

            if args.command == "check":
                statuses.append(run_check(session, keys))

            if args.command in ("prec", "all"):
                statuses.append(
                    run_prec(session, keys[PREC_SOURCE], args.output_dir, args.refresh_all)
                )

            if args.command in ("lifelaw", "all"):
                statuses.append(run_lifelaw(session, keys[LIFELAW_SOURCE], args.output_dir))

            if args.command in ("qa", "all"):
                statuses.append(run_qa(session, keys[QA_SOURCE], args.output_dir))

    except (
        ApiError,
        CollectionError,
        requests.RequestException,
        yaml.YAMLError,
        ValueError,
        KeyError,
        OSError,
    ) as exc:
        print(f"\nCOLLECTION: FAIL - {safe_error(exc, secrets)}")
        return EXIT_CODES["failed"]

    status = worst(statuses)
    print(f"REQUESTS: {session.count}" + (f"/{args.max_requests}" if args.max_requests else ""))
    print(f"\nCOLLECTION: {status.upper()}")
    return EXIT_CODES[status]


if __name__ == "__main__":
    raise SystemExit(main())
