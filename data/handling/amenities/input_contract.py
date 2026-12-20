"""Validate selected run's real sidecars, hash, row counts, source keys and provenance."""
import pyarrow.parquet as pq
from data.common.manifest import read_json, file_entry
from data.common.promotion import require, token, safe
from data.handling.amenities.contracts import INPUTS, COMMON, EXTRA

def load_inputs(root, run):
    run=token(run)
    base=safe(root,f"storage/interim/amenities/d06_d07_d08/runs/{run}")
    summary=safe(root,f"storage/interim/_runs/d06_d07_d08/{run}/run_summary.json")
    evidence=[]; sources={}; counts={}; versions={}
    if summary.is_file():
        d=read_json(summary)
        require(d.get("run_id")==run and d.get("limited_test") is None and
                set(INPUTS)<=set(d.get("written",[])) and not set(INPUTS)&set(d.get("errors",{})),
                "Incomplete or limited D07 run summary")
        evidence.append(summary)
    for n in INPUTS:
        folder=base/n; p=folder/f"{n}_cleaned.parquet"
        m,s,v=[read_json(folder/f) for f in ("manifest.json","schema.json","validation_report.json")]
        require(all(x.get("dataset_id")==n for x in (m,s,v)),f"{n}: dataset mismatch")
        require(m.get("run_id")==run and m.get("limit") is None and v.get("limited_test") is None
                and m.get("status") in {"success","partial"} and v.get("result") in {"PASS","WARNING"}
                and v.get("reconciliation_difference")==0,f"{n}: invalid preprocessing run")
        files={x["path"]:x for x in m["files"]}
        for q in (p,folder/"schema.json",folder/"validation_report.json"):
            require(q.name in files and file_entry(q,folder)==files[q.name],f"{n}: manifest mismatch {q.name}")
        pf=pq.ParquetFile(p)
        require(set(pf.schema_arrow.names)==set(s["output_columns"]) and
                set(COMMON+EXTRA[n])<=set(pf.schema_arrow.names),f"{n}: schema mismatch")
        count=pf.metadata.num_rows
        require(count==v["accepted"]==v["output_records"] and count>0 and
                v["input_records"]==sum(v[k] for k in ("accepted","rejected","duplicate","out_of_scope")),
                f"{n}: count mismatch")
        ids=pf.read(columns=["record_id","facility_id","source_dataset_id","source_version","quality_status"])
        for field in ("record_id","facility_id"):
            require(ids[field].null_count==0 and len(ids[field].unique())==count and "" not in ids[field].unique().to_pylist(),
                    f"{n}: duplicate or null {field}")
        require(ids["source_dataset_id"].unique().to_pylist()==[n] and
                ids["source_version"].unique().to_pylist()==[m["source_version"]] and
                set(ids["quality_status"].unique().to_pylist())<={"PASS","WARNING"},f"{n}: lineage mismatch")
        sources[n]=p; counts[n]=count; versions[n]=m["source_version"]
        evidence.extend([p,folder/"manifest.json",folder/"schema.json",folder/"validation_report.json"])
    return sources,counts,versions,evidence,summary.is_file()
