"""D07 staging-only pipeline. Uses common manifests/validation/approval with compact lineage."""
import argparse
from collections import Counter
from pathlib import Path
import platform, sys, subprocess
import pyarrow as pa
import pyarrow.parquet as pq
from data.common.manifest import file_entry, new_run_id, now_kst, read_json, write_json_atomic, write_manifest
from data.common.promotion import DATA, safe, token, staging, require
from data.common.validation import check_files, check_reproducibility, write_report
from data.common.metadata import get_schema, save_xlsx
from data.common.approval import create_pending
from data.common.pipeline import report_path
from data.handling.amenities.contracts import DATASET, VERSION, MASTER, CANDIDATE, LINEAGE
from data.handling.amenities.input_contract import load_inputs
from data.handling.amenities.classification import load_mapping
from data.handling.amenities.handle_facilities import load_facilities, find_candidates, key, DISTANCE_M

MASTER_FILE="amenity_facility_master.parquet"
CANDIDATE_FILE="amenity_duplicate_candidate.parquet"
NAMES=[MASTER_FILE,CANDIDATE_FILE]

def validate_outputs(rows,pairs,counts):
    ids={r["handled_record_id"] for r in rows}
    require(len(ids)==len(rows)==sum(counts.values()),"Master PK/count mismatch")
    require(Counter(r["source_dataset_id"] for r in rows)==counts,"Source count mismatch")
    require(len({(r["source_dataset_id"],r["source_record_id"]) for r in rows})==len(rows),"Source FK duplicate")
    require(all(r["handled_record_id"] and r["facility_name"] and r["source_facility_id"] and r["admin_dong_id"] is None for r in rows),"Invalid master/null or premature admin mapping")
    pair_ids={r["handled_record_id"] for r in pairs}
    require(len(pair_ids)==len(pairs),"Candidate PK duplicate")
    require(all(p["left_facility_key"] in ids and p["right_facility_key"] in ids and
                p["left_facility_key"]<p["right_facility_key"] and p["distance_m"]>=0 for p in pairs),"Candidate FK invalid")
    degrees=Counter(k for p in pairs for k in (p["left_facility_key"],p["right_facility_key"]))
    require(all(r["candidate_count"]==degrees[r["handled_record_id"]] for r in rows),"Candidate degrees disagree")
    return {MASTER_FILE:dict(status="PASS",records=len(rows),errors={}),CANDIDATE_FILE:dict(status="PASS",records=len(pairs),errors={})}

def write_verified(path,rows,schema):
    table=pa.Table.from_pylist(rows,schema=schema)
    pq.write_table(table,path,compression="zstd",row_group_size=65536)
    require(pq.read_table(path).equals(table),f"Readback mismatch {path.name}")

def write_lineage(root,base,rows,pairs,sources):
    path=root/base/"lineage.parquet"
    master=(base/MASTER_FILE).as_posix(); candidate=(base/CANDIDATE_FILE).as_posix()
    sourcepaths={s:p.relative_to(root).as_posix() for s,p in sources.items()}
    def edge(out,rid,src,sid):
        return dict(lineage_id=key("edge",out,rid,src,sid),handled_record_id=rid,output_file=out,
                    input_file=src,input_record_id=sid,relation_type="SOURCE_RECORD")
    def edges():
        for r in rows:yield edge(master,r["handled_record_id"],sourcepaths[r["source_dataset_id"]],r["source_record_id"])
        for p in pairs:
            for k in ("left_facility_key","right_facility_key"):yield edge(candidate,p["handled_record_id"],master,p[k])
    # Write bounded batches and compare readback to independently regenerated ordered relations.
    def batches():
        chunk=[]
        for e in edges():
            chunk.append(e)
            if len(chunk)==65536:yield pa.RecordBatch.from_pylist(chunk,schema=LINEAGE);chunk=[]
        if chunk:yield pa.RecordBatch.from_pylist(chunk,schema=LINEAGE)
    with pq.ParquetWriter(path,LINEAGE,compression="zstd") as w:
        for batch in batches():w.write_batch(batch)
    pf=pq.ParquetFile(path)
    expected=len(rows)+2*len(pairs)
    require(pf.metadata.num_rows==expected,"Incomplete lineage")
    for a,b in zip(batches(),pf.iter_batches(batch_size=65536),strict=True):
        require(a.equals(b),"Lineage readback mismatch")
    return expected

def run(args,root=DATA):
    root=Path(root).resolve(); rid=token(args.run_id or new_run_id())
    base=staging(DATASET,rid); stage=safe(root,base.as_posix())
    meta=safe(root,f"validation/{DATASET}/handling/runs/{rid}")
    reportfile=report_path(root,DATASET,rid)
    require(not any(p.exists() for p in (stage,meta,reportfile)),"Run already exists")
    pipeline=dict(dataset_id=DATASET,run_id=rid,status="RUNNING",started_at=now_kst(),stages=[])
    write_json_atomic(reportfile,pipeline)
    try:
        source_runs=getattr(args,"source_runs",None)
        sources,counts,versions,evidence,has_summary=load_inputs(root,args.preprocess_run,source_runs=source_runs)
        mapping_path=safe(root,"configs/amenity_category_mapping.csv")
        evidence.append(mapping_path); mapping=load_mapping(mapping_path)
        entries=[file_entry(p,root) for p in evidence]
        context=dict(version=VERSION,preprocess_run=args.preprocess_run,python=platform.python_version(),pyarrow=pa.__version__,
            inputs=entries,implementation={p.name:file_entry(p,p.parent)["sha256"] for p in sorted(Path(__file__).parent.glob("*.py"))})
        if source_runs is not None:
            context["source_runs"]=dict(source_runs)
        prev=None
        if args.previous_run:
            prev=token(args.previous_run)
            require(prev!=rid,"Same run comparison")
            prior=safe(root,f"validation/{DATASET}/handling/runs/{prev}/run_context.json")
            require(read_json(prior)==context,"Previous run differs in input/code/environment")
        pipeline["stages"].append(dict(stage="input_validation",status="PASS"))
        print("Input rows:",counts,flush=True)
        rows=load_facilities(sources,mapping); pairs=find_candidates(rows)
        results=validate_outputs(rows,pairs,counts)
        audit=dict(inputs=counts,source_versions=versions,input_run_summary_verified=has_summary,
            output_records={MASTER_FILE:len(rows),CANDIDATE_FILE:len(pairs)},
            category_group_counts=dict(Counter(r["category_group"] for r in rows)),
            category_leaf_source_count=len({r["source_type_code"] for r in rows if r["source_dataset_id"]=="stores"}),
            classification_status=dict(Counter(r["classification_status"] for r in rows)),
            scope_status=dict(Counter(r["scope_status"] for r in rows)),count_policy=dict(Counter(r["count_policy"] for r in rows)),
            scope_by_source={s:dict(Counter(r["scope_status"] for r in rows if r["source_dataset_id"]==s)) for s in counts},
            duplicate_status=dict(Counter(r["duplicate_status"] for r in rows)),
            candidate_status=dict(Counter(p["match_status"] for p in pairs)),
            candidate_source_pairs=dict(Counter("|".join(sorted((p["left_source"],p["right_source"]))) for p in pairs)),
            coordinate_status=dict(Counter(r["coordinate_status"] for r in rows)),
            candidate_distance_m=DISTANCE_M,physical_merges=0,administrative_mapping="PENDING",
            blocked=["admin_boundary_issue_81","facility_category_approval","candidate_review","source_rights_and_independent_approval","source_completeness"])
        print("Master/candidate rows:",len(rows),len(pairs),flush=True)
        stage.mkdir(parents=True,exist_ok=False)
        write_verified(stage/MASTER_FILE,rows,MASTER);write_verified(stage/CANDIDATE_FILE,pairs,CANDIDATE)
        lineage_count=write_lineage(root,base,rows,pairs,sources)
        del rows,pairs
        pipeline["stages"].append(dict(stage="handle",status="PASS"))
        outputs=[file_entry(stage/n,root) for n in [*NAMES,"lineage.parquet"]]
        reproduction="NOT_RUN"
        if prev:
            old={n:safe(root,(staging(DATASET,prev)/n).as_posix()) for n in NAMES}
            reproduction="PASS" if check_reproducibility(old,{n:stage/n for n in NAMES}) else "FAIL"
        tests="NOT_RUN"
        if args.run_tests:
            rc=subprocess.run([sys.executable,"-m","pytest","-q",str(root/"tests/test_amenity_handling.py")],cwd=root.parent).returncode
            tests="PASS" if rc==0 else "FAIL"
        warnings=["Staging only; no service approval, no physical facility deduplication or administrative aggregation.",
            "Culture datasets are nationwide/unverified scope; do not count as Seoul until spatial join.",
            "Store medical/pharmacy rows retained as secondary source; unmatched secondary rows require review.",
            "Exact normalized-name/category candidates within 30m or exact address are review-only; renamed/alias/missing-coordinate duplicates may remain.",
            "Category mapping is a project proposal, not an authoritative taxonomy; store coverage is limited to observed leaf codes.",
            "Source rights, collection completeness and coordinate provenance review pending."]
        if not has_summary:warnings.append("Global run_summary absent; all eight full-run dataset sidecars and hashes verified individually.")
        meta.mkdir(parents=True,exist_ok=False)
        write_manifest(meta/"manifest.json",dict(dataset_id=DATASET,run_id=rid,created_at=now_kst(),
            inputs=entries,outputs=outputs,status="PENDING_APPROVAL",python_version=platform.python_version()))
        schemas={n:get_schema(stage/n) for n in [*NAMES,"lineage.parquet"]}
        write_json_atomic(meta/"schema.json",dict(schema_kind="observed_output_schema",files=schemas))
        write_report(meta/"validation_report.json",DATASET,rid,results,checks=dict(
            file_integrity="PASS" if check_files(root,entries+outputs) else "FAIL",lineage_integrity="PASS",
            reproducibility=reproduction,pytest_status=tests),warnings=warnings)
        report=read_json(meta/"validation_report.json")
        save_xlsx(meta/"data_dictionary.xlsx",["파일명","컬럼명","타입","NULL 허용"],
            [[n,f["column"],f["type"],f["nullable"]] for n,fields in schemas.items() for f in fields])
        save_xlsx(meta/"feature_definition.xlsx",["파생 항목","생성 기준","활용 목적"],[
            ("handled_record_id","source dataset + facility ID + source version hash","원천 레코드 단위 식별"),
            ("category_code","상가 247개 관측 소분류 매핑 및 전문 원천 분류","표준 분류 검토"),
            ("count_policy","SOURCE_PREFERRED_REVIEW / SECONDARY_HEALTH_REVIEW / SCOPE_REVIEW 등","중복 및 지역 검토; 운영 집계 금지"),
            ("duplicate_status","동일 정규화 명칭·유사 유형·30m 이내 또는 동일 주소","중복 후보 검토"),
            ("admin_dong_id","NULL until verified spatial join","행정동 연계 대기")])
        write_json_atomic(meta/"amenity_quality_report.json",audit);write_json_atomic(meta/"run_context.json",context)
        (meta/"handling_report.md").write_text("\n".join(["# 생활 인프라 핸들링 결과",f"- Run: {rid}",f"- 품질: {report['status']}",
            f"- Lineage: {lineage_count:,}",*[f"- {n}: {r['records']:,}" for n,r in results.items()],
            "## 미해결 사항",*[f"- {w}" for w in report["unresolved_warnings"]]]),encoding="utf-8")
        create_pending(DATASET,rid,{"AMENITY_REFERENCE_REVIEW_ONLY":NAMES},actor=args.actor,root=root)
        pipeline["stages"].append(dict(stage="validate_metadata",status=report["status"]))
        pipeline["blocked_dependencies"]=audit["blocked"]
        pipeline["status"]="FAILED" if report["status"]=="FAIL" else "PENDING_VALIDATION" if reproduction!="PASS" or tests!="PASS" else "PENDING_REVIEW"
        print(DATASET,rid,pipeline["status"],flush=True);return pipeline
    except Exception as e:
        pipeline["status"]="FAILED";pipeline["error_type"]=type(e).__name__;raise
    finally:
        pipeline["finished_at"]=now_kst();write_json_atomic(reportfile,pipeline)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--preprocess-run",required=True);p.add_argument("--run-id");p.add_argument("--previous-run")
    p.add_argument("--actor",required=True);p.add_argument("--run-tests",action="store_true")
    return int(run(p.parse_args())["status"]=="FAILED")
if __name__=="__main__":raise SystemExit(main())
