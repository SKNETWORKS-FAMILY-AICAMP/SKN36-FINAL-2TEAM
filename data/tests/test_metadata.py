import pytest

from data.common import metadata as m
from data.common.manifest import read_json
from data.common.validation import validate_rows
from data.common.promotion import staging


def test_schema(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text('{"id":"001","value":100}\n', encoding="utf-8")

    schema = {f["column"]: f for f in m.get_schema(path)}

    assert schema["id"]["type"] == "str"
    assert schema["value"]["type"] == "int"


def test_xlsx(tmp_path):
    from openpyxl import load_workbook

    path = tmp_path / "dictionary.xlsx"
    m.save_xlsx(path, ["컬럼명"], [["=1+1"]])

    cell = load_workbook(path).active["A2"]
    assert cell.data_type == "s"


@pytest.fixture
def prepared(tmp_path):
    source = "storage/interim/source.jsonl"
    output = (staging("test", "r1") / "data.jsonl").as_posix()

    for name in (source, output):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"id":"001"}\n', encoding="utf-8")

    return {
        "dataset": "test",
        "run": "r1",
        "inputs": [source],
        "outputs": ["data.jsonl"],
        "id_columns": {source: "id", output: "id"},
        "relations": [{
            "output_file": output,
            "handled_record_id": "001",
            "input_file": source,
            "input_record_id": "001",
            "relation_type": "SOURCE",
        }],
        "results": {
            "data.jsonl": validate_rows(
                [{"id": "001"}], primary_key=["id"]
            ),
        },
        "features": {"test_feature": ["data.jsonl"]},
        "actor": "owner",
        "root": tmp_path,
    }


def test_generate(prepared):
    report = m.generate_metadata(**prepared)
    root = prepared["root"]
    folder = root / "validation/test/handling"

    assert report["status"] == "WARNING"
    assert report["lineage_integrity"] == "PASS"

    assert len(list((folder / "runs/r1").iterdir())) == 6

    approval = read_json(folder / "service_eligibility.json")
    assert approval["approvals"][0]["service_eligible"] is False


def test_existing_run(prepared):
    m.generate_metadata(**prepared)

    with pytest.raises(ValueError, match="Existing"):
        m.generate_metadata(**prepared)


@pytest.mark.parametrize("case", ["missing", "unknown", "duplicate"])
def test_invalid_lineage(prepared, case):
    rows = prepared["relations"]

    if case == "missing":
        rows.clear()
    elif case == "unknown":
        rows[0]["input_record_id"] = "unknown"
    else:
        rows.append(rows[0].copy())

    with pytest.raises(ValueError):
        m.generate_metadata(**prepared)