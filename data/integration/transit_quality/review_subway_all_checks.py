"""STEP 3 integrated checks 1-4 with evidence-backed, non-routing transfer overlays."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import pandas as pd
from .review_subway_transfers import distance
from .review_subway_exceptions import classify

EVIDENCE_SHA = "5078cd5e45732b3c7c9e8e1dfbd89f207f1b04ac3716d232c415abc8209f4ff8"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def need(value,message):
    if not value:
        raise ValueError(message)


def apply_review(master, audit, evidence):
    need(master.handled_record_id.is_unique and audit.declaration_key.is_unique,"Duplicate keys")
    by=master.set_index("handled_record_id")
    ev=evidence.copy()
    for r in ev.itertuples():
        need(r.source_station_key in by.index,"Evidence source missing")
        source=by.loc[r.source_station_key]
        need((source.station_name,source.line_name,source.station_code)==
             (r.source_name,r.source_line,r.source_code),"Evidence source identity mismatch")
        if r.target_station_key:
            need(r.target_station_key in by.index,"Evidence target missing")
            target=by.loc[r.target_station_key]
            need((target.station_name,target.line_name,target.station_code)==
                 (r.target_name,r.target_line,r.target_code),"Evidence target identity mismatch")
    ex=audit[audit.review_status.ne("RECIPROCAL_CANDIDATE")].copy()
    decision=classify(ex).set_index("declaration_key")
    decision["evidence_reason"]=""
    decision["evidence_url"]=""
    decision["check_section"]=""
    supported=ev[ev.review_state.eq("TOPOLOGY_SUPPORTED")]
    pairs={}
    for r in supported.to_dict("records"):
        a,b=r["source_station_key"],r["target_station_key"]
        need(b and a!=b,"Invalid supported pair")
        for x,y in [(a,b),(b,a)]:
            need((x,y) not in pairs,"Duplicate supported directed pair")
            pairs[x,y]=r
    # Three missing-name/line declarations can be resolved by the exact reviewed keys.
    mapped={}
    for r in ev[ev.check_section.eq("CHECK1")].itertuples():
        mapped[r.declaration_key]=r.target_station_key
        reverse=audit[(audit.source_station_key==r.target_station_key) &
                      (audit.review_status=="TARGET_NOT_FOUND")]
        for t in reverse.itertuples():
            if t.normalized_target_line==r.source_line:
                mapped[t.declaration_key]=r.source_station_key
    for key,r in decision.iterrows():
        target=r.target_station_key
        if key in mapped:
            target=mapped[key]
        pair=(r.source_station_key,target)
        if pair in pairs:
            info=pairs[pair]
            need(by.loc[r.source_station_key].spatial_assignment_status=="ASSIGNED"
                 and by.loc[target].spatial_assignment_status=="ASSIGNED","Supported pair out of scope")
            decision.at[key,"disposition"]="EVIDENCE_SUPPORTED"
            decision.at[key,"disposition_reason"]=info["reason_code"]
            for c,k in [("evidence_reason","reason_code"),("evidence_url","evidence_url"),("check_section","check_section")]:
                decision.at[key,c]=info[k]
        else:
            match=ev[ev.declaration_key.eq(key)]
            if len(match)==0 and pd.notna(target):
                match=ev[((ev.source_station_key==r.source_station_key)&(ev.target_station_key==target))|
                         ((ev.target_station_key==r.source_station_key)&(ev.source_station_key==target))]
            if len(match):
                info=match.iloc[0]
                for c,k in [("evidence_reason","reason_code"),("evidence_url","evidence_url"),("check_section","check_section")]:
                    decision.at[key,c]=info[k]
    # A self-line declaration is not converted into a different raw declaration.
    # Mark the six associated records as superseded in this ledger only.
    endpoints={k for pair in pairs for k in pair}
    superseded=decision.review_status.eq("SAME_LINE_OR_BRANCH") & decision.source_station_key.isin(endpoints)
    decision.loc[superseded,"disposition"]="SUPERSEDED_SOURCE_DECLARATION"
    decision.loc[superseded,"disposition_reason"]="SELF_LINE_DECLARATION_REPLACED_BY_EVIDENCE_OVERLAY"

    overlay=[]
    for (a,b),r in pairs.items():
        x,y=by.loc[a],by.loc[b]
        overlay.append(dict(transfer_relation_key=hashlib.sha256(f"{a}|{b}".encode()).hexdigest(),
            source_station_key=a,target_station_key=b,source_station_name=x.station_name,
            source_line_name=x.line_name,target_station_name=y.station_name,target_line_name=y.line_name,
            distance_m=distance(x,y),distance_type="REPRESENTATIVE_POINT_STRAIGHT_LINE",
            check_section=r["check_section"],evidence_url=r["evidence_url"],
            evidence_reason=r["reason_code"],verification_level="PUBLIC_TOPOLOGY_SUPPORTED",
            transfer_time_seconds=None,routing_eligible=False))
    overlay=pd.DataFrame(overlay)
    need(not overlay.routing_eligible.any(),"Routing unexpectedly enabled")
    keys=set(zip(overlay.source_station_key,overlay.target_station_key))
    need(all((b,a) in keys for a,b in keys),"Overlay not symmetric")
    base=audit.copy()
    ready=base.review_status.eq("RECIPROCAL_CANDIDATE")
    base["disposition"]="EXISTING_RECIPROCAL_CANDIDATE"
    base["disposition_reason"]="STEP2_CANDIDATE"
    for col in ("evidence_reason","evidence_url","check_section"):
        base[col]=""
    bykey=decision
    for col in ("disposition","disposition_reason","evidence_reason","evidence_url","check_section"):
        base.loc[~ready,col]=base.loc[~ready,"declaration_key"].map(bykey[col])
    need(base.disposition.notna().all(),"Unclassified declaration")
    pd.testing.assert_frame_equal(base[audit.columns],audit)
    return base,overlay


def run(sync,out):
    if out.exists():
        raise FileExistsError("Choose a new run folder")
    paths={k:sync/v for k,v in dict(report="subway_coordinate_sync_validation_report.json",
        master="subway_station_master_synced.parquet",audit="subway_transfer_declaration_review.parquet",
        relations="subway_transfer_relation_candidate.parquet").items()}
    paths["evidence"]=Path(__file__).with_name("subway_transfer_review_evidence.csv")
    hashes={k:sha(v) for k,v in paths.items()}
    need(hashes["evidence"]==EVIDENCE_SHA,"Review evidence version mismatch")
    report=json.loads(paths["report"].read_text(encoding="utf-8-sig"))
    need(report["status"]=="STEP2_VALIDATED","STEP 2 not validated")
    for k in ("master","audit","relations"):
        need(report["output_sha256"][paths[k].name]==hashes[k],"STEP 2 hash mismatch: "+k)
    master,audit,relations=[pd.read_parquet(paths[k]) for k in ("master","audit","relations")]
    need(len(master)==445 and len(audit)==257 and len(relations)==208,"Unexpected STEP 2 counts")
    need(not audit.routing_eligible.any() and not relations.routing_eligible.any(),"Unexpected prior routing")
    evidence=pd.read_csv(paths["evidence"],dtype=str,keep_default_na=False,encoding="utf-8-sig")
    need(len(evidence)==24,"Expected 24 review items")
    ledger,overlay=apply_review(master,audit,evidence)
    counts=ledger.disposition.value_counts().to_dict()
    expected={"EXISTING_RECIPROCAL_CANDIDATE":208,"EVIDENCE_SUPPORTED":18,
              "PENDING_EVIDENCE":11,"EXCLUDED":14,"SUPERSEDED_SOURCE_DECLARATION":6}
    need(counts==expected,"Unexpected review distribution: "+str(counts))
    need(len(overlay)==32,"Expected 16 evidence-supported pairs")
    pending=ledger[ledger.disposition.eq("PENDING_EVIDENCE")]
    changes=ledger[ledger.disposition.ne("EXISTING_RECIPROCAL_CANDIDATE")]
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".rail_review_all_") as tmp:
        folder=Path(tmp)
        for name,df in {"subway_transfer_review_ledger.parquet":ledger,
                        "subway_transfer_evidence_overlay.parquet":overlay}.items():
            df.to_parquet(folder/name,index=False)
            pd.testing.assert_frame_equal(pd.read_parquet(folder/name),df.reset_index(drop=True))
        for name,df in {"subway_transfer_integrated_decisions.csv":changes,
                        "subway_transfer_remaining_review.csv":pending,
                        "subway_transfer_evidence_overlay.csv":overlay,
                        "subway_transfer_checks_1_4.csv":evidence}.items():
            df.to_csv(folder/name,index=False,encoding="utf-8-sig")
        need(all(sha(v)==hashes[k] for k,v in paths.items()),"Inputs changed")
        result=dict(status="STEP3_INTEGRATED_REVIEW_VALIDATED",service_approval="PENDING_REMAINING_REVIEW",
            declaration_records=len(ledger),disposition_counts=counts,
            evidence_supported_pairs=len(overlay)//2,overlay_directed_rows=len(overlay),
            checks_covered=["CHECK1","CHECK2","CHECK3","CHECK4"],
            routing_eligible_relations=0,input_sha256=hashes,
            output_sha256={f.name:sha(f) for f in folder.iterdir()},
            limitations=["Overlay is separate from original reciprocal candidates; it is not an active route graph.",
                         "Historical public sources establish topology, not current operation or transfer duration.",
                         "Seoul Gyeongui out-of-gate conditions remain pending; do not replace them with internal transfers.",
                         "Wangsimni ITX service ambiguity and missing Cheongnyangni Bundang station row remain pending.",
                         "Six self-line source declarations are superseded, not silently rewritten or counted as six new pairs.",
                         "The former checks 1-2 evidence CSV is superseded by the bundled checks 1-4 evidence."])
        (folder/"subway_transfer_integrated_validation_report.json").write_text(
            json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sync",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
