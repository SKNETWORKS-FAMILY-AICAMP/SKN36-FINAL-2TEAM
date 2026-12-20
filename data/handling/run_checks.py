"""실행기 보조 검증 (Issue #89). 공통 모듈을 수정하지 않고 재현성 검사를 보완한다.

- 데이터 파일 재현성과 lineage 재현성을 따로 판정한다.
- 이전 실행·현재 실행 manifest의 출력 해시를 먼저 검증한다.
- lineage는 각 실행 자신의 staging 경로(실행 ID 포함)만 정규화하고, 상류 run ID·실제 레코드 ID는 그대로 비교한다.
"""
from collections import Counter

import pyarrow.parquet as pq

from data.common.manifest import read_json
from data.common.promotion import safe, staging, token, verify

LINEAGE_FIELDS = ("output_file", "handled_record_id", "input_file", "input_record_id", "relation_type")
OWN_STAGE = "<OWN_RUN_STAGING>"


def _manifest(root, dataset, run):
    return read_json(root / "validation" / dataset / "handling" / "runs" / token(run) / "manifest.json")


def normalized_lineage(root, dataset, run):
    prefix = staging(dataset, run).as_posix() + "/"
    table = pq.read_table(safe(root, (staging(dataset, run) / "lineage.parquet").as_posix()),
                          columns=list(LINEAGE_FIELDS))
    rows = Counter()
    for row in table.to_pylist():
        rows[tuple(
            OWN_STAGE + "/" + row[f][len(prefix):] if f in ("output_file", "input_file") and row[f]
            and row[f].startswith(prefix) else row[f]
            for f in LINEAGE_FIELDS
        )] += 1
    return rows


def compare_with_previous(root, dataset, previous_run, run):
    result = {"previous_run_id": previous_run, "run_id": run}
    try:
        previous, current = _manifest(root, dataset, previous_run), _manifest(root, dataset, run)
        verify(root, previous["outputs"])
        verify(root, current["outputs"])
        result["manifest_hashes_verified"] = "PASS"
    except (OSError, ValueError, KeyError) as exc:
        result.update(manifest_hashes_verified="FAIL", error_type=type(exc).__name__,
                      data_files="FAIL", lineage="FAIL")
        return result

    name = lambda e: e["path"].rsplit("/", 1)[-1]
    prev = {name(e): e["sha256"] for e in previous["outputs"]}
    cur = {name(e): e["sha256"] for e in current["outputs"]}
    data_names = sorted(n for n in cur if n != "lineage.parquet")
    details = {n: "PASS" if prev.get(n) == cur[n] else "FAIL" for n in data_names}
    result["data_files"] = "PASS" if set(prev) == set(cur) and all(v == "PASS" for v in details.values()) else "FAIL"
    result["data_file_details"] = details

    a, b = normalized_lineage(root, dataset, previous_run), normalized_lineage(root, dataset, run)
    result["lineage"] = "PASS" if a == b else "FAIL"
    result["lineage_rows"] = {"previous": sum(a.values()), "current": sum(b.values()),
                              "only_previous": sum((a - b).values()), "only_current": sum((b - a).values())}
    result["lineage_rule"] = "자기 실행 staging 경로만 정규화, 5개 필드(output_file, handled_record_id, " \
                             "input_file, input_record_id, relation_type) 다중집합 비교"
    return result
