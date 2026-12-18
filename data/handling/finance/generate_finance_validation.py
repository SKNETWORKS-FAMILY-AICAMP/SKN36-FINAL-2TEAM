import sys
import subprocess
from collections import Counter
from datetime import timedelta

import pyarrow.parquet as pq

from data.common.manifest import (
    read_json, sha256_file, verify_files, write_json_atomic,
)
from data.handling.finance.generate_finance_metadata import (
    DATA, VALIDATION_DIR, OUTPUTS, read_records, build_lineage,
)


def main(run_id):
    run_dir = VALIDATION_DIR / "runs" / run_id
    manifest = read_json(run_dir / "manifest.json")

    entries = manifest["inputs"] + manifest["outputs"]

    if problems := verify_files(DATA, entries):
        raise ValueError(problems)

    hashes = {
        (DATA / entry["path"]).name: entry["sha256"]
        for entry in manifest["outputs"]
    }

    # 현재 산출물과 실행별 스냅샷 일치 검증
    for path in OUTPUTS:
        if sha256_file(path) != hashes[path.name]:
            raise ValueError(f"Output mismatch: {path.name}")

    lineage_entry = next(
        e for e in manifest["outputs"]
        if e["path"].endswith("/lineage.parquet")
    )

    lineage = pq.read_table(DATA / lineage_entry["path"])

    if not lineage.equals(build_lineage()):
        raise ValueError("Lineage mismatch")

    subprocess.run([
        sys.executable, "-m", "pytest",
        "data/tests/test_finance_handling.py", "-q"
    ], cwd=DATA.parent, check=True)

    dates = {
        r["base_date"] for r in read_records(OUTPUTS[0])
    }

    missing_dates = [
        (min(dates) + timedelta(days=i)).isoformat()
        for i in range((max(dates) - min(dates)).days + 1)
        if min(dates) + timedelta(days=i) not in dates
    ]

    report = {
        "dataset_id": "finance_legal",
        "run_id": run_id,
        "status": "WARNING",
        "file_integrity": "PASS",
        "lineage_integrity": "PASS",
        "pytest_status": "PASS",
        "lineage_records": lineage.num_rows,
        "missing_base_rate_dates": missing_dates,
        "outputs": {
            path.name: {
                "records": len(rows := read_records(path)),
                "quality": dict(Counter(
                    r["handling_quality_status"] for r in rows
                )),
                "sha256": hashes[path.name],
            }
            for path in OUTPUTS
        },
        "unresolved_warnings": [
            "기준금리 관측일 누락",
            "법령 적용 기간 및 중개보수 참조 근거 미검증",
            "시장 비교용 전월세전환율 미확보",
        ],
        "service_eligibility": "PENDING",
    }

    write_json_atomic(run_dir / "validation_report.json", report)

    print("FILE INTEGRITY: PASS")
    print("LINEAGE INTEGRITY: PASS")
    print("VALIDATION REPORT: CREATED")
    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    main(sys.argv[1])