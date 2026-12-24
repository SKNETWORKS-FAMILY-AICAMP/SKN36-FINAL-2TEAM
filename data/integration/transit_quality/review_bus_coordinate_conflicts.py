"""Three-way coordinate audit. All coordinate adoption requires approval."""
from __future__ import annotations
import argparse,csv,json,math,tempfile
from pathlib import Path
from collections import defaultdict,Counter
from .resolve_bus_crosswalk import sha,coord,haversine,name,clean,score,read_national

POLICY="BUS_COORDINATE_REVIEW_V1"
PREFERRED="ROUTE_COORDINATE_PREFERRED_CANDIDATE"
IMPACT="ADMIN_DONG_IMPACT_REVIEW"
COMPETING="COMPETING_PROVIDER_COORDINATE_REVIEW"

def decide(route, scored, old, new):
    seb=[x for x in scored if x["national_stop_id"]=="SEB"+route["node_id"] and
         x["national_manager"]=="서울BIS" and x["code_suffix_agrees"] and x["ars_agrees"] and x["name_agrees"] and
         x["distance_m"] is not None and x["distance_m"]<=1]
    if len(seb)!=1:return "NO_SEB_ROUTE_CORROBORATION",None
    if any(x["national_stop_id"]!=seb[0]["national_stop_id"] and x["code_suffix_agrees"] and
           x["ars_agrees"] and x["name_agrees"] and x["master_distance_m"] is not None and
           x["master_distance_m"]<=50 for x in scored):
        return COMPETING,None
    return (PREFERRED if len(old)==len(new)==1 and old==new else IMPACT),(route["lon"],route["lat"])

def run(master,mapping,routes,national,boundary,out):
    import pyarrow as pa
    import pyarrow.parquet as pq
    import shapely
    master,mapping,routes,national,boundary,out=map(Path,(master,mapping,routes,national,boundary,out))
    if out.exists():raise FileExistsError(out)
    paths=dict(master=master,mapping=mapping,routes=routes,national=national,boundary=boundary)
    hashes={k:sha(v) for k,v in paths.items()}
    masters=pq.read_table(master).to_pylist();official={r["handled_record_id"]:r for r in masters}
    if len(official)!=len(masters) or None in official:raise ValueError("Nonunique official key")
    mapped=pq.read_table(mapping).to_pylist()
    if len({r["route_node_key"] for r in mapped})!=len(mapped):raise ValueError("Nonunique route node key")
    target={r["route_node_key"]:r for r in mapped if r["coordinate_review_status"]=="COORDINATE_REVIEW"}
    if not target:raise ValueError("No coordinate review target")
    route_rows=pq.read_table(routes).to_pylist(); groups=defaultdict(list)
    for r in route_rows:
        if r["route_node_key"] in target:groups[r["route_node_key"]].append(r)
    if set(groups)!=set(target):raise ValueError("Missing route node")
    _,index=read_national(national)
    geo=pq.read_table(boundary,columns=["admin_dong_id","geometry"])
    meta=json.loads(geo.schema.metadata[b"geo"])
    if meta["columns"]["geometry"]["crs"]["id"]!={"authority":"EPSG","code":4326}:raise ValueError("Boundary CRS mismatch")
    codes=geo["admin_dong_id"].to_pylist()
    if len(codes)!=427 or len(set(codes))!=427 or any(not c.startswith("11") for c in codes):raise ValueError("Unexpected boundary coverage")
    shapes=shapely.from_wkb(geo["geometry"].to_pylist())
    if any(s is None or not s.is_valid or s.is_empty for s in shapes):raise ValueError("Invalid geometry")
    tree=shapely.STRtree(shapes)
    def dongs(p):return sorted(codes[i] for i in tree.query(shapely.Point(*p),predicate="intersects"))
    results=[];ev=[]
    for k,m in sorted(target.items()):
        if m["identity_status"]!="OFFICIAL_NODE_MATCH":raise ValueError("Not official matched")
        s=official[m["seoul_stop_key"]];rr=groups[k];r=rr[0]
        if len({(x["node_id"],clean(x["ars_id"]),x["stop_name"],x["lon"],x["lat"]) for x in rr})!=1:
            raise ValueError("Route occurrence conflict")
        if not (s["node_id"]==r["node_id"]==m["node_id"] and clean(s["ars_id"]) and
                clean(s["ars_id"])==clean(r["ars_id"]) and name(s["stop_name"]) and name(s["stop_name"])==name(r["stop_name"])):
            raise ValueError("Official identity mismatch")
        a,b=coord(s["lon"],s["lat"]),coord(r["lon"],r["lat"])
        if not a or not b:raise ValueError("Invalid review coordinate")
        dist=haversine(a,b)
        if dist<=50 or not math.isclose(dist,m["distance_m"],abs_tol=.05):raise ValueError("Previous distance mismatch")
        scored=[]
        for n in index.get(r["node_id"],[]):
            e=score(r,n);p=coord(n["경도"],n["위도"])
            e["master_distance_m"]=haversine(a,p) if p else None
            scored.append(e);ev.append(dict(route_node_key=k,official_stop_key=s["handled_record_id"],node_id=r["node_id"],**e))
        old,new=dongs(a),dongs(b); status,proposal=decide(r,scored,old,new)
        results.append(dict(route_node_key=k,official_stop_key=s["handled_record_id"],node_id=r["node_id"],
             official_stop_name=s["stop_name"],route_stop_name=r["stop_name"],ars_id=r["ars_id"],
             master_lon=a[0],master_lat=a[1],route_lon=b[0],route_lat=b[1],master_route_distance_m=dist,
             master_admin_dong_ids=";".join(old),route_admin_dong_ids=";".join(new),
             admin_dong_impact=old!=new or len(old)!=1 or len(new)!=1,
             national_candidate_count=len(scored),national_seb_route_distance_m=next((e["distance_m"] for e in scored if e["national_stop_id"]=="SEB"+r["node_id"]),None),
             proposed_lon=proposal[0] if proposal else None,proposed_lat=proposal[1] if proposal else None,
             coordinate_review_status=status,route_occurrence_count=len(rr),coordinate_adoption_status="PENDING_APPROVAL",service_eligibility="PENDING"))
    if len(results)!=len(target) or hashes!={k:sha(v) for k,v in paths.items()}:raise ValueError("Reconciliation failed")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".bus_coord_",dir=out.parent) as tmp:
        folder=Path(tmp)
        for filename,data in [("bus_coordinate_review.parquet",results),("bus_coordinate_national_evidence.parquet",ev)]:
            fp=folder/filename;pq.write_table(pa.Table.from_pylist(data),fp,compression="zstd")
            if pq.read_table(fp).to_pylist()!=data:raise ValueError("Parquet readback mismatch")
        for filename,data in [("bus_coordinate_review.csv",results),("bus_coordinate_priority_review.csv",[r for r in results if r["coordinate_review_status"]!=PREFERRED])]:
            fp=folder/filename
            with fp.open("w",encoding="utf-8-sig",newline="") as f:
                w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(data)
            with fp.open(encoding="utf-8-sig",newline="") as f:
                if [r["route_node_key"] for r in csv.DictReader(f)]!=[r["route_node_key"] for r in data]:raise ValueError("CSV readback mismatch")
        counts=Counter(r["coordinate_review_status"] for r in results)
        summary=dict(status="STAGING_VALIDATED",policy=POLICY,service_eligibility="PENDING",
                     review_nodes=len(results),review_distance_m=50,seb_agreement_threshold_m=1,
                     review_counts=dict(counts),route_preferred_candidates=counts[PREFERRED],
                     priority_review_nodes=len(results)-counts[PREFERRED],admin_dong_impact_nodes=sum(r["admin_dong_impact"] for r in results),
                     max_master_route_distance_m=max(r["master_route_distance_m"] for r in results),
                     seb_within_1m=sum(r["national_seb_route_distance_m"] is not None and r["national_seb_route_distance_m"]<=1 for r in results),
                     coordinate_updates_applied=0,source_rows_deleted=0,source_route_records=len(route_rows),
                     input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
                     limitations=["SEB may share upstream Seoul BIS provenance; not independent physical verification.",
                                  "Route proposal is not an approved master coordinate correction.",
                                  "Competing provider and administrative-dong impact require review.",
                                  "Existing spatial assignments and aggregations remain unchanged."])
        (folder/"bus_coordinate_validation_report.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists():raise FileExistsError(out)
        folder.rename(out)
    return summary

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("master","mapping","routes","national","boundary","out"):p.add_argument("--"+key,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
