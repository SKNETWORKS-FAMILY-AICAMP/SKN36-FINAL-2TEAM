"""Repair the verified Line 6 coordinate displacement with Seoul TAIMS evidence."""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import tempfile
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from .review_subway_transfers import review, sha, station_name

POLICY = "SEOUL_TAIMS_LINE6_SHIFT_V1"
REFERENCE_URL = "https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=36"
REFERENCE_SHA = "f6a1eb4282660041ce791ef9391848f320a3b8f7ea7ffbd4365372ea6e5b1608"
CODES = {str(i) for i in range(2615, 2649)}


def meters(lat, lon, lat2, lon2):
    p, q = math.radians(lat), math.radians(lat2)
    h = math.sin((q-p)/2)**2 + math.cos(p)*math.cos(q)*math.sin(math.radians(lon2-lon)/2)**2
    return 6371000*2*math.asin(math.sqrt(min(1, max(0,h))))


def correction_plan(stations, reference, raw):
    subset = stations[(stations.operator=="서울교통공사") & (stations.line_name=="6호선") &
                      stations.station_code.isin(CODES)].copy()
    if len(subset)!=34 or set(subset.station_code)!=CODES:
        raise ValueError("Expected exact 34 Line 6 records")
    ref = reference[reference["호선명칭"].eq("6호선") & reference["외구간_역_수"].isin(CODES)]
    if len(ref)!=34 or set(ref["외구간_역_수"])!=CODES:
        raise ValueError("Reference code coverage mismatch")
    source = raw[(raw["철도운영기관명"]=="서울교통공사") & (raw["운영노선"]=="6호선") &
                 raw["역 번호"].isin(CODES)]
    if len(source)!=34 or set(source["역 번호"])!=CODES:
        raise ValueError("Raw code coverage mismatch")
    source = source.set_index("역 번호")
    ref = ref.set_index("외구간_역_수")
    subset = subset.set_index("station_code").sort_index()
    rows=[]
    for code,r in subset.iterrows():
        orig=source.loc[code]; official=ref.loc[code]
        if (r.station_name!=orig["역명(한글)"] or float(r.lat)!=float(orig["역 위치(위도)"]) or
            float(r.lon)!=float(orig["역 위치(경도)"])):
            raise ValueError("Raw/master values disagree: "+code)
        if station_name(r.station_name)!=station_name(official["역한글명칭"]):
            raise ValueError("Official station name mismatch: "+code)
        lat,lon=float(official["환승역Y좌표"]),float(official["환승역X좌표"])
        if not (math.isfinite(lat) and math.isfinite(lon) and 37<=lat<=38 and 126<=lon<=128):
            raise ValueError("Invalid official coordinate")
        original_distance=meters(r.lat,r.lon,lat,lon)
        # The source block is cyclically shifted; the first row contains the final row's position.
        shifted_code=str(int(code)+1) if code!="2648" else "2615"
        shifted=subset.loc[shifted_code]
        shift_distance=meters(shifted.lat,shifted.lon,lat,lon)
        if original_distance<=500 or shift_distance>300 or shift_distance>=original_distance:
            raise ValueError("Expected coordinate displacement not corroborated: "+code)
        rows.append(dict(station_key=r.handled_record_id,station_code=code,station_name=r.station_name,
                         line_name=r.line_name,original_lat=r.lat,original_lon=r.lon,
                         effective_lat=lat,effective_lon=lon,official_name=official["역한글명칭"],
                         original_reference_distance_m=original_distance,shifted_source_code=shifted_code,
                         shifted_reference_distance_m=shift_distance,source_url=REFERENCE_URL,
                         coordinate_policy=POLICY))
    return pd.DataFrame(rows)


def make_lookup(boundaries):
    import shapely
    shapes=shapely.from_wkb(boundaries.geometry.to_numpy())
    tree=shapely.STRtree(shapes)
    codes=boundaries.admin_dong_id.tolist()
    def lookup(lon,lat):
        point=shapely.Point(lon,lat)
        hits=tree.query(point,predicate="intersects")
        if len(hits)!=1 or not shapes[hits[0]].contains(point):
            raise ValueError(f"Not unique strict-interior admin assignment: {lon},{lat}")
        return codes[hits[0]]
    return lookup


def patch_spatial(spatial, plan, lookup):
    corrected=spatial.copy()
    details=[]
    for r in plan.to_dict("records"):
        indexes=corrected.index[corrected.handled_record_id.eq(r["station_key"])].tolist()
        if len(indexes)!=1: raise ValueError("Missing/duplicate station assignment")
        i=indexes[0]; a=corrected.loc[i]
        if (a.assignment_status!="ASSIGNED" or a.resolution_status!="NOT_REQUIRED" or not a.included_in_observed_count
            or a.lat!=r["original_lat"] or a.lon!=r["original_lon"]
            or a.effective_lat!=a.lat or a.effective_lon!=a.lon):
            raise ValueError("Unexpected prior station correction")
        new=lookup(r["effective_lon"],r["effective_lat"])
        details.append(dict(r,old_admin_dong_id=a.admin_dong_id,new_admin_dong_id=new))
        for c,v in dict(effective_lat=r["effective_lat"],effective_lon=r["effective_lon"],
                        admin_dong_id=new,spatial_status="UNIQUE_INTERIOR",
                        assignment_method="PRIMARY_STRICT_INTERIOR",
                        resolution_status="CORRECTED_POLICY_SEOUL_TAIMS",
                        resolution_evidence=POLICY).items():
            corrected.at[i,c]=v
        corrected.at[i,"candidate_admin_dong_ids"]=[new]
    return corrected,pd.DataFrame(details)


def count_groups(s):
    assigned=s[s.assignment_status.eq("ASSIGNED")].groupby(["admin_dong_id","dataset","source_group"]).size()
    observed=s[s.included_in_observed_count].groupby(["admin_dong_id","dataset","source_group"]).size()
    return assigned,observed


def aggregate_counts(counts,old,new):
    keys=["admin_dong_id","dataset","source_group"]
    if counts.duplicated(keys).any(): raise ValueError("Duplicate aggregate key")
    out=counts.set_index(keys).copy()
    olda,oldo=count_groups(old);newa,newo=count_groups(new)
    rail=out.index.get_level_values("dataset")=="subway_station_master"
    if not (set(olda.index)|set(oldo.index)|set(newa.index)|set(newo.index)).issubset(set(out.index)):
        raise ValueError("Missing aggregate group")
    for c,before,after in (("assigned_record_count",olda,newa),("observed_count",oldo,newo)):
        if not out.loc[rail,c].eq(before.reindex(out.index[rail],fill_value=0)).all():
            raise ValueError("Prior subway aggregate mismatch")
        out.loc[rail,c]=after.reindex(out.index[rail],fill_value=0).to_numpy()
        if out[c].sum()!=counts[c].sum(): raise ValueError("Aggregate total changed")
    result=out.reset_index()
    delta=result.merge(counts,on=keys,suffixes=("_after","_before"),validate="1:1")
    delta=delta[delta.observed_count_after.ne(delta.observed_count_before)].copy()
    delta["observed_delta"]=delta.observed_count_after-delta.observed_count_before
    return result,delta


def run(stations,lines,declarations,station_raw,reference,boundary,spatial,out,lookup_factory=make_lookup):
    if out.exists(): raise FileExistsError("Choose a new run directory")
    paths=dict(stations=stations,lines=lines,declarations=declarations,station_raw=station_raw,
               reference=reference,boundary=boundary,
               assignment=spatial/"facility_admin_dong_assignment.parquet",
               counts=spatial/"admin_dong_observed_record_counts.parquet",
               prior_report=spatial/"bus_coordinate_policy_validation_report.json")
    hashes={k:sha(p) for k,p in paths.items()}
    if hashes["reference"]!=REFERENCE_SHA: raise ValueError("TAIMS reference file hash differs")
    previous=json.loads(paths["prior_report"].read_text(encoding="utf-8-sig"))
    if previous["status"]!="STAGING_VALIDATED" or previous["input_sha256"]["boundary"]!=hashes["boundary"]:
        raise ValueError("Prior output/boundary mismatch")
    for k in ("assignment","counts"):
        if previous["output_sha256"][paths[k].name]!=hashes[k]:
            raise ValueError("Prior spatial output hash mismatch")
    s,l,d=[pd.read_parquet(paths[k]) for k in ("stations","lines","declarations")]
    if set(s.source_version)!={"sha256:"+hashes["station_raw"]}:
        raise ValueError("Raw source hash mismatch")
    raw=pd.read_excel(station_raw,dtype={"역 번호":str})
    ref=pd.read_csv(reference,dtype={"외구간_역_수":str})
    plan=correction_plan(s,ref,raw)
    src=pq.ParquetFile(paths["assignment"])
    old=pd.read_parquet(paths["assignment"],filters=[("dataset","=","subway_station_master")])
    _,_,baseline=review(s,l,d,old)
    new,corrected=patch_spatial(old,plan,lookup_factory(pd.read_parquet(boundary)))
    relation,audit,stats=review(s,l,d,new)
    counts,delta=aggregate_counts(pd.read_parquet(paths["counts"]),old,new)
    if int(counts.observed_count.sum())!=previous["observed_count_records"]:
        raise ValueError("Prior observed total mismatch")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".rail_policy_") as tmp:
        folder=Path(tmp)
        replacement=new.set_index("handled_record_id")
        seen=set(); total=0; correction_keys=set(corrected.station_key)
        # Preserve original schema, raw coordinates and all non-subway rows.
        with pq.ParquetWriter(folder/paths["assignment"].name,src.schema_arrow,compression="zstd") as writer:
            for batch in src.iter_batches(batch_size=20000):
                rows=batch.to_pylist()
                for i,r in enumerate(rows):
                    total+=1
                    if r["dataset"]=="subway_station_master" and r["handled_record_id"] in correction_keys:
                        key=r["handled_record_id"]
                        if key in seen: raise ValueError("Duplicate corrected station")
                        seen.add(key)
                        for c in ("effective_lon","effective_lat","admin_dong_id","spatial_status","assignment_method",
                                  "resolution_status","resolution_evidence","candidate_admin_dong_ids"):
                            r[c]=replacement.at[key,c]
                writer.write_table(pa.Table.from_pylist(rows,schema=src.schema_arrow))
        if total!=previous["total_records"] or seen!=set(corrected.station_key):
            raise ValueError("Assignment row reconciliation failed")
        actual=pd.read_parquet(folder/paths["assignment"].name,filters=[("dataset","=","subway_station_master")])
        pd.testing.assert_frame_equal(actual,new,check_dtype=False)
        counts.to_parquet(folder/paths["counts"].name,index=False)
        corrected.to_parquet(folder/"subway_station_coordinate_corrections.parquet",index=False)
        corrected.to_csv(folder/"subway_station_coordinate_corrections.csv",index=False,encoding="utf-8-sig")
        delta.to_csv(folder/"subway_admin_dong_count_delta.csv",index=False,encoding="utf-8-sig")
        relation.to_parquet(folder/"subway_transfer_relation_candidate.parquet",index=False)
        audit.to_parquet(folder/"subway_transfer_declaration_review.parquet",index=False)
        audit[audit.review_status.ne("RECIPROCAL_CANDIDATE")].to_csv(folder/"subway_transfer_exception_review.csv",index=False,encoding="utf-8-sig")
        if any(sha(p)!=hashes[k] for k,p in paths.items()): raise ValueError("Input changed")
        report=dict(status="STAGING_VALIDATED",service_approval="PENDING",policy=POLICY,
                    reference_url=REFERENCE_URL,reference_download_date="2026-12-23",
                    coordinate_corrections_applied=len(corrected),
                    reassigned_admin_dong=int(corrected.old_admin_dong_id.ne(corrected.new_admin_dong_id).sum()),
                    aggregation_groups_changed=len(delta),total_records=total,
                    observed_count_records=int(counts.observed_count.sum()),
                    original_coordinates_preserved=True,
                    before=baseline,after=stats,input_sha256=hashes,
                    output_sha256={p.name:sha(p) for p in folder.iterdir()},
                    limitations=["Reference points are TAIMS station representative coordinates, not surveyed entrances.",
                                 "Only verified Line 6 displacement 2615–2648 repaired; other disagreements stay pending.",
                                 "All routing_eligible remain false; no travel time or physical connection inferred."])
        (folder/"subway_coordinate_policy_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("stations","lines","declarations","station-raw","reference","boundary","spatial","out"):
        p.add_argument("--"+k,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))


if __name__=="__main__": main()
