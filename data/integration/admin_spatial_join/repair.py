"""DH039 exception review and non-destructive assignment repair."""
import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
import re
import tempfile

from .diagnose import SPEC, classify, read_boundaries, sha
from .assign import apply_policy

ADDR = ("address", "road_address", "parcel_address")
SEOUL = re.compile(r"^서울(?:특별시|시)?(?:\s|$)")
OUTSIDE = re.compile(r"^(?:경기도|경기|인천(?:광역시)?|부산(?:광역시)?|대구(?:광역시)?|대전(?:광역시)?|광주광역시|울산(?:광역시)?|세종(?:특별자치시)?|강원(?:특별자치도|도)?|충청[남북]도|충[남북]|전라[남북]도|전북특별자치도|전[남북]|경상[남북]도|경[남북]|제주(?:특별자치도|도)?)(?:\s|$)")
KEY = ("dataset", "handled_record_id")
REVIEW_FIELDS = [*KEY, "name", "original_lon", "original_lat", "original_status",
                 "road_address", "parcel_address", "address", "scope_status", "source_record_id",
                 "node_id", "ars_id", "station_code", "line_name", "source_facility_id",
                 "source_region_status", "nearest_boundary_degrees", "resolution_status",
                 "suggested_lon", "suggested_lat", "candidate_evidence", "decision",
                 "corrected_lon", "corrected_lat", "evidence", "reviewer"]

def key(r):
    return tuple(r[k] for k in KEY)

def numeric(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None

def kr_coordinate(x, y):
    return x is not None and y is not None and 124 <= x <= 132 and 33 <= y <= 39

def address_scope(src):
    values = [str(src.get(k) or "").strip() for k in ADDR]
    seoul = any(SEOUL.match(s) for s in values)
    outside = any(OUTSIDE.match(s) for s in values)
    if seoul and outside:
        return "CONFLICT"
    return "SEOUL" if seoul else "OUTSIDE" if outside else "UNKNOWN"

def normalized(v):
    return re.sub(r"\s+", "", str(v or "")).replace("서울특별시", "서울").replace("서울시", "서울")

def load_reviews(path):
    if path is None:
        return {}
    result = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if not r.get("decision", "").strip():
                continue
            k = key(r)
            if k in result or not r.get("evidence", "").strip() or not r.get("reviewer", "").strip():
                raise ValueError(f"Duplicate decision or missing evidence/reviewer: {k}")
            if r["decision"] not in ("CORRECT_COORDINATE", "CONFIRM_OUT_OF_SCOPE", "CORRECT_OUT_OF_SCOPE_COORDINATE"):
                raise ValueError(f"Unsupported decision: {k}")
            result[k] = r
    return result

def decide(row, src, donors, geo, review=None, accept_coordinate_scope=False):
    import shapely
    codes, shapes, tree, _ = geo
    x, y = row["lon"], row["lat"]
    status, candidates = row["spatial_status"], row["candidate_admin_dong_ids"]
    scope = address_scope(src)
    distance = None
    suggestion = (None, None, "")
    if kr_coordinate(x, y) and status == "NO_COVER":
        p = shapely.Point(x, y)
        distance = min(s.distance(p) for s in shapes)
    def result(resolution, xx=x, yy=y, cause="", fixed=False):
        ss, cc = classify(xx, yy, codes, shapes, tree) if fixed else (status, candidates)
        code, _, include, _ = apply_policy(row["dataset"], row["source_group"], ss, cc)
        return dict(effective_lon=xx, effective_lat=yy, spatial_status=ss,
                    candidate_admin_dong_ids=cc, admin_dong_id=code,
                    included_in_observed_count=include,
                    resolution_status=resolution, resolution_evidence=cause,
                    nearest_boundary_degrees=distance, suggested_lon=suggestion[0],
                    suggested_lat=suggestion[1], candidate_evidence=suggestion[2])
    if review:
        cause = f'{review["reviewer"]}: {review["evidence"]}'
        if review["decision"] == "CONFIRM_OUT_OF_SCOPE":
            if scope == "SEOUL":
                raise ValueError(f"Source Seoul address conflicts with exclusion: {key(row)}")
            return result("OUT_OF_SCOPE_REVIEWED", cause=cause)
        xx, yy = numeric(review.get("corrected_lon")), numeric(review.get("corrected_lat"))
        if review["decision"] == "CORRECT_OUT_OF_SCOPE_COORDINATE":
            if scope in ("SEOUL", "CONFLICT") or src.get("scope_status") == "SOURCE_SEOUL":
                raise ValueError(f"Source Seoul address conflicts with corrected exclusion: {key(row)}")
            if not kr_coordinate(xx, yy) or classify(xx, yy, codes, shapes, tree)[0] != "NO_COVER":
                raise ValueError(f"Corrected exclusion must have valid Korean coordinates outside primary boundary: {key(row)}")
            return result("OUT_OF_SCOPE_CORRECTED", xx, yy, cause, True)
        if not kr_coordinate(xx, yy) or classify(xx, yy, codes, shapes, tree)[0] != "UNIQUE_INTERIOR":
            raise ValueError(f"Correction not in unique Seoul interior: {key(row)}")
        return result("CORRECTED_REVIEWED", xx, yy, cause, True)
    if row["dataset"] == "subway_station_master" and status == "INVALID_COORDINATE":
        # Only recover a misplaced source coordinate, never invent a missing longitude.
        misplaced = numeric(src.get("parcel_address"))
        if x is None and y is not None and kr_coordinate(misplaced, y):
            matches = [d for d in donors if normalized(d.get("road_address")) and
                       normalized(src.get("road_address")) and
                       normalized(src["road_address"]) in normalized(d.get("parcel_address")) and
                       abs(d["lon"]-misplaced) < .005 and abs(d["lat"]-y) < .005]
            if matches and classify(misplaced, y, codes, shapes, tree)[0] == "UNIQUE_INTERIOR":
                return result("CORRECTED_SOURCE_FIELD_SHIFT", misplaced, y,
                              "Numeric parcel_address is original longitude; matching same-name station parcel and nearby valid point: "
                              + ";".join(d["handled_record_id"] for d in matches), True)
        # Candidates from a same-name station with matching address and preserved latitude.
        yy = y if y is not None else x if x is not None and 33 <= x <= 39 else None
        for d in sorted(donors, key=lambda d: abs(d["lat"]-yy) if yy is not None else float("inf")):
            if yy is not None and abs(d["lat"]-yy) <= .002 and any(
                len(normalized(src.get(k))) >= 12 and (normalized(src[k]) == normalized(d.get(k)) or
                (len(normalized(d.get(k))) >= 12 and (normalized(src[k]).startswith(normalized(d[k])) or normalized(d[k]).startswith(normalized(src[k]))))) for k in ADDR
            ) and classify(d["lon"], yy, codes, shapes, tree)[0] == "UNIQUE_INTERIOR":
                suggestion = (d["lon"], yy, "Same-name/address reference candidate; verify original line coordinates: "+d["handled_record_id"])
                break
        return result("INVALID_COORDINATE", cause="Missing/misplaced coordinate; exact source verification required")
    if scope == "OUTSIDE" and status == "NO_COVER" and src.get("scope_status") != "SOURCE_SEOUL":
        return result("OUT_OF_SCOPE_ADDRESS", cause="Explicit non-Seoul source address and no Seoul polygon")
    if scope == "SEOUL" or src.get("scope_status") == "SOURCE_SEOUL":
        return result("BOUNDARY_MISMATCH" if status == "NO_COVER" else status,
                      cause="Source indicates Seoul; verify coordinates and boundary")
    # Conservative threshold in angular degrees, not a metric distance.
    # Applies only to nationwide scope-review records, never bus or known Seoul addresses.
    if (scope == "UNKNOWN" and src.get("scope_status") == "SCOPE_REVIEW"
            and distance is not None and distance >= .02):
        return result("OUTSIDE_COORDINATE_SCOPE" if accept_coordinate_scope else "SCOPE_UNVERIFIED",
                      cause="Recorded point >=0.02 degrees outside snapshot; source address not verified")
    return result("INVALID_COORDINATE" if status == "INVALID_COORDINATE" else "UNRESOLVED",
                  cause="Source address or authoritative coordinate needed")

def run(boundary, bus, subway, amenity, baseline, out, reviews=None, accept_coordinate_scope=False):
    import pyarrow as pa
    import pyarrow.parquet as pq
    baseline, out, boundary = Path(baseline), Path(out), Path(boundary)
    if out.exists():
        raise FileExistsError(out)
    report_path = baseline / "spatial_assignment_validation_report.json"
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    inputs = dict(zip(SPEC, map(Path, (bus, subway, amenity))))
    hashes = {"boundary": sha(boundary), **{k: sha(v) for k,v in inputs.items()}}
    if report["status"] != "STAGING_VALIDATED" or hashes != report["input_sha256"]:
        raise ValueError("Baseline report or input versions mismatch")
    source = baseline / "facility_admin_dong_assignment.parquet"
    for name, digest in report["output_sha256"].items():
        if sha(baseline / name) != digest:
            raise ValueError("Baseline output hash mismatch: "+name)
    geo = read_boundaries(boundary)
    if geo[3] != report["boundary_release"]:
        raise ValueError("Boundary release mismatch")
    pf = pq.ParquetFile(source)
    exceptions = {}
    for b in pf.iter_batches():
        for r in b.to_pylist():
            if r["assignment_status"] == "UNASSIGNED":
                if key(r) in exceptions:
                    raise ValueError("Duplicate exception")
                exceptions[key(r)] = r
    if len(exceptions) != report["unassigned_records"]:
        raise ValueError("Exception count mismatch")
    originals, donors = {}, defaultdict(list)
    for dataset, path in inputs.items():
        f = pq.ParquetFile(path)
        cols = [c for c in f.schema_arrow.names if c in {
            "handled_record_id", "lat", "lon", "station_name", *ADDR, "scope_status",
            "source_record_id", "node_id", "ars_id", "station_code", "line_name",
            "source_facility_id", "source_region_status", "region_status"}]
        for b in f.iter_batches(columns=cols):
            for r in b.to_pylist():
                k = (dataset, r["handled_record_id"])
                if k in exceptions:
                    if k in originals:
                        raise ValueError("Duplicate source key")
                    originals[k] = r
                if dataset == "subway_station_master" and kr_coordinate(r["lon"], r["lat"]):
                    donors[r["station_name"]].append(r)
    if set(originals) != set(exceptions):
        raise ValueError("Source exception keys mismatch")
    decisions = load_reviews(reviews)
    if set(decisions) - set(exceptions):
        raise ValueError("Review refers to non-exception key")
    resolved = {}
    for k,r in exceptions.items():
        src = originals[k]
        if (r["lon"],r["lat"]) != (src["lon"],src["lat"]):
            raise ValueError("Original coordinate mismatch")
        resolved[k] = decide(r, src, donors.get(r["name"], []), geo, decisions.get(k), accept_coordinate_scope)
    pending = {"INVALID_COORDINATE","BOUNDARY_MISMATCH","UNRESOLVED","SCOPE_UNVERIFIED",
               "BOUNDARY_ONLY","MULTIPLE_INTERIOR","MULTIPLE_COVER_BOUNDARY"}
    status_counts = Counter(r["resolution_status"] for r in resolved.values())
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".repair_", dir=out.parent) as temp:
        folder = Path(temp)
        path = folder / source.name
        schema = pf.schema_arrow.append(pa.field("effective_lon",pa.float64())).append(
            pa.field("effective_lat",pa.float64())).append(pa.field("original_spatial_status",pa.string())).append(
            pa.field("resolution_status",pa.string())).append(pa.field("resolution_evidence",pa.string()))
        schema = schema.with_metadata({**(schema.metadata or {}), b"dh039_repair_policy":b"V1"})
        assigned, observed, groups, seen = Counter(), Counter(), set(), set()
        with pq.ParquetWriter(path,schema,compression="zstd") as w:
            for batch in pf.iter_batches():
                records=[]
                for r in batch.to_pylist():
                    k=key(r)
                    if k in seen:
                        raise ValueError("Duplicate assignment key")
                    seen.add(k)
                    r.update(effective_lon=r["lon"],effective_lat=r["lat"],
                             original_spatial_status=r["spatial_status"], resolution_status="NOT_REQUIRED",
                             resolution_evidence=None)
                    if k in resolved:
                        d=resolved[k]
                        for col in ("effective_lon","effective_lat","spatial_status","candidate_admin_dong_ids",
                                    "admin_dong_id","included_in_observed_count","resolution_status","resolution_evidence"):
                            r[col]=d[col]
                        r["assignment_status"]="ASSIGNED" if r["admin_dong_id"] else "UNASSIGNED"
                        r["review_reason"]=None if r["admin_dong_id"] else d["resolution_status"]
                    group=(r["dataset"],r["source_group"])
                    groups.add(group)
                    if r["admin_dong_id"]:
                        ck=(r["admin_dong_id"],*group)
                        assigned[ck]+=1
                        observed[ck]+=int(r["included_in_observed_count"])
                    records.append(r)
                w.write_table(pa.Table.from_pylist(records,schema=schema))
        counts_path=folder/"admin_dong_observed_record_counts.parquet"
        count_schema=pq.ParquetFile(baseline/counts_path.name).schema_arrow
        pq.write_table(pa.Table.from_pylist([
            dict(admin_dong_id=c,dataset=g[0],source_group=g[1],
                 assigned_record_count=assigned[(c,*g)],observed_count=observed[(c,*g)])
            for c in sorted(geo[0]) for g in sorted(groups)],schema=count_schema),counts_path)
        review_path=folder/"exception_review.csv"
        pending_path=folder/"pending_review.csv"
        with review_path.open("w",encoding="utf-8-sig",newline="") as a, pending_path.open("w",encoding="utf-8-sig",newline="") as b:
            wa,wb=(csv.DictWriter(f,fieldnames=REVIEW_FIELDS,extrasaction="ignore") for f in (a,b))
            wa.writeheader(); wb.writeheader()
            for k,r in exceptions.items():
                d=resolved[k]; src=originals[k]
                row={**src,**r,**d,"original_lon":r["lon"],"original_lat":r["lat"],"original_status":r["spatial_status"]}
                wa.writerow(row)
                if d["resolution_status"] in pending: wb.writerow(row)
        total=len(seen); n_assigned=sum(assigned.values()); n_pending=sum(status_counts[s] for s in pending)
        n_excluded=sum(v for s,v in status_counts.items() if s.startswith("OUT_") or s=="OUTSIDE_COORDINATE_SCOPE")
        if total!=report["total_records"] or total!=n_assigned+n_pending+n_excluded:
            raise ValueError("Row conservation failed")
        # Independently reconcile persisted assignment, aggregate, coordinates, strict interior and dock policy.
        ca,co=Counter(),Counter()
        for b in pq.ParquetFile(path).iter_batches():
            for r in b.to_pylist():
                expected=apply_policy(r["dataset"],r["source_group"],r["spatial_status"],r["candidate_admin_dong_ids"])
                if (r["admin_dong_id"],r["assignment_status"],r["included_in_observed_count"])!=expected[:3]:
                    raise ValueError("Written assignment policy mismatch")
                if r["admin_dong_id"]:
                    ck=(r["admin_dong_id"],r["dataset"],r["source_group"]);ca[ck]+=1;co[ck]+=int(r["included_in_observed_count"])
        if ca!=assigned or co!=observed or pq.ParquetFile(path).metadata.num_rows!=total:
            raise ValueError("Assignment readback mismatch")
        persisted=pq.read_table(counts_path).to_pylist()
        if len(persisted)!=len(geo[0])*len(groups) or any(
            (r["assigned_record_count"],r["observed_count"])!=(ca[(r["admin_dong_id"],r["dataset"],r["source_group"])],
            co[(r["admin_dong_id"],r["dataset"],r["source_group"])]) for r in persisted):
            raise ValueError("Aggregate readback mismatch")
        if hashes!={"boundary":sha(boundary),**{k:sha(v) for k,v in inputs.items()}}:
            raise ValueError("Inputs changed")
        result=dict(status="STAGING_VALIDATED",service_eligibility="PENDING",
                    pr_data_quality_gate="PASS" if n_pending==0 else "PENDING_REVIEW",
                    total_records=total,original_unassigned=report["unassigned_records"],
                    assigned_records=n_assigned,observed_count_records=sum(observed.values()),
                    excluded_records=n_excluded,pending_records=n_pending,resolution_counts=dict(status_counts),
                    coordinate_scope_policy_accepted=accept_coordinate_scope,
                    input_sha256=hashes,baseline_report_sha256=sha(report_path),
                    reviews_sha256=sha(Path(reviews)) if reviews else None,
                    output_sha256={p.name:sha(p) for p in folder.iterdir()})
        (folder/"spatial_repair_validation_report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists(): raise FileExistsError(out)
        folder.rename(out)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("boundary","bus","subway","amenity","baseline","out"):
        p.add_argument("--"+arg,required=True,type=Path)
    p.add_argument("--reviews",type=Path)
    p.add_argument("--accept-coordinate-scope",action="store_true",help="Explicitly accept coordinate-only exclusion for far nationwide scope-review records; not verified source addresses.")
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":
    main()
