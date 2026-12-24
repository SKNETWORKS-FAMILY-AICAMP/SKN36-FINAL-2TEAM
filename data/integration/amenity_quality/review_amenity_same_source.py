"""#98 amenity STEP 2-2: complete-group same-source count suppression."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unicodedata
from collections import defaultdict

import pandas as pd

KEY="handled_record_id"
PREVIOUS_SUPPRESS="SUPPRESS_SECONDARY_COUNT_STRONG_MATCH"
PENDING="RETAIN_PENDING_REVIEW"
GROUP_ACCEPT="SAME_SOURCE_COMPLETE_GROUP_COUNT_MATCH"


def need(ok,msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def norm(v):
    if pd.isna(v):
        return ""
    return " ".join(unicodedata.normalize("NFKC",str(v)).strip().split())


def floor(v):
    s=norm(v)
    if re.fullmatch(r"[0-9]{1,2}",s) and int(s)>0:
        return int(s)
    a=re.fullmatch(r"(?:[Bb]|지하)\s*0*([1-9][0-9]?)(?:층)?",s)
    if a:
        return -int(a[1])
    a=re.fullmatch(r"(?:지상)?\s*0*([1-9][0-9]?)층",s)
    return int(a[1]) if a else None


def matched(a,b):
    return bool(norm(a)) and norm(a)==norm(b)


def pair_key(a,b):
    return tuple(sorted((a,b)))


def scan_groups(master, service, decisions):
    need(master[KEY].is_unique and service[KEY].is_unique and decisions[KEY].is_unique,
         "Duplicate primary key")
    need(set(master[KEY])==set(service[KEY]),"Master/service key mismatch")
    m=master.set_index(KEY)
    s=service.set_index(KEY)
    pend=decisions.loc[decisions.count_decision.eq(PENDING)].copy()
    need(len(set(pair_key(a,b) for a,b in zip(pend.left_facility_key,pend.right_facility_key)))==len(pend),
         "Duplicate candidate pair")
    graph=defaultdict(set)
    reasons={}
    for r in pend.itertuples(index=False):
        a,b=r.left_facility_key,r.right_facility_key
        need(a!=b and a in m.index and b in m.index,"Invalid candidate IDs")
        need(m.at[a,"source_dataset_id"]==r.left_source and m.at[b,"source_dataset_id"]==r.right_source,
             "Candidate source mismatch")
        graph[a].add(b);graph[b].add(a)
        x,y=m.loc[a],m.loc[b]
        fails=[]
        if r.left_source!=r.right_source:
            fails.append("CROSS_SOURCE_PENDING")
        else:
            for col in ("facility_name","category_code","address","road_address","parcel_address"):
                if not matched(x[col],y[col]):
                    fails.append(col.upper()+"_MISSING_OR_DIFFERENT")
            # Missing branch on both sides supplies no evidence; it is not treated as a match.
            # If either side supplies a branch, both must explicitly match.
            if (norm(x.branch_name) or norm(y.branch_name)) and not matched(x.branch_name,y.branch_name):
                fails.append("BRANCH_MISSING_OR_DIFFERENT")
            fx,fy=floor(x.floor_raw),floor(y.floor_raw)
            if fx is None or fy is None or fx!=fy:
                fails.append("FLOOR_MISSING_AMBIGUOUS_OR_DIFFERENT")
            if bool(r.branch_conflict) or bool(r.floor_conflict):
                fails.append("SOURCE_BRANCH_OR_FLOOR_CONFLICT")
            if not (pd.notna(r.distance_m) and 0<=r.distance_m<=5):
                fails.append("DISTANCE_OVER_5M_OR_MISSING")
            if not (matched(s.at[a,"admin_dong_id"],s.at[b,"admin_dong_id"])
                    and bool(s.at[a,"included_in_provisional_count"])
                    and bool(s.at[b,"included_in_provisional_count"])):
                fails.append("ADMIN_OR_COUNT_SCOPE_CONFLICT")
            if not matched(x.source_version,y.source_version):
                fails.append("SOURCE_VERSION_MISMATCH")
        reasons[pair_key(a,b)]=fails

    seen=set()
    mapping={}
    component_by_key={}
    groups=[]
    pair_disposition={}
    for start in sorted(graph):
        if start in seen:
            continue
        stack=[start]; members=set()
        while stack:
            v=stack.pop()
            if v in members:
                continue
            members.add(v)
            stack.extend(graph[v]-members)
        seen.update(members)
        members=sorted(members)
        edges={pair_key(v,w) for v in members for w in graph[v]}
        size=len(members)
        complete=len(edges)==size*(size-1)//2
        sources={m.at[v,"source_dataset_id"] for v in members}
        failed_edges=sum(bool(reasons[e]) for e in edges)
        accepted=complete and len(sources)==1 and failed_edges==0
        group_id=hashlib.sha256(("amenity-same-source-v1|"+"|".join(members)).encode()).hexdigest()
        canonical=members[0] if accepted else None
        state=GROUP_ACCEPT if accepted else "RETAIN_GROUP_PENDING"
        for v in members:
            component_by_key[v]=group_id
            if accepted:
                mapping[v]=canonical
        for e in edges:
            pair_disposition[e]=state
        groups.append(dict(review_group_id=group_id,source_datasets="|".join(sorted(sources)),
                           member_count=size,pair_count=len(edges),complete_pair_evidence=complete,
                           failed_pair_count=failed_edges,group_decision=state,
                           canonical_facility_id=canonical,suppressed_record_count=size-1 if accepted else 0))
    out=pend.reset_index(drop=True)
    edges=[pair_key(a,b) for a,b in zip(out.left_facility_key,out.right_facility_key)]
    out["step2b_pair_reason"]=[";".join(reasons[e]) or "STRICT_PAIR_EVIDENCE" for e in edges]
    out["step2b_group_id"]=out.left_facility_key.map(component_by_key)
    out["step2b_group_decision"]=[pair_disposition[e] for e in edges]
    return out,pd.DataFrame(groups),mapping


def apply(service, pair_review, mapping):
    result=service.copy()
    # Preserve the STEP 2 cross-source suppression and all legacy columns.
    canonical=result[KEY].map(mapping).fillna(result[KEY])
    canonical=result.preferred_facility_key.where(result.duplicate_count_suppressed,canonical)
    result["canonical_facility_id"]=canonical
    result["same_source_count_suppressed"]=result[KEY].isin(mapping) & result[KEY].ne(canonical)
    need(not (result.same_source_count_suppressed & result.duplicate_count_suppressed).any(),
         "Double suppression")
    result["count_eligible_provisional"]=result.included_in_provisional_count & ~result.same_source_count_suppressed
    remaining=pair_review.loc[pair_review.step2b_group_decision.ne(GROUP_ACCEPT)]
    pending_keys=set(remaining.left_facility_key).union(remaining.right_facility_key)
    result["step2b_unresolved_duplicate"]=result[KEY].isin(pending_keys)
    result["step2b_requires_review"]=result.step2b_unresolved_duplicate|result.unresolved_secondary_health
    result["step2b_count_disposition"]="RETAIN_PROVISIONAL"
    result.loc[result.step2b_requires_review,"step2b_count_disposition"]="RETAIN_PROVISIONAL_PENDING"
    result.loc[result.duplicate_count_suppressed,"step2b_count_disposition"]="SUPPRESSED_CROSS_SOURCE"
    result.loc[result.same_source_count_suppressed,"step2b_count_disposition"]="SUPPRESSED_SAME_SOURCE"
    result.loc[~result.included_in_observed_count,"step2b_count_disposition"]="OUTSIDE_OBSERVED_SCOPE"
    need(result.canonical_facility_id.notna().all() and set(result.canonical_facility_id).issubset(set(result[KEY])),
         "Canonical ID missing")
    counted=result.loc[result.count_eligible_provisional]
    need(counted.canonical_facility_id.is_unique,"Duplicate canonical IDs in count eligible rows")
    suppressed=result.loc[result.same_source_count_suppressed|result.duplicate_count_suppressed]
    need(set(suppressed.canonical_facility_id).issubset(set(counted[KEY])),"Suppressed target not count eligible")
    need(int(result.included_in_provisional_count.sum())-int(result.count_eligible_provisional.sum())
         ==int(result.same_source_count_suppressed.sum()),"Count delta mismatch")
    observed=result.loc[result.included_in_observed_count].copy()
    observed["unresolved_retained"]=observed.step2b_requires_review&observed.count_eligible_provisional
    aggregate=observed.groupby(["admin_dong_id","category_group","category_code","source_dataset_id"],dropna=False).agg(
        observed_record_count=(KEY,"size"),
        cross_source_suppressed=("duplicate_count_suppressed","sum"),
        same_source_suppressed=("same_source_count_suppressed","sum"),
        provisional_facility_count=("count_eligible_provisional","sum"),
        unresolved_retained_count=("unresolved_retained","sum")).reset_index()
    need((aggregate.observed_record_count-aggregate.cross_source_suppressed-aggregate.same_source_suppressed
          ==aggregate.provisional_facility_count).all(),"Aggregate delta mismatch")
    return result,aggregate


def run(amenity_run,previous,out):
    need(not out.exists(),"Choose a fresh output directory")
    rp=previous/"amenity_step2_validation_report.json"
    prev=json.loads(rp.read_text(encoding="utf-8-sig"))
    need(prev["status"]=="AMENITY_STEP2_PROVISIONAL_COUNT_VALIDATED","Unexpected prior run")
    paths={"report":rp,"master":amenity_run/"amenity_facility_master.parquet",
           "service":previous/"amenity_service_count_master.parquet",
           "review":previous/"amenity_duplicate_review.parquet"}
    hashes={k:sha(v) for k,v in paths.items()}
    need(hashes["master"]==prev["input_sha256"]["master"],"Source master hash mismatch")
    for k in ("service","review"):
        need(hashes[k]==prev["output_sha256"][paths[k].name],"Step 2 artifact hash mismatch: "+k)
    master=pd.read_parquet(paths["master"],columns=[KEY,"source_dataset_id","source_version","facility_name",
        "address","road_address","parcel_address","floor_raw","branch_name","category_code"])
    service=pd.read_parquet(paths["service"])
    decisions=pd.read_parquet(paths["review"])
    need(len(master)==len(service)==585032 and len(decisions)==27373
         and prev["pending_pairs"]==13114 and int(service.duplicate_count_suppressed.sum())==14259
         and int(service.included_in_provisional_count.sum())==566152,"Unexpected input counts")
    pending=decisions.loc[decisions.count_decision.eq(PENDING)]
    need(len(pending)==13114 and int(pending.left_source.eq(pending.right_source).sum())==10107,
         "Pending coverage mismatch")
    pairs,groups,mapping=scan_groups(master,service,decisions)
    result,aggregate=apply(service,pairs,mapping)
    accepted=groups.loc[groups.group_decision.eq(GROUP_ACCEPT)]
    n=int(result.same_source_count_suppressed.sum())
    need(n==int(accepted.suppressed_record_count.sum()),"Group suppression mismatch")
    pd.testing.assert_frame_equal(result[service.columns],service)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".amenity_same_source_") as tmp:
        f=Path(tmp)
        for name,df in {"amenity_service_count_master_step2b.parquet":result,
                        "amenity_admin_dong_provisional_counts_step2b.parquet":aggregate,
                        "amenity_duplicate_review_step2b.parquet":pairs}.items():
            df.to_parquet(f/name,index=False)
        for name,df in {"amenity_same_source_group_review.csv":groups,
                        "amenity_same_source_remaining_review.csv":pairs.loc[pairs.step2b_group_decision.ne(GROUP_ACCEPT)],
                        "amenity_count_summary_step2b.csv":aggregate.groupby(["category_group","source_dataset_id"],dropna=False)[[
                            "observed_record_count","cross_source_suppressed","same_source_suppressed",
                            "provisional_facility_count","unresolved_retained_count"]].sum().reset_index()}.items():
            df.to_csv(f/name,index=False,encoding="utf-8-sig")
        need(all(sha(v)==hashes[k] for k,v in paths.items()),"Inputs changed")
        remain=pairs.loc[pairs.step2b_group_decision.ne(GROUP_ACCEPT)]
        res=dict(status="AMENITY_STEP2B_PROVISIONAL_VALIDATED",service_approval="PENDING_REVIEW",
                 original_records=len(master),raw_observed_records=int(result.included_in_observed_count.sum()),
                 prior_cross_source_suppressed=14259,
                 same_source_candidates_before=10107,prior_pending_pairs=len(pairs),
                 accepted_groups=len(accepted),accepted_pair_count=int(pairs.step2b_group_decision.eq(GROUP_ACCEPT).sum()),
                 added_same_source_suppressed=n,
                 provisional_facility_count=int(result.count_eligible_provisional.sum()),
                 remaining_candidate_pairs=len(remain),
                 remaining_same_source_pairs=int(remain.left_source.eq(remain.right_source).sum()),
                 remaining_cross_source_pairs=int(remain.left_source.ne(remain.right_source).sum()),
                 unresolved_retained_records=int((result.step2b_requires_review&result.count_eligible_provisional).sum()),
                 same_source_suppressed_by_dataset=result.loc[result.same_source_count_suppressed,"source_dataset_id"].value_counts().to_dict(),
                 physical_deletions=0,physical_merges=0,input_sha256=hashes,
                 output_sha256={p.name:sha(p) for p in f.iterdir()},
                 limitations=["Count suppression policy, not independent proof of physical identity.",
                              "All edges of a connected component must satisfy strict rules; incomplete or mixed-source components held.",
                              "Explicit matching floors and road plus parcel addresses required; both absent branch fields are not matching evidence.",
                              "Canonical representative is deterministic lexicographical key, not an assessment of recency.",
                              "Ambiguous records remain provisional; no service approval or original file overwrite."])
        (f/"amenity_step2b_validation_report.json").write_text(json.dumps(res,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        f.rename(out)
    return res


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("amenity-run","previous","out"):
        p.add_argument("--"+arg,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
