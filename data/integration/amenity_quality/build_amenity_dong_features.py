"""#98 STEP 4: observed amenity features for the 427-dong boundary snapshot."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import math
import pandas as pd
import pyarrow.parquet as pq

# Same versions used by DH-039 spatial crosscheck (not new assignments).
BOUNDARY_SHA="a0b0dae4c0c989519afebd10d457a87f3f9d20b0be282f88333ef42ee8d9303e"
MAPPING_SHA="074d590cc41530af275eb1f29d22163dbd75dacd4541c097b6029fc4045eb469"
CATEGORIES={
    "STUDY":("공부",("stores","culture_library")),
    "VET":("동물병원",("stores",)),
    "PET_SUPPLIES":("반려동물용품",("stores",)),
    "GROCERY":("마트, 식료품점",("stores",)),
    "HOSPITAL":("병원",("hospitals",)),
    "BOOKSTORE":("서점",("stores",)),
    "LAUNDRY":("세탁",("stores",)),
    "SHOPPING":("쇼핑",("stores",)),
    "PHARMACY":("약국",("pharmacies",)),
    "ENTERTAINMENT":("오락",("stores",)),
    "FITNESS":("운동",("stores",)),
    "RESTAURANT":("음식점",("stores",)),
    "FUEL":("주유소",("stores",)),
    "CONVENIENCE":("편의점",("stores",)),
    "ACADEMY":("학원",("stores",)),
    "CAFE":("카페",("stores",)),
    "CULTURE":("문화",("culture_artgallery","culture_hall","culture_museum","culture_performingplace")),
}


def need(ok,message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def read_areas(boundary,mapping):
    from shapely.wkb import loads
    from shapely.ops import transform
    from pyproj import CRS,Transformer
    meta=pq.read_metadata(boundary).metadata
    geo=json.loads(meta[b"geo"])
    crs=CRS.from_user_input(geo["columns"]["geometry"]["crs"])
    need(crs.to_epsg()==4326,"Unexpected boundary CRS")
    tx=Transformer.from_crs(crs,CRS.from_epsg(5179),always_xy=True)
    b=pd.read_parquet(boundary)
    m=pd.read_parquet(mapping,columns=["admin_dong_id","mapping_status","spatial_reason"])
    need(len(b)==427 and b.admin_dong_id.is_unique and b.admin_dong_id.notna().all(),"Invalid boundary code set")
    need(len(m)==427 and m.admin_dong_id.is_unique and m.mapping_status.eq("MATCHED").all()
         and set(b.admin_dong_id)==set(m.admin_dong_id),"Boundary/code map mismatch")
    need(b.admin_dong_id.str.fullmatch(r"11\d{8}").all(),"Unexpected admin dong code")
    b=b.merge(m,on="admin_dong_id",validate="one_to_one")
    areas=[];statuses=[]
    for r in b.itertuples(index=False):
        geom=loads(r.geometry)
        if geom.is_empty or not geom.is_valid or geom.geom_type not in ("Polygon","MultiPolygon"):
            areas.append(None);statuses.append("INVALID_GEOMETRY");continue
        projected=transform(tx.transform,geom)
        area=projected.area/1e6
        if not projected.is_valid or not math.isfinite(area) or area<=0:
            areas.append(None);statuses.append("INVALID_PROJECTED_AREA");continue
        areas.append(area)
        statuses.append("BOUNDARY_CONFLICT_FLAGGED" if pd.notna(r.spatial_reason)
                        else "NO_MAPPED_TOPOLOGY_CONFLICT_FLAG")
    b["boundary_area_km2"]=pd.array(areas,dtype="Float64")
    b["area_quality_status"]=statuses
    # A calculated individual polygon area is not verified official land area.
    return b[["admin_dong_id","region_code_version","boundary_version","spatial_reason","boundary_area_km2","area_quality_status"]]


def aggregate(service,areas):
    dongs=list(areas.admin_dong_id)
    need(len(dongs)==len(set(dongs)),"Duplicate dong identifiers")
    need(service.handled_record_id.is_unique,"Duplicate master identifiers")
    for col in ("included_in_service_count","included_in_primary_count","included_in_observed_count",
                "service_count_unresolved_duplicate"):
        need(service[col].notna().all(),"Null boolean: "+col)
    counts=service.loc[service.included_in_service_count].copy()
    need(counts.included_in_primary_count.all() and counts.included_in_observed_count.all(),"Prior count policy conflict")
    need(counts.canonical_facility_id_step2c.notna().all() and counts.canonical_facility_id_step2c.is_unique,"Repeated canonical record")
    raw=service.loc[service.included_in_observed_count]
    need(raw.admin_dong_id.notna().all() and set(raw.admin_dong_id).issubset(dongs),"Observed records outside dong universe")
    need(counts.admin_dong_id.notna().all() and set(counts.admin_dong_id).issubset(dongs),"Counted facility without recognized dong")
    need(counts.service_category_code.notna().all() and set(counts.service_category_code).issubset(CATEGORIES),"Unknown counted category")
    for code,(_,expected) in CATEGORIES.items():
        need(counts.loc[counts.service_category_code.eq(code),"source_dataset_id"].isin(expected).all(),
             "Unexpected count source for "+code)
    group=counts.groupby(["admin_dong_id","service_category_code"]).agg(
       observed_count=("handled_record_id","size"),
       unresolved_duplicate_count=("service_count_unresolved_duplicate","sum")).reset_index()
    index=pd.MultiIndex.from_product([dongs,list(CATEGORIES)],names=["admin_dong_id","service_category_code"])
    long=index.to_frame(index=False).merge(group,on=list(index.names),how="left",validate="one_to_one")
    for col in ("observed_count","unresolved_duplicate_count"):
        long[col]=long[col].fillna(0).astype("int64")
    long["service_category_name"]=long.service_category_code.map({k:v[0] for k,v in CATEGORIES.items()})
    source_rows=raw.groupby(["admin_dong_id","source_dataset_id"]).size().to_dict()
    present=[];expected_n=[];missing=[];source_state=[]
    for r in long.itertuples(index=False):
        expected=CATEGORIES[r.service_category_code][1]
        no=[s for s in expected if source_rows.get((r.admin_dong_id,s),0)==0]
        n=len(expected)-len(no)
        present.append(n);expected_n.append(len(expected));missing.append("|".join(no))
        source_state.append("ALL_EXPECTED_SOURCES_HAVE_ROWS" if not no else
                            ("SOME_EXPECTED_SOURCES_HAVE_ROWS" if n else "NO_EXPECTED_SOURCE_ROWS"))
    long["expected_source_count"]=expected_n
    long["source_presence_count"]=present
    long["sources_without_observed_rows"]=missing
    long["source_presence_status"]=source_state
    long["source_coverage_verified"]=False
    long["observation_status"]="COUNT_OBSERVED"
    zero=long.observed_count.eq(0)
    long.loc[zero&long.source_presence_status.eq("ALL_EXPECTED_SOURCES_HAVE_ROWS"),"observation_status"]="ZERO_OBSERVED_SOURCE_ROWS_PRESENT"
    long.loc[zero&long.source_presence_status.eq("SOME_EXPECTED_SOURCES_HAVE_ROWS"),"observation_status"]="ZERO_OBSERVED_PARTIAL_SOURCE_PRESENCE"
    long.loc[zero&long.source_presence_status.eq("NO_EXPECTED_SOURCE_ROWS"),"observation_status"]="ZERO_OBSERVED_NO_SOURCE_ROWS"
    # Raw zero is an observed count, NOT a verified statement that no physical facility exists.
    # Nullable candidate count avoids forcing unknown zero into a ranking formula.
    unknown_zero=zero&~long.source_presence_status.eq("ALL_EXPECTED_SOURCES_HAVE_ROWS")
    long["feature_count_candidate"]=long.observed_count.astype("Int64").mask(unknown_zero)
    long=long.merge(areas,on="admin_dong_id",validate="many_to_one")
    long["observed_density_per_km2"]=long.observed_count/long.boundary_area_km2
    long["density_feature_candidate_per_km2"]=long.feature_count_candidate/long.boundary_area_km2
    # Area for flagged topology is still an observed approximation; no certified
    # area or density is claimed. Candidate density is withheld on flagged boundaries.
    long["density_feature_candidate_per_km2"]=long.density_feature_candidate_per_km2.mask(
       long.area_quality_status.ne("NO_MAPPED_TOPOLOGY_CONFLICT_FLAG"))
    wide=areas.set_index("admin_dong_id").copy()
    for field,suffix in (("observed_count","count"),("feature_count_candidate","count_candidate"),
                         ("unresolved_duplicate_count","unresolved_count"),
                         ("observation_status","observation_status"),
                         ("source_presence_status","source_presence_status"),
                         ("observed_density_per_km2","density_per_km2"),
                         ("density_feature_candidate_per_km2","density_candidate_per_km2")):
        p=long.pivot(index="admin_dong_id",columns="service_category_code",values=field)
        p.columns=[f"{c.lower()}_{suffix}" for c in p.columns]
        wide=wide.join(p,validate="one_to_one")
    wide["total_amenity_observed_count"]=long.groupby("admin_dong_id").observed_count.sum()
    wide["total_amenity_unresolved_count"]=long.groupby("admin_dong_id").unresolved_duplicate_count.sum()
    wide["source_coverage_verified"]=False
    wide=wide.reset_index()
    need(len(long)==len(dongs)*len(CATEGORIES) and len(wide)==len(dongs),"Grid size mismatch")
    need(int(long.observed_count.sum())==len(counts)==int(wide.total_amenity_observed_count.sum()),"Count total mismatch")
    need(int(long.unresolved_duplicate_count.sum())==int(counts.service_count_unresolved_duplicate.sum()),"Unresolved count mismatch")
    need((long.unresolved_duplicate_count<=long.observed_count).all(),"Invalid unresolved count")
    need(not long.loc[unknown_zero.to_numpy(),"feature_count_candidate"].notna().any(),"Unknown zeros entered candidate count")
    return long,wide


def run(previous,region_run,out):
    need(not out.exists(),"Output exists; choose a new output folder")
    paths={"prior_report":previous/"amenity_step3_validation_report.json",
           "classified":previous/"amenity_service_classified_master.parquet",
           "boundary":region_run/"admin_region_boundary.parquet",
           "mapping":region_run/"sgis_admin_mapping.parquet"}
    hashes={k:sha(p) for k,p in paths.items()}
    prev=json.loads(paths["prior_report"].read_text(encoding="utf-8-sig"))
    need(prev["status"]=="AMENITY_STEP3_CLASSIFICATION_VALIDATED","Unexpected prior step")
    need(prev["expected_categories"]=={v[0]:k for k,v in CATEGORIES.items()},"Category mapping version mismatch")
    need(hashes["classified"]==prev["output_sha256"][paths["classified"].name],"Classified master hash mismatch")
    need(hashes["boundary"]==BOUNDARY_SHA and hashes["mapping"]==MAPPING_SHA,"Boundary or mapping version differs from DH-039 snapshot")
    cols=["handled_record_id","source_dataset_id","admin_dong_id","canonical_facility_id_step2c",
          "service_category_code","included_in_observed_count","included_in_primary_count",
          "included_in_service_count","service_count_unresolved_duplicate"]
    service=pd.read_parquet(paths["classified"],columns=cols)
    need(len(service)==prev["original_records"] and int(service.included_in_service_count.sum())==prev["service_count"],"Previous count mismatch")
    need(int(service.service_count_unresolved_duplicate.sum())==prev["unresolved_in_service_count"],"Previous unresolved count mismatch")
    areas=read_areas(paths["boundary"],paths["mapping"])
    long,wide=aggregate(service,areas)
    summary=long.groupby(["service_category_code","service_category_name"],dropna=False).agg(
       observed_count=("observed_count","sum"),unresolved_duplicate_count=("unresolved_duplicate_count","sum"),
       dongs_with_nonzero_count=("observed_count",lambda x:int(x.gt(0).sum())),
       dongs_with_zero_observed=("observed_count",lambda x:int(x.eq(0).sum())),
       dongs_with_unknown_zero=("feature_count_candidate",lambda x:int(x.isna().sum())),
       dongs_with_observed_density=("observed_density_per_km2","count"),
       dongs_with_density_candidate=("density_feature_candidate_per_km2","count")).reset_index()
    need((summary.dongs_with_nonzero_count+summary.dongs_with_zero_observed==427).all(),"Category coverage mismatch")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".amenity_step4_") as tmp:
        folder=Path(tmp)
        long.to_parquet(folder/"amenity_admin_dong_features_long.parquet",index=False)
        wide.to_parquet(folder/"amenity_admin_dong_features.parquet",index=False)
        wide.to_csv(folder/"amenity_admin_dong_features.csv",index=False,encoding="utf-8-sig")
        summary.to_csv(folder/"amenity_admin_dong_feature_summary.csv",index=False,encoding="utf-8-sig")
        areas.to_csv(folder/"amenity_admin_dong_area_audit.csv",index=False,encoding="utf-8-sig")
        need(all(sha(p)==hashes[k] for k,p in paths.items()),"Inputs changed")
        report=dict(status="AMENITY_STEP4_FEATURES_VALIDATED",service_approval="PENDING_FINAL_VALIDATION",
            admin_dong_count=len(wide),category_count=len(CATEGORIES),long_rows=len(long),
            previous_service_count=prev["service_count"],aggregated_service_count=int(long.observed_count.sum()),
            unresolved_count=int(long.unresolved_duplicate_count.sum()),
            zero_observed_cells=int(long.observed_count.eq(0).sum()),unknown_zero_cells=int(long.feature_count_candidate.isna().sum()),
            area_quality_counts=areas.area_quality_status.value_counts().to_dict(),area_epsg=5179,
            valid_approximate_area_dongs=int(areas.boundary_area_km2.notna().sum()),
            source_coverage_verified=False,count_policy_changes=0,physical_deletions=0,
            input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
            notes=["Observed counts include previously retained uncertain duplicate records.",
              "A zero is absence from counted records, not verified absence of actual facilities.",
              "Expected source presence is a proxy, not acquisition completeness. Unknown zero candidates are null.",
              "Area derived from adopted boundary snapshot, not official area. Flagged topology retains approximate observed density but null candidate density.",
              "Feature count candidates are not standardized ranking scores. Coverage and density policy need service approval."])
        (folder/"amenity_step4_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("previous","region-run","out"):
        p.add_argument("--"+name,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
