from io import BytesIO
from zipfile import ZipFile

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data.validation import validate_region_housing as check


def test_lineage_replay_accepts_only_run_path_variations(tmp_path):
    before, after = (tmp_path / name for name in ("before.parquet", "after.parquet"))
    row = {"output_file": "storage/example/runs/first/file.parquet",
           "input_file": "storage/example/runs/unchanged/source.parquet",
           "input_record_id": "row-3"}
    pq.write_table(pa.Table.from_pylist([row]), before)
    changed = dict(row, output_file="storage/example/runs/repeat/file.parquet")
    pq.write_table(pa.Table.from_pylist([changed]), after)
    assert check.lineage_equal(before, after, "first", "repeat")
    pq.write_table(pa.Table.from_pylist([dict(changed, input_record_id="row-4")]), after)
    assert not check.lineage_equal(before, after, "first", "repeat")


def test_archive_requires_exact_member():
    with ZipFile(BytesIO(), "w") as z:
        z.writestr("run/result.parquet", b"mock")
        assert check.zip_member(z, "run/result.parquet").filename == "run/result.parquet"
        with pytest.raises(ValueError, match="Missing or duplicate"):
            check.zip_member(z, "other/result.parquet")


def test_reproduction_rejects_different_contexts_and_data_hashes(tmp_path):
    path = tmp_path / "output.parquet"
    base = dict(manifest={"inputs": []}, files={"output.parquet": (path, "a")},
                context={"run_id": "first", "python": "3.14", "version": 1}, run_id="first")
    assert check.compare_runs(base, dict(base, run_id="repeat"))["status"] == "PASS"
    with pytest.raises(ValueError, match="different code"):
        check.compare_runs(base, dict(base, context={"run_id": "repeat", "python": "3.14", "version": 2}))
    with pytest.raises(ValueError, match="hashes differ"):
        check.compare_runs(base, dict(base, files={"output.parquet": (path, "b")}))


@pytest.mark.parametrize("values", [["duplicate", "duplicate"], [None], [""]])
def test_key_index_rejects_duplicates_and_missing_keys(values):
    with pytest.raises(ValueError, match="NULL or duplicate"):
        check.index([{"record_id": v} for v in values], "record_id")
