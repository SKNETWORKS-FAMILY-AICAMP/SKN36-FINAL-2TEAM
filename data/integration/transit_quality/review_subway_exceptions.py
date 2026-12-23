"""STEP 3: disposition transfer exceptions and propose identity matches for review."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import pandas as pd
from .review_subway_transfers import station_name, line_name, distance

EMPTY_TARGETS = {"없음", "해당없음", "", "nan"}
# Explicit review aliases only. These never create transfer edges.
NAME_ALIASES = {"총신대입구": "이수"}
LINE_ALIASES = {"GTX": "GTX-A"}


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def need(value, message):
    if not value:
        raise ValueError(message)


def disposition(row):
    status = row["review_status"]
    if status == "SAME_LINE_OR_BRANCH":
        return "EXCLUDED", "SAME_LINE_NOT_INTERLINE_TRANSFER"
    if status == "SOURCE_OUT_OF_SCOPE":
        return "EXCLUDED", "OUTSIDE_CURRENT_SEOUL_SCOPE"
    if status == "TRANSFER_NEGATIVE" and str(row["target_line_raw"]).strip() in EMPTY_TARGETS:
        return "EXCLUDED", "NO_TRANSFER_TARGET_DECLARED"
    reasons = {
        "TRANSFER_NEGATIVE": "EXPLICIT_TARGET_WITH_NEGATIVE_FLAG",
        "RECIPROCAL_FLAG_CONFLICT": "CONFLICTING_SOURCE_FLAGS",
        "ONE_SIDED_DECLARATION": "REVERSE_DECLARATION_OR_EXTERNAL_EVIDENCE_REQUIRED",
        "COORDINATE_DISTANCE_REVIEW": "STATION_LAYOUT_AND_TRANSFER_PATH_EVIDENCE_REQUIRED",
        "TARGET_NOT_FOUND": "STATION_IDENTITY_OR_LINE_MAPPING_REQUIRED",
    }
    need(status in reasons, "Unhandled exception status: "+status)
    return "PENDING_EVIDENCE", reasons[status]


def classify(exceptions):
    need(exceptions.declaration_key.is_unique, "Duplicate declaration keys")
    rows = []
    for r in exceptions.to_dict("records"):
        state, reason = disposition(r)
        rows.append(dict(r, disposition=state, disposition_reason=reason,
                         decision_basis="SOURCE_RECORD_AND_CURRENT_PROJECT_SCOPE",
                         routing_eligible=False))
    return pd.DataFrame(rows)


def identity_candidates(pending, master):
    m = master.copy()
    m["_name"] = m.station_name.map(station_name).map(lambda v: NAME_ALIASES.get(v,v))
    m["_line"] = m.line_name.map(line_name)
    by = m.set_index("handled_record_id")
    candidates = []
    for r in pending[pending.review_status.eq("TARGET_NOT_FOUND")].itertuples():
        source = by.loc[r.source_station_key]
        target_line = LINE_ALIASES.get(line_name(r.target_line_raw), line_name(r.target_line_raw))
        hits = m[(m["_name"] == source["_name"]) & (m["_line"] == target_line) &
                 (m.handled_record_id != r.source_station_key) &
                 m.spatial_assignment_status.eq("ASSIGNED")]
        for target in hits.itertuples(index=False):
            candidates.append(dict(declaration_key=r.declaration_key,
                source_station_key=r.source_station_key, source_station_name=r.source_station_name,
                source_line_name=r.source_line_name, target_line_raw=r.target_line_raw,
                target_station_key=target.handled_record_id, target_station_name=target.station_name,
                target_line_name=target.line_name, distance_m=distance(source,target),
                identity_candidate_count=len(hits), mapping_basis="EXPLICIT_REVIEW_ALIAS_OR_EXISTING_NORMALIZATION",
                approval_status="REVIEW_REQUIRED", routing_eligible=False))
    cols = ["declaration_key","source_station_key","source_station_name","source_line_name",
            "target_line_raw","target_station_key","target_station_name","target_line_name",
            "distance_m","identity_candidate_count","mapping_basis","approval_status","routing_eligible"]
    return pd.DataFrame(candidates,columns=cols)


def run(sync,out):
    if out.exists():
        raise FileExistsError("Choose a new run directory")
    paths = {k:sync/v for k,v in {
        "report":"subway_coordinate_sync_validation_report.json",
        "master":"subway_station_master_synced.parquet",
        "audit":"subway_transfer_declaration_review.parquet",
        "exceptions":"subway_transfer_exception_review.csv",
        "relations":"subway_transfer_relation_candidate.parquet"}.items()}
    hashes = {k:sha(v) for k,v in paths.items()}
    prior = json.loads(paths["report"].read_text(encoding="utf-8-sig"))
    need(prior["status"] == "STEP2_VALIDATED", "Expected validated STEP 2")
    for k in ("master","audit","exceptions","relations"):
        need(prior["output_sha256"][paths[k].name] == hashes[k], "STEP 2 output mismatch: "+k)
    master,audit,relations = [pd.read_parquet(paths[k]) for k in ("master","audit","relations")]
    ex = pd.read_csv(paths["exceptions"],dtype={"declaration_key":str})
    need(len(master)==445 and master.handled_record_id.is_unique, "Master coverage mismatch")
    need(len(audit)==257 and audit.declaration_key.is_unique, "Audit coverage mismatch")
    expected=audit[audit.review_status.ne("RECIPROCAL_CANDIDATE")]
    need(len(ex)==49 and set(ex.declaration_key)==set(expected.declaration_key), "Exception coverage mismatch")
    by=expected.set_index("declaration_key")
    for r in ex.itertuples():
        need(r.review_status==by.at[r.declaration_key,"review_status"], "Exception status mismatch")
    need(not audit.routing_eligible.any() and not relations.routing_eligible.any(), "Unexpected routing activation")
    result=classify(ex)
    pending=result[result.disposition.eq("PENDING_EVIDENCE")]
    excluded=result[result.disposition.eq("EXCLUDED")]
    need(len(excluded)==20 and len(pending)==29, "Unexpected disposition counts")
    candidates=identity_candidates(pending,master)
    # Review every declaration in one ledger; source classifications are preserved.
    ledger=audit.merge(result[["declaration_key","disposition","disposition_reason","decision_basis"]],
                       on="declaration_key",how="left",validate="1:1")
    ready=ledger.review_status.eq("RECIPROCAL_CANDIDATE")
    ledger.loc[ready,"disposition"]="EXISTING_RECIPROCAL_CANDIDATE"
    ledger.loc[ready,"disposition_reason"]="CANDIDATE_ONLY_PENDING_SERVICE_APPROVAL"
    ledger.loc[ready,"decision_basis"]="STEP2_RECIPROCAL_DECLARATIONS"
    need(ledger.disposition.notna().all(), "Unclassified declaration")
    need(all(sha(v)==hashes[k] for k,v in paths.items()), "Input changed during review")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".rail_step3_") as tmp:
        folder=Path(tmp)
        frames={"subway_transfer_exception_decisions.csv":result,
                "subway_transfer_pending_evidence.csv":pending,
                "subway_transfer_identity_candidates.csv":candidates}
        for name,frame in frames.items():
            frame.to_csv(folder/name,index=False,encoding="utf-8-sig")
        ledger.to_parquet(folder/"subway_transfer_decision_ledger.parquet",index=False)
        pd.testing.assert_frame_equal(pd.read_parquet(folder/"subway_transfer_decision_ledger.parquet"),ledger)
        report=dict(status="STEP3_TRIAGE_VALIDATED",service_approval="PENDING_EVIDENCE",
            declaration_records=len(ledger),existing_reciprocal_candidate_declarations=int(ready.sum()),
            reviewed_exceptions=len(result),excluded_declarations=len(excluded),
            pending_evidence_declarations=len(pending),identity_candidate_rows=len(candidates),
            excluded_reasons=excluded.disposition_reason.value_counts().to_dict(),
            pending_statuses=pending.review_status.value_counts().to_dict(),
            new_transfer_edges=0,routing_eligible_relations=0,input_sha256=hashes,
            output_sha256={f.name:sha(f) for f in folder.iterdir()},
            limitations=["Exclusions concern individual declarations within the current scope, not real-world station connectivity.",
                         "Explicit name and GTX aliases generate review candidates only; they do not prove transfers.",
                         "29 declarations still need supporting evidence; this is not final resolution of STEP 3.",
                         "Synced master, spatial results and previous transfer relations remain unchanged."])
        (folder/"subway_transfer_step3_validation_report.json").write_text(
            json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sync",required=True,type=Path)
    p.add_argument("--out",required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
