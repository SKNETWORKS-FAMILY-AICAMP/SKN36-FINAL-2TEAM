"""Issue #98: resolve national fallback candidates for previously unmatched Seoul route nodes."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
import re
import tempfile
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

POLICY = "BUS_NATIONAL_FALLBACK_STRICT_V1"
MISSING = "NOT_IN_OFFICIAL_SNAPSHOT"
THRESHOLD_M = 50.0
CONFIRMED = "NATIONAL_MATCH_CONFIRMED"

def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def clean(value):
    return str(value if value is not None else "").strip()

def suffix(value):
    v=clean(value)
    m=re.fullmatch(r"[A-Za-z]*([0-9]+)",v)
    return m.group(1) if m else ""

def name(value):
    return re.sub(r"[^\w]","",unicodedata.normalize("NFKC",clean(value))).casefold()

def coord(lon,lat):
    try:
        x,y=float(lon),float(lat)
        if math.isfinite(x) and math.isfinite(y) and 124<=x<=132 and 33<=y<=39:
            return x,y
    except (ValueError,TypeError):
        pass
    return None

def haversine(a,b):
    x,y,u,v=map(math.radians,(*a,*b))
    q=math.sin((v-y)/2)**2+math.cos(y)*math.cos(v)*math.sin((u-x)/2)**2
    return 6371000*2*math.asin(min(1,math.sqrt(q)))

def score(route, national):
    a=coord(route["lon"],route["lat"]);b=coord(national["경도"],national["위도"])
    d=haversine(a,b) if a and b else None
    code=bool(clean(route["node_id"])) and clean(route["node_id"])==suffix(national["정류장번호"])
    ars=bool(clean(route["ars_id"])) and clean(route["ars_id"])==clean(national["모바일단축번호"])
    same_name=bool(name(route["stop_name"])) and name(route["stop_name"])==name(national["정류장명"])
    return dict(national_stop_id=national["정류장번호"], national_name=national["정류장명"],
                national_ars_id=clean(national["모바일단축번호"]), national_lon=b[0] if b else None,
                national_lat=b[1] if b else None, national_city=national["도시명"],
                national_manager=national["관리도시명"],national_date=national["정보수집일"],
                code_suffix_agrees=code,ars_agrees=ars,name_agrees=same_name,distance_m=d,
                strong=bool(code and ars and same_name and d is not None and d<=THRESHOLD_M))

def old_strong(r):
    return bool(r["national_stop_id"] and r["code_suffix_agrees"] and r["ars_agrees"]
                and r["name_agrees"] and r["distance_m"] is not None
                and r["distance_m"]<=THRESHOLD_M)

def decide(route, raw, old):
    evaluated=[score(route,x) for x in raw]
    strong=[x for x in evaluated if x["strong"]]
    previous={x["national_stop_id"] for x in old if old_strong(x)}
    # Virtual labels indicate a route node may not represent a passenger stop.
    # Do not delete or authorize boarding; retain for source review.
    if "가상" in clean(route["stop_name"]) or "미정차" in clean(route["stop_name"]):
        status="VIRTUAL_NODE_REVIEW"
    elif not coord(route["lon"],route["lat"]):
        status="INVALID_ROUTE_COORDINATE"
    elif len(strong)>1:
        status="MULTIPLE_STRONG_CANDIDATES"
    elif len(strong)==1 and previous=={strong[0]["national_stop_id"]}:
        status=CONFIRMED
    elif len(strong)==1:
        status="PRIOR_CANDIDATE_CONFLICT"
    elif not raw:
        status="NO_SUFFIX_CANDIDATE"
    else:
        status="INSUFFICIENT_EVIDENCE"
    return status,strong,evaluated,previous

def read_national(path):
    rows={}
    suffix_index=defaultdict(list)
    with Path(path).open(encoding="cp949",newline="") as f:
        rd=csv.DictReader(f)
        required={"정류장번호","정류장명","위도","경도","정보수집일","모바일단축번호","도시명","관리도시명"}
        if not required.issubset(rd.fieldnames or []): raise ValueError("National CSV columns missing")
        for r in rd:
            rid=clean(r["정류장번호"])
            if not rid or rid in rows: raise ValueError("Missing/duplicate national stop ID")
            r["정류장번호"]=rid;rows[rid]=r
            if suffix(rid):suffix_index[suffix(rid)].append(r)
    return rows,suffix_index

def read_boundaries(path):
    import pyarrow.parquet as pq
    import shapely
    t=pq.read_table(path,columns=["admin_dong_id","geometry"])
    meta=t.schema.metadata or {}
    geo=json.loads(meta[b"geo"])
    if geo["columns"]["geometry"]["crs"]["id"]!={"authority":"EPSG","code":4326}:
        raise ValueError("Expected WGS84 primary boundary")
    codes=t["admin_dong_id"].to_pylist()
    if len(codes)!=427 or len(set(codes))!=427 or any(not c.startswith("11") for c in codes):
        raise ValueError("Unexpected Seoul boundary coverage")
    shapes=shapely.from_wkb(t["geometry"].to_pylist())
    if any(s is None or not s.is_valid or s.is_empty for s in shapes):
        raise ValueError("Invalid boundary geometry")
    return shapely.STRtree(shapes)

def scope(tree,lon,lat):
    import shapely
    p=coord(lon,lat)
    if p is None:return "INVALID_COORDINATE"
    return "IN_SEOUL_SNAPSHOT" if len(tree.query(shapely.Point(*p),predicate="intersects")) else "OUTSIDE_SEOUL_SNAPSHOT"

def run(mapping, routes, candidates, national, boundary, out):
    import pyarrow as pa
    import pyarrow.parquet as pq
    paths={k:Path(v) for k,v in dict(mapping=mapping,routes=routes,candidates=candidates,national=national,boundary=boundary).items()}
    out=Path(out)
    if out.exists():raise FileExistsError(out)
    hashes={k:sha(v) for k,v in paths.items()}
    base=pq.read_table(paths["mapping"]).to_pylist()
    all_keys={r["route_node_key"] for r in base}
    if len(all_keys)!=len(base) or None in all_keys:raise ValueError("Mapping keys not unique")
    target={r["route_node_key"]:r for r in base if r["identity_status"]==MISSING}
    if len({r["node_id"] for r in target.values()})!=len(target):
        raise ValueError("Target node IDs not unique")
    if any(r["seoul_stop_key"] is not None for r in target.values()):raise ValueError("Target already assigned")
    route_rows=defaultdict(list); versions=set(); route_count=0
    for r in pq.read_table(paths["routes"]).to_pylist():
        route_count+=1;versions.add(r["source_version"])
        if r["route_node_key"] in target: route_rows[r["route_node_key"]].append(r)
    if set(route_rows)!=set(target):raise ValueError("Missing route node in route source")
    national_rows,index=read_national(paths["national"])
    old=defaultdict(list); old_ids=set(); candidate_rows=0
    for r in pq.read_table(paths["candidates"]).to_pylist():
        candidate_rows+=1
        if not r["handled_record_id"] or r["handled_record_id"] in old_ids:
            raise ValueError("Duplicate/missing candidate key")
        old_ids.add(r["handled_record_id"])
        if r["source_version_route"] not in versions:raise ValueError("Candidate route source version mismatch")
        if r["national_stop_id"]:
            if r["source_version_stop"]!="sha256:"+hashes["national"]:
                raise ValueError("National raw version diverges from existing candidate file")
            if r["national_stop_id"] not in national_rows:raise ValueError("Candidate not in national raw")
        if r["route_node_key"] in target:
            if r["node_id"]!=target[r["route_node_key"]]["node_id"]:raise ValueError("Candidate node ID mismatch")
            old[r["route_node_key"]].append(r)
    if set(old)!=set(target):raise ValueError("Candidate coverage incomplete for target")
    tree=read_boundaries(paths["boundary"])
    result=[];evidence=[];stats=Counter();by_scope=Counter()
    for k,base_row in sorted(target.items()):
        records=route_rows[k]
        # Every route occurrence for a node must agree; never choose one divergent occurrence.
        identities={(clean(x["node_id"]),clean(x["ars_id"]),clean(x["stop_name"]),x["lon"],x["lat"]) for x in records}
        if len(identities)!=1:raise ValueError(f"Inconsistent route node occurrences: {k}")
        route=records[0]
        if route["node_id"]!=base_row["node_id"]:raise ValueError("Route node ID mismatch")
        # Independently enumerate ALL raw nationwide records with the same numeric suffix.
        full=index.get(clean(route["node_id"]),[])
        status,strong,evaluated,previous=decide(route,full,old[k])
        region=scope(tree,route["lon"],route["lat"])
        choice=strong[0] if status==CONFIRMED else {}
        row=dict(route_node_key=k,node_id=route["node_id"],route_stop_name=route["stop_name"],
                 route_ars_id=clean(route["ars_id"]),route_lon=route["lon"],route_lat=route["lat"],
                 route_occurrence_count=len(records),route_count=len({x["route_id"] for x in records}),
                 original_identity_status=base_row["identity_status"],seoul_stop_key=base_row["seoul_stop_key"],
                 route_scope_status=region,resolution_status=status,
                 national_stop_id=choice.get("national_stop_id"),national_name=choice.get("national_name"),
                 national_city=choice.get("national_city"),national_manager=choice.get("national_manager"),
                 national_date=choice.get("national_date"),national_lon=choice.get("national_lon"),
                 national_lat=choice.get("national_lat"),distance_m=choice.get("distance_m"),
                 strong_raw_candidate_count=len(strong),suffix_candidate_count=len(full),
                 prior_candidate_count=len(old[k]),prior_strong_count=len(previous),
                 prior_strong_ids=";".join(sorted(previous)),strong_candidate_ids=";".join(sorted(x["national_stop_id"] for x in strong)),
                 service_eligibility="PENDING")
        result.append(row);stats[status]+=1;by_scope[(region,status)]+=1
        old_by_id={x["national_stop_id"]:x for x in old[k] if x["national_stop_id"]}
        # Evidence union: raw suffix search + previous candidate identities (including weak ARS/name-only).
        evaluations={x["national_stop_id"]:x for x in evaluated}
        for rid in sorted(set(old_by_id)|set(evaluations)):
            raw_score=evaluations.get(rid) or score(route,national_rows[rid])
            prev=old_by_id.get(rid)
            evidence.append(dict(route_node_key=k,node_id=route["node_id"],resolution_status=status,
                                 **raw_score,in_prior_candidates=prev is not None,
                                 prior_mapping_status=prev["mapping_status"] if prev else None,
                                 prior_stop_key=prev["stop_key"] if prev else None))
    confirmed=[r for r in result if r["resolution_status"]==CONFIRMED]
    pending=[r for r in result if r["resolution_status"]!=CONFIRMED]
    if len(result)!=len(target) or len(confirmed)+len(pending)!=len(target):raise ValueError("Row reconciliation failed")
    if len({r["national_stop_id"] for r in confirmed})!=len(confirmed):
        raise ValueError("National ID selected for multiple route nodes")
    if any((r["national_stop_id"] is not None)!=(r["resolution_status"]==CONFIRMED) for r in result):
        raise ValueError("Invalid resolved identifier")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".national_bus_",dir=out.parent) as tmp:
        folder=Path(tmp)
        result_path=folder/"bus_stop_national_resolution.parquet"
        ev_path=folder/"bus_stop_national_candidate_evidence.parquet"
        pq.write_table(pa.Table.from_pylist(result),result_path,compression="zstd")
        pq.write_table(pa.Table.from_pylist(evidence),ev_path,compression="zstd")
        pending_path=folder/"bus_stop_national_pending_review.csv"
        with pending_path.open("w",encoding="utf-8-sig",newline="") as f:
            wr=csv.DictWriter(f,fieldnames=list(result[0]));wr.writeheader();wr.writerows(pending)
        persisted=pq.read_table(result_path).to_pylist()
        if persisted!=result:raise ValueError("Resolution readback mismatch")
        if pq.ParquetFile(ev_path).metadata.num_rows!=len(evidence):raise ValueError("Evidence readback mismatch")
        with pending_path.open(encoding="utf-8-sig",newline="") as f:
            if {r["route_node_key"] for r in csv.DictReader(f)}!={r["route_node_key"] for r in pending}:
                raise ValueError("Pending readback mismatch")
        if hashes!={k:sha(v) for k,v in paths.items()}:raise ValueError("Inputs changed during run")
        report=dict(status="STAGING_VALIDATED",service_eligibility="PENDING",
                    pr_data_quality_gate="PASS" if not pending else "PENDING_REVIEW",
                    policy=POLICY,threshold_m=THRESHOLD_M,official_mapping_records=len(base),
                    original_official_matches=len(base)-len(target),target_unmatched_nodes=len(target),
                    target_route_occurrences=sum(len(v) for v in route_rows.values()),
                    source_route_records=route_count,national_source_records=len(national_rows),
                    original_crosswalk_candidate_rows=candidate_rows,
                    confirmed_national_nodes=len(confirmed),pending_nodes=len(pending),
                    resolution_counts=dict(stats),scope_resolution_counts=[
                        dict(scope=s,resolution=t,count=n) for (s,t),n in sorted(by_scope.items())],
                    input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
                    limitations=["National fallback supplements, never changes official Seoul stop key or source master.",
                                 "A unique strong nationwide candidate must independently agree with the previously generated candidate.",
                                 "50m threshold is a project review policy, not official identity proof.",
                                 "Virtual/non-stopping labels are review-only; no route sequence deletion or boarding authorization.",
                                 "National match does not prove physical stop deduplication, Seoul residence, or service approval."])
        (folder/"bus_stop_national_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists():raise FileExistsError(out)
        folder.rename(out)
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("mapping","routes","candidates","national","boundary","out"):
        p.add_argument("--"+arg,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
