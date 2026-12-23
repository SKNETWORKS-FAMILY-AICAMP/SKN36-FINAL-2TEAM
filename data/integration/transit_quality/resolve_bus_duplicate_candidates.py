"""Resolve Seoul-route link IDs for corroborated cross-BIS pairs, not physical identity."""
from __future__ import annotations
import argparse
import csv
import json
import math
import tempfile
from pathlib import Path
from collections import Counter, defaultdict
from .resolve_bus_crosswalk import sha, score, read_national, haversine, coord, clean

POLICY="SEOUL_ROUTE_SEB_PREFERENCE_V1"
TARGET="MULTIPLE_STRONG_CANDIDATES"
LINKED="NATIONAL_LINKED_DUAL_BIS_POLICY"
PAIR_MAX_M=10.0

def choose(row, route, raw, evidence):
    """Return preferred route-link candidate, alternate, pair distance, or reject reason."""
    scored=[score(route, r) for r in raw]
    strong={r["national_stop_id"]:r for r in scored if r["strong"]}
    node=clean(route["node_id"])
    seb,ggb="SEB"+node,"GGB"+node
    if len(strong)!=2 or set(strong)!={seb,ggb}:
        return None,"RAW_PAIR_NOT_UNIQUE"
    a,b=strong[seb],strong[ggb]
    if (a["national_manager"],b["national_manager"])!=("서울BIS","경기BIS"):
        return None,"BIS_MANAGER_MISMATCH"
    if row["prior_strong_ids"]!=seb or set(row["strong_candidate_ids"].split(";"))!={seb,ggb}:
        return None,"PRIOR_EVIDENCE_MISMATCH"
    ev={r["national_stop_id"]:r for r in evidence}
    if len(ev)!=len(evidence) or {k for k,v in ev.items() if v["strong"]}!={seb,ggb}:
        return None,"EVIDENCE_PAIR_MISMATCH"
    for candidate in (a,b):
        e=ev[candidate["national_stop_id"]]
        for field in ("national_name","national_ars_id","national_lon","national_lat","national_city",
                      "national_manager","national_date","code_suffix_agrees","ars_agrees","name_agrees"):
            if e[field]!=candidate[field]:
                return None,"EVIDENCE_VALUE_MISMATCH"
        if e["distance_m"] is None or not math.isclose(e["distance_m"],candidate["distance_m"],abs_tol=1e-6):
            return None,"EVIDENCE_DISTANCE_MISMATCH"
    if not ev[seb]["in_prior_candidates"]:
        return None,"NO_PRIOR_SEB_LINK"
    pair_distance=haversine((a["national_lon"],a["national_lat"]),(b["national_lon"],b["national_lat"]))
    if pair_distance>PAIR_MAX_M:
        return None,"PAIR_DISTANCE_EXCEEDS_POLICY"
    return (a,b,pair_distance),"DUAL_BIS_ROUTE_LINK_POLICY"

def run(prior, first, routes, national, out):
    import pyarrow.parquet as pq
    import pyarrow as pa
    prior,first,routes,national,out=map(Path,(prior,first,routes,national,out))
    if out.exists(): raise FileExistsError(out)
    paths=dict(resolution=prior/"bus_stop_national_resolution_virtual_classified.parquet",
               pending=prior/"bus_stop_remaining_mapping_review.csv",
               virtual_report=prior/"bus_stop_virtual_classification_report.json",
               evidence=first/"bus_stop_national_candidate_evidence.parquet",
               national_report=first/"bus_stop_national_validation_report.json",
               routes=routes,national=national)
    hashes={k:sha(p) for k,p in paths.items()}
    vr=json.loads(paths["virtual_report"].read_text(encoding="utf-8-sig"))
    nr=json.loads(paths["national_report"].read_text(encoding="utf-8-sig"))
    if vr["status"]!="STAGING_VALIDATED" or nr["status"]!="STAGING_VALIDATED":
        raise ValueError("Unvalidated prior run")
    for key,report in [("resolution",vr),("pending",vr),("evidence",nr)]:
        if report["output_sha256"][paths[key].name]!=hashes[key]:
            raise ValueError("Prior output hash mismatch: "+key)
    if vr["input_sha256"]["prior_report"]!=hashes["national_report"]:
        raise ValueError("First-pass report does not match virtual classification")
    for key in ("routes","national"):
        if nr["input_sha256"][key]!=hashes[key]:
            raise ValueError("Source hash mismatch: "+key)
    if vr["input_sha256"]["routes"]!=hashes["routes"]: raise ValueError("Route source mismatch")
    rows=pq.read_table(paths["resolution"]).to_pylist()
    keys={r["route_node_key"] for r in rows}
    if len(keys)!=len(rows) or None in keys or len(rows)!=vr["prior_nodes"]: raise ValueError("Invalid node keys")
    pending={r["route_node_key"]:r for r in rows if r["needs_physical_id_mapping"]}
    with paths["pending"].open(encoding="utf-8-sig",newline="") as f:
        review=list(csv.DictReader(f))
    if len(review)!=len(pending) or {r["route_node_key"] for r in review}!=set(pending):
        raise ValueError("Pending list mismatch")
    for r in review:
        if r["resolution_status"]!=pending[r["route_node_key"]]["resolution_status"]: raise ValueError("Pending status mismatch")
    targets={k:r for k,r in pending.items() if r["resolution_status"]==TARGET}
    if len(targets)!=vr["remaining_mapping_reasons"].get(TARGET,0): raise ValueError("Target count mismatch")
    _,index=read_national(national)
    route_groups=defaultdict(list)
    for r in pq.read_table(routes).to_pylist():
        if r["route_node_key"] in targets: route_groups[r["route_node_key"]].append(r)
    evidence_groups=defaultdict(list)
    for e in pq.read_table(paths["evidence"]).to_pylist():
        if e["route_node_key"] in targets: evidence_groups[e["route_node_key"]].append(e)
    used={r["national_stop_id"] for r in rows if r["national_stop_id"] is not None}
    if len(used)!=sum(r["national_stop_id"] is not None for r in rows): raise ValueError("Duplicate existing national IDs")
    result=[]; pairs=[]; reasons=Counter()
    for source in rows:
        k=source["route_node_key"]
        row=dict(source, effective_resolution_status=source["resolution_status"],
                 alternate_national_stop_id=None, alternate_identity_status="NOT_APPLICABLE",
                 dual_bis_pair_distance_m=None, dual_bis_policy_reason=None)
        if k in targets:
            rr=route_groups[k]
            expected=(source["node_id"],source["route_ars_id"],source["route_stop_name"],source["route_lon"],source["route_lat"])
            if not rr or len(rr)!=source["route_occurrence_count"] or any(
                (r["node_id"],clean(r["ars_id"]),r["stop_name"],r["lon"],r["lat"])!=expected for r in rr):
                raise ValueError("Route occurrence evidence mismatch: "+k)
            choice,reason=choose(source,rr[0],index.get(source["node_id"],[]),evidence_groups[k])
            if choice:
                a,b,d=choice
                if a["national_stop_id"] in used or b["national_stop_id"] in used:
                    choice=None;reason="ID_ALREADY_LINKED"
            if choice:
                used.update((a["national_stop_id"],b["national_stop_id"]))
                for field in ("national_stop_id","national_name","national_city","national_manager","national_date","national_lon","national_lat","distance_m"):
                    row[field]=a[field]
                row.update(mapping_work_status=LINKED,needs_physical_id_mapping=False,
                           classification_reason=reason,effective_resolution_status=LINKED,
                           alternate_national_stop_id=b["national_stop_id"],alternate_identity_status="CANDIDATE_NOT_PHYSICAL_CONFIRMED",
                           dual_bis_pair_distance_m=d)
                pairs.append(dict(route_node_key=k,node_id=row["node_id"],route_stop_name=row["route_stop_name"],
                                  route_ars_id=row["route_ars_id"],preferred_id=a["national_stop_id"],alternate_id=b["national_stop_id"],
                                  preferred_manager=a["national_manager"],alternate_manager=b["national_manager"],
                                  preferred_lon=a["national_lon"],preferred_lat=a["national_lat"],alternate_lon=b["national_lon"],alternate_lat=b["national_lat"],
                                  preferred_route_distance_m=a["distance_m"],alternate_route_distance_m=b["distance_m"],
                                  pair_distance_m=d,route_occurrence_count=len(rr),route_ids=";".join(sorted({r["route_id"] for r in rr})),
                                  physical_identity_status="UNVERIFIED",policy=POLICY))
            row["dual_bis_policy_reason"]=reason
            reasons[reason]+=1
        result.append(row)
    remaining=[r for r in result if r["needs_physical_id_mapping"]]
    if len(remaining)+len(pairs)!=len(pending) or len(result)!=len(rows): raise ValueError("Count mismatch")
    if any(a["route_node_key"]!=b["route_node_key"] or a["resolution_status"]!=b["resolution_status"] for a,b in zip(rows,result)):
        raise ValueError("Prior statuses changed")
    if hashes!={k:sha(p) for k,p in paths.items()}: raise ValueError("Input changed")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".dual_bis_",dir=out.parent) as tmp:
        folder=Path(tmp)
        path=folder/"bus_stop_national_resolution_dual_bis.parquet"
        pq.write_table(pa.Table.from_pylist(result),path,compression="zstd")
        if pq.read_table(path).to_pylist()!=result: raise ValueError("Parquet readback mismatch")
        for filename,selected,fieldnames in [
            ("bus_stop_dual_bis_links.csv",pairs,list(pairs[0]) if pairs else ["route_node_key","preferred_id","alternate_id"]),
            ("bus_stop_remaining_mapping_review.csv",remaining,list(result[0]))]:
            with (folder/filename).open("w",encoding="utf-8-sig",newline="") as f:
                wr=csv.DictWriter(f,fieldnames=fieldnames);wr.writeheader();wr.writerows(selected)
            with (folder/filename).open(encoding="utf-8-sig",newline="") as f:
                if [r["route_node_key"] for r in csv.DictReader(f)]!=[r["route_node_key"] for r in selected]:
                    raise ValueError("CSV readback mismatch")
        report=dict(status="STAGING_VALIDATED",service_eligibility="PENDING",policy=POLICY,pair_threshold_m=PAIR_MAX_M,
                    target_nodes=len(targets),dual_bis_policy_linked=len(pairs),previous_national_links=vr["national_linked"],
                    total_route_id_links=vr["national_linked"]+len(pairs),source_virtual_labelled=vr["explicitly_virtual_labelled"],
                    remaining_mapping_nodes=len(remaining),remaining_mapping_reasons=dict(Counter(r["resolution_status"] for r in remaining)),
                    policy_decisions=dict(reasons),maximum_pair_distance_m=max((p["pair_distance_m"] for p in pairs),default=None),
                    physical_identity_unverified=len(pairs),source_route_records=vr["source_route_records"],source_rows_deleted=0,
                    input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
                    limitations=["SEB is a project-preferred route link, not an official canonical physical-stop ID.",
                                 "GGB alternate retained; physical identity, deduplication and boarding not confirmed.",
                                 "10m pair threshold is a project policy. Prior status and source records retained.",
                                 "Service eligibility remains pending."])
        (folder/"bus_stop_dual_bis_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists(): raise FileExistsError(out)
        folder.rename(out)
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("prior","first","routes","national","out"):p.add_argument("--"+arg,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
