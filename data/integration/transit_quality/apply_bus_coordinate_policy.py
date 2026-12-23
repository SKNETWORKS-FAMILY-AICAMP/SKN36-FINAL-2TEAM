"""Issue #98: approved Seoul BIS coordinate policy, with spatial count reconciliation."""
from __future__ import annotations
import argparse,csv,json,tempfile
from collections import Counter
from pathlib import Path
from .resolve_bus_crosswalk import sha,coord,haversine
from .review_bus_coordinate_conflicts import run as review_run

POLICY="SEOUL_BIS_PRIORITY_V1"

def verify_raw(master_rows,route_rows,master_raw,route_raw):
    import openpyxl
    for rows,p in [(master_rows,master_raw),(route_rows,route_raw)]:
        if {r["source_version"] for r in rows}!={"sha256:"+sha(p)}:raise ValueError("Raw source hash mismatch")
    def xlsx(path,expected):
        w=openpyxl.load_workbook(path,read_only=True,data_only=True)
        try:
            it=w.active.iter_rows(values_only=True)
            if tuple(next(it))!=expected:raise ValueError("Unexpected raw columns")
            return list(it)
        finally:w.close()
    m=xlsx(master_raw,("NODE_ID","ARS_ID","정류소명","X좌표","Y좌표","정류소타입"))
    r=xlsx(route_raw,("ROUTE_ID","노선명","순번","NODE_ID","ARS_ID","정류소명","X좌표","Y좌표"))
    raw_m=Counter((str(x[0]),x[3],x[4]) for x in m)
    raw_r=Counter((str(x[3]),x[6],x[7]) for x in r)
    if raw_m!=Counter((x["node_id"],x["lon"],x["lat"]) for x in master_rows):raise ValueError("Master coordinate changed from raw")
    if raw_r!=Counter((x["node_id"],x["lon"],x["lat"]) for x in route_rows):raise ValueError("Route coordinate changed from raw")

def strict_dong(tree,codes,shapes,lon,lat):
    import shapely
    p=coord(lon,lat)
    if p is None:raise ValueError("Invalid coordinate")
    point=shapely.Point(*p)
    covered=tree.query(point,predicate="intersects")
    if len(covered)!=1 or not shapes[covered[0]].contains(point):
        raise ValueError("Not unique strict-interior admin assignment")
    return codes[covered[0]]

def update_assignment(row,correction):
    if row["dataset"]!="seoul_bus_stop_master" or row["handled_record_id"]!=correction["official_stop_key"]:
        raise ValueError("Assignment identity mismatch")
    if row["assignment_status"]!="ASSIGNED" or row["resolution_status"]!="NOT_REQUIRED" or not row["included_in_observed_count"]:
        raise ValueError("Existing correction or unresolved assignment")
    if (row["lon"],row["lat"],row["effective_lon"],row["effective_lat"],row["admin_dong_id"])!=(
       correction["master_lon"],correction["master_lat"],correction["master_lon"],correction["master_lat"],correction["old_admin_dong_id"]):
        raise ValueError("Existing coordinate/dong mismatch")
    return dict(row,effective_lon=correction["effective_lon"],effective_lat=correction["effective_lat"],
                admin_dong_id=correction["new_admin_dong_id"],candidate_admin_dong_ids=[correction["new_admin_dong_id"]],
                spatial_status="UNIQUE_INTERIOR",resolution_status="CORRECTED_POLICY_SEOUL_BIS",
                resolution_evidence=POLICY,assignment_method="PRIMARY_STRICT_INTERIOR")

def tally(counts,row):
    if row["assignment_status"]=="ASSIGNED":
        key=(row["admin_dong_id"],row["dataset"],row["source_group"])
        counts[key]+=1
def tally_observed(counts,row):
    if row["included_in_observed_count"]:
        if row["assignment_status"]!="ASSIGNED":raise ValueError("Observed but not assigned")
        counts[(row["admin_dong_id"],row["dataset"],row["source_group"])]+=1

def run(master,mapping,routes,national,boundary,master_raw,route_raw,spatial,out):
    import pyarrow as pa
    import pyarrow.parquet as pq
    import shapely
    master,mapping,routes,national,boundary,master_raw,route_raw,spatial,out=map(Path,(master,mapping,routes,national,boundary,master_raw,route_raw,spatial,out))
    if out.exists():raise FileExistsError(out)
    paths=dict(master=master,mapping=mapping,routes=routes,national=national,boundary=boundary,master_raw=master_raw,route_raw=route_raw,
               spatial_assignment=spatial/"facility_admin_dong_assignment.parquet",
               spatial_counts=spatial/"admin_dong_observed_record_counts.parquet",
               spatial_report=spatial/"spatial_crosscheck_validation_report.json")
    hashes={k:sha(p) for k,p in paths.items()}
    previous=json.loads(paths["spatial_report"].read_text(encoding="utf-8-sig"))
    if previous["status"]!="STAGING_VALIDATED" or previous["pending_records"]!=0:
        raise ValueError("Expected validated final spatial crosscheck without pending rows")
    for key in ("spatial_assignment","spatial_counts"):
        if previous["output_sha256"][paths[key].name]!=hashes[key]:raise ValueError("Previous spatial output hash mismatch: "+key)
    if previous["input_sha256"]["admin_region_boundary.parquet"]!=hashes["boundary"]:raise ValueError("Boundary version mismatch")
    verify_raw(pq.read_table(master).to_pylist(),pq.read_table(routes).to_pylist(),master_raw,route_raw)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".bus_coordinate_apply_",dir=out.parent) as tmp:
        folder=Path(tmp);audit=folder/"coordinate_review"
        review_run(master,mapping,routes,national,boundary,audit)
        reviews=pq.read_table(audit/"bus_coordinate_review.parquet").to_pylist()
        if len(reviews)!=28:raise ValueError("Expected 28 approved coordinate exceptions")
        geot=pq.read_table(boundary,columns=["admin_dong_id","geometry"])
        codes=geot["admin_dong_id"].to_pylist();shapes=shapely.from_wkb(geot["geometry"].to_pylist());tree=shapely.STRtree(shapes)
        evidence=pq.read_table(audit/"bus_coordinate_national_evidence.parquet").to_pylist()
        sebs={e["route_node_key"]:e for e in evidence if e["national_stop_id"]=="SEB"+e["node_id"] and
              e["national_manager"]=="서울BIS" and e["code_suffix_agrees"] and e["ars_agrees"] and e["name_agrees"] and
              e["distance_m"] is not None and e["distance_m"]<=1}
        corrections={}
        for r in reviews:
            if r["route_node_key"] not in sebs:raise ValueError("Missing qualifying SEB corroboration")
            old=strict_dong(tree,codes,shapes,r["master_lon"],r["master_lat"])
            new=strict_dong(tree,codes,shapes,r["route_lon"],r["route_lat"])
            if old!=r["master_admin_dong_ids"] or new!=r["route_admin_dong_ids"]:raise ValueError("Review dong mismatch")
            corrections[r["official_stop_key"]]=dict(r,old_admin_dong_id=old,new_admin_dong_id=new,
                effective_lon=r["route_lon"],effective_lat=r["route_lat"],
                coordinate_adoption_status="POLICY_APPLIED_STAGING",coordinate_policy=POLICY,
                national_reference_id=sebs[r["route_node_key"]]["national_stop_id"],
                physical_location_verification="UNVERIFIED",service_eligibility="PENDING")
        if len(corrections)!=28:raise ValueError("Nonunique corrections")
        source=pq.ParquetFile(paths["spatial_assignment"])
        schema=source.schema_arrow.with_metadata(dict(source.schema_arrow.metadata or {})|{b"bus_coordinate_policy":POLICY.encode()})
        seen=set();old_assigned=Counter();old_obs=Counter();new_assigned=Counter();new_obs=Counter()
        statuses_before=Counter();statuses_after=Counter();total=0
        assignment_out=folder/"facility_admin_dong_assignment.parquet"
        with pq.ParquetWriter(assignment_out,schema,compression="zstd") as writer:
            for batch in source.iter_batches(batch_size=20000):
                output=[]
                for row in batch.to_pylist():
                    total+=1;tally(old_assigned,row);tally_observed(old_obs,row);statuses_before[row["assignment_status"]]+=1
                    if row["dataset"]=="seoul_bus_stop_master" and row["handled_record_id"] in corrections:
                        key=row["handled_record_id"]
                        if key in seen:raise ValueError("Duplicate spatial assignment")
                        seen.add(key);row=update_assignment(row,corrections[key])
                    tally(new_assigned,row);tally_observed(new_obs,row);statuses_after[row["assignment_status"]]+=1;output.append(row)
                writer.write_table(pa.Table.from_pylist(output,schema=schema))
        if seen!=set(corrections) or total!=previous["total_records"] or statuses_before!=statuses_after:
            raise ValueError("Assignment reconciliation failed")
        counts_input=pq.read_table(paths["spatial_counts"]);new_counts=[];count_keys=set();delta=[]
        for row in counts_input.to_pylist():
            k=(row["admin_dong_id"],row["dataset"],row["source_group"])
            if k in count_keys:raise ValueError("Duplicate count group")
            count_keys.add(k)
            if row["assigned_record_count"]!=old_assigned[k] or row["observed_count"]!=old_obs[k]:raise ValueError("Prior aggregate mismatch")
            a,b=new_assigned[k],new_obs[k]
            if a!=row["assigned_record_count"] or b!=row["observed_count"]:
                if row["dataset"]!="seoul_bus_stop_master":raise ValueError("Nonbus aggregate change")
                delta.append(dict(admin_dong_id=k[0],dataset=k[1],source_group=k[2],assigned_before=row["assigned_record_count"],
                                  assigned_after=a,observed_before=row["observed_count"],observed_after=b,observed_delta=b-row["observed_count"]))
            new_counts.append(dict(row,assigned_record_count=a,observed_count=b))
        if (set(old_assigned)|set(old_obs)|set(new_assigned)|set(new_obs))-count_keys:raise ValueError("Missing count group")
        if sum(old_assigned.values())!=sum(new_assigned.values()) or sum(old_obs.values())!=sum(new_obs.values()):raise ValueError("Aggregate totals changed")
        if sum(new_obs.values())!=previous["observed_count_records"]:raise ValueError("Prior observed total mismatch")
        counts_out=folder/"admin_dong_observed_record_counts.parquet"
        pq.write_table(pa.Table.from_pylist(new_counts,schema=counts_input.schema.with_metadata(dict(counts_input.schema.metadata or {})|{b"bus_coordinate_policy":POLICY.encode()})),counts_out,compression="zstd")
        if pq.read_table(counts_out).to_pylist()!=new_counts or pq.ParquetFile(assignment_out).metadata.num_rows!=total:
            raise ValueError("Output readback mismatch")
        after=pq.read_table(assignment_out,filters=[("dataset","=","seoul_bus_stop_master")]).to_pylist()
        check={r["handled_record_id"]:r for r in after if r["handled_record_id"] in seen}
        for key,c in corrections.items():
            x=check[key]
            if (x["effective_lon"],x["effective_lat"],x["admin_dong_id"],x["lon"],x["lat"])!=(c["effective_lon"],c["effective_lat"],c["new_admin_dong_id"],c["master_lon"],c["master_lat"]):
                raise ValueError("Corrected output mismatch")
        data=list(corrections.values())
        pq.write_table(pa.Table.from_pylist(data),folder/"bus_stop_coordinate_corrections.parquet",compression="zstd")
        for filename,rows,fields in [("bus_stop_coordinate_corrections.csv",data,list(data[0])),
                                    ("bus_admin_dong_count_delta.csv",delta,list(delta[0]) if delta else ["admin_dong_id","observed_delta"])]:
            with (folder/filename).open("w",encoding="utf-8-sig",newline="") as f:
                w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
        if hashes!={k:sha(p) for k,p in paths.items()}:raise ValueError("Source changed during run")
        report=dict(status="STAGING_VALIDATED",policy=POLICY,service_eligibility="PENDING",
                    coordinate_corrections_applied=len(data),admin_dong_reassigned=sum(c["old_admin_dong_id"]!=c["new_admin_dong_id"] for c in data),
                    aggregation_groups_changed=len(delta),source_rows_deleted=0,total_records=total,
                    assigned_records=sum(new_assigned.values()),observed_count_records=sum(new_obs.values()),
                    original_raw_coordinates_preserved=True,raw_coordinate_comparison="EXACT_FOR_ALL_MASTER_AND_ROUTE_ROWS",
                    physical_location_verification="UNVERIFIED",input_sha256=hashes,
                    output_sha256={str(p.relative_to(folder)):sha(p) for p in folder.rglob("*") if p.is_file()},
                    limitations=["Project-approved Seoul BIS priority, not official physical verification.",
                                 "Original Master and route Parquets unchanged; effective coordinate and assignment patch in new output.",
                                 "Observed inventory counts are not unique facility counts nor route accessibility metrics.",
                                 "Prior official-only and national fallback overlays are not merged into physical inventory."])
        (folder/"bus_coordinate_policy_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists():raise FileExistsError(out)
        folder.rename(out)
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for a in ("master","mapping","routes","national","boundary","master-raw","route-raw","spatial","out"):
        p.add_argument("--"+a,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
