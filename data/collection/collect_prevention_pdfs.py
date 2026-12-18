"""전세피해 예방 공식 PDF 수집 (WBS-045)

수집 대상: data/configs/sources.yaml의 prevention_official_pdfs.params.documents
  - 공식 기관 도메인에서 확인한 PDF 직접 다운로드 주소만 사용한다. (크롤링 없음)

실행 (레포 루트에서)
  python -m data.collection.collect_prevention_pdfs
  python -m data.collection.collect_prevention_pdfs --output-dir <경로>

저장 구조 ({output}/pdfs/ 아래)
  files/{doc_id}/{sha256 앞 12자리}_{filename}   PDF 원본 (내용별 1개, 덮어쓰지 않음)
  runs/{run_id}/manifest.json                     실행별 수집 이력
  latest_success.json                             전체 문서 수집·검증이 성공한 최신 실행

- 내용(SHA256)이 같으면 파일을 다시 쓰지 않고 기존 파일을 가리킨다.
- 내용이 바뀌면 새 파일로 저장하고 이전 판 파일은 그대로 둔다.
- 다운로드는 임시 파일에 받은 뒤 검증(HTTP 상태, HTML 응답 여부, %PDF- 서명,
  %%EOF, Content-Length)을 통과한 경우에만 최종 경로로 옮긴다.
  실패하면 임시 파일만 지우므로 기존 파일은 영향을 받지 않는다.
- 같은 출력 경로의 동시 실행은 지원하지 않는다.

종료 코드: 0 success / 1 failed / 2 partial
"""

import argparse
import hashlib
import re
import secrets as random_secrets
import sys
import time
from pathlib import Path

import requests
import yaml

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
    sha256_file,
    write_manifest,
)
from data.common.redaction import safe_error  # noqa: E402


# =========================
# 1. 환경 설정
# =========================

CONFIG_PATH = ROOT_DIR / "data/configs/sources.yaml"
OUTPUT_DIR = ROOT_DIR / "data/storage/raw/legal/prevention_cases"
COLLECTOR = "data/collection/collect_prevention_pdfs.py"
SOURCE_ID = "prevention_official_pdfs"
PDF_SUBDIR = "pdfs"

# 팀 PDF 수집 코드(collect_rental_documents.py 등)와 같은 요청 헤더·제한 시간
HEADERS = {"User-Agent": "Mozilla/5.0"}
TIMEOUT = (10, 120)
MAX_RETRIES = 3
RETRY_STATUS = {429, 500, 502, 503, 504}
CHUNK_SIZE = 64 * 1024
DEFAULT_MAX_BYTES = 100 * 1024 * 1024

DOCUMENT_FIELDS = (
    "doc_id",
    "title",
    "provider",
    "edition",
    "published_date",
    "posted_date",
    "post_url",
    "download_url",
    "filename",
    "license",
)

# 경로 조작 방지: 저장 경로에 쓰는 값은 영문·숫자·_.- 만 허용
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

EXIT_CODES = {"success": 0, "failed": 1, "partial": 2}


class PdfError(RuntimeError):
    """응답이 정상 PDF가 아니거나 저장 조건을 만족하지 않는 경우."""


def load_documents(config_path=CONFIG_PATH):
    """sources.yaml에서 수집 대상 문서 목록과 실행 설정을 읽고 검증한다."""
    with Path(config_path).open(encoding="utf-8") as file:
        config = yaml.safe_load(file) or {}

    source = next(
        (item for item in config.get("sources", []) if item.get("source_id") == SOURCE_ID),
        None,
    )

    if source is None or not isinstance(source.get("params"), dict):
        raise ValueError(f"실행 설정(params) 없음: {SOURCE_ID}")

    params = source["params"]
    documents = params.get("documents")

    if not isinstance(documents, list) or not documents:
        raise ValueError("params.documents가 비어 있음")

    seen = set()

    for doc in documents:
        missing = [key for key in DOCUMENT_FIELDS if not isinstance(doc.get(key), str) or not doc[key]]

        if missing:
            raise ValueError(f"문서 설정 누락 또는 문자열 아님: {doc.get('doc_id')} {missing}")

        if not SAFE_NAME.match(doc["doc_id"]) or not SAFE_NAME.match(doc["filename"]):
            raise ValueError(f"doc_id/filename에 허용되지 않는 문자: {doc['doc_id']}")

        if not doc["filename"].lower().endswith(".pdf"):
            raise ValueError(f"filename은 .pdf로 끝나야 함: {doc['doc_id']}")

        if not doc["download_url"].startswith("https://"):
            raise ValueError(f"download_url은 https 주소여야 함: {doc['doc_id']}")

        if doc["doc_id"] in seen:
            raise ValueError(f"doc_id 중복: {doc['doc_id']}")

        seen.add(doc["doc_id"])

    settings = {
        "request_interval_sec": float(params.get("request_interval_sec", 0.5)),
        "max_bytes": int(params.get("max_bytes", DEFAULT_MAX_BYTES)),
    }

    return documents, settings


# =========================
# 2. 다운로드 및 검증
# =========================

def download_to_temp(session, url, temp_dir, max_bytes):
    """응답을 temp_dir의 임시 파일로 받으며 검증한다.

    성공하면 {temp_path, sha256, bytes, http_status, content_type}를 반환한다.
    검증에 실패하면 임시 파일을 지우고 PdfError를 발생시킨다.
    """
    response = session.get(url, headers=HEADERS, timeout=TIMEOUT, stream=True)
    temp_path = Path(temp_dir) / f".download.{random_secrets.token_hex(4)}.tmp"

    try:
        if response.status_code != 200:
            raise PdfError(f"HTTP {response.status_code}")

        content_type = response.headers.get("Content-Type", "")

        if "html" in content_type.lower():
            raise PdfError(f"PDF가 아닌 HTML 응답 (Content-Type: {content_type})")

        digest = hashlib.sha256()
        size = 0
        head = b""
        tail = b""

        Path(temp_dir).mkdir(parents=True, exist_ok=True)

        with temp_path.open("wb") as file:
            for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue

                size += len(chunk)

                if size > max_bytes:
                    raise PdfError(f"파일 크기 상한 초과 ({max_bytes} bytes)")

                if len(head) < 5:
                    head = (head + chunk)[:5]

                tail = (tail + chunk)[-1024:]
                digest.update(chunk)
                file.write(chunk)

        if head != b"%PDF-":
            raise PdfError("PDF 서명(%PDF-) 없음")

        if b"%%EOF" not in tail:
            raise PdfError("PDF 끝 표시(%%EOF) 없음 (다운로드 중단 가능성)")

        # gzip 등으로 전송되면 Content-Length는 압축 크기이므로 비교하지 않는다.
        declared = response.headers.get("Content-Length")
        encoding = response.headers.get("Content-Encoding", "identity").lower()

        if declared and encoding == "identity" and int(declared) != size:
            raise PdfError(f"Content-Length 불일치 (헤더 {declared}, 수신 {size})")

        return {
            "temp_path": temp_path,
            "sha256": digest.hexdigest(),
            "bytes": size,
            "http_status": response.status_code,
            "content_type": content_type or None,
        }

    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise

    finally:
        response.close()


def download_with_retry(session, url, temp_dir, max_bytes, counter):
    """연결 오류와 일시적 HTTP 오류(429, 5xx)만 재시도한다. 검증 실패는 재시도하지 않는다."""
    last_error = None

    for attempt in range(1, MAX_RETRIES + 1):
        counter["requests"] += 1

        try:
            return download_to_temp(session, url, temp_dir, max_bytes)

        except PdfError as exc:
            status = re.match(r"HTTP (\d+)$", str(exc))

            if not status or int(status.group(1)) not in RETRY_STATUS:
                raise

            last_error = exc

        except requests.RequestException as exc:
            last_error = exc

        if attempt < MAX_RETRIES:
            time.sleep(attempt)

    raise last_error


# =========================
# 3. 문서별 수집
# =========================

def stored_path(base_dir, doc, sha256):
    return Path(base_dir) / "files" / doc["doc_id"] / f"{sha256[:12]}_{doc['filename']}"


def previous_documents(manifest):
    """이전 성공 실행 manifest의 문서별 기록 (doc_id → 항목)."""
    if manifest is None:
        return {}

    return {
        doc["doc_id"]: doc
        for doc in manifest.get("documents", [])
        if doc.get("result") != "failed" and doc.get("sha256")
    }


def collect_document(session, doc, base_dir, previous, max_bytes, counter):
    """문서 1건을 받아 저장한다. 수집 결과를 담은 manifest 항목을 반환한다.

    result
      new         : 이전 성공 기록이 없는 문서를 처음 저장
      unchanged   : 이전 성공 기록과 SHA256이 같음 (파일을 다시 쓰지 않음)
      new_edition : 이전 성공 기록과 SHA256이 다름 (새 파일 저장, 이전 파일 유지)
      failed      : 다운로드 또는 검증 실패 (기존 파일 변경 없음)
    """
    entry = {key: doc[key] for key in DOCUMENT_FIELDS}
    entry.update({key: doc[key] for key in ("original_filename", "notes") if key in doc})
    entry["collected_at"] = now_kst()

    doc_dir = Path(base_dir) / "files" / doc["doc_id"]

    try:
        result = download_with_retry(session, doc["download_url"], doc_dir, max_bytes, counter)
    except (PdfError, requests.RequestException, OSError) as exc:
        entry.update({"result": "failed", "error": safe_error(exc)})
        return entry

    temp_path = result.pop("temp_path")

    try:
        target = stored_path(base_dir, doc, result["sha256"])

        if target.exists():
            # 같은 이름이면 같은 내용이어야 한다. 다르면 덮어쓰지 않고 실패 처리.
            if sha256_file(target) != result["sha256"]:
                raise PdfError(f"기존 파일과 SHA256 불일치, 덮어쓰지 않음: {target.name}")
            file_written = False
        else:
            temp_path.replace(target)
            file_written = True

    except (PdfError, OSError) as exc:
        entry.update({"result": "failed", "error": safe_error(exc)})
        return entry

    finally:
        temp_path.unlink(missing_ok=True)

    prev = previous.get(doc["doc_id"])

    if prev is None:
        outcome = "new"
    elif prev["sha256"] == result["sha256"]:
        outcome = "unchanged"
    else:
        outcome = "new_edition"

    entry.update(result)
    entry.update(
        {
            "result": outcome,
            "file_written": file_written,
            "path": target.relative_to(base_dir).as_posix(),
            "previous_sha256": prev["sha256"] if prev else None,
            "first_collected_at": (
                (prev.get("first_collected_at") or prev.get("collected_at"))
                if outcome == "unchanged"
                else entry["collected_at"]
            ),
        }
    )
    return entry


# =========================
# 4. 실행
# =========================

def run(session, output_dir=OUTPUT_DIR, config_path=CONFIG_PATH):
    documents, settings = load_documents(config_path)
    base_dir = Path(output_dir) / PDF_SUBDIR
    run_id = new_run_id()
    run_dir = base_dir / "runs" / run_id
    previous_manifest = load_latest_success(base_dir)
    previous = previous_documents(previous_manifest)
    counter = {"requests": 0}

    manifest = {
        "collector": COLLECTOR,
        "source_id": SOURCE_ID,
        "run_id": run_id,
        "started_at": now_kst(),
        "git_commit": git_commit(ROOT_DIR),
        "previous_success_run_id": previous_manifest["run_id"] if previous_manifest else None,
    }

    entries = []

    print("=== PREVENTION PDF ===")

    for index, doc in enumerate(documents):
        if index:
            time.sleep(settings["request_interval_sec"])

        entry = collect_document(session, doc, base_dir, previous, settings["max_bytes"], counter)
        entries.append(entry)

        if entry["result"] == "failed":
            print(f"{doc['doc_id']}: FAIL - {entry['error']}")
        else:
            print(f"{doc['doc_id']}: {entry['result']} ({entry['bytes']} bytes, sha256 {entry['sha256'][:12]})")

    ok = [entry for entry in entries if entry["result"] != "failed"]
    status = decide_status(len(documents), len(ok), len(entries) - len(ok))

    manifest.update(
        {
            "finished_at": now_kst(),
            "status": status,
            "expected_count": len(documents),
            "collected_count": len(ok),
            "failed_count": len(entries) - len(ok),
            "request_count": counter["requests"],
            "documents": entries,
            "files": [file_entry(base_dir / entry["path"], base_dir) for entry in ok],
        }
    )

    manifest_path = write_manifest(run_dir / "manifest.json", manifest)

    if status == "success":
        try:
            publish_latest_success(base_dir, manifest_path, manifest)
            print("LATEST_SUCCESS: UPDATED")
        except ValueError as exc:
            # 저장 직후 재검증 실패: failed로 다시 기록하고 포인터는 바꾸지 않는다.
            status = "failed"
            manifest.update({"status": status, "publish_error": safe_error(exc)})
            manifest_path = write_manifest(run_dir / "manifest.json", manifest)
            print(f"LATEST_SUCCESS: UNCHANGED ({manifest['publish_error']})")
    else:
        print("LATEST_SUCCESS: UNCHANGED (이번 실행은 success가 아님)")

    print(f"MANIFEST: {manifest_path.relative_to(base_dir).as_posix()}")
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(description="전세피해 예방 공식 PDF를 수집합니다.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=OUTPUT_DIR,
        help=f"저장 경로 (기본 {OUTPUT_DIR.relative_to(ROOT_DIR).as_posix()}, 그 아래 {PDF_SUBDIR}/ 사용)",
    )
    args = parser.parse_args(argv)

    try:
        with requests.Session() as session:
            status = run(session, args.output_dir)

    except (yaml.YAMLError, ValueError, KeyError, OSError) as exc:
        print(f"\nCOLLECTION: FAIL - {safe_error(exc)}")
        return EXIT_CODES["failed"]

    print(f"\nCOLLECTION: {status.upper()}")
    return EXIT_CODES[status]


if __name__ == "__main__":
    raise SystemExit(main())
