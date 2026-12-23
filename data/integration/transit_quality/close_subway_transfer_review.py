"""Record evidence review of the final eight relations without inventing service data."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import pandas as pd

EVIDENCE_SHA="676e8173d3b5e9c50355068a48a8cfe6e0e8e528584d808002e984408fc998a8"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def need(value,message):
    if not value:
        raise ValueError(message)


def apply_closeout(ledger,evidence,master):
    need(ledger.declaration_key.is_unique and evidence.declaration_key.is_unique,"Duplicate declaration")
    pending=ledger.disposition.eq("PENDING_EVIDENCE")
    need(set(ledger.loc[pending,"declaration_key"])==set(evidence.declaration_key),"Pending coverage mismatch")
    need(evidence.evidence_url.str.strip().ne("").all() and
         evidence.evidence_summary.str.strip().ne("").all(),"Missing evidence")
    lookup=master.set_index("handled_record_id")
    for r in evidence.itertuples():
        need(r.source_station_key in lookup.index,"Missing source station")
        need(lookup.at[r.source_station_key,"station_name"]==r.source_station_name and
             lookup.at[r.source_station_key,"line_name"]==r.source_line_name,"Source identity mismatch")
        if r.target_station_key:
            need(r.target_station_key in lookup.index,"Missing reviewed target")
        original=ledger.set_index("declaration_key").loc[r.declaration_key]
        need(original.source_station_key==r.source_station_key and
             original.target_line_raw==r.target_line_raw and
             original.review_status==r.original_review_status,"Declaration changed")
        if pd.notna(original.target_station_key) and original.target_station_key:
            need(original.target_station_key==r.target_station_key,"Reviewed target changed")
    result=ledger.copy()
    ev=evidence.set_index("declaration_key")
    # Preserve source columns, including raw target nulls and original pending classification.
    for name in ("final_review_decision","review_pair_id","evidence_url","evidence_summary",
                 "followup_dependency","review_date"):
        result["closeout_"+name]=result.declaration_key.map(ev[name])
    result["reviewed_target_station_key"]=result.declaration_key.map(ev.target_station_key)
    result["review_complete"]=True
    result["service_ready"]=False
    pd.testing.assert_frame_equal(result[ledger.columns],ledger)
    details=result.loc[pending].copy()
    need(details.closeout_evidence_summary.notna().all(),"Unexplained closeout")
    pairs=evidence.drop_duplicates("review_pair_id").copy()
    return result,details,pairs


def run(integrated,sync,out):
    if out.exists():
        raise FileExistsError("Choose a fresh output folder")
    paths=dict(report=integrated/"subway_transfer_integrated_validation_report.json",
        ledger=integrated/"subway_transfer_review_ledger.parquet",
        overlay=integrated/"subway_transfer_evidence_overlay.parquet",
        sync_report=sync/"subway_coordinate_sync_validation_report.json",
        master=sync/"subway_station_master_synced.parquet",
        relations=sync/"subway_transfer_relation_candidate.parquet",
        evidence=Path(__file__).with_name("subway_transfer_closeout_evidence.csv"))
    hashes={k:sha(v) for k,v in paths.items()}
    r=json.loads(paths["report"].read_text(encoding="utf-8-sig"))
    sr=json.loads(paths["sync_report"].read_text(encoding="utf-8-sig"))
    need(r["status"]=="STEP3_INTEGRATED_REVIEW_VALIDATED","Invalid integrated review")
    need(hashes["evidence"]==EVIDENCE_SHA,"Evidence file changed")
    for k in ("ledger","overlay"):
        need(r["output_sha256"][paths[k].name]==hashes[k],"Integrated hash mismatch: "+k)
    need(r["input_sha256"]["master"]==hashes["master"] and
         r["input_sha256"]["relations"]==hashes["relations"],"Prior station/relations mismatch")
    for k in ("master","relations"):
        need(sr["output_sha256"][paths[k].name]==hashes[k],"Sync hash mismatch: "+k)
    ledger,overlay,master,relations=[pd.read_parquet(paths[k]) for k in ("ledger","overlay","master","relations")]
    need(len(ledger)==257 and len(master)==445 and len(overlay)==32 and len(relations)==208,
         "Unexpected input coverage")
    evidence=pd.read_csv(paths["evidence"],dtype=str,keep_default_na=False,encoding="utf-8-sig")
    need(len(evidence)==11 and evidence.review_pair_id.nunique()==8,"Closeout evidence coverage mismatch")
    final,details,pairs=apply_closeout(ledger,evidence,master)

    # Homogeneous station-pair registry. Candidate verification levels stay explicit.
    columns=["source_station_key","target_station_key"]
    base=relations[columns].copy()
    base["verification_level"]="RECIPROCAL_CANDIDATE"
    base["evidence_url"]=None
    extra=overlay[columns+["verification_level","evidence_url"]].copy()
    combined=pd.concat([base,extra],ignore_index=True)
    need(not combined.duplicated(columns).any(),"Overlapping candidates; manual reconciliation required")
    combined["routing_eligible"]=False
    combined["transfer_time_seconds"]=None
    combined["service_ready"]=False
    directed=set(zip(combined.source_station_key,combined.target_station_key))
    need(all((b,a) in directed for a,b in directed),"Asymmetric combined candidate pairs")
    need(all(sha(v)==hashes[k] for k,v in paths.items()),"Inputs changed")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".rail_closeout_") as tmp:
        folder=Path(tmp)
        for name,frame in {"subway_transfer_review_final.parquet":final,
                           "subway_transfer_candidate_registry.parquet":combined}.items():
            frame.to_parquet(folder/name,index=False)
            actual=pd.read_parquet(folder/name)
            expected=frame.reset_index(drop=True)
            # Parquet may restore nullable strings as ArrowStringArray and
            # represent missing values as NaN rather than Python None.
            # Check null locations separately, then compare exact values.
            pd.testing.assert_frame_equal(actual.isna(),expected.isna())
            pd.testing.assert_frame_equal(
                actual.astype(object).where(actual.notna(),None),
                expected.astype(object).where(expected.notna(),None),
                check_dtype=False,check_exact=True)
        for name,frame in {"subway_transfer_last_eight_decisions.csv":pairs,
                           "subway_transfer_last_eleven_declarations.csv":details,
                           "subway_transfer_followup_dependencies.csv":pairs[[
                               "review_pair_id","source_station_name","source_line_name","target_line_raw",
                               "final_review_decision","followup_dependency","evidence_url"]]}.items():
            frame.to_csv(folder/name,index=False,encoding="utf-8-sig")
        report=dict(status="STEP3_REVIEW_DOCUMENTED_WITH_SERVICE_LIMITATIONS",
            service_approval="BLOCKED_BY_DEPENDENCIES",declaration_records=257,
            last_declarations_documented=11,last_pairs_reviewed=8,
            pair_decisions=pairs.final_review_decision.value_counts().to_dict(),
            candidate_pairs=len(combined)//2,candidate_directed_rows=len(combined),
            missing_reverse_evidence_fixed=3,unreviewed_last_declarations=0,
            unresolved_service_dependencies=8,master_records=445,master_rows_added=0,
            routing_eligible_relations=0,input_sha256=hashes,
            output_sha256={f.name:sha(f) for f in folder.iterdir()},
            limitations=["Review documented does not mean operational validation or service approval.",
              "Six conditional pairs remain outside the ordinary candidate registry.",
              "One Wangsimni declaration is excluded by current commuter-graph policy, not proven nonexistent.",
              "Cheongnyangni Bundang master row still needs acquisition; no fabricated row or coordinate added.",
              "GTX operator page was blocked. Gate conditions and service patterns not independently validated.",
              "120 pairs in the candidate registry contain different verification levels, all disabled for routing."])
        (folder/"subway_transfer_closeout_validation_report.json").write_text(
            json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("integrated","sync","out"):
        p.add_argument("--"+key,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
