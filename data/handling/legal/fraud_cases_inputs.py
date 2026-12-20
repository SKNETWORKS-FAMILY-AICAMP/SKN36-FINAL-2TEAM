"""fraud_cases 입력 준비·검증 (Issue #89).

제한 root(레포 밖)에 공통 모듈 generate_metadata(root=...)가 요구하는 상대 경로 구조를 만든다.

    {root}/storage/interim/legal/prevention_cases/runs/{run}/...     우리 전처리 결과 (포인터가 가리키는 실행)
    {root}/storage/processed/.staging/contract_risk/runs/{run}/...  효원 님 계약 위험 출력 (필요 파일만)
    {root}/storage/processed/.staging/legal_rag/runs/{run}/...      계약 실행이 참조한 법령 출력 (필요 파일만)
    {root}/validation/{contract_risk,legal_rag}/handling/runs/{run}/manifest.json, validation_report.json

- 원본(레포 interim, 참고자료 ZIP)은 읽기만 한다.
- 같은 위치에 같은 파일이 있으면 해시 대조 후 건너뛰고, 다른 파일이 있으면 중단한다 (덮어쓰지 않음).
- 복사 전후 SHA256을 확인한다.
"""
import hashlib
import os
import shutil
import zipfile
from pathlib import Path, PurePosixPath

import yaml

from data.common.manifest import read_json, sha256_file, LATEST_SUCCESS
from data.common.promotion import require, safe, token, staging
from data.common.validation import read_records
from data.handling.restricted_storage import approved_root
from data.preprocessing.prevention_living_common import (
    load_pointer, validate_manifest_files,
)

REPO_DATA = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_DATA / "configs" / "fraud_cases.yaml"


def load_config(path=CONFIG_PATH):
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    token(cfg["dataset_id"])
    for name in ("contract_risk", "legal_rag"):
        token(cfg["upstream"][name]["run_id"])
    return cfg


def restricted_root(path, approved, repo_data=REPO_DATA):
    """설정에 등록된 레포 밖·비동기화 제한 root만 허용한다 (없으면 만든다)."""
    return approved_root(path, approved, Path(repo_data).resolve().parent, create=True)


def _place(dest, data_or_path, expected_sha):
    """dest에 파일을 둔다. 이미 있으면 해시 비교만 하고, 다르면 중단한다."""
    if dest.exists():
        require(sha256_file(dest) == expected_sha, f"다른 파일이 이미 있음 (덮어쓰지 않음): {dest.name}")
        return "SKIPPED_IDENTICAL"

    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(dest.name + ".partial")
    require(not temp.exists(), f"이전 임시 파일이 남아 있음: {temp.name}")

    try:
        if isinstance(data_or_path, bytes):
            temp.write_bytes(data_or_path)
        else:
            shutil.copyfile(data_or_path, temp)
        require(sha256_file(temp) == expected_sha, f"복사 후 해시 불일치: {dest.name}")
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)

    return "COPIED"


def _zip_member(zip_path, member):
    with zipfile.ZipFile(zip_path) as z:
        name = PurePosixPath(member)
        require(not name.is_absolute() and ".." not in name.parts, "ZIP 경로 오류")
        return z.read(member)


def prepare_prevention(root, cfg, repo_data=REPO_DATA):
    """레포 interim 포인터가 가리키는 실행의 필요한 파일을 제한 root로 복사한다."""
    spec = cfg["prevention_input"]
    base = Path(repo_data) / spec["base_dir"]
    require(spec["pointer"] == LATEST_SUCCESS, "latest_success.json만 사용")

    manifest = load_pointer(base, spec["pointer"])
    require(manifest is not None, "전처리 성공 포인터를 읽을 수 없음")
    require(manifest.get("pointer_name") == LATEST_SUCCESS
            and not manifest.get("legacy_snapshot_sources"), "legacy 입력이 섞인 실행은 사용하지 않음")
    validate_manifest_files(base, manifest["files"])

    run = token(manifest["run_id"])
    hashes = {e["path"]: e["sha256"] for e in manifest["files"]}
    target = Path("storage/interim/legal/prevention_cases/runs") / run
    actions = {}

    for name in spec["files"]:
        rel = f"runs/{run}/{name}"
        require(rel in hashes, f"전처리 manifest에 없는 파일: {name}")
        actions[name] = _place(safe(root, (target / name).as_posix()), base / rel, hashes[rel])
        rows = read_records(safe(root, (target / name).as_posix()))
        require(len(rows) == manifest["output_record_counts"][name], f"레코드 수 불일치: {name}")

    manifest_src = base / "runs" / run / "manifest.json"
    actions["manifest.json"] = _place(
        safe(root, (target / "manifest.json").as_posix()), manifest_src, sha256_file(manifest_src)
    )

    return {
        "run_id": run,
        "manifest": manifest,
        "dir": target.as_posix(),
        "files": [(target / n).as_posix() for n in spec["files"]],
        "evidence": [(target / "manifest.json").as_posix()],
        "actions": actions,
    }


def _upstream_paths(dataset, run):
    meta = Path("validation") / dataset / "handling" / "runs" / run
    return staging(dataset, run), meta / "manifest.json", meta / "validation_report.json"


def prepare_upstream(root, cfg, zips=None):
    """효원 님 계약·법령 실행 파일을 제한 root에 두고 manifest와 대조한다.

    zips: {"contract_data", "legal_data", "contract_meta", "legal_meta"} ZIP 경로.
    이미 root에 같은 파일이 있으면 ZIP 없이도 검증만 한다.
    """
    zips = zips or {}
    up = cfg["upstream"]
    crun, lrun = up["contract_risk"]["run_id"], up["legal_rag"]["run_id"]
    sources = {
        "contract_risk": (crun, zips.get("contract_data"), zips.get("contract_meta"), up["contract_risk"]["files"]),
        "legal_rag": (lrun, zips.get("legal_data"), zips.get("legal_meta"), up["legal_rag"]["files"]),
    }
    result, actions = {}, {}

    for dataset, (run, data_zip, meta_zip, files) in sources.items():
        stage, manifest_rel, report_rel = _upstream_paths(dataset, run)

        for rel in (manifest_rel, report_rel):
            dest = safe(root, rel.as_posix())
            if meta_zip:
                member = PurePosixPath(*rel.parts[1:]).as_posix()  # validation/ 제외
                data = _zip_member(meta_zip, member)
                actions[rel.as_posix()] = _place(dest, data, hashlib.sha256(data).hexdigest())
            else:
                require(dest.exists(), f"{dataset} 관리 산출물 ZIP 필요")
                actions[rel.as_posix()] = "EXISTING_UNVERIFIED_AGAINST_ZIP"

        manifest = read_json(safe(root, manifest_rel.as_posix()))
        report = read_json(safe(root, report_rel.as_posix()))
        require(manifest["dataset_id"] == dataset and manifest["run_id"] == run, f"{dataset} manifest 불일치")
        require(report["dataset_id"] == dataset and report["run_id"] == run, f"{dataset} report 불일치")

        outputs = {e["path"]: e["sha256"] for e in manifest["outputs"]}
        paths = []

        for name in files:
            rel = (stage / name).as_posix()
            require(rel in outputs, f"{dataset} manifest에 없는 출력: {name}")
            dest = safe(root, rel)
            if dest.exists():
                require(sha256_file(dest) == outputs[rel], f"{dataset} 출력 해시 불일치 (덮어쓰지 않음): {name}")
                actions[rel] = "SKIPPED_IDENTICAL"
            else:
                require(data_zip, f"{dataset} 데이터 ZIP 필요")
                member = PurePosixPath(*Path(rel).parts[3:]).as_posix()  # storage/processed/.staging/ 제외
                actions[rel] = _place(dest, _zip_member(data_zip, member), outputs[rel])
            paths.append(rel)

        result[dataset] = {
            "run_id": run, "manifest": manifest, "report": report, "files": paths,
            "evidence": [manifest_rel.as_posix(), report_rel.as_posix()],
        }

    contract, legal = result["contract_risk"]["manifest"], result["legal_rag"]["manifest"]
    require(contract.get("upstream_run_id") == lrun, "계약 실행이 참조한 법령 실행과 설정이 다름")

    legal_manifest_rel = result["legal_rag"]["evidence"][0]
    contract_inputs = {e["path"]: e["sha256"] for e in contract["inputs"]}
    require(contract_inputs.get(legal_manifest_rel) == sha256_file(safe(root, legal_manifest_rel)),
            "계약 manifest의 법령 manifest 해시 불일치")
    legal_outputs = {e["path"]: e["sha256"] for e in legal["outputs"]}
    for rel in result["legal_rag"]["files"]:
        if rel in contract_inputs:
            require(contract_inputs[rel] == legal_outputs[rel], f"계약 입력과 법령 출력 해시 불일치: {rel}")

    result["actions"] = actions
    return result


def verify_inputs(root, paths):
    """입력 파일이 root 안에 있고 읽을 수 있는지 확인한다."""
    for rel in paths:
        require(safe(root, rel).is_file(), f"입력 없음: {rel}")
