"""데이터 저장소 및 실행별 작업 공간 관리."""

import os
import re
from pathlib import Path

from data.common.manifest import sha256_file

DEFAULT_STORAGE = (
    Path(__file__).resolve().parents[1] / "storage"
)

STORAGE_ENV = "ESCAPEHOME_DATA_STORAGE"

TOKEN_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")

STORAGE_LAYERS = (
    "raw",
    "interim",
    "processed",
    "processed/.staging",
    "rejected",
)


class StorageError(ValueError):
    """저장소 및 파일 경로 관련 오류."""


def get_storage_root() -> Path:
    """환경변수 또는 기본 저장소 경로를 반환한다."""
    value = os.getenv(STORAGE_ENV)

    return Path(value or DEFAULT_STORAGE).expanduser().resolve()


def safe_path(root: Path, relative: str) -> Path:
    """저장소 외부로 접근하는 경로를 차단한다."""
    root = Path(root).resolve()

    if not relative or "\\" in relative or ":" in relative:
        raise StorageError(f"Invalid path: {relative}")

    parts = relative.split("/")

    if any(part in ("", ".", "..") for part in parts):
        raise StorageError(f"Unsafe path: {relative}")

    target = root.joinpath(*parts).resolve()

    if not target.is_relative_to(root):
        raise StorageError(f"Path traversal: {relative}")

    return target


def create_run_workspace(
    dataset_id: str,
    run_id: str,
    root: Path | None = None,
) -> Path:
    """실행별 독립 작업 공간을 생성한다."""

    for value in (dataset_id, run_id):
        if not TOKEN_PATTERN.fullmatch(value):
            raise StorageError(f"Invalid identifier: {value}")

    root = Path(root or get_storage_root()).resolve()

    workspace = safe_path(
        root,
        f".runs/{dataset_id}/{run_id}",
    )

    # 동일 실행 ID에 대한 덮어쓰기 방지
    workspace.mkdir(parents=True, exist_ok=False)

    for layer in STORAGE_LAYERS:
        safe_path(workspace, layer).mkdir(
            parents=True,
            exist_ok=True,
        )

    return workspace


def require_file(root: Path, relative: str) -> Path:
    """필수 입력 또는 산출물의 존재 여부를 검증한다."""
    path = safe_path(root, relative)

    if not path.is_file():
        raise FileNotFoundError(path)

    if path.stat().st_size == 0:
        raise StorageError(f"Empty file: {relative}")

    return path


def describe_file(root: Path, relative: str) -> dict:
    """파일의 크기와 SHA256 해시를 반환한다."""
    path = require_file(root, relative)

    return {
        "path": relative,
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def verify_file(
    root: Path,
    relative: str,
    expected_sha256: str,
) -> bool:
    """파일 무결성을 검증한다."""
    path = require_file(root, relative)

    return sha256_file(path) == expected_sha256