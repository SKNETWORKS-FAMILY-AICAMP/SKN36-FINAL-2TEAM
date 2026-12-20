"""제한 폴더 경로 보호 (Issue #89).

레포 밖이라는 이유만으로 안전한 제한 폴더가 되지는 않는다. 운영 실행은 설정에 등록된 승인 경로만 허용하고,
동기화·공유 폴더로 보이는 경로는 거부한다. 합성 테스트는 실행 함수(build_run)에 임시 폴더를 직접 넘긴다.
"""
import os
from pathlib import Path

SYNC_ENVS = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
SYNC_NAME_PARTS = ("onedrive", "google drive", "googledrive", "my drive", "dropbox", "icloud", "icloud drive", "box sync")


def sync_problems(path):
    """동기화·공유 폴더로 의심되는 사유 목록. 비어 있으면 문제 없음."""
    path = Path(path).resolve()
    problems = []
    for env in SYNC_ENVS:
        synced = os.environ.get(env)
        if synced and path.is_relative_to(Path(synced).resolve()):
            problems.append(f"SYNC_ENV:{env}")
    lowered = [p.lower() for p in path.parts]
    for part in lowered:
        if any(name in part for name in SYNC_NAME_PARTS):
            problems.append(f"SYNC_NAME:{part}")
    if str(path).startswith("\\\\"):
        problems.append("NETWORK_SHARE")
    return problems


def approved_root(path, approved, repo_root, *, create=False):
    """승인 목록에 있는 레포 밖 비동기화 경로만 반환한다."""
    root = Path(path).resolve()
    approved = {Path(p).resolve() for p in approved or ()}
    if root.is_relative_to(Path(repo_root).resolve()):
        raise ValueError("제한 root는 레포 밖이어야 함")
    if root not in approved:
        raise ValueError("설정에 등록된 승인 제한 root가 아님")
    problems = sync_problems(root)
    if problems:
        raise ValueError(f"동기화·공유 경로로 보여 중단: {problems}")
    if create:
        root.mkdir(parents=True, exist_ok=True)
    if not root.is_dir():
        raise ValueError("제한 root가 없음")
    return root
