"""Build a subway-only validated handoff from existing #98 runs; no route activation."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import pandas as pd


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def equal(a, b):
    a, b = a.reset_index(drop=True), b.reset_index(drop=True)
    pd.testing.assert_frame_equal(a.isna(), b.isna())
    pd.testing.assert_frame_equal(
        a.astype(object).where(a.notna(), None),
        b.astype(object).where(b.notna(), None),
        check_dtype=False, check_exact=True)


def check_spatial(master, spatial, counts):
    key = "handled_record_id"
    need(master[key].is_unique and spatial[key].is_unique
         and set(master[key]) == set(spatial[key]), "Station assignment key mismatch")
    cols = ["effective_lat", "effective_lon", "admin_dong_id", "included_in_observed_count"]
    equal(master.set_index(key)[cols],
          spatial.set_index(key).loc[master[key], cols])
    groups = ["admin_dong_id", "dataset", "source_group"]
    need(not counts.duplicated(groups).any(), "Duplicate count keys")
    dest = counts.set_index(groups)
    for col, mask in (
        ("assigned_record_count", spatial.assignment_status.eq("ASSIGNED")),
        ("observed_count", spatial.included_in_observed_count),
    ):
        actual = spatial.loc[mask].groupby(groups).size()
        need(set(actual.index).issubset(set(dest.index)), "Missing count group")
        need(dest[col].eq(actual.reindex(dest.index, fill_value=0)).all(),
             "Count mismatch: " + col)


def check_candidates(master, registry, base, overlay):
    keys = ["source_station_key", "target_station_key"]
    need(len(registry) == 240 and len(base) == 208 and len(overlay) == 32,
         "Unexpected candidate coverage")
    station_ids = set(master.handled_record_id)
    pairs = set(zip(registry[keys[0]], registry[keys[1]]))
    need(len(pairs) == 240 and all(a != b and a in station_ids and b in station_ids
         and (b, a) in pairs for a, b in pairs), "Invalid or asymmetric candidate")
    expected = base[keys].copy()
    expected["verification_level"] = "RECIPROCAL_CANDIDATE"
    expected["evidence_url"] = None
    expected = pd.concat([expected, overlay[keys+["verification_level","evidence_url"]]],
                         ignore_index=True)
    equal(registry[expected.columns].sort_values(keys), expected.sort_values(keys))
    need(registry.routing_eligible.eq(False).all() and registry.service_ready.eq(False).all()
         and registry.transfer_time_seconds.isna().all(), "Unexpected routing/time activation")


def run(reference, sync, integrated, closeout, out):
    need(not out.exists(), "Use a new output folder")
    srp = sync/"subway_coordinate_sync_validation_report.json"
    irp = integrated/"subway_transfer_integrated_validation_report.json"
    crp = closeout/"subway_transfer_closeout_validation_report.json"
    sr, ir, cr = [json.loads(p.read_text(encoding="utf-8-sig")) for p in (srp, irp, crp)]
    need(sr["status"] == "STEP2_VALIDATED"
         and ir["status"] == "STEP3_INTEGRATED_REVIEW_VALIDATED"
         and cr["status"] == "STEP3_REVIEW_DOCUMENTED_WITH_SERVICE_LIMITATIONS"
         and cr["service_approval"] == "BLOCKED_BY_DEPENDENCIES", "Unexpected source run status")
    need(cr["input_sha256"]["sync_report"] == sha(srp)
         and cr["input_sha256"]["report"] == sha(irp)
         and ir["input_sha256"]["report"] == sha(srp), "Run chain mismatch")
    verified = {}

    def checked(folder, name, expected):
        p = folder/name
        need(sha(p) == expected, "Hash mismatch: " + str(p))
        verified[p] = expected
        return p

    def prior(key, name):
        return checked(reference, name, sr["input_sha256"][key])

    def produced(folder, report, name):
        return checked(folder, name, report["output_sha256"][name])

    for p in (srp, irp, crp):
        verified[p] = sha(p)
    raw = prior("stations","subway_station_master.parquet")
    lines = prior("lines","subway_line_master.parquet")
    declarations = prior("declarations","subway_transfer_declaration.parquet")
    mp = produced(sync,sr,"subway_station_master_synced.parquet")
    ap = produced(sync,sr,"facility_admin_dong_assignment.parquet")
    cp = produced(sync,sr,"admin_dong_observed_record_counts.parquet")
    bp = produced(sync,sr,"subway_transfer_relation_candidate.parquet")
    op = produced(integrated,ir,"subway_transfer_evidence_overlay.parquet")
    lp = produced(integrated,ir,"subway_transfer_review_ledger.parquet")
    fp = produced(closeout,cr,"subway_transfer_review_final.parquet")
    rp = produced(closeout,cr,"subway_transfer_candidate_registry.parquet")
    for key,p in (("master",mp),("relations",bp),("overlay",op),("ledger",lp)):
        need(cr["input_sha256"][key] == verified[p], "Closeout lineage mismatch: "+key)
    raw_df, master, line_df, decl, ledger, final, registry, base, overlay = [
        pd.read_parquet(p) for p in (raw,mp,lines,declarations,lp,fp,rp,bp,op)]
    need(len(raw_df)==len(master)==445 and len(line_df)==25 and len(decl)==len(final)==257,
         "Unexpected master or declaration coverage")
    equal(master[raw_df.columns],raw_df)
    need(master.handled_record_id.is_unique and line_df.handled_record_id.is_unique
         and decl.handled_record_id.is_unique and final.declaration_key.is_unique
         and set(master.line_key).issubset(set(line_df.handled_record_id))
         and set(decl.station_key).issubset(set(master.handled_record_id))
         and set(final.declaration_key)==set(decl.handled_record_id), "Source key mismatch")
    need(int(master.coordinate_policy.ne("ORIGINAL_UNCHANGED").sum())==47,
         "Coordinate repair coverage mismatch")
    spatial=pd.read_parquet(ap,filters=[("dataset","=","subway_station_master")])
    counts=pd.read_parquet(cp,filters=[("dataset","=","subway_station_master")])
    need(len(spatial)==445 and int(counts.observed_count.sum())==410, "Unexpected subway spatial coverage")
    check_spatial(master,spatial,counts)
    equal(final[ledger.columns],ledger)
    pending=final[final.disposition.eq("PENDING_EVIDENCE")]
    need(len(pending)==11 and pending.closeout_review_pair_id.nunique()==8
         and pending.closeout_final_review_decision.notna().all()
         and pending.closeout_evidence_summary.notna().all()
         and final.review_complete.eq(True).all() and final.service_ready.eq(False).all(),
         "Incomplete transfer closeout")
    check_candidates(master,registry,base,overlay)
    files = {
        "subway_station_master.parquet":mp,
        lines.name:lines, declarations.name:declarations,
        bp.name:bp, op.name:op, fp.name:fp, rp.name:rp,
        srp.name:srp, irp.name:irp, crp.name:crp,
    }
    for folder,report,names in (
        (sync,sr,["subway_coordinate_spatial_sync.csv","subway_prior_coordinate_repairs_preserved.csv",
                  "subway_admin_dong_count_delta.csv"]),
        (integrated,ir,["subway_transfer_checks_1_4.csv"]),
        (closeout,cr,["subway_transfer_last_eight_decisions.csv","subway_transfer_last_eleven_declarations.csv",
                      "subway_transfer_followup_dependencies.csv"]),
    ):
        for name in names:
            files[name]=produced(folder,report,name)
    deps=pd.read_csv(files["subway_transfer_followup_dependencies.csv"],dtype=str,keep_default_na=False)
    need(len(deps)==8 and deps.review_pair_id.is_unique
         and set(deps.review_pair_id)==set(pending.closeout_review_pair_id),
         "Follow-up dependency coverage mismatch")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".subway_handoff_") as tmp:
        folder=Path(tmp)
        for name,src in files.items():
            shutil.copyfile(src,folder/name)
            need(sha(folder/name)==verified[src],"Copied bytes mismatch: "+name)
        for name,df in (("subway_station_admin_dong_assignment.parquet",spatial),
                        ("subway_admin_dong_observed_record_counts.parquet",counts)):
            df=df.reset_index(drop=True)
            df.to_parquet(folder/name,index=False)
            equal(pd.read_parquet(folder/name),df)
        need(all(sha(p)==h for p,h in verified.items()),"Source changed during run")
        report=dict(status="SUBWAY_HANDLING_FINAL_VALIDATED",service_approval="BLOCKED_BY_DEPENDENCIES",
                    station_records=445,line_records=25,declaration_records=257,
                    coordinate_overrides=47,spatial_records=445,observed_station_records=410,
                    unassigned_station_records=35,candidate_pairs=120,candidate_directed_rows=240,
                    last_pairs_reviewed=8,unreviewed_last_declarations=0,
                    unresolved_service_dependencies=8,routing_eligible_relations=0,
                    source_sha256={str(p):h for p,h in verified.items()},
                    output_sha256={p.name:sha(p) for p in folder.iterdir()},
                    limitations=[
                        "Subway-only staging handoff; does not overwrite production or other facility snapshots.",
                        "Full facility assignment/count snapshots remain in the sync run; only subway slices exported.",
                        "Candidate registry is not a timetable, route graph, fare engine or service approval.",
                        "All eight recorded follow-up dependencies remain; no fabricated history/station/time.",
                        "Source dispositions are preserved; closeout fields record final review decisions."])
        (folder/"subway_handling_final_validation_report.json").write_text(
            json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("reference","sync","integrated","closeout","out"):
        parser.add_argument("--"+key,type=Path,required=True)
    print(json.dumps(run(**vars(parser.parse_args())),ensure_ascii=False,indent=2))
