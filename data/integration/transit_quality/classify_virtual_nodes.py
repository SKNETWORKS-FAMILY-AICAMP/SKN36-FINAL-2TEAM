"""Classify explicitly virtual-labelled route nodes without deleting source data."""
from __future__ import annotations
import argparse
import csv
import json
import tempfile
import hashlib
from collections import Counter, defaultdict
from pathlib import Path

CONFIRMED = "NATIONAL_MATCH_CONFIRMED"
VIRTUAL = "VIRTUAL_NODE_REVIEW"
POLICY = "SOURCE_VIRTUAL_LABEL_V1"

def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def classify(row, occurrences):
    """The source label proves a classification, not boarding rights."""
    if not occurrences:
        raise ValueError("Missing route occurrences")
    if len(occurrences) != row["route_occurrence_count"]:
        raise ValueError("Route occurrence count mismatch")
    if any(r["node_id"] != row["node_id"] or r["stop_name"] != row["route_stop_name"] for r in occurrences):
        raise ValueError("Route source identity/label mismatch")
    status = row["resolution_status"]
    if status == CONFIRMED:
        if not row["national_stop_id"]:
            raise ValueError("Confirmed node without national ID")
        return "NATIONAL_LINKED", False, "NATIONAL_ID_CONFIRMED"
    if row["national_stop_id"] is not None:
        raise ValueError("Unconfirmed node has national ID")
    if status == VIRTUAL and all("가상" in (r["stop_name"] or "") for r in occurrences):
        return "SOURCE_VIRTUAL_LABEL", False, "EXPLICIT_SOURCE_LABEL"
    return "PENDING_MAPPING", True, status

def run(prior, routes, out):
    import pyarrow as pa
    import pyarrow.parquet as pq
    prior, routes, out = map(Path,(prior,routes,out))
    if out.exists():
        raise FileExistsError(out)
    resolution=prior/"bus_stop_national_resolution.parquet"
    report_path=prior/"bus_stop_national_validation_report.json"
    paths={"prior_resolution":resolution,"prior_report":report_path,"routes":routes}
    hashes={k:sha(v) for k,v in paths.items()}
    previous=json.loads(report_path.read_text(encoding="utf-8-sig"))
    if previous["status"]!="STAGING_VALIDATED":
        raise ValueError("Expected validated first-pass run")
    if previous["output_sha256"][resolution.name]!=hashes["prior_resolution"]:
        raise ValueError("Prior output hash mismatch")
    if previous["input_sha256"]["routes"]!=hashes["routes"]:
        raise ValueError("Route source version mismatch")
    rows=pq.read_table(resolution).to_pylist()
    keys={r["route_node_key"] for r in rows}
    if len(keys)!=len(rows) or None in keys or len(rows)!=previous["target_unmatched_nodes"]:
        raise ValueError("Prior node count/keys mismatch")
    if Counter(r["resolution_status"] for r in rows)!=previous["resolution_counts"]:
        raise ValueError("Prior status count mismatch")
    grouped=defaultdict(list)
    for r in pq.read_table(routes,columns=["route_node_key","node_id","stop_name"]).to_pylist():
        if r["route_node_key"] in keys:
            grouped[r["route_node_key"]].append(r)
    result=[]
    for row in rows:
        state,needs_mapping,reason=classify(row,grouped[row["route_node_key"]])
        result.append(dict(row, mapping_work_status=state, needs_physical_id_mapping=needs_mapping,
                           classification_reason=reason,
                           boarding_status="UNKNOWN",
                           exclude_from_physical_stop_candidates=(state=="SOURCE_VIRTUAL_LABEL"),
                           source_label_review_status="PENDING_OFFICIAL_CONFIRMATION" if state=="SOURCE_VIRTUAL_LABEL" else "NOT_APPLICABLE"))
    virtual=[r for r in result if r["mapping_work_status"]=="SOURCE_VIRTUAL_LABEL"]
    pending=[r for r in result if r["needs_physical_id_mapping"]]
    counts=Counter(r["mapping_work_status"] for r in result)
    if counts["NATIONAL_LINKED"]!=previous["confirmed_national_nodes"] or len(virtual)+len(pending)!=previous["pending_nodes"]:
        raise ValueError("Mapping count reconciliation failed")
    if any(r["national_stop_id"] is not None for r in virtual+pending):
        raise ValueError("Virtual/pending node acquired an ID")
    if sum(r["route_occurrence_count"] for r in result)!=previous["target_route_occurrences"]:
        raise ValueError("Occurrence count mismatch")
    if hashes!={k:sha(v) for k,v in paths.items()}:
        raise ValueError("Source changed during run")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".virtual_nodes_",dir=out.parent) as tmp:
        folder=Path(tmp)
        parquet=folder/"bus_stop_national_resolution_virtual_classified.parquet"
        pq.write_table(pa.Table.from_pylist(result),parquet,compression="zstd")
        for filename, selected in [("bus_stop_virtual_label_review.csv",virtual),("bus_stop_remaining_mapping_review.csv",pending)]:
            with (folder/filename).open("w",encoding="utf-8-sig",newline="") as f:
                writer=csv.DictWriter(f,fieldnames=list(result[0]))
                writer.writeheader()
                writer.writerows(selected)
            with (folder/filename).open(encoding="utf-8-sig",newline="") as f:
                if [r["route_node_key"] for r in csv.DictReader(f)]!=[r["route_node_key"] for r in selected]:
                    raise ValueError("CSV readback mismatch")
        if pq.read_table(parquet).to_pylist()!=result:
            raise ValueError("Parquet readback mismatch")
        summary=dict(status="STAGING_VALIDATED",policy=POLICY,service_eligibility="PENDING",
                     prior_nodes=len(rows),national_linked=counts["NATIONAL_LINKED"],
                     explicitly_virtual_labelled=len(virtual),remaining_mapping_nodes=len(pending),
                     virtual_official_confirmation_pending=len(virtual),
                     virtual_route_occurrences=sum(r["route_occurrence_count"] for r in virtual),
                     remaining_mapping_reasons=dict(Counter(r["resolution_status"] for r in pending)),
                     virtual_coordinate_scope=dict(Counter(r["route_scope_status"] for r in virtual)),
                     source_route_records=previous["source_route_records"],
                     route_records_modified=0,source_rows_deleted=0,
                     input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
                     limitations=["Explicit source label classification only; boarding rights UNKNOWN.",
                                  "Virtual nodes excluded from physical-stop matching workload, not deleted from routes.",
                                  "Previously confirmed national IDs and original resolution status preserved.",
                                  "No passenger-service authorization or physical stop counting approval."])
        (folder/"bus_stop_virtual_classification_report.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
        if out.exists():
            raise FileExistsError(out)
        folder.rename(out)
    return summary

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("prior","routes","out"):
        p.add_argument("--"+name,required=True,type=Path)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
if __name__=="__main__":
    main()
