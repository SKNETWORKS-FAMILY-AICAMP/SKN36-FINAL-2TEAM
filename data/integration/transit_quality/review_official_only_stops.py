"""Audit Seoul official stops absent from the route snapshot; never invent a route relation."""
from __future__ import annotations
import argparse
import csv
import json
import math
import tempfile
from pathlib import Path
from collections import Counter, defaultdict
from .resolve_bus_crosswalk import sha, clean, name, coord, haversine, read_national, score

POLICY="OFFICIAL_ONLY_STOP_REVIEW_V1"
LIMIT=50.0

def route_evidence(stop,route):
    a,b=coord(stop["lon"],stop["lat"]),coord(route["lon"],route["lat"])
    d=haversine(a,b) if a and b else None
    ars=bool(clean(stop["ars_id"])) and clean(stop["ars_id"])==clean(route["ars_id"])
    nm=bool(name(stop["stop_name"])) and name(stop["stop_name"])==name(route["stop_name"])
    return dict(route_node_key=route["route_node_key"],route_node_id=route["node_id"],route_stop_name=route["stop_name"],
                route_ars_id=route["ars_id"],route_lon=route["lon"],route_lat=route["lat"],
                distance_m=d,ars_agrees=ars,name_agrees=nm,within_50m=d is not None and d<=LIMIT,
                strong_alternate=bool(ars and nm and d is not None and d<=LIMIT))

def route_category(evidence):
    if any(e["strong_alternate"] for e in evidence):return "STRONG_ALTERNATE_REVIEW"
    if any(e["within_50m"] and (e["name_agrees"] or e["ars_agrees"]) for e in evidence):
        return "PARTIAL_NEARBY_ROUTE_REVIEW"
    if any(e["ars_agrees"] for e in evidence):return "ARS_CONFLICT_REVIEW"
    if any(e["within_50m"] for e in evidence):return "NEARBY_DIFFERENT_ROUTE_NODE"
    return "NO_NEARBY_ROUTE_NODE"

def bin_key(p):
    return (math.floor(p[0]*1000),math.floor(p[1]*1000))

def run(master,mapping,routes,national,out):
    import pyarrow as pa
    import pyarrow.parquet as pq
    master,mapping,routes,national,out=map(Path,(master,mapping,routes,national,out))
    if out.exists():raise FileExistsError(out)
    paths=dict(master=master,mapping=mapping,routes=routes,national=national)
    hashes={k:sha(p) for k,p in paths.items()}
    stops=pq.read_table(master).to_pylist()
    map_rows=pq.read_table(mapping).to_pylist()
    route_rows=pq.read_table(routes).to_pylist()
    master_ids={r["node_id"] for r in stops};master_keys={r["handled_record_id"] for r in stops}
    if len(master_ids)!=len(stops) or len(master_keys)!=len(stops) or None in master_ids|master_keys:
        raise ValueError("Nonunique official stop identity")
    map_by_key={r["route_node_key"]:r for r in map_rows}
    if len(map_by_key)!=len(map_rows) or None in map_by_key:raise ValueError("Nonunique route mapping key")
    groups=defaultdict(list)
    for r in route_rows:groups[r["route_node_key"]].append(r)
    if set(groups)!=set(map_by_key):raise ValueError("Route/mapping key mismatch")
    route_nodes={}
    for key,rr in groups.items():
        # Same node ID and evidence must hold across all route occurrences.
        identities={(r["node_id"],clean(r["ars_id"]),r["stop_name"],r["lon"],r["lat"]) for r in rr}
        if len(identities)!=1 or rr[0]["node_id"]!=map_by_key[key]["node_id"]:
            raise ValueError("Inconsistent route identity: "+key)
        route_nodes[key]=rr[0]
    route_ids={r["node_id"] for r in route_nodes.values()}
    if len(route_ids)!=len(route_nodes):raise ValueError("Duplicate route node IDs")
    expected={r["handled_record_id"] for r in stops if r["node_id"] in route_ids}
    official={r["seoul_stop_key"] for r in map_rows if r["identity_status"]=="OFFICIAL_NODE_MATCH"}
    flags={r["handled_record_id"] for r in stops if r["route_observed"] is True}
    if official!=expected or flags!=expected or None in official:
        raise ValueError("Official join/observed flags inconsistent")
    master_by_id={r["node_id"]:r for r in stops}
    for r in map_rows:
        matches=r["node_id"] in master_by_id
        if matches:
            if r["identity_status"]!="OFFICIAL_NODE_MATCH" or r["seoul_stop_key"]!=master_by_id[r["node_id"]]["handled_record_id"]:
                raise ValueError("Official identity mapping inconsistent")
        elif r["identity_status"]!="NOT_IN_OFFICIAL_SNAPSHOT" or r["seoul_stop_key"] is not None:
            raise ValueError("Unexpected nonofficial mapping")
    target=[r for r in stops if r["node_id"] not in route_ids]
    if any(r["route_observed"] is not False for r in target):raise ValueError("Missing observed flag")
    if not target:raise ValueError("No review target")
    _,national_index=read_national(national)
    grid=defaultdict(list);ars_index=defaultdict(list)
    for r in route_nodes.values():
        p=coord(r["lon"],r["lat"])
        if p:grid[bin_key(p)].append(r)
        if clean(r["ars_id"]):ars_index[clean(r["ars_id"])].append(r)
    results=[];route_ev=[];nat_ev=[]
    for s in sorted(target,key=lambda r:r["node_id"]):
        p=coord(s["lon"],s["lat"])
        pool={r["route_node_key"]:r for r in ars_index[clean(s["ars_id"])]} if clean(s["ars_id"]) else {}
        if p:
            i,j=bin_key(p)
            for dx in range(-1,2):
                for dy in range(-1,2):
                    for r in grid[i+dx,j+dy]:pool[r["route_node_key"]]=r
        ev=[]
        for k,r in sorted(pool.items()):
            e=route_evidence(s,r)
            if e["within_50m"] or e["ars_agrees"]:
                e.update(official_stop_key=s["handled_record_id"],official_node_id=s["node_id"],
                         route_identity_status=map_by_key[k]["identity_status"],
                         route_official_stop_key=map_by_key[k]["seoul_stop_key"],
                         route_occurrence_count=len(groups[k]),route_count=len({x["route_id"] for x in groups[k]}))
                ev.append(e)
        route_ev.extend(ev)
        national_candidates=national_index.get(s["node_id"],[])
        scored=[score(s,n) for n in national_candidates]
        for e in scored:nat_ev.append(dict(official_stop_key=s["handled_record_id"],official_node_id=s["node_id"],**e))
        strong=[e for e in scored if e["strong"]]
        nearby=[e for e in ev if e["within_50m"]]
        row=dict(s,route_review_status=route_category(ev) if p else "INVALID_OFFICIAL_COORDINATE",
                 national_review_status="STRONG_NATIONAL_CORROBORATION" if strong else
                      ("SUFFIX_PRESENT_WEAK" if scored else "NO_NATIONAL_SUFFIX"),
                 national_suffix_count=len(scored),national_strong_count=len(strong),
                 national_strong_ids=";".join(sorted(e["national_stop_id"] for e in strong)),
                 near_route_nodes=len(nearby),near_route_same_name_count=sum(e["name_agrees"] for e in nearby),
                 near_route_same_ars_count=sum(e["ars_agrees"] for e in nearby),
                 strong_alternate_route_count=sum(e["strong_alternate"] for e in ev),
                 exact_ars_route_count=sum(e["ars_agrees"] for e in ev),
                 nearest_route_within_50m_m=min((e["distance_m"] for e in nearby),default=None),
                 route_link_status="NOT_OBSERVED_IN_SNAPSHOT",boarding_status="UNKNOWN",
                 route_accessibility_eligible=False,official_inventory_preserved=True,service_eligibility="PENDING")
        results.append(row)
    if len(results)+len(official)!=len(stops) or hashes!={k:sha(p) for k,p in paths.items()}:
        raise ValueError("Source reconciliation failed")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".official_only_",dir=out.parent) as tmp:
        folder=Path(tmp)
        for file,data in [("bus_official_only_review.parquet",results),("bus_official_only_route_evidence.parquet",route_ev),("bus_official_only_national_evidence.parquet",nat_ev)]:
            path=folder/file
            pq.write_table(pa.Table.from_pylist(data),path,compression="zstd")
            if pq.read_table(path).to_pylist()!=data:raise ValueError("Parquet readback mismatch: "+file)
        csv_path=folder/"bus_official_only_review.csv"
        with csv_path.open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
        with csv_path.open(encoding="utf-8-sig",newline="") as f:
            if [r["handled_record_id"] for r in csv.DictReader(f)]!=[r["handled_record_id"] for r in results]:
                raise ValueError("CSV readback mismatch")
        report=dict(status="STAGING_VALIDATED",policy=POLICY,service_eligibility="PENDING",threshold_m=LIMIT,
                    official_stop_records=len(stops),route_node_records=len(route_nodes),source_route_records=len(route_rows),
                    directly_observed_official_stops=len(official),official_only_review_nodes=len(results),
                    route_review_counts=dict(Counter(r["route_review_status"] for r in results)),
                    national_review_counts=dict(Counter(r["national_review_status"] for r in results)),
                    stop_type_counts=dict(Counter(r["stop_type"] for r in results)),
                    official_reference_dates=sorted({str(r["reference_date"]) for r in stops}),
                    route_reference_periods=sorted({str(r["reference_period"]) for r in route_rows}),
                    official_nodes_with_any_nearby_route=sum(r["near_route_nodes"]>0 for r in results),
                    official_nodes_with_nearby_same_name=sum(r["near_route_same_name_count"]>0 for r in results),
                    official_nodes_with_strong_alternate=sum(r["strong_alternate_route_count"]>0 for r in results),
                    new_route_links=0,source_rows_deleted=0,operational_confirmation_pending=len(results),
                    input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
                    limitations=["Official inventory and existing mapping are unchanged.",
                                 "Missing route observation is not evidence of closure or inactive service.",
                                 "Nationwide corroboration does not establish operation or route membership.",
                                 "Exclude from route-based accessibility until route membership verified; inventory may be retained separately.",
                                 "50m review policy is not official identity proof."])
        (folder/"bus_official_only_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists():raise FileExistsError(out)
        folder.rename(out)
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("master","mapping","routes","national","out"):p.add_argument("--"+arg,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
