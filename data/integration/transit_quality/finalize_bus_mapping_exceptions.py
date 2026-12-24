"""Issue #98: apply explicitly approved, case-specific route-node exception policies."""
from __future__ import annotations
import argparse
import csv
import json
import math
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from .resolve_bus_crosswalk import sha, read_national, score, coord, haversine, clean

POLICY="BUS_FINAL_EXCEPTIONS_V1"
PASS_THROUGH={
    "168000773":("노오지TG.노오지분기점JC","92640"),
    "168000692":("북인천IC","90617"),
    "161000332":("공항입구JC","92606"),
    "168000693":("북인천IC","90618"),
    "161000333":("공항입구JC","92652"),
    "161000381":("영종대교","92630"),
}
NAME_NODE="206000794"
CONFLICT_NODE="213000349"
NAME_STATUS="NATIONAL_LINKED_NAME_EXCEPTION"
CONFLICT_STATUS="NATIONAL_LINKED_PRIOR_CONFLICT_EXCEPTION"
PASS_STATUS="PASS_THROUGH_CANDIDATE"
EXPECTED=set(PASS_THROUGH)|{NAME_NODE,CONFLICT_NODE}

def evidence_equal(candidate, old):
    fields=("national_name","national_ars_id","national_lon","national_lat","national_city","national_manager",
            "national_date","code_suffix_agrees","ars_agrees","name_agrees","strong")
    return (all(candidate[k]==old[k] for k in fields) and candidate["distance_m"] is not None
            and old["distance_m"] is not None and math.isclose(candidate["distance_m"],old["distance_m"],abs_tol=1e-6))

def decide(row, route, candidates, evidence, nearby):
    """Return status, chosen candidate, alternative candidate, reason; otherwise fail closed."""
    node=clean(route["node_id"])
    label=route["stop_name"]
    ars=clean(route["ars_id"])
    prior=row["resolution_status"]
    if node in PASS_THROUGH:
        if (label,ars)!=PASS_THROUGH[node] or prior!="NO_SUFFIX_CANDIDATE" or candidates or nearby:
            raise ValueError("Pass-through evidence changed: "+node)
        if not coord(route["lon"],route["lat"]):
            raise ValueError("Missing route coordinate: "+node)
        return PASS_STATUS,None,None,"NO_SUFFIX_OR_NATIONAL_STOP_WITHIN_50M"
    if node not in (NAME_NODE,CONFLICT_NODE):
        raise ValueError("Unapproved exception: "+node)
    scored={r["정류장번호"]:score(route,r) for r in candidates}
    seb,ggb="SEB"+node,"GGB"+node
    if set(scored)!={seb,ggb} or len(candidates)!=2:
        raise ValueError("Unexpected raw candidate set: "+node)
    a,b=scored[seb],scored[ggb]
    old={r["national_stop_id"]:r for r in evidence}
    if len(old)!=len(evidence) or any(k not in old or not evidence_equal(v,old[k]) for k,v in scored.items()):
        raise ValueError("Prior evidence mismatch: "+node)
    if (a["national_manager"],b["national_manager"])!=("서울BIS","경기BIS"):
        raise ValueError("Unexpected manager: "+node)
    if node==NAME_NODE:
        if (label,ars,prior)!=("판교반디유치원.복합문화단지","07831","INSUFFICIENT_EVIDENCE"):
            raise ValueError("Name exception source changed")
        if (a["national_name"],b["national_name"])!=("판교반디유치원.판교대장도서관",)*2:
            raise ValueError("Name exception candidate label changed")
        if not (a["code_suffix_agrees"] and a["ars_agrees"] and not a["name_agrees"]
                and a["distance_m"]<=1 and old[seb]["in_prior_candidates"]
                and not b["ars_agrees"] and not any(x["strong"] for x in scored.values())):
            raise ValueError("Name exception evidence insufficient")
        return NAME_STATUS,a,b,"EXACT_ID_ARS_WITHIN_1M_NAME_VARIANT"
    if (label,ars,prior)!=("범안사거리","14309","PRIOR_CANDIDATE_CONFLICT"):
        raise ValueError("Conflict exception source changed")
    if not (b["strong"] and not a["strong"] and a["code_suffix_agrees"] and a["name_agrees"]
            and not a["ars_agrees"] and a["distance_m"]<=1 and old[seb]["in_prior_candidates"]
            and row["strong_candidate_ids"]==ggb and not row["prior_strong_ids"]):
        raise ValueError("Conflict exception evidence insufficient")
    return CONFLICT_STATUS,b,a,"UNIQUE_RAW_STRONG_GGB_PRIOR_SEB_ARS_CONFLICT"

def nearby_ids(raw, routes):
    points={node:coord(r["lon"],r["lat"]) for node,r in routes.items()}
    if any(p is None for p in points.values()): raise ValueError("Invalid pass-through coordinate")
    found=defaultdict(list)
    for n in raw.values():
        p=coord(n["경도"],n["위도"])
        if p is None:continue
        for node,q in points.items():
            if abs(p[0]-q[0])>.002 or abs(p[1]-q[1])>.002:continue
            if haversine(p,q)<=50.0:found[node].append(n["정류장번호"])
    return found

def run(prior, first, routes, national, out):
    import pyarrow as pa
    import pyarrow.parquet as pq
    prior,first,routes,national,out=map(Path,(prior,first,routes,national,out))
    if out.exists():raise FileExistsError(out)
    paths=dict(resolution=prior/"bus_stop_national_resolution_dual_bis.parquet",
               pending=prior/"bus_stop_remaining_mapping_review.csv",
               report=prior/"bus_stop_dual_bis_validation_report.json",
               evidence=first/"bus_stop_national_candidate_evidence.parquet",
               first_report=first/"bus_stop_national_validation_report.json",
               routes=routes,national=national)
    hashes={k:sha(p) for k,p in paths.items()}
    report=json.loads(paths["report"].read_text(encoding="utf-8-sig"))
    first_report=json.loads(paths["first_report"].read_text(encoding="utf-8-sig"))
    if report["status"]!="STAGING_VALIDATED" or first_report["status"]!="STAGING_VALIDATED":
        raise ValueError("Unvalidated input")
    for key in ("resolution","pending"):
        if hashes[key]!=report["output_sha256"][paths[key].name]:raise ValueError("Previous output hash mismatch: "+key)
    for key in ("routes","national","evidence"):
        if hashes[key]!=report["input_sha256"][key]:raise ValueError("Previous input hash mismatch: "+key)
    if hashes["first_report"]!=report["input_sha256"]["national_report"]:raise ValueError("First report hash mismatch")
    if hashes["evidence"]!=first_report["output_sha256"][paths["evidence"].name]:raise ValueError("Evidence hash mismatch")
    rows=pq.read_table(paths["resolution"]).to_pylist()
    keys={r["route_node_key"] for r in rows}
    if len(rows)!=len(keys) or None in keys or len(rows)!=first_report["target_unmatched_nodes"]:
        raise ValueError("Invalid mapping keys/count")
    pending={r["route_node_key"]:r for r in rows if r["needs_physical_id_mapping"]}
    if len(pending)!=8 or {r["node_id"] for r in pending.values()}!=EXPECTED:
        raise ValueError("Unapproved pending target set")
    with paths["pending"].open(encoding="utf-8-sig",newline="") as f:
        review=list(csv.DictReader(f))
    if len(review)!=len(pending) or {r["route_node_key"] for r in review}!=set(pending):
        raise ValueError("Pending CSV mismatch")
    for r in review:
        orig=pending[r["route_node_key"]]
        if any(r[k]!=orig[k] for k in ("node_id","route_stop_name","route_ars_id","resolution_status")):
            raise ValueError("Pending CSV identity mismatch")
    route_rows=pq.read_table(routes).to_pylist()
    if len(route_rows)!=report["source_route_records"]:raise ValueError("Route source count mismatch")
    grouped=defaultdict(list)
    for r in route_rows:
        if r["route_node_key"] in pending:grouped[r["route_node_key"]].append(r)
    selected={}
    for k,r in pending.items():
        rr=grouped[k]
        expected=(r["node_id"],r["route_ars_id"],r["route_stop_name"],r["route_lon"],r["route_lat"])
        if not rr or len(rr)!=r["route_occurrence_count"] or any(
            (x["node_id"],clean(x["ars_id"]),x["stop_name"],x["lon"],x["lat"])!=expected for x in rr):
            raise ValueError("Route source mismatch: "+k)
        selected[k]=rr[0]
    national_rows,index=read_national(national)
    near=nearby_ids(national_rows,{r["node_id"]:r for r in selected.values() if r["node_id"] in PASS_THROUGH})
    evidence=defaultdict(list)
    for e in pq.read_table(paths["evidence"]).to_pylist():
        if e["route_node_key"] in pending:evidence[e["route_node_key"]].append(e)
    used={r["national_stop_id"] for r in rows if r["national_stop_id"]}
    if len(used)!=report["total_route_id_links"]:raise ValueError("Prior linked ID count/uniqueness mismatch")
    occupied=used|{r["alternate_national_stop_id"] for r in rows if r["alternate_national_stop_id"]}
    result=[]; audit=[]
    for source in rows:
        k=source["route_node_key"]
        row=dict(source,final_exception_status="NOT_APPLICABLE",exception_review_status="NOT_APPLICABLE",
                 exception_policy=None,exception_reason=None)
        if k in pending:
            node=source["node_id"]
            status,a,b,reason=decide(source,selected[k],index.get(node,[]),evidence[k],near[node])
            if source["national_stop_id"] is not None:raise ValueError("Existing target ID")
            if a:
                if a["national_stop_id"] in occupied or b["national_stop_id"] in occupied:
                    raise ValueError("Exception ID already in use")
                occupied.update((a["national_stop_id"],b["national_stop_id"]))
                used.add(a["national_stop_id"])
                for field in ("national_stop_id","national_name","national_city","national_manager","national_date","national_lon","national_lat","distance_m"):
                    row[field]=a[field]
                row.update(alternate_national_stop_id=b["national_stop_id"],
                           alternate_identity_status="EXCEPTION_ALTERNATE_UNVERIFIED")
            row.update(mapping_work_status=status,effective_resolution_status=status,needs_physical_id_mapping=False,
                       classification_reason=reason,exclude_from_physical_stop_candidates=status==PASS_STATUS,
                       final_exception_status=status,exception_review_status="PENDING_OFFICIAL_CONFIRMATION",
                       exception_policy=POLICY,exception_reason=reason)
            audit.append(dict(route_node_key=k,node_id=node,route_stop_name=source["route_stop_name"],
                              route_ars_id=source["route_ars_id"],original_status=source["resolution_status"],
                              final_status=status,chosen_id=a["national_stop_id"] if a else None,
                              chosen_name=a["national_name"] if a else None,chosen_ars=a["national_ars_id"] if a else None,
                              chosen_distance_m=a["distance_m"] if a else None,alternate_id=b["national_stop_id"] if b else None,
                              alternate_name=b["national_name"] if b else None,alternate_ars=b["national_ars_id"] if b else None,
                              alternate_distance_m=b["distance_m"] if b else None,national_ids_within_50m=";".join(sorted(near[node])) if node in PASS_THROUGH else None,
                              route_occurrence_count=source["route_occurrence_count"],reason=reason,
                              official_confirmation="PENDING"))
        result.append(row)
    counts=Counter(r["mapping_work_status"] for r in result)
    if len(audit)!=8 or counts[PASS_STATUS]!=6 or counts[NAME_STATUS]!=1 or counts[CONFLICT_STATUS]!=1:
        raise ValueError("Exception count mismatch")
    if any(r["needs_physical_id_mapping"] for r in result):raise ValueError("Unclassified mapping target")
    if len(used)!=report["total_route_id_links"]+2:raise ValueError("Linked count mismatch")
    if any(a["route_node_key"]!=b["route_node_key"] or a["resolution_status"]!=b["resolution_status"] for a,b in zip(rows,result)):
        raise ValueError("Previous source identity changed")
    if hashes!={k:sha(p) for k,p in paths.items()}:raise ValueError("Inputs changed")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".bus_final_",dir=out.parent) as tmp:
        folder=Path(tmp)
        fp=folder/"bus_stop_national_resolution_final.parquet"
        pq.write_table(pa.Table.from_pylist(result),fp,compression="zstd")
        if pq.read_table(fp).to_pylist()!=result:raise ValueError("Output readback mismatch")
        # Keep the 112 virtual, 70 dual-BIS, 6 pass-through and 2 exception links in explicit follow-up.
        followup=[r for r in result if r["mapping_work_status"]!="NATIONAL_LINKED"]
        for file,selected,fields in [
            ("bus_stop_final_exception_audit.csv",audit,list(audit[0])),
            ("bus_stop_remaining_mapping_review.csv",[],list(result[0])),
            ("bus_stop_official_confirmation_pending.csv",followup,list(result[0]))]:
            with (folder/file).open("w",encoding="utf-8-sig",newline="") as f:
                w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(selected)
            with (folder/file).open(encoding="utf-8-sig",newline="") as f:
                if [r["route_node_key"] for r in csv.DictReader(f)]!=[r["route_node_key"] for r in selected]:
                    raise ValueError("CSV readback mismatch")
        summary=dict(status="STAGING_VALIDATED",policy=POLICY,service_eligibility="PENDING",
                     target_nodes=len(result),strict_national_links=report["previous_national_links"],
                     dual_bis_policy_links=report["dual_bis_policy_linked"],exception_policy_links=2,
                     total_route_id_links=len(used),virtual_labelled=counts["SOURCE_VIRTUAL_LABEL"],
                     pass_through_candidates=counts[PASS_STATUS],remaining_mapping_nodes=0,
                     official_confirmation_pending_nodes=len(followup),classification_counts=dict(counts),
                     source_route_records=len(route_rows),source_rows_deleted=0,
                     input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
                     limitations=["Zero unclassified mapping tasks does not mean official identity or service approval.",
                                  "Six pass-through candidates are inferred from source labels, no suffix or stop within 50m; boarding UNKNOWN.",
                                  "Name exception is not proof of a historical rename; conflict exception is project policy.",
                                  "Prior 70 dual-BIS pairs and 112 virtual labels still require official confirmation.",
                                  "This is a supplemental overlay for 1862 formerly unmatched route nodes; no official master or route modification."])
        (folder/"bus_stop_final_mapping_validation_report.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists():raise FileExistsError(out)
        folder.rename(out)
    return summary

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for a in ("prior","first","routes","national","out"):p.add_argument("--"+a,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
