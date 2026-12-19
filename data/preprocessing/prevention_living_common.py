"""WBS-045 피해예방 사례 / WBS-047 청년 생활비 전처리 공통 함수 (Issue #80).

이 모듈의 역할
- 원천 읽기: 수집기 실행 경로(latest_success.json 또는 runs/{run_id}/manifest.json),
  ZIP 묶음, 일반 폴더를 같은 방식으로 읽는다. 원천 파일은 수정하지 않는다.
- 추적 컬럼: record_id, source_* 컬럼, quality_status/quality_warnings를 같은 규칙으로 만든다.
- 실행 격리 저장: runs/{run_id}/ 임시 폴더에 쓰고 검증한 뒤에만 확정하고,
  성공한 실행만 latest_success.json으로 가리킨다. 실패하면 이전 정상 실행이 그대로 남는다.

공통 모듈(data/common)은 수정하지 않고 가져다 쓴다.
"""

import hashlib
import html
import json
import os
import re
import shutil
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from data.common.manifest import (
    LATEST_SUCCESS,
    git_commit,
    new_run_id,
    now_kst,
    read_json,
    sha256_file,
    verify_files,
    write_json_atomic,
    write_manifest,
)
from data.common.redaction import SECRET_PARAMS, assert_no_secret
from data.common.validation import check_counts, write_report

REPO_ROOT = Path(__file__).resolve().parents[2]
STORAGE = REPO_ROOT / "data" / "storage"

# 마스킹 대상 인증값 환경변수 (수집기와 동일한 이름, 값은 출력하지 않는다)
SECRET_ENVS = ("LAW_API_OC", "PUBLIC_DATA_API_KEY")

# 출력 문자열에 남으면 안 되는 인증 파라미터 (값이 REMOVED여도 파라미터 자체를 제거한다)
_SECRET_PARAM_TEXT = re.compile(
    r"(?i)(?:^|[?&;/]|%3F|%26)(?:" + "|".join(SECRET_PARAMS) + r")(?:=|%3D)"
)

LEGACY_POINTER = "latest_legacy_success.json"

LEGACY_NOTE = "기존 수동 수집 스냅샷: 비교·검증용. 최신 원천으로 사용하지 않는다."


# =========================
# 1. 기본 변환
# =========================


def make_id(*parts):
    """구성 요소를 '|'로 이어 SHA256 (팀 handling common.make_id와 같은 규칙)."""
    return hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def nfc(text):
    return unicodedata.normalize("NFC", text) if isinstance(text, str) else text


def blank_to_none(value):
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return value


_BR = re.compile(r"(?i)<br\s*/?>")
_BLOCK_END = re.compile(r"(?i)</(?:p|div|li|tr|h[1-6]|table)\s*>")
_TAG = re.compile(r"<[^>]+>")


def html_to_text(value):
    """HTML 원문을 정제 텍스트로 바꾼다. 원문은 호출하는 쪽에서 별도 필드로 보존한다.

    - <br>, 블록 종료 태그 → 줄바꿈
    - 나머지 태그 제거, HTML 엔티티 복원, NFC 정규화
    - 줄 끝 공백 제거, 3줄 이상 빈 줄은 2줄로 축소 (내용 문자는 바꾸지 않음)
    """
    if value is None:
        return None

    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = _BR.sub("\n", text)
    text = _BLOCK_END.sub("\n", text)
    text = _TAG.sub("", text)
    text = html.unescape(text).replace(" ", " ")
    text = nfc(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()

    return text or None


def contains_html(value):
    return isinstance(value, str) and bool(_TAG.search(value))


def has_secret_param(text):
    """OC=, serviceKey= 파라미터가 (URL 인코딩 포함) 남아 있는지."""
    return isinstance(text, str) and bool(_SECRET_PARAM_TEXT.search(text))


def known_secrets(extra=()):
    """환경변수 인증값 + 원천에서 발견한 실제 값. 값은 절대 출력하지 않는다."""
    values = [os.getenv(name, "").strip() for name in SECRET_ENVS]
    return sorted({v for v in [*values, *extra] if v and v != "REMOVED"})


# =========================
# 2. 원천 읽기
# =========================


@dataclass(frozen=True)
class SourceFile:
    name: str       # 원천 내부 상대 경로 (posix). 절대 경로는 기록하지 않는다.
    data: bytes
    sha256: str

    def json(self):
        return json.loads(self.data.decode("utf-8-sig"))


@dataclass
class SourceBundle:
    files: list
    info: dict      # manifest에 기록할 원천 정보 (사용자 절대 경로 제외)

    def match(self, pattern):
        """(파일, 정규식 match) 목록. 파일명 정렬 순서."""
        regex = re.compile(pattern)
        found = []

        for item in sorted(self.files, key=lambda f: f.name):
            matched = regex.search(item.name)
            if matched:
                found.append((item, matched))

        return found


def zip_member_name(info):
    """ZIP 항목 이름. UTF-8 플래그(0x800)가 없으면 Windows 탐색기 방식(CP949)으로 읽는다."""
    if info.flag_bits & 0x800:
        return info.filename

    try:
        return info.filename.encode("cp437").decode("cp949")
    except UnicodeError:
        return info.filename


def safe_child(base_dir, relative):
    """base_dir 아래의 상대 경로만 허용 (절대 경로·'..'·경로 이탈 거부)."""
    rel = Path(str(relative or ""))
    if not str(relative or "") or rel.is_absolute() or ".." in rel.parts:
        raise ValueError("manifest 경로 이탈 또는 빈 경로")
    base = Path(base_dir).resolve()
    target = (base / rel).resolve()
    if base not in target.parents:
        raise ValueError("manifest 경로 이탈")
    return Path(base_dir) / rel


def validate_manifest_files(base_dir, entries):
    """manifest files 목록: 비어 있지 않음, 중복 없음, 경로 이탈 없음, 파일 존재·SHA256 일치."""
    if not entries:
        raise ValueError("manifest files 목록이 비어 있음")
    paths = [e.get("path") for e in entries]
    if len(paths) != len(set(paths)):
        raise ValueError("manifest files 목록에 중복 경로")
    for entry in entries:
        safe_child(base_dir, entry.get("path"))
    problems = verify_files(base_dir, entries)
    if problems:
        raise ValueError(f"manifest 파일 검증 실패: {problems[:3]}")


def load_pointer(base_dir, pointer_name=LATEST_SUCCESS):
    """포인터 파일이 가리키는 manifest (경로·SHA256·status·run_id 검증). 없거나 맞지 않으면 None."""
    base_dir = Path(base_dir)
    pointer_path = base_dir / pointer_name
    if not pointer_path.is_file():
        return None
    try:
        pointer = read_json(pointer_path)
        manifest_path = safe_child(base_dir, pointer["manifest"])
        if sha256_file(manifest_path) != pointer["manifest_sha256"]:
            return None
        manifest = read_json(manifest_path)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if manifest.get("status") != "success" or manifest.get("run_id") != pointer.get("run_id"):
        return None
    return manifest


def publish_pointer(base_dir, pointer_name, manifest_path, manifest):
    """success 실행의 파일을 모두 다시 검증한 뒤 포인터를 원자적으로 교체한다.

    common.manifest.publish_latest_success와 같은 포인터 형식이지만, 포인터 파일 이름을
    지정할 수 있다 (latest_success.json / latest_legacy_success.json). 공통 모듈은 수정하지 않는다.
    """
    if manifest.get("status") != "success":
        raise ValueError("success 실행만 포인터로 지정할 수 있음")
    validate_manifest_files(base_dir, manifest.get("files", []))
    return write_json_atomic(Path(base_dir) / pointer_name, {
        "run_id": manifest["run_id"],
        "manifest": Path(manifest_path).relative_to(base_dir).as_posix(),
        "manifest_sha256": sha256_file(manifest_path),
        "finished_at": manifest.get("finished_at"),
    })


def _collector_manifest(path):
    """수집기 출력이면 (base_dir, manifest_path, manifest). 아니면 None."""
    if (path / LATEST_SUCCESS).is_file():
        manifest = load_pointer(path, LATEST_SUCCESS)
        if manifest is None:
            raise ValueError("latest_success.json 검증 실패 (경로·manifest SHA256·status 불일치)")
        pointer = read_json(path / LATEST_SUCCESS)
        return path, safe_child(path, pointer["manifest"]), manifest

    if (path / "manifest.json").is_file() and path.parent.name == "runs":
        manifest = read_json(path / "manifest.json")
        if manifest.get("status") != "success":
            raise ValueError(f"success가 아닌 수집 실행은 전처리하지 않음: status={manifest.get('status')}")
        if manifest.get("run_id") != path.name:
            raise ValueError("수집 manifest run_id와 폴더명이 다름")
        return path.parents[1], path / "manifest.json", manifest

    return None


def open_source(path, *, legacy=False):
    """원천 입력을 읽어 SourceBundle로 반환한다.

    - 수집기 경로: manifest의 files 목록만 읽고 SHA256을 모두 검증한다.
    - ZIP / 폴더: manifest가 없으므로 legacy=True(기존 스냅샷)로 표시해야 한다.
    """
    path = Path(path)

    if path.is_file() and zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            files = [
                SourceFile(zip_member_name(i), data := archive.read(i), sha256_bytes(data))
                for i in archive.infolist()
                if not i.is_dir()
            ]
        info = {
            "input_kind": "ZIP_ARCHIVE",
            "input_name": path.name,
            "input_sha256": sha256_file(path),
        }
        collector = None

    elif path.is_dir():
        collector = _collector_manifest(path)

        if collector:
            base_dir, manifest_path, manifest = collector
            validate_manifest_files(base_dir, manifest.get("files", []))
            files = []
            for entry in manifest["files"]:
                data = (base_dir / entry["path"]).read_bytes()
                files.append(SourceFile(entry["path"], data, entry["sha256"]))
            info = {
                "input_kind": "COLLECTOR_MANIFEST",
                "input_name": base_dir.name,
                "collector_source_id": manifest.get("source_id"),
                "collector_run_id": manifest.get("run_id"),
                "collector_status": manifest.get("status"),
                "collector_finished_at": manifest.get("finished_at"),
                "collector_manifest_sha256": sha256_file(manifest_path),
                "collector_git_commit": manifest.get("git_commit"),
                "collector_request": manifest.get("request"),
                "collector_expected_count": manifest.get("expected_count"),
                "collector_target_ids": manifest.get("target_ids"),
                "collector_documents": manifest.get("documents"),
            }
        else:
            files = [
                SourceFile(p.relative_to(path).as_posix(), data := p.read_bytes(), sha256_bytes(data))
                for p in sorted(path.rglob("*"))
                if p.is_file()
            ]
            info = {"input_kind": "DIRECTORY", "input_name": path.name}
    else:
        raise FileNotFoundError(f"원천 입력 없음: {path.name}")

    if collector:
        info["source_collection_type"] = "COLLECTOR_RUN"
        info["legacy_snapshot"] = False
    elif legacy:
        info["source_collection_type"] = "LEGACY_SNAPSHOT"
        info["legacy_snapshot"] = True
        info["legacy_note"] = LEGACY_NOTE
    else:
        raise ValueError(
            "수집 manifest가 없는 입력은 출처 판본을 확인할 수 없음: "
            "기존 스냅샷이면 --legacy로 표시해야 함"
        )

    info["file_count"] = len(files)
    return SourceBundle(files, info)


def source_id_check(bundle, expected_source_id):
    """수집기 입력이면 manifest source_id가 기대값과 같은지. 기존 스냅샷은 확인 대상 아님(명시)."""
    info = bundle.info
    if info.get("source_collection_type") != "COLLECTOR_RUN":
        return {"status": "PASS", "records": 0, "errors": {},
                "note": "NOT_APPLICABLE: 기존 스냅샷은 수집 manifest가 없음 (LEGACY_SNAPSHOT로 표시)"}
    actual = info.get("collector_source_id")
    return check_result(
        {"source_id_mismatch": [] if actual == expected_source_id else [f"expected={expected_source_id} actual={actual}"]},
        1,
    )


def used_files_entry(files):
    """manifest에 기록할 사용 원천 파일 목록 (이름·SHA256·크기)."""
    unique = {f.name: f for f in files}
    return [
        {"name": f.name, "sha256": f.sha256, "bytes": len(f.data)}
        for f in sorted(unique.values(), key=lambda x: x.name)
    ]


# =========================
# 3. 추적 컬럼
# =========================


def tracking(
    dataset_id, version, *, record_key, source_record_id, source_file, locator,
    row_number=None, source_record_id_status="PROVIDED", warnings=(), fail=False,
):
    """모든 정제 레코드에 붙이는 공통 추적 컬럼.

    record_id는 (dataset_id, record_key) 해시: 같은 입력이면 실행이 달라도 같다.
    record_key에는 목록 행 번호를 쓰지 않는다 (원천 고유 식별자 사용).
    """
    warnings = sorted(set(warnings))

    return {
        "record_id": make_id(dataset_id, *record_key),
        "source_dataset_id": dataset_id,
        "source_record_id": source_record_id,
        "source_record_id_status": source_record_id_status if source_record_id is not None else "NOT_PROVIDED",
        "source_file_name": source_file.name if source_file else None,
        "source_row_number": row_number,
        "source_row_number_status": "PROVIDED" if row_number is not None else "NOT_APPLICABLE",
        "source_locator": locator,
        "source_version": source_file.sha256 if source_file else None,
        "preprocessing_version": version,
        "quality_status": "FAIL" if fail else "WARNING" if warnings else "PASS",
        "quality_warnings": warnings,
    }


# =========================
# 4. 개인정보 / 인증정보 점검
# =========================

# 확정 패턴: 형식이 명확해 오탐 가능성이 낮은 값만 마스킹한다.
CONFIRMED_PII = {
    "RRN": re.compile(r"(?<!\d)\d{6}\s?-\s?[1-4]\d{6}(?!\d)"),
    "MOBILE_PHONE": re.compile(r"(?<!\d)01[016789]-?\d{3,4}-?\d{4}(?!\d)"),
    "EMAIL": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
}

# 후보 패턴: 당사자 지위 뒤의 한글 2~3자. 실명인지 확인할 수 없으므로 마스킹하지 않고 검토 필요로만 표시한다.
_ROLE = (
    "원고|피고|피고인|신청인|피신청인|채권자|채무자|청구인|피청구인|"
    "원고들|피고들|소외|참가인|상고인|피상고인|재항고인|항고인"
)
_NAME_CANDIDATE = re.compile(rf"(?:{_ROLE})\s+([가-힣]{{2,3}})(?=[\s,은는이가의에와과을를(]|$)")
_NOT_NAME = re.compile(
    r"^(?:주식회사|회사|은행|공사|조합|법인|공단|대표|본인|명의|소유|측|등|들|또는|및|사이|"
    r"보조|대리|소송|승계|겸|외|전부|일부|각자|각|모두|이는|그|이|위|같은|대한|에게|"
    r"사이에|으로|에서|부분|주장|청구|패소|승소|항소|상고|보조참가|본소|반소|대리인)$"
    r"|(?:회사|은행|공사|조합|법인|공단|금고|협회|연합|공제|보험|신탁|건설|개발|주택|산업|부동산|"
    r"대리인|참가인|승계인|보조|들|측|인지|에게|으로|라고|이라)$"
)


def scan_pii(text):
    """개인정보 점검 결과 (건수만). 후보 문자열은 반환하지 않는다."""
    if not text:
        return {"confirmed": {}, "candidate_count": 0}

    confirmed = {k: len(p.findall(text)) for k, p in CONFIRMED_PII.items()}
    candidates = [
        m.group(1) for m in _NAME_CANDIDATE.finditer(text)
        if not _NOT_NAME.search(m.group(1))
    ]

    return {
        "confirmed": {k: v for k, v in confirmed.items() if v},
        "candidate_count": len(candidates),
    }


def mask_confirmed_pii(text):
    """확정 패턴만 [개인정보 유형] 표시로 치환한다. 그 밖의 문자열(법률 용어·법관명 등)은 그대로 둔다."""
    if not text:
        return text, {}

    counts = {}
    for kind, pattern in CONFIRMED_PII.items():
        text, n = pattern.subn(f"[MASKED_{kind}]", text)
        if n:
            counts[kind] = n

    return text, counts


# 마스킹 대상에서 제외하는 키 (해시·식별자: 개인정보가 아니며 바꾸면 추적이 깨진다)
PII_SKIP_KEYS = {
    "record_id", "source_version", "document_version", "list_source_version", "precedent_record_id",
    "rule_node_record_id", "document_record_id", "parent_record_id", "duplicate_row_group_id",
}


def _confirmed_counts(text):
    """원문과 HTML 엔티티 해제본 중 더 많이 탐지된 쪽의 유형별 건수."""
    counts = Counter()
    for kind, pattern in CONFIRMED_PII.items():
        n = max(len(pattern.findall(text)), len(pattern.findall(html.unescape(text))))
        if n:
            counts[kind] = n
    return counts


def protect_record(record, candidate_texts):
    """레코드의 모든 문자열(중첩 dict/list 포함)에서 확정 개인정보 패턴을 마스킹한다.

    - 마스킹 전 탐지 건수(pii_detected_counts)와 실제 치환 건수(pii_masked_counts)를 따로 기록한다.
    - HTML 엔티티로 숨은 값(예: &#64;)은 엔티티를 해제한 뒤 마스킹한다 (해당 필드는 PII_ENTITY_DECODED 표시).
    - 마스킹 후 원문·엔티티 해제본을 다시 검사해 잔존 건수(pii_residual_count)를 기록한다 (0이어야 정상).
    - 실명 후보는 candidate_texts(마스킹 후 텍스트)에서 건수만 센다. 후보 문자열은 기록하지 않는다.
    반환: (보호된 레코드, 품질 경고 목록)
    """
    detected, masked = Counter(), Counter()
    decoded_fields = []

    def walk(value, path):
        if isinstance(value, str):
            detected.update(_confirmed_counts(value))
            new, counts = mask_confirmed_pii(value)
            masked.update(counts)
            if any(p.search(html.unescape(new)) for p in CONFIRMED_PII.values()):
                new, counts = mask_confirmed_pii(html.unescape(new))
                masked.update(counts)
                decoded_fields.append(path)
            return new
        if isinstance(value, dict):
            return {k: (v if k in PII_SKIP_KEYS else walk(v, f"{path}.{k}" if path else k)) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, f"{path}[]") for v in value]
        return value

    protected = walk(record, "")

    residual = 0

    def scan(value, key=None):
        nonlocal residual
        if key in PII_SKIP_KEYS:
            return
        if isinstance(value, str):
            residual += sum(_confirmed_counts(value).values())
        elif isinstance(value, dict):
            for k, v in value.items():
                scan(v, k)
        elif isinstance(value, list):
            for v in value:
                scan(v)

    scan(protected)

    candidates = sum(scan_pii(protected_text(protected, key))["candidate_count"] for key in candidate_texts)

    warnings = []
    if detected:
        warnings.append("PII_CONFIRMED_PATTERN_MASKED")
    if decoded_fields:
        warnings.append("PII_ENTITY_DECODED")
    if candidates:
        warnings.append("PII_CANDIDATE_REVIEW_REQUIRED")

    protected.update({
        "pii_scan_method": "REGEX_PATTERN_V2",
        "pii_detected_counts": dict(sorted(detected.items())),
        "pii_masked_counts": dict(sorted(masked.items())),
        "pii_entity_decoded_fields": sorted(set(decoded_fields)),
        "pii_residual_count": residual,
        "pii_candidate_count": candidates,
        "pii_review_status": "HUMAN_REVIEW_PENDING",
        "service_use_status": "BLOCKED_PENDING_PII_REVIEW",
    })
    return protected, warnings


def protect_records(records, candidate_texts=()):
    """여러 레코드에 protect_record를 적용하고 품질 상태에 반영한다."""
    out = []
    for record in records:
        record, warnings = protect_record(record, candidate_texts)
        if warnings:
            record["quality_warnings"] = sorted(set(record["quality_warnings"]) | set(warnings))
            if record["quality_status"] == "PASS":
                record["quality_status"] = "WARNING"
        if record["pii_residual_count"]:
            record["quality_status"] = "FAIL"
        out.append(record)
    return out


def protected_text(record, key):
    value = record.get(key)
    return value if isinstance(value, str) else None


def inherit_restrictions(child, parent):
    """파생 레코드에 부모의 개인정보·이용 제한 상태를 그대로 붙인다."""
    child["parent_record_id"] = parent["record_id"]
    for key in ("pii_review_status", "service_use_status"):
        child[key] = parent[key]
    return child


def restriction_check(children, parents):
    """모든 파생 레코드가 부모와 같은 이용 제한 상태를 가지는지."""
    index = {p["record_id"]: p for p in parents}
    errors = []
    for child in children:
        parent = index.get(child.get("parent_record_id"))
        if parent is None:
            errors.append(f"부모 없음: {child['source_locator']}")
        elif any(child.get(k) != parent.get(k) for k in ("pii_review_status", "service_use_status")):
            errors.append(f"상태 불일치: {child['source_locator']}")
    return check_result({"restriction_not_inherited": errors[:20], "count": len(errors)}, len(children))


def residual_pii_check(records):
    return check_result(
        {"pii_residual": [r["source_locator"] for r in records if r.get("pii_residual_count")][:20]},
        len(records),
    )


def pii_fields(texts):
    """레코드의 텍스트 목록을 점검한 결과를 레코드 필드로 만든다.

    자동 점검은 사람 검토를 대신하지 않으므로 pii_review_status는 항상 사람 검토 전 상태다.
    """
    confirmed, candidates = Counter(), 0

    for text in texts:
        result = scan_pii(text)
        confirmed.update(result["confirmed"])
        candidates += result["candidate_count"]

    warnings = []
    if confirmed:
        warnings.append("PII_CONFIRMED_PATTERN")
    if candidates:
        warnings.append("PII_CANDIDATE_REVIEW_REQUIRED")

    return {
        "pii_scan_method": "REGEX_PATTERN_V1",
        "pii_confirmed_pattern_counts": dict(sorted(confirmed.items())),
        "pii_candidate_count": candidates,
        "pii_review_status": "HUMAN_REVIEW_PENDING",
        "service_use_status": "BLOCKED_PENDING_PII_REVIEW",
    }, warnings


# =========================
# 5. 스키마 / 검증
# =========================


def _type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def observed_schema(rows, descriptions=None, primary_key=("record_id",)):
    """정제 레코드에서 관측한 필드·타입·NULL 건수 (값 자체는 기록하지 않는다)."""
    fields = {}

    for row in rows:
        for key, value in row.items():
            entry = fields.setdefault(key, {"types": set(), "null_count": 0})
            entry["types"].add(_type_name(value))
            if value is None:
                entry["null_count"] += 1

    descriptions = descriptions or {}

    return {
        "record_count": len(rows),
        "primary_key": list(primary_key),
        "fields": {
            key: {
                "types": sorted(v["types"]),
                "null_count": v["null_count"],
                "description": descriptions.get(key),
            }
            for key, v in fields.items()
        },
    }


def reconcile(stage, **counts):
    """INPUT = ACCEPTED + DUPLICATE + REJECTED + OUT_OF_SCOPE 검증 결과."""
    total = counts.pop("input")
    groups = {k: counts.get(k, 0) for k in ("accepted", "duplicate", "rejected", "out_of_scope")}
    passed = check_counts(total, **groups)

    return {
        "status": "PASS" if passed else "FAIL",
        "records": total,
        "errors": {} if passed else {"count_reconciliation": [stage]},
        "counts": {"input": total, **groups},
    }


def check_result(errors, records):
    """오류 dict → validate_rows 형식 결과."""
    errors = {k: v for k, v in errors.items() if v}
    return {"status": "FAIL" if errors else "PASS", "records": records, "errors": errors}


def unique_check(rows, key_fields):
    keys = Counter(tuple(r.get(f) for f in key_fields) for r in rows)
    duplicates = sum(1 for n in keys.values() if n > 1)
    return check_result({"duplicate_key": duplicates}, len(rows))


# =========================
# 6. 실행 격리 저장
# =========================


def jsonl_bytes(rows):
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode("utf-8")


def _verify_jsonl(path, expected):
    count = 0
    with path.open(encoding="utf-8") as file:
        for line in file:
            json.loads(line)
            count += 1
    if count != expected:
        raise ValueError(f"저장 후 건수 불일치: {path.name} {count} != {expected}")


def _scan_output(path, secrets):
    text = path.read_text(encoding="utf-8")
    assert_no_secret(text, secrets)
    if has_secret_param(text):
        raise ValueError(f"인증 파라미터(OC/serviceKey) 잔존: {path.name}")


def write_rejected(rejected_base, run_id, rows):
    """거부 레코드는 식별자·사유만 저장한다 (원문 내용·개인정보 미포함)."""
    if not rows:
        return None
    path = Path(rejected_base) / "runs" / run_id / "rejected_records.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jsonl_bytes(rows))
    return path


def finalize_run(
    base_dir, dataset_id, outputs, *, results, manifest_extra, input_fingerprint,
    descriptions=None, secrets=(), warnings=(), rejected=(), rejected_base=None,
    file_format="jsonl", run_id=None, schemas=None, pointer_name=LATEST_SUCCESS,
):
    """정제 결과를 runs/{run_id}/ 로 확정하고 성공 시 latest_success.json을 교체한다.

    1) runs/.{run_id}.tmp/ 에 데이터 파일 작성 → 다시 읽어 건수·인증정보 확인
    2) schema.json, validation_report.json, manifest.json 작성
    3) 임시 폴더를 runs/{run_id}/ 로 이름 변경 (이전 실행 폴더는 건드리지 않음)
    4) validation_report가 FAIL이 아니면 파일 해시를 다시 검증한 뒤 pointer_name 포인터 교체
       (최신 수집 원천: latest_success.json, 기존 스냅샷 포함: latest_legacy_success.json)
    도중 예외가 나면 임시 폴더만 지우고 기존 latest_success.json은 그대로 둔다.

    outputs: {파일명: rows(list[dict]) 또는 작성 함수(callable(path) → 건수)}
    schemas: {파일명: 스키마 dict} (작성 함수로 만든 파일의 스키마)
    """
    base_dir = Path(base_dir)
    run_id = run_id or new_run_id()
    runs_dir = base_dir / "runs"
    temp_dir = runs_dir / f".{run_id}.tmp"
    run_dir = runs_dir / run_id

    if run_dir.exists():
        raise ValueError(f"이미 존재하는 run_id: {run_id}")

    previous = load_pointer(base_dir, pointer_name)
    started_at = now_kst()
    temp_dir.mkdir(parents=True)

    try:
        schema, counts = {}, {}

        for name, rows in outputs.items():
            path = temp_dir / name
            if callable(rows):
                counts[name] = rows(path)
                schema[name] = {"record_count": counts[name], **((schemas or {}).get(name) or {})}
            else:
                path.write_bytes(jsonl_bytes(rows))
                _verify_jsonl(path, len(rows))
                counts[name] = len(rows)
                schema[name] = observed_schema(rows, descriptions)
            if path.suffix in {".jsonl", ".json"}:
                _scan_output(path, secrets)

        write_json_atomic(temp_dir / "schema.json", {
            "dataset_id": dataset_id,
            "files": schema,
        })

        data_names = list(outputs)
        hashes = {name: sha256_file(temp_dir / name) for name in data_names}

        # 재현성: 같은 입력(input_fingerprint)으로 만든 이전 정상 실행과 데이터 파일 해시 비교
        if previous and previous.get("input_fingerprint") == input_fingerprint:
            previous_hashes = previous.get("data_file_sha256", {})
            reproducible = previous_hashes == hashes
            reproducibility = "PASS" if reproducible else "FAIL"
            reproducibility_detail = {
                "compared_run_id": previous.get("run_id"),
                "mismatched_files": sorted(
                    n for n in set(hashes) | set(previous_hashes)
                    if hashes.get(n) != previous_hashes.get(n)
                ),
            }
        else:
            reproducibility = "NOT_RUN"
            reproducibility_detail = {
                "compared_run_id": None,
                "reason": "같은 입력으로 만든 이전 정상 실행 없음" if not previous
                else "이전 정상 실행과 입력(input_fingerprint)이 다름",
            }

        report = write_report(
            temp_dir / "validation_report.json",
            dataset_id,
            run_id,
            results,
            checks={"file_integrity": "PASS", "reproducibility": reproducibility},
            warnings=warnings,
        )
        # write_report가 만든 보고서에 재현성 비교 대상·건수를 덧붙인다 (공통 모듈은 수정하지 않음)
        report["reproducibility_detail"] = reproducibility_detail
        report["output_record_counts"] = counts
        report["pytest_status_note"] = "pytest는 전처리 실행과 별도로 수행·기록한다 (이 실행 안에서는 NOT_RUN)"
        write_json_atomic(temp_dir / "validation_report.json", report)
        _scan_output(temp_dir / "validation_report.json", secrets)

        status = "failed" if report["status"] == "FAIL" else "success"
        file_names = [*data_names, "schema.json", "validation_report.json"]

        manifest = {
            "dataset_id": dataset_id,
            "run_id": run_id,
            "started_at": started_at,
            "finished_at": now_kst(),
            "status": status,
            "validation_status": report["status"],
            "service_eligibility": report["service_eligibility"],
            "git_commit": git_commit(REPO_ROOT),
            "input_fingerprint": input_fingerprint,
            "pointer_name": pointer_name,
            "previous_success_run_id": previous.get("run_id") if previous else None,
            "output_record_counts": counts,
            "output_format": file_format,
            "data_file_sha256": hashes,
            **manifest_extra,
            "redaction": {"secret_envs": list(SECRET_ENVS)},
            "files": [
                {
                    "path": f"runs/{run_id}/{name}",
                    "sha256": sha256_file(temp_dir / name),
                    "bytes": (temp_dir / name).stat().st_size,
                }
                for name in file_names
            ],
        }
        write_manifest(temp_dir / "manifest.json", manifest, secrets)
        temp_dir.rename(run_dir)

    except BaseException:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise

    rejected_path = None
    if rejected:
        rejected_path = write_rejected(rejected_base, run_id, list(rejected))

    if status == "success":
        publish_pointer(base_dir, pointer_name, run_dir / "manifest.json", read_json(run_dir / "manifest.json"))

    return {
        "run_id": run_id,
        "status": status,
        "run_dir": run_dir,
        "report": report,
        "counts": counts,
        "rejected_path": rejected_path,
    }


def fingerprint(*parts):
    """입력 식별값: 원천 파일 SHA256 목록 + 전처리 버전 + 설정 파일 해시."""
    return make_id(*(json.dumps(p, ensure_ascii=False, sort_keys=True) for p in parts))
