import pytest

from data.common import validation as v
from data.common.manifest import file_entry


def sample():
    return {
        "id": "001",
        "region": "11110",
        "price": 500000,
        "lat": 37.5,
        "type": "월세",
        "start": "2026-01-01",
        "end": "2026-12-31",
    }


def validate(rows):
    return v.validate_rows(
        rows,
        required=["id", "region", "price"],
        not_null=["id", "price"],
        types={"id": str, "price": int},
        primary_key=["id"],
        references={("region",): {("11110",)}},
        ranges={"price": (0, 10000000), "lat": (-90, 90)},
        allowed={"type": {"월세", "전세"}},
        dates=["start", "end"],
        periods=[("start", "end")],
    )


def test_valid():
    assert validate([sample()])["status"] == "PASS"


@pytest.mark.parametrize("changes", [
    {"id": None},
    {"price": "500000"},
    {"price": True},
    {"price": -1},
    {"region": "99999"},
    {"lat": 100},
    {"type": "unknown"},
    {"start": "invalid"},
    {"end": "2025-12-31"},
])
def test_invalid(changes):
    assert validate([{**sample(), **changes}])["status"] == "FAIL"


def test_missing_column():
    row = sample()
    del row["price"]
    assert "missing:price" in validate([row])["errors"]


def test_duplicate():
    result = validate([sample(), sample()])
    assert result["errors"]["duplicate_primary_key"] == 1


def test_counts():
    assert v.check_counts(100, valid=90, rejected=10)
    assert not v.check_counts(100, valid=90, rejected=5)
    assert v.validate_rows([], expected_count=1)["status"] == "FAIL"


def test_csv(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("id,price\n001,500000\n", encoding="utf-8")
    assert v.read_records(path)[0]["id"] == "001"


def test_jsonl(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text('{"id": "001"}\n', encoding="utf-8")
    assert v.read_records(path) == [{"id": "001"}]


def test_parquet(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    path = tmp_path / "data.parquet"
    pq.write_table(pa.Table.from_pylist([sample()]), path)

    assert validate(v.read_records(path))["status"] == "PASS"


def test_integrity(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text("original")
    entries = [file_entry(path, tmp_path)]

    assert v.check_files(tmp_path, entries)

    path.write_text("changed")
    assert not v.check_files(tmp_path, entries)


def test_reproducibility(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"

    a.write_text("same")
    b.write_text("same")

    assert v.check_reproducibility({"data": a}, {"data": b})

    b.write_text("different")
    assert not v.check_reproducibility({"data": a}, {"data": b})


def test_report(tmp_path):
    report = v.write_report(
        tmp_path / "report.json", "test", "r1",
        {"data": validate([sample()])},
        checks={
            "file_integrity": "PASS",
            "pytest_status": "PASS",
            "reproducibility": "PASS",
        },
    )

    assert report["status"] == "PASS"
    assert report["service_eligibility"] == "PENDING"
    v.check_quality(report, {})


def test_unverified_report(tmp_path):
    report = v.write_report(
        tmp_path / "report.json", "test", "r1",
        {"data": validate([sample()])},
    )

    with pytest.raises(ValueError):
        v.check_quality(report, {})