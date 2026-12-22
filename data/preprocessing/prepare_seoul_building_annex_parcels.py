"""Prepare Seoul building-registry annex parcel evidence from the existing source ZIP."""

import argparse
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import file_entry, write_json_atomic
from data.common.promotion import DATA, digest, lock, require, safe, token, verify
from data.preprocessing.subset_building_data import ANNEX, LOT, PK, Geography, parse_row, zip_rows


PERIOD = "2026-10"
NAME = "building_annex_parcels.parquet"
SCHEMA = pa.schema([
    *[(name, pa.string()) for name in ("record_id", "registry_pk", "primary_parcel_key", "related_parcel_key",
                                       "reference_period", "source_locator")],
    ("source_row_number", pa.int64()),
])


def extract(zip_path, geography, source_sha):
    rows, counts = [], Counter()
    for number, raw in zip_rows(zip_path, ANNEX):
        row, reason = parse_row(raw, ANNEX)
        if row is None:
            counts[reason] += 1
            continue
        primary_district, related_district = (row[prefix + LOT[0]].strip() for prefix in ("", "부속_"))
        if not (primary_district.startswith("11") and related_district.startswith("11")):
            counts["OUT_OF_SCOPE"] += 1
            continue
        pk = row[PK].strip()
        primary, related = (geography.parcel(row, prefix) for prefix in ("", "부속_"))
        if not pk or not primary or not related or primary == related:
            counts["INVALID_OR_IDENTICAL_PARCEL"] += 1
            continue
        rows.append(dict(record_id=digest([source_sha, ANNEX.member_no, number]), registry_pk=pk,
                         primary_parcel_key=primary, related_parcel_key=related, reference_period=PERIOD,
                         source_locator=f"mart_djy_{ANNEX.member_no:02d}.txt:{number}", source_row_number=number))
        counts["ACCEPTED"] += 1
    require(rows, "No validated Seoul annex parcels")
    require(not any(counts[k] for k in ("인코딩 오류", "열 수 불일치")), "Unexpected annex ZIP record format")
    return pa.Table.from_pylist(rows, schema=SCHEMA), dict(counts)


def prepare(root, zip_path, legal_path, run):
    inputs = [file_entry(p, root) for p in (zip_path, legal_path)]
    folder = root / "storage/interim/housing" / run
    with lock(folder.parent):
        require(not folder.exists(), f"Existing annex preprocessing run: {run}")
        table, counts = extract(zip_path, Geography(legal_path), inputs[0]["sha256"])
        with TemporaryDirectory(dir=folder.parent) as tmp:
            stage = Path(tmp) / run
            stage.mkdir()
            output = stage / NAME
            pq.write_table(table, output, compression="zstd")
            require(pq.ParquetFile(output).read().equals(table), "Annex Parquet round trip failed")
            verify(root, inputs)
            write_json_atomic(stage / "schema.json", {
                "columns": [{"name": f.name, "type": str(f.type), "nullable": f.nullable} for f in SCHEMA],
            })
            write_json_atomic(stage / "validation_report.json", {
                "run_id": run, "status": "PASS", "reference_period": PERIOD,
                "records": table.num_rows, "dispositions": counts,
            })
            entries = [{**file_entry(p, root), "path": (folder / p.name).relative_to(root).as_posix()}
                       for p in sorted(stage.iterdir())]
            write_json_atomic(stage / "manifest.json", {"run_id": run, "inputs": inputs, "outputs": entries})
            stage.rename(folder)
    return folder / NAME


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annex-zip", type=Path, required=True)
    parser.add_argument("--legal-csv", type=Path, required=True, help="Existing nationwide legal dong CSV")
    parser.add_argument("--run-id", default="building_annex_202610")
    args = parser.parse_args()
    zip_path, legal_path = [safe(DATA, p.resolve().relative_to(DATA).as_posix())
                            for p in (args.annex_zip, args.legal_csv)]
    print(prepare(DATA, zip_path, legal_path, token(args.run_id)))


if __name__ == "__main__":
    main()
