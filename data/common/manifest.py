"""수집 이력(manifest) 기록 공통 함수.

실행 1회마다 manifest.json 1개를 남긴다.
확인할 수 없는 값(예: git commit)은 추측하지 않고 None으로 둔다.

status 정의
- success: 예상 건수 전체를 실패 없이 확보
- partial: 일부만 확보 (후속 전처리에서 완전한 데이터셋으로 쓰면 안 됨)
- failed : 확보한 데이터가 없거나 실행이 중간에 중단됨
"""

import hashlib
import json
import secrets as random_secrets
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from data.common.redaction import assert_no_secret, redact

# ZoneInfo("Asia/Seoul")은 Windows에서 tzdata 패키지가 추가로 필요하다.
# 한국은 서머타임이 없으므로 고정 오프셋(UTC+9)을 사용한다.
KST = timezone(timedelta(hours=9), "KST")


def now_kst():
    return datetime.now(KST).isoformat(timespec="seconds")


def new_run_id():
    """예: 20261218T153012_a1b2 (KST 시각 + 충돌 방지용 4자리)."""
    stamp = datetime.now(KST).strftime("%Y%m%dT%H%M%S")
    return f"{stamp}_{random_secrets.token_hex(2)}"


def sha256_file(path):
    digest = hashlib.sha256()

    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def file_entry(path, base_dir):
    """manifest에 기록할 파일 정보 (base_dir 기준 상대 경로)."""
    path = Path(path)

    return {
        "path": path.relative_to(base_dir).as_posix(),
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
    }


def git_commit(repo_dir):
    """현재 HEAD 커밋. git이 없거나 확인할 수 없으면 None."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    commit = result.stdout.strip()
    return commit or None


def decide_status(expected_count, collected_count, failed_count, aborted=False):
    """건수로 실행 상태를 판정한다. expected_count를 모르면 success가 될 수 없다."""
    if aborted:
        return "failed"

    # 정상적인 0건 결과 (예: 검색 결과 없음)
    if expected_count == 0 and collected_count == 0 and failed_count == 0:
        return "success"

    if not collected_count:
        return "failed"

    if (
        expected_count is not None
        and failed_count == 0
        and collected_count == expected_count
    ):
        return "success"

    return "partial"


def write_json_atomic(path, data):
    """임시 파일에 먼저 쓰고 성공한 경우에만 기존 파일을 교체한다.

    직렬화나 쓰기가 실패하면 기존 파일은 그대로 남는다.
    """
    path = Path(path)
    content = json.dumps(data, ensure_ascii=False, indent=2)

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{random_secrets.token_hex(4)}.tmp")

    try:
        temp_path.write_text(content, encoding="utf-8")
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)

    return path


def write_manifest(path, manifest, secrets=()):
    """manifest를 마스킹·검증한 뒤 저장한다."""
    manifest = redact(manifest, secrets)
    manifest.setdefault("redaction", {})
    manifest["redaction"]["applied"] = True

    assert_no_secret(json.dumps(manifest, ensure_ascii=False), secrets)
    manifest["redaction"]["verified"] = True

    return write_json_atomic(path, manifest)


# =========================
# 성공 데이터셋 포인터 (latest_success.json)
# =========================
#
# 실행마다 runs/{run_id}/ 아래에 독립된 데이터셋을 만들고,
# 전체 검증을 통과한 실행만 latest_success.json으로 가리킨다.
# 포인터 파일 1개만 원자적으로 교체하므로, 교체 도중 장애가 나도
# 이전 포인터 또는 새 포인터 중 하나만 유효하다.

LATEST_SUCCESS = "latest_success.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify_files(base_dir, files):
    """manifest의 files 항목이 모두 존재하고 SHA256이 같은지. 문제 목록 반환."""
    problems = []

    for entry in files:
        path = Path(base_dir) / entry["path"]

        if not path.is_file():
            problems.append(f"파일 없음: {entry['path']}")
        elif sha256_file(path) != entry["sha256"]:
            problems.append(f"SHA256 불일치: {entry['path']}")

    return problems


def load_latest_success(base_dir):
    """latest_success.json이 가리키는 manifest를 반환한다.

    포인터가 없거나, manifest의 SHA256·run_id·status가 맞지 않으면 None.
    (데이터 파일의 SHA256은 사용하는 쪽에서 verify_files로 확인한다)
    """
    pointer_path = Path(base_dir) / LATEST_SUCCESS

    if not pointer_path.exists():
        return None

    try:
        pointer = read_json(pointer_path)
        manifest_path = Path(base_dir) / pointer["manifest"]

        if sha256_file(manifest_path) != pointer["manifest_sha256"]:
            return None

        manifest = read_json(manifest_path)

    except (OSError, ValueError, KeyError, TypeError):
        return None

    if manifest.get("status") != "success" or manifest.get("run_id") != pointer.get("run_id"):
        return None

    return manifest


def publish_latest_success(base_dir, manifest_path, manifest):
    """success 실행의 파일을 전부 다시 검증한 뒤 포인터를 원자적으로 교체한다.

    검증에 실패하면 ValueError를 발생시키고 기존 포인터는 그대로 둔다.
    """
    if manifest.get("status") != "success":
        raise ValueError("success 실행만 latest_success로 지정할 수 있음")

    problems = verify_files(base_dir, manifest.get("files", []))

    if problems:
        raise ValueError(f"데이터셋 검증 실패: {problems[:3]}")

    return write_json_atomic(
        Path(base_dir) / LATEST_SUCCESS,
        {
            "run_id": manifest["run_id"],
            "manifest": Path(manifest_path).relative_to(base_dir).as_posix(),
            "manifest_sha256": sha256_file(manifest_path),
            "finished_at": manifest.get("finished_at"),
        },
    )
