"""DH039 dual-snapshot review: preserve coordinates, allow explicit conservative SGIS fallback."""
import argparse
from collections import Counter
import csv
import io
import json
from pathlib import Path, PurePosixPath
import tempfile
import zipfile

from .diagnose import classify, read_boundaries, sha
from .repair import address_scope, kr_coordinate, numeric, key

POLICY = "DH039_DUAL_BOUNDARY_V1"
SGIS_DATE = "20250630"
MAX_DISTANCE_M = 10.0
MIN_OVERLAP = .95
SOURCE_CODE_MAX_DISTANCE_M = 30.0
RESOLVED_FALLBACK = "ASSIGNED_SGIS_FALLBACK"
EXCLUDED = "OUTSIDE_BOTH_BOUNDARY_COORDINATES"

def read_sgis(path):
    import shapefile
    import shapely
    from shapely.geometry import shape
    from shapely.ops import transform
    from pyproj import CRS, Transformer
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        shp = [n for n in names if PurePosixPath(n).name == "bnd_dong_11_2025_2Q.shp"]
        if len(shp) != 1:
            raise ValueError("Expected one SGIS Seoul 2025 Q2 shapefile")
        base = shp[0][:-4]
        with shapefile.Reader(shp=io.BytesIO(z.read(base+".shp")),
                              shx=io.BytesIO(z.read(base+".shx")),
                              dbf=io.BytesIO(z.read(base+".dbf")), encoding="utf-8") as r:
            crs = CRS.from_wkt(z.read(base+".prj").decode("utf-8-sig"))
            if crs.to_epsg() != 5179:
                raise ValueError("Unexpected SGIS CRS (expected EPSG:5179)")
            t = Transformer.from_crs(crs, 4326, always_xy=True)
            records = [rr.as_dict() for rr in r.records()]
            codes = [str(rr["ADM_CD"]) for rr in records]
            if len(codes) != len(set(codes)) or any(
                len(c)!=8 or not c.isdigit() or not c.startswith("11") for c in codes
            ) or {str(rr["BASE_DATE"]) for rr in records}!={SGIS_DATE}:
                raise ValueError("Unexpected SGIS Seoul codes or date")
            geoms = [transform(t.transform, shape(s.__geo_interface__)) for s in r.shapes()]
    if not geoms or any(g.is_empty or not g.is_valid or g.geom_type not in ("Polygon","MultiPolygon") for g in geoms):
        raise ValueError("Invalid SGIS geometry")
    return codes, geoms, shapely.STRtree(geoms)

def load_crosswalk(path, admin_codes, sgis_codes, release):
    import pyarrow.parquet as pq
    rows = pq.read_table(path).to_pylist()
    grouped = {}
    for r in rows:
        grouped.setdefault(r["sgis_code"], []).append(r)
    if set(grouped) != set(sgis_codes):
        raise ValueError("Crosswalk does not cover exact SGIS snapshot")
    result = {}
    for c,records in grouped.items():
        # One-to-many relations are valid source records but not eligible for fallback.
        if len(records) != 1:
            continue
        r = records[0]
        if (r["mapping_status"]=="MATCHED" and r["mapping_method"]=="OFFICIAL_CODE_RELATION"
                and r["sgis_code_version"]=="2025-06-30"
                and r["admin_code_version"]==release["admin_code_reference_date"]
                and r["admin_dong_id"] in admin_codes
                and r["candidate_admin_dong_id"] is None
                and r["overlap_share"] is not None and r["overlap_share"]>=MIN_OVERLAP):
            result[c]=r
    return result

def evaluate(row, primary_status, sgis_status, sgis_candidates, mapping, distances,
             accept_dual_coordinate_scope=False):
    """Return evidence and decision; no coordinate is shifted, and no uncertain mapping is forced."""
    result = dict(crosscheck_status="PENDING_OTHER", sgis_code=None, proposed_admin_dong_id=None,
                  nearest_primary_code=None, mapped_primary_distance_m=None,
                  mapping_overlap_share=None, source_admin_dong_code_raw=row.get("source_admin_dong_code_raw"), crosscheck_reason=None)
    def finish(status, reason):
        result.update(crosscheck_status=status,crosscheck_reason=reason)
        return result
    if primary_status=="INVALID_COORDINATE" or sgis_status=="INVALID_COORDINATE":
        return finish("PENDING_INVALID_COORDINATE","Missing or invalid source coordinate")
    if primary_status!="NO_COVER":
        return finish("PENDING_OTHER","Primary is not a simple no-cover exception")
    if distances:
        ordered=sorted((v,k) for k,v in distances.items())
        result["nearest_primary_code"]=ordered[0][1]
    if sgis_status=="NO_COVER":
        if address_scope(row) in ("SEOUL","CONFLICT") or row.get("scope_status")=="SOURCE_SEOUL":
            return finish("PENDING_SEOUL_ADDRESS","Source Seoul address conflicts with both snapshots")
        return finish(EXCLUDED if accept_dual_coordinate_scope else "PENDING_DUAL_OUTSIDE",
                      "Coordinate outside both snapshots; not confirmation of facility address")
    if sgis_status!="UNIQUE_INTERIOR" or len(sgis_candidates)!=1:
        return finish("PENDING_SGIS_AMBIGUOUS","No unique strict SGIS interior")
    code=sgis_candidates[0]; result["sgis_code"]=code
    m=mapping.get(code)
    if not m:
        return finish("PENDING_CROSSWALK","Official code mapping not eligible")
    target=m["admin_dong_id"]
    result.update(proposed_admin_dong_id=target,mapping_overlap_share=m["overlap_share"],
                  mapped_primary_distance_m=distances.get(target))
    if address_scope(row)!="SEOUL":
        return finish("PENDING_SOURCE_ADDRESS","Explicit Seoul source address required for fallback")
    if (target not in distances or distances[target]>MAX_DISTANCE_M
            or result["nearest_primary_code"]!=target):
        # A separately retained source administrative code is stronger than
        # proximity alone. Accept only exact 8/10 digit agreement and <=30m.
        raw = str(row.get("source_admin_dong_code_raw") or "").strip()
        source_code = raw+"00" if len(raw)==8 and raw.isdigit() else raw
        if target in distances and distances[target]<=SOURCE_CODE_MAX_DISTANCE_M and source_code==target and len(source_code)==10:
            return finish(RESOLVED_FALLBACK,"Unique SGIS interior agrees with original source administrative code and Seoul address; mapped primary polygon within 30m")
        return finish("PENDING_BOUNDARY_CONFLICT","SGIS target differs from nearest primary polygon or exceeds 10m without source code agreement")
    return finish(RESOLVED_FALLBACK,"Unique SGIS interior, eligible official crosswalk, source Seoul address, same nearest primary code within 10m")

def run(boundary, sgis, crosswalk, repair, out, amenity=None, accept_dual_coordinate_scope=False):
    import pyarrow as pa
    import pyarrow.parquet as pq
    import shapely
    from shapely.ops import transform
    from pyproj import Transformer
    boundary,sgis,crosswalk,repair,out=map(Path,(boundary,sgis,crosswalk,repair,out))
    if out.exists(): raise FileExistsError(out)
    report_path=repair/"spatial_repair_validation_report.json"
    report=json.loads(report_path.read_text(encoding="utf-8-sig"))
    if report["status"]!="STAGING_VALIDATED" or report["input_sha256"]["boundary"]!=sha(boundary):
        raise ValueError("Repair run and boundary mismatch")
    for n,d in report["output_sha256"].items():
        if sha(repair/n)!=d: raise ValueError("Repair output hash mismatch: "+n)
    input_paths=[boundary,sgis,crosswalk]
    if amenity is not None:
        amenity=Path(amenity)
        if sha(amenity)!=report["input_sha256"]["amenity_facility_master"]:
            raise ValueError("Amenity source hash mismatch")
        input_paths.append(amenity)
    hashes={p.name:sha(p) for p in input_paths}
    codes,shapes,tree,release=read_boundaries(boundary)
    scodes,sgeoms,stree=read_sgis(sgis)
    mapping=load_crosswalk(crosswalk,set(codes),set(scodes),release)
    t=Transformer.from_crs(4326,5179,always_xy=True)
    projected={c:transform(t.transform,g) for c,g in zip(codes,shapes)}
    with (repair/"pending_review.csv").open(encoding="utf-8-sig",newline="") as f:
        fields=csv.DictReader(f)
        base_fields=fields.fieldnames
        pending={}
        for r in fields:
            if key(r) in pending: raise ValueError("Duplicate pending key")
            pending[key(r)]=r
    if len(pending)!=report["pending_records"]: raise ValueError("Pending count mismatch")
    if amenity is not None:
        ids={k[1] for k in pending if k[0]=="amenity_facility_master"}
        found=set()
        for batch in pq.ParquetFile(amenity).iter_batches(columns=["handled_record_id","source_admin_dong_code_raw","source_record_id"]):
            for r in batch.to_pylist():
                rid=r["handled_record_id"]
                if rid in ids:
                    src=pending[("amenity_facility_master",rid)]
                    if rid in found or src["source_record_id"]!=r["source_record_id"]:
                        raise ValueError("Amenity source key mismatch")
                    found.add(rid);src["source_admin_dong_code_raw"]=r["source_admin_dong_code_raw"]
        if found!=ids: raise ValueError("Missing amenity source key")
    source=repair/"facility_admin_dong_assignment.parquet"
    pf=pq.ParquetFile(source)
    decisions={}; base_pending_seen=set()
    for b in pf.iter_batches():
        for r in b.to_pylist():
            k=key(r)
            if k not in pending: continue
            if k in decisions or r["admin_dong_id"] is not None:
                raise ValueError("Invalid pending assignment")
            src=pending[k]
            if r["resolution_status"]!=src["resolution_status"] or (r["lon"],r["lat"])!=(numeric(src["original_lon"]),numeric(src["original_lat"])):
                raise ValueError("Pending review differs from assignment")
            x,y=r["effective_lon"],r["effective_lat"]
            if kr_coordinate(x,y):
                pstatus,_=classify(x,y,codes,shapes,tree)
                sstatus,scandidates=classify(x,y,scodes,sgeoms,stree)
                pt=shapely.Point(*t.transform(x,y))
                # Calculate distances to actual primary polygons, not an approximate angular conversion.
                distances={c:g.distance(pt) for c,g in projected.items()}
            else:
                pstatus=sstatus="INVALID_COORDINATE";scandidates=[];distances={}
            d=evaluate(src,pstatus,sstatus,scandidates,mapping,distances,accept_dual_coordinate_scope)
            d.update(primary_check_status=pstatus,sgis_check_status=sstatus)
            decisions[k]=d
    if set(decisions)!=set(pending): raise ValueError("Pending keys not reconciled")
    counts=Counter(d["crosscheck_status"] for d in decisions.values())
    extra_fields=[("assignment_method",pa.string()),("crosscheck_status",pa.string()),
                  ("sgis_code",pa.string()),("proposed_admin_dong_id",pa.string()),
                  ("nearest_primary_code",pa.string()),("mapped_primary_distance_m",pa.float64()),
                  ("mapping_overlap_share",pa.float64()),("source_admin_dong_code_raw",pa.string()),("crosscheck_reason",pa.string()),
                  ("primary_check_status",pa.string()),("sgis_check_status",pa.string())]
    schema=pf.schema_arrow
    for f,typ in extra_fields: schema=schema.append(pa.field(f,typ))
    schema=schema.with_metadata({**(schema.metadata or {}),b"dh039_crosscheck_policy":POLICY.encode(),
                                 b"dh039_sgis_snapshot":b"2025-06-30"})
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".crosscheck_",dir=out.parent) as temp:
        folder=Path(temp); dest=folder/source.name
        assigned,observed,groups,seen=Counter(),Counter(),set(),set()
        with pq.ParquetWriter(dest,schema,compression="zstd") as w:
            for b in pf.iter_batches():
                records=[]
                for r in b.to_pylist():
                    k=key(r)
                    if k in seen: raise ValueError("Duplicate assignment key")
                    seen.add(k)
                    r.update({f:None for f,_ in extra_fields})
                    r["assignment_method"]="PRIMARY_STRICT_INTERIOR" if r["admin_dong_id"] else "NONE"
                    if k in decisions:
                        d=decisions[k];r.update(d)
                        if d["crosscheck_status"]==RESOLVED_FALLBACK:
                            r.update(admin_dong_id=d["proposed_admin_dong_id"],
                                     assignment_status="ASSIGNED",included_in_observed_count=True,
                                     resolution_status=RESOLVED_FALLBACK,
                                     assignment_method="SGIS_FALLBACK",review_reason=None,
                                     resolution_evidence=d["crosscheck_reason"])
                        elif d["crosscheck_status"]==EXCLUDED:
                            r.update(resolution_status=EXCLUDED,review_reason=EXCLUDED,
                                     resolution_evidence=d["crosscheck_reason"])
                    group=(r["dataset"],r["source_group"]);groups.add(group)
                    if r["admin_dong_id"]:
                        ck=(r["admin_dong_id"],*group);assigned[ck]+=1
                        observed[ck]+=int(r["included_in_observed_count"])
                    records.append(r)
                w.write_table(pa.Table.from_pylist(records,schema=schema))
        counts_path=folder/"admin_dong_observed_record_counts.parquet"
        cs=pq.ParquetFile(repair/counts_path.name).schema_arrow
        cs=cs.with_metadata({**(cs.metadata or {}),b"dh039_crosscheck_policy":POLICY.encode()})
        pq.write_table(pa.Table.from_pylist([
            dict(admin_dong_id=c,dataset=g[0],source_group=g[1],assigned_record_count=assigned[(c,*g)],
                 observed_count=observed[(c,*g)]) for c in sorted(codes) for g in sorted(groups)],schema=cs),counts_path)
        fields=list(base_fields)+[f for f,_ in extra_fields if f not in base_fields]
        with (folder/"crosscheck_review.csv").open("w",encoding="utf-8-sig",newline="") as a, (folder/"pending_review.csv").open("w",encoding="utf-8-sig",newline="") as b:
            wa,wb=(csv.DictWriter(f,fieldnames=fields,extrasaction="ignore") for f in (a,b))
            wa.writeheader(); wb.writeheader()
            for k,r in pending.items():
                d=decisions[k]; row={**r,**d};wa.writerow(row)
                if d["crosscheck_status"] not in (RESOLVED_FALLBACK,EXCLUDED): wb.writerow(row)
        # Verify persisted policy and counts independently.
        ca,co=Counter(),Counter(); check_fallback=set()
        for b in pq.ParquetFile(dest).iter_batches():
            for r in b.to_pylist():
                k=key(r);code=r["admin_dong_id"]
                if r["assignment_method"]=="SGIS_FALLBACK":
                    d=decisions[k]
                    if d["crosscheck_status"]!=RESOLVED_FALLBACK or code!=d["proposed_admin_dong_id"] or r["spatial_status"]!="NO_COVER" or not r["included_in_observed_count"]:
                        raise ValueError("Invalid fallback in output")
                    check_fallback.add(k)
                elif code is not None and r["spatial_status"]!="UNIQUE_INTERIOR":
                    raise ValueError("Invalid primary assignment")
                if code:
                    if code not in codes or r["assignment_status"]!="ASSIGNED": raise ValueError("Invalid code")
                    ck=(code,r["dataset"],r["source_group"]);ca[ck]+=1;co[ck]+=int(r["included_in_observed_count"])
                elif r["included_in_observed_count"] or r["assignment_status"]!="UNASSIGNED": raise ValueError("Invalid exclusion")
        if ca!=assigned or co!=observed or len(check_fallback)!=counts[RESOLVED_FALLBACK]:
            raise ValueError("Readback assignment mismatch")
        saved=pq.read_table(counts_path).to_pylist()
        if len(saved)!=len(codes)*len(groups) or any(
            (r["assigned_record_count"],r["observed_count"])!=(ca[(r["admin_dong_id"],r["dataset"],r["source_group"])],
            co[(r["admin_dong_id"],r["dataset"],r["source_group"])]) for r in saved):
            raise ValueError("Count readback mismatch")
        total=len(seen);nassigned=sum(assigned.values())
        excluded=report["excluded_records"]+counts[EXCLUDED]
        remaining=len(pending)-counts[RESOLVED_FALLBACK]-counts[EXCLUDED]
        if total!=report["total_records"] or total!=nassigned+excluded+remaining or pq.ParquetFile(dest).metadata.num_rows!=total:
            raise ValueError("Total reconciliation failed")
        if hashes!={p.name:sha(p) for p in input_paths}: raise ValueError("Input changed")
        for n,d in report["output_sha256"].items():
            if sha(repair/n)!=d: raise ValueError("Repair output changed")
        result=dict(status="STAGING_VALIDATED",service_eligibility="PENDING",
                    pr_data_quality_gate="PASS" if remaining==0 else "PENDING_REVIEW",
                    policy_version=POLICY, total_records=total,original_pending=len(pending),
                    assigned_records=nassigned,observed_count_records=sum(observed.values()),
                    excluded_records=excluded,pending_records=remaining,crosscheck_counts=dict(counts),
                    dual_coordinate_scope_accepted=accept_dual_coordinate_scope,
                    sgis_snapshot="2025-06-30",primary_boundary_release=release,
                    fallback_max_distance_m=MAX_DISTANCE_M,source_code_fallback_max_distance_m=SOURCE_CODE_MAX_DISTANCE_M,min_mapping_overlap_share=MIN_OVERLAP,
                    input_sha256=hashes,repair_report_sha256=sha(report_path),
                    output_sha256={p.name:sha(p) for p in folder.iterdir()},
                    limitations=["Outside both means recorded coordinate only, not verified outside address.",
                                 "SGIS fallback does not change original or effective coordinates; primary spatial status remains NO_COVER.",
                                 "SGIS snapshot is older than adopted GEMD; code mapping legal effective date is unverified.",
                                 "Service approval and physical-facility deduplication remain separate."])
        (folder/"spatial_crosscheck_validation_report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists(): raise FileExistsError(out)
        folder.rename(out)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("boundary","sgis","crosswalk","repair","out"):
        p.add_argument("--"+arg,required=True,type=Path)
    p.add_argument("--amenity",type=Path,help="Original amenity master, verified against repair input hash, to validate source administrative code")
    p.add_argument("--accept-dual-coordinate-scope",action="store_true")
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
