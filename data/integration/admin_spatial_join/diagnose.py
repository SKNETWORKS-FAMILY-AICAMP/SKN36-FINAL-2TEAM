"""Read-only, snapshot-based D06/D07 spatial assignment diagnosis (not service approval)."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path

import pyarrow.parquet as pq
import shapely
from shapely import STRtree

SPEC = {
    "seoul_bus_stop_master": ("stop_type", "stop_name"),
    "subway_station_master": ("scope_status", "station_name"),
    "amenity_facility_master": ("source_dataset_id", "facility_name"),
}

def read_boundaries(path):
    table = pq.read_table(path, columns=["admin_dong_id", "geometry"])
    metadata = table.schema.metadata or {}
    geo = json.loads(metadata[b"geo"])
    crs = geo["columns"]["geometry"]["crs"]
    if crs["id"] != {"authority": "EPSG", "code": 4326}:
        raise ValueError("Expected verified EPSG:4326 boundary snapshot")
    release = json.loads(metadata[b"dh064_boundary_release"])
    if release["point_assignment_rule"] != "SINGLE_COVERING_POLYGON_STRICT_INTERIOR":
        raise ValueError("Unexpected point assignment rule")
    codes = table["admin_dong_id"].to_pylist()
    shapes = shapely.from_wkb(table["geometry"].to_pylist())
    if len(codes) != 427 or len(set(codes)) != 427 or any(
        not isinstance(c, str) or len(c) != 10 or not c.isdigit() or not c.startswith("11")
        for c in codes
    ):
        raise ValueError("Unexpected Seoul code coverage")
    if any(s is None or s.is_empty or not s.is_valid or
           s.geom_type not in ("Polygon", "MultiPolygon") for s in shapes):
        raise ValueError("Invalid boundary geometry")
    return codes, shapes, STRtree(shapes), release

def classify(x, y, codes, shapes, tree):
    if x is None or y is None or not (math.isfinite(x) and math.isfinite(y)) or not (
        -180 <= x <= 180 and -90 <= y <= 90
    ):
        return "INVALID_COORDINATE", []
    point = shapely.Point(x, y)
    hits = tree.query(point, predicate="intersects").tolist()
    interior = [i for i in hits if shapes[i].contains(point)]
    candidates = sorted(codes[i] for i in hits)
    if not hits:
        return "NO_COVER", []
    if len(hits) == 1:
        return ("UNIQUE_INTERIOR" if len(interior) == 1 else "BOUNDARY_ONLY"), candidates
    return ("MULTIPLE_INTERIOR" if len(interior) > 1 else "MULTIPLE_COVER_BOUNDARY"), candidates

def sha(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundary", required=True, type=Path)
    parser.add_argument("--bus", required=True, type=Path)
    parser.add_argument("--subway", required=True, type=Path)
    parser.add_argument("--amenity", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    paths = dict(zip(SPEC, (args.bus, args.subway, args.amenity)))
    codes, shapes, tree, release = read_boundaries(args.boundary)
    args.out.mkdir(parents=True, exist_ok=False)
    report = {"service_eligibility": "PENDING", "diagnostic_only": True,
              "boundary_release": release, "input_sha256": {
                  "boundary": sha(args.boundary), **{k: sha(v) for k,v in paths.items()}},
              "datasets": {}}
    fields = ["dataset","group","id","name","lon","lat","status","candidates"]
    with (args.out / "spatial_join_exceptions.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        for dataset, (group, name) in SPEC.items():
            parquet = pq.ParquetFile(paths[dataset])
            total, groups = Counter(), defaultdict(Counter)
            seen = set()
            for batch in parquet.iter_batches(columns=["handled_record_id", "lat", "lon", group, name]):
                for row in batch.to_pylist():
                    rid = row["handled_record_id"]
                    if not rid or rid in seen:
                        raise ValueError(f"Null or duplicate identifier: {dataset}")
                    seen.add(rid)
                    cat = row[group] or "NULL"
                    status, candidates = classify(row["lon"], row["lat"], codes, shapes, tree)
                    total[status] += 1
                    groups[cat][status] += 1
                    if status != "UNIQUE_INTERIOR":
                        writer.writerow(dict(dataset=dataset, group=cat, id=rid, name=row[name],
                                             lon=row["lon"], lat=row["lat"], status=status,
                                             candidates=";".join(candidates)))
            if sum(total.values()) != parquet.metadata.num_rows:
                raise ValueError(f"Count reconciliation failed: {dataset}")
            report["datasets"][dataset] = {"total": dict(total),
                                            "groups": {k: dict(v) for k,v in groups.items()}}
    (args.out / "spatial_join_diagnostic_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
if __name__ == "__main__":
    main()
