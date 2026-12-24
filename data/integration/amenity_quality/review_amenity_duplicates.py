"""#98 amenity STEP 2: conservative cross-source count suppression, not physical deletion."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unicodedata

import pandas as pd

MASTER_SHA = "4d22e9700da025c46659ceb9c15fb4ec83ada80b751babbd180c57612fed6b32"
CANDIDATE_SHA = "15e27911b499e754154cc42b4e1b7bd565d1a28565dbf5dd87e8f06db9e476ad"
ROAD = re.compile(r"^(서울특별시|서울시|서울)\s+([가-힣]+구)\s+([^\s,()]+(?:로|길|대로))\s+(\d+(?:-\d+)?)(?=$|[\s,(])")
FLOOR = re.compile(r"(지하|지상)?\s*(\d+)\s*층")
KEY = "handled_record_id"
EXCLUDE = "SUPPRESS_SECONDARY_COUNT_STRONG_MATCH"
PENDING = "RETAIN_PENDING_REVIEW"


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def norm_road(v):
    if pd.isna(v):
        return None
    match = ROAD.match(unicodedata.normalize("NFKC",str(v)).strip())
    return " ".join(("서울",*match.groups()[1:])) if match else None


def floor_value(v):
    if pd.isna(v):
        return None
    s = str(v).strip()
    if re.fullmatch(r"\d+",s):
        return int(s)
    if s in {"지","지하","B1","B01"}:
        return -1
    return None


def floor_address(v):
    if pd.isna(v):
        return None
    vals = {(-1 if p=="지하" else 1)*int(n) for p,n in FLOOR.findall(str(v))}
    return next(iter(vals)) if len(vals)==1 else None


def present(v):
    return pd.notna(v) and bool(str(v).strip())


def review(master, candidates, spatial):
    need(master[KEY].is_unique and spatial[KEY].is_unique and candidates[KEY].is_unique,
         "Duplicate primary key")
    need(set(master[KEY])==set(spatial[KEY]),"Master/spatial key coverage mismatch")
    m=master.set_index(KEY)
    sp=spatial.set_index(KEY)
    left,right=candidates.left_facility_key,candidates.right_facility_key
    need(left.ne(right).all() and set(left).union(right).issubset(m.index),"Invalid pair keys")
    need(len(set(tuple(sorted((a,b))) for a,b in zip(left,right)))==len(candidates),"Duplicate pair")
    need(left.map(m.source_dataset_id).eq(candidates.left_source).all()
         and right.map(m.source_dataset_id).eq(candidates.right_source).all(),"Pair source mismatch")
    degrees=pd.concat([left,right]).value_counts()
    decisions=[]
    for r in candidates.itertuples(index=False):
        sources={r.left_source,r.right_source}
        cross=sources in ({"stores","hospitals"},{"stores","pharmacies"})
        reasons=[]
        secondary,primary=None,None
        ra,rb=None,None
        fl,fr=None,None
        same_dong=False
        unique=(degrees[r.left_facility_key]==1 and degrees[r.right_facility_key]==1)
        if cross:
            secondary,primary=(r.left_facility_key,r.right_facility_key) if r.left_source=="stores" else (r.right_facility_key,r.left_facility_key)
            x,y=m.loc[secondary],m.loc[primary]
            ra,rb=norm_road(x.road_address),norm_road(y.address)
            fl,fr=floor_value(x.floor_raw),floor_address(y.address)
            left_dong,right_dong=sp.at[secondary,"admin_dong_id"],sp.at[primary,"admin_dong_id"]
            same_dong=present(left_dong) and present(right_dong) and left_dong==right_dong
            if x.count_policy!="SECONDARY_HEALTH_REVIEW": reasons.append("NOT_SECONDARY_HEALTH")
            if not present(x.facility_name) or x.facility_name!=y.facility_name: reasons.append("RAW_NAME_DIFFERENCE")
            if not present(x.category_code) or x.category_code!=y.category_code: reasons.append("CATEGORY_DIFFERENCE")
            if ra is None or ra!=rb: reasons.append("ROAD_BUILDING_MISMATCH_OR_MISSING")
            if fl is not None and fr is not None and fl!=fr: reasons.append("EXPLICIT_FLOOR_CONFLICT")
            if present(x.branch_name) or present(y.branch_name): reasons.append("BRANCH_REVIEW")
            if not same_dong: reasons.append("ADMIN_DONG_MISMATCH_OR_MISSING")
            if not (bool(sp.at[secondary,"included_in_observed_count"]) and bool(sp.at[primary,"included_in_observed_count"])):
                reasons.append("NOT_BOTH_OBSERVED")
            if not (pd.notna(r.distance_m) and 0<=r.distance_m<=5): reasons.append("DISTANCE_OVER_5M_OR_MISSING")
            if not unique: reasons.append("MULTI_CANDIDATE")
        else:
            reasons.append("SAME_SOURCE_OR_UNSUPPORTED_SOURCE_PAIR")
        if bool(r.branch_conflict): reasons.append("SOURCE_BRANCH_CONFLICT")
        if bool(r.floor_conflict): reasons.append("SOURCE_FLOOR_CONFLICT")
        decision=EXCLUDE if cross and not reasons else PENDING
        decisions.append(dict(secondary_facility_key=secondary,preferred_facility_key=primary,
             secondary_road_building=ra,preferred_road_building=rb,
             secondary_floor_parsed=fl,preferred_floor_parsed=fr,
             same_admin_dong=same_dong,one_to_one_pair=unique,
             count_decision=decision,review_reason=";".join(reasons) if reasons else "STRICT_CROSS_SOURCE_MATCH"))
    review_df=pd.concat([candidates.reset_index(drop=True),pd.DataFrame(decisions)],axis=1)
    strong=review_df.loc[review_df.count_decision.eq(EXCLUDE)]
    need(strong.secondary_facility_key.is_unique and strong.preferred_facility_key.is_unique,
         "Suppression map not one-to-one")
    need(set(strong.secondary_facility_key).isdisjoint(set(strong.preferred_facility_key)),
         "Suppressed target also preferred")
    mapping=strong.set_index("secondary_facility_key").preferred_facility_key
    pending=review_df.loc[review_df.count_decision.eq(PENDING)]
    pending_keys=set(pending.left_facility_key).union(pending.right_facility_key)
    # New lightweight service master; the source Master remains read-only and fully traceable.
    cols=[KEY,"source_dataset_id","source_facility_id","facility_name","category_group","category_code","category_label","count_policy"]
    result=master[cols].merge(spatial[[KEY,"admin_dong_id","assignment_status","included_in_observed_count",
                                      "effective_lat","effective_lon"]],on=KEY,validate="1:1")
    result["preferred_facility_key"]=result[KEY].map(mapping)
    result["duplicate_count_suppressed"]=result.preferred_facility_key.notna()
    result["unresolved_duplicate_candidate"]=result[KEY].isin(pending_keys)
    result["unresolved_secondary_health"]=result.count_policy.eq("SECONDARY_HEALTH_REVIEW") & ~result.duplicate_count_suppressed
    result["included_in_provisional_count"]=result.included_in_observed_count & ~result.duplicate_count_suppressed
    result["requires_followup_review"]=result.unresolved_duplicate_candidate | result.unresolved_secondary_health
    result["count_decision"]="RETAIN_OBSERVED_RECORD"
    result.loc[result.requires_followup_review,"count_decision"]="RETAIN_PROVISIONAL_PENDING_REVIEW"
    result.loc[result.duplicate_count_suppressed,"count_decision"]=EXCLUDE
    result.loc[~result.included_in_observed_count,"count_decision"]="OUTSIDE_OBSERVED_SCOPE"
    result["service_approved"]=False
    need(result[KEY].is_unique and set(result[KEY])==set(master[KEY]),"Master coverage changed")
    need(result.loc[result.duplicate_count_suppressed,"included_in_observed_count"].all(),"Suppressed non-observed")
    need(result.loc[result.duplicate_count_suppressed,"source_dataset_id"].eq("stores").all(),"Non-store suppressed")
    need(int(result.included_in_observed_count.sum())-int(result.included_in_provisional_count.sum())==len(strong),
         "Count delta differs from suppression map")
    observed=result.loc[result.included_in_observed_count].copy()
    observed["review_pending_retained"]=observed.requires_followup_review & observed.included_in_provisional_count
    observed["secondary_health_retained"]=observed.unresolved_secondary_health & observed.included_in_provisional_count
    aggregate=observed.groupby(["admin_dong_id","category_group","category_code","source_dataset_id"],dropna=False).agg(
        observed_record_count=(KEY,"size"),
        suppressed_duplicate_count=("duplicate_count_suppressed","sum"),
        provisional_record_count=("included_in_provisional_count","sum"),
        unresolved_retained_count=("review_pending_retained","sum"),
        unresolved_secondary_health_count=("secondary_health_retained","sum"),
    ).reset_index()
    need((aggregate.observed_record_count-aggregate.suppressed_duplicate_count==aggregate.provisional_record_count).all(),
         "Aggregate delta mismatch")
    return review_df,result,aggregate


def run(amenity_run,sync,out):
    need(not out.exists(),"Choose a fresh output directory")
    mp=amenity_run/"amenity_facility_master.parquet"
    dp=amenity_run/"amenity_duplicate_candidate.parquet"
    sp=sync/"facility_admin_dong_assignment.parquet"
    sr=sync/"subway_coordinate_sync_validation_report.json"
    report=json.loads(sr.read_text(encoding="utf-8-sig"))
    need(report["status"]=="STEP2_VALIDATED","Unexpected spatial snapshot")
    paths={"master":mp,"candidates":dp,"spatial":sp,"spatial_report":sr}
    hashes={k:sha(v) for k,v in paths.items()}
    need(hashes["master"]==MASTER_SHA and hashes["candidates"]==CANDIDATE_SHA,"Amenity input differs from reviewed version")
    need(hashes["spatial"]==report["output_sha256"][sp.name],"Spatial snapshot hash mismatch")
    cols=[KEY,"source_dataset_id","source_facility_id","facility_name","address","road_address","floor_raw",
          "branch_name","category_group","category_code","category_label","count_policy"]
    master=pd.read_parquet(mp,columns=cols)
    candidates=pd.read_parquet(dp)
    spatial=pd.read_parquet(sp,filters=[("dataset","=","amenity_facility_master")],
        columns=[KEY,"admin_dong_id","assignment_status","included_in_observed_count","effective_lat","effective_lon"])
    need(len(master)==len(spatial)==585032 and len(candidates)==27373,"Unexpected input coverage")
    need(int(spatial.included_in_observed_count.sum())==580411,"Unexpected observed coverage")
    need(spatial.included_in_observed_count.notna().all(),"Missing count flag")
    need(spatial.loc[spatial.included_in_observed_count,"admin_dong_id"].notna().all(),"Observed station without admin ID")
    decisions,service,aggregate=review(master,candidates,spatial)
    strong=decisions.loc[decisions.count_decision.eq(EXCLUDE)]
    pending=decisions.loc[decisions.count_decision.eq(PENDING)]
    # Guard against silent changes to the approved input-specific screening rules.
    need(len(strong)==14259,"Strong candidate count changed; review instead of silently suppressing")
    need(all(sha(v)==hashes[k] for k,v in paths.items()),"Inputs changed")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".amenity_step2_") as tmp:
        f=Path(tmp)
        for name,df in {
            "amenity_duplicate_review.parquet":decisions,
            "amenity_service_count_master.parquet":service,
            "amenity_admin_dong_provisional_counts.parquet":aggregate,
        }.items():
            df.to_parquet(f/name,index=False)
        for name,df in {
            "amenity_duplicate_strong_matches.csv":strong,
            "amenity_duplicate_pending_review.csv":pending,
            "amenity_count_summary.csv":aggregate.groupby(["category_group","source_dataset_id"],dropna=False)[[
                "observed_record_count","suppressed_duplicate_count","provisional_record_count",
                "unresolved_retained_count","unresolved_secondary_health_count"]].sum().reset_index(),
        }.items():
            df.to_csv(f/name,index=False,encoding="utf-8-sig")
        res=dict(status="AMENITY_STEP2_PROVISIONAL_COUNT_VALIDATED",service_approval="PENDING_REVIEW",
                 original_master_records=len(master),service_master_records=len(service),
                 raw_observed_records=int(service.included_in_observed_count.sum()),
                 unassigned_records=int((~service.included_in_observed_count).sum()),
                 candidate_pairs=len(decisions),strong_cross_source_pairs=len(strong),pending_pairs=len(pending),
                 suppressed_secondary_records=int(service.duplicate_count_suppressed.sum()),
                 provisional_observed_records=int(service.included_in_provisional_count.sum()),
                 unresolved_retained_records=int((service.requires_followup_review & service.included_in_provisional_count).sum()),
                 unresolved_secondary_health_records=int(service.unresolved_secondary_health.sum()),
                 suppressed_by_preferred_source=strong.preferred_facility_key.map(master.set_index(KEY).source_dataset_id).value_counts().to_dict(),
                 pending_reason_counts=pending.review_reason.str.split(";").explode().value_counts().to_dict(),
                 physical_merges=0,physical_deletions=0,
                 input_sha256=hashes,output_sha256={p.name:sha(p) for p in f.iterdir()},
                 limitations=["Provisional record counts, not verified unique physical facility totals.",
                       "Same-source, ambiguous and unmatched secondary health records remain in provisional counts and are flagged.",
                       "Only strict one-to-one cross-source matches suppressed for counting; not definitive identity proof.",
                       "Missing floor is not proof of matching floors; known conflicts block suppression.",
                       "Original master, full spatial snapshot and observed-count table remain unchanged."])
        (f/"amenity_step2_validation_report.json").write_text(json.dumps(res,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        f.rename(out)
    return res


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("amenity-run","sync","out"):
        p.add_argument("--"+arg,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
