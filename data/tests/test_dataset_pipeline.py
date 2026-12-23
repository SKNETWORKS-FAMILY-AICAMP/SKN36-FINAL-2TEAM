import json
import os
import subprocess
import sys
from decimal import Decimal

import pyarrow.parquet as pq

from data.common.execution import execute_stage, REPO_ROOT
from data.common.registry import DatasetRegistry
from data.common.storage import (
    STORAGE_ENV,
    create_run_workspace,
    require_file,
    describe_file,
)


def test_base_rate_pipeline(tmp_path):
    registry = DatasetRegistry()
    config = registry.get("bok_base_rate")

    workspace = create_run_workspace(
        "bok_base_rate",
        "test_run_001",
        tmp_path,
    )

    # 외부 API 대신 테스트용 원천 데이터 사용
    records = [
        {
            "STAT_CODE": "722Y001",
            "STAT_NAME": "한국은행 기준금리",
            "ITEM_CODE1": "0101000",
            "ITEM_NAME1": "한국은행 기준금리",
            "ITEM_CODE2": "",
            "ITEM_NAME2": "",
            "ITEM_CODE3": "",
            "ITEM_NAME3": "",
            "ITEM_CODE4": "",
            "ITEM_NAME4": "",
            "UNIT_NAME": "연%",
            "WGT": "",
            "TIME": day,
            "DATA_VALUE": rate,
        }
        for day, rate in [
            ("20261217", "3.25"),
            ("20261218", "3.50"),
        ]
    ]

    env = os.environ.copy()
    env[STORAGE_ENV] = str(workspace)
    env["PYTHONUTF8"] = "1"

    # 실제 수집 모듈의 검증 및 저장 함수 실행
    script = """
import json
import sys

from data.collection.collect_bok_base_rate import (
    validate_data,
    save_data,
)

records = json.loads(sys.argv[1])
validate_data(records, len(records))
save_data(records)
"""

    subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            json.dumps(records),
        ],
        cwd=REPO_ROOT,
        env=env,
        timeout=30,
        check=True,
        capture_output=True,
    )

    raw_path = "raw/finance/bok_base_rate.csv"

    require_file(workspace, raw_path)

    raw_metadata = describe_file(workspace, raw_path)

    # 실제 전처리 및 핸들링 스크립트 실행
    for stage in config["stages"]:
        if stage["name"] == "collect":
            continue

        result = execute_stage(stage, workspace)

        assert result["status"] == "PASS"

    interim = require_file(
        workspace,
        "interim/finance/bok_base_rate_cleaned.parquet",
    )

    handled = require_file(
        workspace,
        "processed/.staging/finance_legal/base_rate_history.parquet",
    )

    interim_table = pq.read_table(interim)
    handled_table = pq.read_table(handled)

    # 데이터 건수 검증
    assert interim_table.num_rows == 2
    assert handled_table.num_rows == 2

    # 기준금리 단위 변환 검증
    assert handled_table["base_rate"].to_pylist() == [
        Decimal("0.0325"),
        Decimal("0.0350"),
    ]

    # 원천 데이터 추적 정보 검증
    assert set(
        handled_table["source_version"].to_pylist()
    ) == {raw_metadata["sha256"]}

    assert set(
        handled_table["input_record_id"].to_pylist()
    ) == set(
        interim_table["record_id"].to_pylist()
    )

    # 핸들링 품질 및 단위 검증
    assert handled_table["rate_unit"].to_pylist() == [
        "ratio",
        "ratio",
    ]

    assert handled_table[
        "handling_quality_status"
    ].to_pylist() == ["PASS", "PASS"]