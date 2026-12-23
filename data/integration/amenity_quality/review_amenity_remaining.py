"""#98 STEP 2-3: additional explicit evidence and source-priority count policy."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unicodedata

import pandas as pd

KEY="handled_record_id"
ACCEPTED="SAME_SOURCE_COMPLETE_GROUP_COUNT_MATCH"
NEW_ACCEPTED="ADDITIONAL_COMPLETE_GROUP_COUNT_MATCH"
PRIORITY_GROUPS={"HEALTH","EDUCATION","FOOD","LEISURE","CULTURE","RETAIL","PET"}
PRIORITY_CODES={"LAUNDRY","COIN_LAUNDRY"}
# Broad priority flags only: STEP 3 will decide the final feature taxonomy.


def need(ok,msg):
    if not ok:
        raise ValueError(msg)


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def norm(v):
    return "" if pd.isna(v) else " ".join(unicodedata.normalize("NFKC",str(v)).strip().split())


def equal(a,b):
    return bool(norm(a)) and norm(a)==norm(b)


def floor(v):
    s=norm(v)
    if re.fullmatch(r"[0-9]{1,2}",s) and int(s)>0:
        return int(s)
    a=re.fullmatch(r"(?:[Bb]|지하)\s*0*([1-9][0-9]?)(?:층)?",s)
    if a:
        return -int(a[1])
    a=re.fullmatch(r"(?:지상)?\s*0*([1-9][0-9]?)층",s)
    return int(a[1]) if a else None


def unit(v):
    # Require both an explicit single floor and a single room identifier.
    s=norm(v)
    fs=set((-1 if p=="지하" else 1)*int(n) for p,n in re.findall(r"(지하|지상)?\s*(\d+)\s*층",s))
    rs=set(re.findall(r"(?<!\d)(\d{1,5}(?:-\d+)?)\s*호(?!선)",s))
    return (next(iter(fs)),next(iter(rs))) if len(fs)==len(rs)==1 else None


def key(a,b):
    return tuple(sorted((a,b)))


def screen(x,y,sx,sy,r):
    if r.left_source!=r.right_source:
        return "CROSS_SOURCE_UNRESOLVED"
    if not (equal(x.source_version,y.source_version) and equal(x.facility_name,y.facility_name)
            and equal(x.category_code,y.category_code) and equal(x.address,y.address)):
        return "IDENTITY_OR_FULL_ADDRESS_DIFFERENCE"
    if not (equal(sx.admin_dong_id,sy.admin_dong_id)
            and bool(sx.count_eligible_provisional) and bool(sy.count_eligible_provisional)):
        return "SPATIAL_OR_COUNT_SCOPE_CONFLICT"
    if pd.isna(r.branch_conflict) or pd.isna(r.floor_conflict) or bool(r.branch_conflict) or bool(r.floor_conflict):
        return "SOURCE_BRANCH_OR_FLOOR_CONFLICT"
    if (norm(x.branch_name) or norm(y.branch_name)) and not equal(x.branch_name,y.branch_name):
        return "BRANCH_MISSING_OR_DIFFERENT"
    fx,fy=floor(x.floor_raw),floor(y.floor_raw)
    if norm(x.floor_raw) and norm(y.floor_raw):
        if fx is not None and fy is not None:
            if fx!=fy:
                return "FLOOR_CONFLICT"
        elif not equal(x.floor_raw,y.floor_raw):
            return "FLOOR_AMBIGUOUS_OR_DIFFERENT"
    # An earlier strict pair may become usable if the rest of its group is now proven.
    if r.step2b_pair_reason=="STRICT_PAIR_EVIDENCE":
        return "PASS_PRIOR_STRICT_PAIR"
    if not (pd.notna(r.distance_m) and 0<=r.distance_m<=1):
        return "ADDITIONAL_DISTANCE_OVER_1M_OR_MISSING"
    # Explicit identical branch is evidence, not an assumption of matching missing floors.
    if (equal(x.branch_name,y.branch_name) and equal(x.road_address,y.road_address)
            and equal(x.parcel_address,y.parcel_address)):
        return "PASS_EXPLICIT_BRANCH_AND_BUILDING"
    # Official-source records may lack structured road/parcel fields; exact full address
    # with explicit matching floor and room is an alternative. Conflicting structured
    # address fields or floor fields still block.
    ux,uy=unit(x.address),unit(y.address)
    if ux is not None and ux==uy:
        for col in ("road_address","parcel_address"):
            if norm(x[col]) and norm(y[col]) and not equal(x[col],y[col]):
                return "STRUCTURED_ADDRESS_CONFLICT"
        if (fx is not None and fx!=ux[0]) or (fy is not None and fy!=uy[0]):
            return "FLOOR_FIELD_ADDRESS_CONFLICT"
        return "PASS_EXPLICIT_FLOOR_ROOM_FULL_ADDRESS"
    return "INSUFFICIENT_ADDITIONAL_IDENTITY_EVIDENCE"


def review_groups(master,service,previous):
    m=master.set_index(KEY)
    s=service.set_index(KEY)
    need(m.index.is_unique and s.index.is_unique and set(m.index)==set(s.index),"Master/service keys differ")
    pending=previous.loc[previous.step2b_group_decision.ne(ACCEPTED)].copy().reset_index(drop=True)
    graph=defaultdict(set)
    evidence={}
    pairs=[]
    for r in pending.itertuples(index=False):
        a,b=r.left_facility_key,r.right_facility_key
        p=key(a,b)
        need(a!=b and p not in evidence and a in m.index and b in m.index,"Invalid candidate pair")
        need(m.at[a,"source_dataset_id"]==r.left_source and m.at[b,"source_dataset_id"]==r.right_source,
             "Candidate source mismatch")
        graph[a].add(b);graph[b].add(a)
        evidence[p]=screen(m.loc[a],m.loc[b],s.loc[a],s.loc[b],r)
        pairs.append(p)
    protected=set(service.loc[service.duplicate_count_suppressed|service.same_source_count_suppressed,"canonical_facility_id"])
    seen=set();mapping={};states={};groupids={};groups=[]
    for start in sorted(graph):
        if start in seen:
            continue
        stack=[start]; members=set()
        while stack:
            v=stack.pop()
            if v in members:continue
            members.add(v)
            stack.extend(graph[v]-members)
        seen.update(members)
        members=sorted(members)
        edges={key(v,w) for v in members for w in graph[v]}
        complete=len(edges)==len(members)*(len(members)-1)//2
        sources=set(m.loc[members,"source_dataset_id"])
        nfail=sum(not evidence[p].startswith("PASS_") for p in edges)
        targets=protected.intersection(members)
        accepted=complete and len(sources)==1 and nfail==0 and len(targets)<=1
        representative=next(iter(targets)) if len(targets)==1 else members[0]
        gid=hashlib.sha256(("amenity-step2c|"+"|".join(members)).encode()).hexdigest()
        state=NEW_ACCEPTED if accepted else "RETAIN_UNRESOLVED"
        for e in edges:
            states[e]=state;groupids[e]=gid
        if accepted:
            mapping.update({v:representative for v in members})
        groups.append(dict(review_group_id=gid,member_count=len(members),pair_count=len(edges),
             sources="|".join(sorted(sources)),complete_pair_evidence=complete,failed_pair_count=nfail,
             group_decision=state,prior_canonical_targets=len(targets),canonical_facility_id=representative if accepted else None,
             suppressed_records=len(members)-1 if accepted else 0))
    pending["step2c_pair_evidence"]=[evidence[p] for p in pairs]
    pending["step2c_group_decision"]=[states[p] for p in pairs]
    pending["step2c_group_id"]=[groupids[p] for p in pairs]
    groups=pd.DataFrame(groups)
    return pending,groups,mapping


def apply(service,pairs,mapping):
    result=service.copy()
    canonical=result[KEY].map(mapping).fillna(result.canonical_facility_id)
    result["canonical_facility_id_step2c"]=canonical
    result["additional_duplicate_suppressed"]=result[KEY].isin(mapping)&result[KEY].ne(canonical)
    need(result.loc[result.additional_duplicate_suppressed,"count_eligible_provisional"].all(),
         "Trying to suppress an already excluded record")
    result["included_in_dedup_count_step2c"]=result.count_eligible_provisional&~result.additional_duplicate_suppressed
    # Do not claim these secondary records are duplicates or invalid. Separately retain
    # them as unverified supplementary health coverage, not primary recommended counts.
    result["secondary_health_primary_hold"]=result.included_in_dedup_count_step2c & result.source_dataset_id.eq("stores") & result.count_policy.eq("SECONDARY_HEALTH_REVIEW")
    result["included_in_primary_count"]=result.included_in_dedup_count_step2c&~result.secondary_health_primary_hold
    result["recommendation_review_priority"]=result.category_group.isin(PRIORITY_GROUPS)|result.category_code.isin(PRIORITY_CODES)
    pending=pairs.loc[pairs.step2c_group_decision.ne(NEW_ACCEPTED)]
    pending_keys=set(pending.left_facility_key).union(pending.right_facility_key)
    result["step2c_unresolved_duplicate"]=result[KEY].isin(pending_keys)
    result["primary_count_unresolved"]=result.included_in_primary_count & result.step2c_unresolved_duplicate
    result["step2c_disposition"]="PRIMARY_PROVISIONAL"
    result.loc[result.primary_count_unresolved,"step2c_disposition"]="PRIMARY_PROVISIONAL_UNRESOLVED"
    result.loc[result.secondary_health_primary_hold,"step2c_disposition"]="SECONDARY_HEALTH_SUPPLEMENT_ONLY"
    result.loc[result.duplicate_count_suppressed,"step2c_disposition"]="PREVIOUS_CROSS_SOURCE_SUPPRESSION"
    result.loc[result.same_source_count_suppressed,"step2c_disposition"]="PREVIOUS_SAME_SOURCE_SUPPRESSION"
    result.loc[result.additional_duplicate_suppressed,"step2c_disposition"]="ADDITIONAL_SAME_SOURCE_SUPPRESSION"
    result.loc[~result.included_in_observed_count,"step2c_disposition"]="OUTSIDE_OBSERVED_SCOPE"
    dedup=result.loc[result.included_in_dedup_count_step2c]
    need(dedup.canonical_facility_id_step2c.is_unique,"Canonical duplicate in dedup counts")
    # No prior suppressed canonical target may point to a newly suppressed representative.
    prior=result.loc[result.duplicate_count_suppressed|result.same_source_count_suppressed|result.additional_duplicate_suppressed]
    need(set(prior.canonical_facility_id_step2c).issubset(set(dedup[KEY])),"Canonical target absent")
    need(int(result.count_eligible_provisional.sum())-int(result.included_in_dedup_count_step2c.sum())
         ==int(result.additional_duplicate_suppressed.sum()),"Dedup delta mismatch")
    need(int(result.included_in_dedup_count_step2c.sum())-int(result.included_in_primary_count.sum())
         ==int(result.secondary_health_primary_hold.sum()),"Source policy delta mismatch")
    obs=result.loc[result.included_in_observed_count]
    counts=obs.groupby(["admin_dong_id","category_group","category_code","source_dataset_id"],dropna=False).agg(
        prior_provisional_count=("count_eligible_provisional","sum"),
        additional_suppressed_count=("additional_duplicate_suppressed","sum"),
        dedup_provisional_count=("included_in_dedup_count_step2c","sum"),
        secondary_health_hold_count=("secondary_health_primary_hold","sum"),
        primary_provisional_count=("included_in_primary_count","sum"),
        primary_unresolved_count=("primary_count_unresolved","sum")).reset_index()
    need((counts.prior_provisional_count-counts.additional_suppressed_count==counts.dedup_provisional_count).all()
         and (counts.dedup_provisional_count-counts.secondary_health_hold_count==counts.primary_provisional_count).all(),
         "Group aggregate mismatch")
    return result,counts


def run(amenity_run,previous,out):
    need(not out.exists(),"Choose a fresh output folder")
    rp=previous/"amenity_step2b_validation_report.json"
    prev=json.loads(rp.read_text(encoding="utf-8-sig"))
    need(prev["status"]=="AMENITY_STEP2B_PROVISIONAL_VALIDATED","Unexpected previous run")
    paths={"report":rp,"master":amenity_run/"amenity_facility_master.parquet",
        "service":previous/"amenity_service_count_master_step2b.parquet",
        "review":previous/"amenity_duplicate_review_step2b.parquet"}
    hashes={k:sha(v) for k,v in paths.items()}
    need(hashes["master"]==prev["input_sha256"]["master"],"Source master mismatch")
    for k in ("service","review"):
        need(hashes[k]==prev["output_sha256"][paths[k].name],"Previous output hash mismatch: "+k)
    master=pd.read_parquet(paths["master"],columns=[KEY,"source_dataset_id","source_version","facility_name",
        "address","road_address","parcel_address","floor_raw","branch_name","category_code"])
    service=pd.read_parquet(paths["service"])
    previous_review=pd.read_parquet(paths["review"])
    need(len(master)==len(service)==585032 and len(previous_review)==13114 and
         int(service.count_eligible_provisional.sum())==565067,"Previous coverage mismatch")
    pairs,groups,mapping=review_groups(master,service,previous_review)
    need(len(pairs)==11119,"Remaining pair coverage mismatch")
    result,counts=apply(service,pairs,mapping)
    pd.testing.assert_frame_equal(result[service.columns],service)
    remaining=pairs.loc[pairs.step2c_group_decision.ne(NEW_ACCEPTED)].copy()
    priority=result.set_index(KEY).recommendation_review_priority
    remaining["recommendation_priority_review"]=remaining.left_facility_key.map(priority)|remaining.right_facility_key.map(priority)
    accepted_groups=groups.loc[groups.group_decision.eq(NEW_ACCEPTED)]
    need(int(accepted_groups.suppressed_records.sum())==int(result.additional_duplicate_suppressed.sum()),
         "Group suppression mismatch")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".amenity_step2c_") as tmp:
        folder=Path(tmp)
        for name,df in {"amenity_service_count_master_step2c.parquet":result,
                        "amenity_admin_dong_primary_counts_step2c.parquet":counts,
                        "amenity_duplicate_review_step2c.parquet":pairs}.items():
            df.to_parquet(folder/name,index=False)
        for name,df in {"amenity_step2c_group_review.csv":groups,
                        "amenity_priority_pending_review.csv":remaining,
                        "amenity_count_summary_step2c.csv":counts.groupby(["category_group","source_dataset_id"],dropna=False)[[
                            "prior_provisional_count","additional_suppressed_count","dedup_provisional_count",
                            "secondary_health_hold_count","primary_provisional_count","primary_unresolved_count"]].sum().reset_index()}.items():
            df.to_csv(folder/name,index=False,encoding="utf-8-sig")
        need(all(sha(v)==hashes[k] for k,v in paths.items()),"Inputs changed")
        res=dict(status="AMENITY_STEP2C_SOURCE_POLICY_VALIDATED",service_approval="PENDING_REVIEW",
                 original_records=len(master),observed_records=int(result.included_in_observed_count.sum()),
                 previous_provisional_count=565067,prior_pending_pairs=len(pairs),
                 additional_accepted_groups=len(accepted_groups),additional_accepted_pairs=int(pairs.step2c_group_decision.eq(NEW_ACCEPTED).sum()),
                 additional_same_source_suppressed=int(result.additional_duplicate_suppressed.sum()),
                 dedup_provisional_count=int(result.included_in_dedup_count_step2c.sum()),
                 secondary_health_hold_count=int(result.secondary_health_primary_hold.sum()),
                 primary_provisional_count=int(result.included_in_primary_count.sum()),
                 primary_unresolved_count=int(result.primary_count_unresolved.sum()),
                 remaining_pairs=len(remaining),remaining_same_source_pairs=int(remaining.left_source.eq(remaining.right_source).sum()),
                 remaining_cross_source_pairs=int(remaining.left_source.ne(remaining.right_source).sum()),
                 priority_remaining_pairs=int(remaining.recommendation_priority_review.sum()),
                 remaining_pair_reason_counts=remaining.step2c_pair_evidence.value_counts().to_dict(),
                 physical_merges=0,physical_deletions=0,input_sha256=hashes,
                 output_sha256={p.name:sha(p) for p in folder.iterdir()},
                 limitations=["Additional suppression requires complete same-source group and explicit positive address evidence; not independently confirmed identity.",
                     "Secondary health retained as supplemental coverage, not claimed duplicate or necessarily invalid; primary source completeness remains unverified.",
                     "Priority flags are broad triage only, not the approved recommendation taxonomy.",
                     "Primary and dedup counts remain provisional; unresolved pairs and original records preserved; category approval not performed."])
        (folder/"amenity_step2c_validation_report.json").write_text(json.dumps(res,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return res


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("amenity-run","previous","out"):
        p.add_argument("--"+arg,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
