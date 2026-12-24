"""#98 STEP 5: final load-ready amenity count features and quality audit.

No database writes, score calculation, new deduplication or spatial assignment.
"""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import pandas as pd

KEY="admin_dong_id"
CAT="service_category_code"
CODES=("ACADEMY","BOOKSTORE","CAFE","CONVENIENCE","CULTURE","ENTERTAINMENT","FITNESS","FUEL",
       "GROCERY","HOSPITAL","LAUNDRY","PET_SUPPLIES","PHARMACY","RESTAURANT","SHOPPING","STUDY","VET")
VERSIONS=["region_code_version","boundary_version"]
QUALITY=["service_category_name","observed_count","feature_count_candidate","unresolved_duplicate_count",
         "observation_status","source_presence_status","source_coverage_verified",
         "boundary_area_km2","area_quality_status","observed_density_per_km2"]


def need(ok,message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def compare(a,b,message):
    # Align keys, normalize dtype only; missingness remains significant.
    try:
        pd.testing.assert_series_equal(a.sort_index(),b.sort_index(),check_dtype=False,check_names=False,
                                      check_exact=True)
    except AssertionError as e:
        raise ValueError(message) from e


def build_tables(wide,long):
    need(len(wide)==427 and wide[KEY].is_unique and wide[KEY].notna().all(),"427 unique dongs required")
    need(wide[KEY].str.fullmatch(r"11\d{8}").all(),"Invalid Seoul dong code")
    need(len(long)==7259 and not long.duplicated([KEY,CAT]).any(),"Incomplete/duplicate long grid")
    need(set(long[KEY])==set(wide[KEY]) and set(long[CAT])==set(CODES),"Dong/category mismatch")
    need(long.groupby(KEY)[CAT].nunique().eq(17).all(),"Not all 17 features in each dong")
    need(long.observed_count.notna().all() and long.unresolved_duplicate_count.notna().all() and
         (long.observed_count>=0).all() and (long.unresolved_duplicate_count>=0).all() and
         (long.unresolved_duplicate_count<=long.observed_count).all(),"Invalid facility counts")
    need(not long.source_coverage_verified.isna().any() and not long.source_coverage_verified.any(),"Unexpected source coverage policy")
    unknown=long.observed_count.eq(0)&~long.source_presence_status.eq("ALL_EXPECTED_SOURCES_HAVE_ROWS")
    need(long.feature_count_candidate.isna().eq(unknown).all(),"Unexpected NULL policy")
    need(long.loc[~unknown,"feature_count_candidate"].eq(long.loc[~unknown,"observed_count"]).all(),"Candidate changed observed counts")
    idx=wide.set_index(KEY)
    for code in CODES:
        group=long.loc[long[CAT].eq(code)].set_index(KEY)
        for lc,wc in (("observed_count","count"),("feature_count_candidate","count_candidate"),
                      ("unresolved_duplicate_count","unresolved_count"),
                      ("observation_status","observation_status"),("source_presence_status","source_presence_status")):
            compare(group[lc],idx[code.lower()+"_"+wc],"Wide/long discrepancy: "+code+" "+lc)
        for ver in VERSIONS:
            compare(group[ver],idx[ver],"Version mismatch "+ver)
    observed=long.groupby(KEY).observed_count.sum()
    unresolved=long.groupby(KEY).unresolved_duplicate_count.sum()
    compare(observed,idx.total_amenity_observed_count,"Dong totals mismatch")
    compare(unresolved,idx.total_amenity_unresolved_count,"Dong unresolved mismatch")
    features=wide[[KEY,*VERSIONS]].copy()
    for code in CODES:
        features[code.lower()+"_count"]=wide[code.lower()+"_count_candidate"].astype("Int64")
    features["available_category_count"]=features[[c.lower()+"_count" for c in CODES]].notna().sum(axis=1)
    features["missing_category_count"]=17-features.available_category_count
    quality=long[[KEY,CAT,*VERSIONS,*QUALITY]].copy().rename(columns={"feature_count_candidate":"feature_count",
          "observed_density_per_km2":"reference_density_per_km2"})
    quality["feature_count"]=quality.feature_count.astype("Int64")
    quality["observed_count"]=quality.observed_count.astype("int64")
    quality["unresolved_duplicate_count"]=quality.unresolved_duplicate_count.astype("int64")
    for col in ["boundary_area_km2","reference_density_per_km2"]:
        quality[col]=quality[col].astype("Float64")
    features=features.sort_values(KEY).reset_index(drop=True)
    quality=quality.sort_values([KEY,CAT]).reset_index(drop=True)
    need(int(features.missing_category_count.sum())==int(quality.feature_count.isna().sum()),"NULL count mismatch")
    need(int(features[[c.lower()+"_count" for c in CODES]].sum().sum())==int(quality.observed_count.sum()),"Final sum changed")
    return features,quality


def schema_rows(features,quality):
    rows=[]
    for name,df,pk in (("amenity_dong_features",features,[KEY]),("amenity_dong_feature_quality",quality,[KEY,CAT])):
        for col in df.columns:
            if col in ("boundary_area_km2","reference_density_per_km2"):
                typ="DOUBLE PRECISION"
            elif pd.api.types.is_bool_dtype(df[col]):
                typ="BOOLEAN"
            elif pd.api.types.is_integer_dtype(df[col]):
                typ="INTEGER"
            elif col==KEY:
                typ="VARCHAR(10)"
            else:
                typ="TEXT"
            nullable=(name=="amenity_dong_features" and col in [c.lower()+"_count" for c in CODES]) or col in (
                    "feature_count","boundary_area_km2","reference_density_per_km2")
            need(nullable or df[col].notna().all(),"Unexpected schema null: "+col)
            meaning={
                KEY:"MOIS 행정동 코드 (행정동 마스터 연결 키)",
                CAT:"서비스 시설 유형 코드",
                "region_code_version":"행정동 코드 기준 버전",
                "boundary_version":"행정동 경계 기준 버전",
                "available_category_count":"NULL이 아닌 추천 입력 시설 유형 수",
                "missing_category_count":"추천 입력이 NULL인 시설 유형 수",
                "feature_count":"추천용 관측 시설 수, 근거 부족 0은 NULL",
                "observed_count":"원천 관측 기준 집계 수(0 포함)",
                "unresolved_duplicate_count":"기존 중복 미확정 포함 레코드 수",
                "observation_status":"관측/0값 처리 상태",
                "source_presence_status":"예상 원천의 행정동 내 레코드 존재 상태",
                "source_coverage_verified":"원천 완전성 검증 여부(현재 false)",
                "boundary_area_km2":"경계 스냅샷으로 계산한 참고 면적(km²)",
                "area_quality_status":"경계 면적 품질 상태",
                "reference_density_per_km2":"참고용 시설 밀도. 추천 점수 입력 제외",
                "service_category_name":"서비스 시설 유형명",
            }.get(col,"추천용 관측 시설 수, 정보 불충분 0은 NULL")
            rows.append(dict(table_name=name,column_name=col,postgresql_type=typ,
                             nullable=nullable,primary_key=col in pk,description=meaning))
    return pd.DataFrame(rows)


def run(previous,classified_run,out):
    need(not out.exists(),"Output exists; choose a new run")
    paths={"step4_report":previous/"amenity_step4_validation_report.json",
           "wide":previous/"amenity_admin_dong_features.parquet",
           "long":previous/"amenity_admin_dong_features_long.parquet",
           "step3_report":classified_run/"amenity_step3_validation_report.json",
           "classified":classified_run/"amenity_service_classified_master.parquet"}
    hashes={k:sha(p) for k,p in paths.items()}
    r4=json.loads(paths["step4_report"].read_text(encoding="utf-8-sig"))
    r3=json.loads(paths["step3_report"].read_text(encoding="utf-8-sig"))
    need(r4["status"]=="AMENITY_STEP4_FEATURES_VALIDATED" and r3["status"]=="AMENITY_STEP3_CLASSIFICATION_VALIDATED","Unexpected upstream status")
    for k in ("wide","long"):
        need(hashes[k]==r4["output_sha256"][paths[k].name],"Step4 file hash mismatch: "+k)
    need(hashes["step3_report"]==r4["input_sha256"]["prior_report"],"Step3 report version mismatch")
    need(hashes["classified"]==r4["input_sha256"]["classified"]==r3["output_sha256"][paths["classified"].name],"Classified input version mismatch")
    w=pd.read_parquet(paths["wide"]);l=pd.read_parquet(paths["long"])
    f,q=build_tables(w,l)
    # Independent replay from classified facility records, not just comparing reports.
    m=pd.read_parquet(paths["classified"],columns=["handled_record_id",KEY,CAT,"included_in_service_count",
                   "included_in_primary_count","included_in_observed_count","service_count_unresolved_duplicate","canonical_facility_id_step2c"])
    need(len(m)==r3["original_records"] and m.handled_record_id.is_unique,"Original record coverage mismatch")
    need(m.included_in_service_count.notna().all(),"NULL service count flag")
    selected=m.loc[m.included_in_service_count]
    need(selected[KEY].notna().all() and selected[CAT].notna().all(),"Counted facility missing key")
    need(selected.included_in_primary_count.all() and selected.included_in_observed_count.all(),"Prior inclusion policy changed")
    need(selected.canonical_facility_id_step2c.notna().all() and selected.canonical_facility_id_step2c.is_unique,"Repeated canonical identifiers")
    actual=selected.groupby([KEY,CAT]).agg(observed_count=("handled_record_id","size"),
             unresolved_duplicate_count=("service_count_unresolved_duplicate","sum"))
    expected=q.set_index([KEY,CAT])
    need(set(actual.index).issubset(set(expected.index)),"Unexpected counted dong/type")
    actual=actual.reindex(expected.index,fill_value=0)
    for col in actual.columns:
        compare(actual[col],expected[col],"Independent source aggregation mismatch: "+col)
    need(len(selected)==r3["service_count"]==r4["aggregated_service_count"]==int(q.observed_count.sum()),"Service count drift")
    need(int(q.unresolved_duplicate_count.sum())==r4["unresolved_count"],"Unresolved count drift")
    need(int(q.feature_count.isna().sum())==r4["unknown_zero_cells"],"NULL count drift")
    schema=schema_rows(f,q)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".amenity_final_") as tmp:
        folder=Path(tmp)
        f.to_parquet(folder/"amenity_dong_features.parquet",index=False)
        q.to_parquet(folder/"amenity_dong_feature_quality.parquet",index=False)
        schema.to_csv(folder/"amenity_final_schema.csv",index=False,encoding="utf-8-sig")
        f.to_csv(folder/"amenity_dong_features.csv",index=False,encoding="utf-8-sig")
        for name,df in (("amenity_dong_features",f),("amenity_dong_feature_quality",q)):
            pd.testing.assert_frame_equal(df,pd.read_parquet(folder/(name+".parquet")))
        policy={
            "join_key":KEY,"feature_columns":[c.lower()+"_count" for c in CODES],
            "count_semantics":"observed dedup-policy facility counts; uncertain duplicate records retained",
            "null_policy":"Do not fill unknown with zero. Distinguish unknown from observed zero, skip/fallback or explicitly handle unavailable values in the recommendation engine.",
            "density_policy":"Excluded from recommendation inputs; reference only in quality table.",
            "normalization_policy":"Raw counts, not scores. Weighting/normalization and missing-value comparison are implemented by recommendation owner.",
            "database_policy":"Logical schema / load-ready files only. Confirm names, constraints and actual DB loader with DB owner. No database writes."
        }
        (folder/"amenity_feature_policy.json").write_text(json.dumps(policy,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        need(all(sha(p)==hashes[k] for k,p in paths.items()),"Input files changed")
        report=dict(status="AMENITY_FINAL_HANDLING_VALIDATED",service_approval="DATA_HANDLING_COMPLETE_PENDING_DB_AND_ENGINE_INTEGRATION",
                    admin_dong_count=len(f),category_count=len(CODES),quality_rows=len(q),original_records=len(m),
                    counted_facilities=len(selected),unresolved_retained=int(q.unresolved_duplicate_count.sum()),
                    observed_zero_cells=int(q.observed_count.eq(0).sum()),null_count_cells=int(q.feature_count.isna().sum()),
                    source_coverage_verified=False,density_used_for_recommendation=False,count_policy_changes=0,
                    independent_source_aggregation_passed=True,parquet_roundtrip_passed=True,
                    db_writes=0,physical_deletions=0,input_sha256=hashes,
                    output_sha256={p.name:sha(p) for p in folder.iterdir()},policy=policy)
        (folder/"amenity_final_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("previous","classified-run","out"):
        p.add_argument("--"+name,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
