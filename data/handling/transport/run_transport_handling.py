"""Create transit-reference staging, lineage and validation without promoting data."""
import argparse
from collections import Counter
import platform
from pathlib import Path
import subprocess
import sys
import pyarrow as pa
import pyarrow.parquet as pq
from data.common.manifest import file_entry, new_run_id, now_kst, read_json, write_json_atomic, sha256_file
from data.common.promotion import DATA, require, safe, staging, token
from data.common.metadata import generate_metadata
from data.common.validation import check_files, validate_rows
from data.common.pipeline import report_path
from data.handling.transport.contracts import DATASET, SCHEMAS, VERSION
from data.handling.transport.input_contract import load_inputs
from data.handling.transport.handle_bus_network import build_bus
from data.handling.transport.handle_rail_network import build_rail
from data.handling.transport.handle_fares import build_fares
from data.handling.transport.official_seoul_stops import load_official, build_official, OUTPUT_SCHEMAS

FK = {
 "seoul_bus_route_node_mapping":{"route_node_key":"bus_route_node_master","seoul_stop_key":"seoul_bus_stop_master"},
 "bus_route_stop":{"route_key":"bus_route_master","route_node_key":"bus_route_node_master"},
 "bus_stop_crosswalk_candidate":{"route_node_key":"bus_route_node_master","stop_key":"bus_stop_master"},
 "subway_station_master":{"line_key":"subway_line_master"},
 "subway_transfer_declaration":{"station_key":"subway_station_master"},
 "bus_base_fare":{"rule_key":"bus_fare_rule"},
 "subway_fare_observation":{"departure_station_candidate_key":"subway_station_master","arrival_station_candidate_key":"subway_station_master"},
}
NATURAL = {"seoul_bus_stop_master":("node_id",),"seoul_bus_route_node_mapping":("node_id",),"bus_stop_master":("stop_id",), "bus_route_master":("route_id",),
 "bus_route_node_master":("node_id",),"bus_route_stop":("route_key","stop_sequence"),
 "subway_line_master":("operator","line_name"),"subway_station_master":("operator","line_name","station_code"),
 "subway_transfer_declaration":("station_key","target_line_raw"),
 "bus_base_fare":("region_name","transport_mode","passenger_type","effective_from"),
 "subway_fare_observation":("departure_station_code","arrival_station_code","reference_date"),
 "bus_fare_rule":("bus_type_code",),"integrated_transfer_rule":("transfer_rule_id",)}
def run(args,root=DATA):
    root=Path(root).resolve(); rid=token(args.run_id or new_run_id())
    stage=safe(root,staging(DATASET,rid).as_posix()); management=root/"validation"/DATASET/"handling"/"runs"/rid
    reportfile=report_path(root,DATASET,rid)
    require(not any(p.exists() for p in [stage,management,reportfile]),"Run already exists")
    pipeline={"dataset_id":DATASET,"run_id":rid,"started_at":now_kst(),"status":"RUNNING","stages":[]}
    write_json_atomic(reportfile,pipeline)
    try:
        records,sources,evidence,manifests=load_inputs(root,args.preprocess_run)
        require(bool(args.bus_rule)==bool(args.transfer_rule),"Provide both rule files or neither")
        rule_paths={}
        if args.bus_rule:
            for n,p in [("bus_fare_rule",args.bus_rule),("integrated_transfer_rule",args.transfer_rule)]:
                path=Path(p).resolve()
                require(path.is_relative_to(root/"storage"/"raw") and path.is_file(), "Rule CSV must be inside data/storage/raw")
                rule_paths[n]=path; sources[n+"_csv"]=path; evidence.append(path)
        if args.seoul_stop_run:
            official,source,extra=load_official(root,args.seoul_stop_run)
            records["seoul_bus_stops"]=official; sources["seoul_bus_stops"]=source; evidence.extend(extra)
        entries=[file_entry(p,root) for p in evidence]
        schemas=dict(SCHEMAS); tables={}; lineage=[]; base=staging(DATASET,rid)
        def emit(name,k,row,refs):
            require(refs,"Missing lineage")
            data=dict(row); data["handled_record_id"]=k
            tables.setdefault(name,[]).append(data)
            for src,sid in refs:
                if src in sources:
                    p=sources[src].relative_to(root).as_posix()
                else:p=(base/f"{src}.parquet").as_posix()
                lineage.append(dict(output_file=(base/f"{name}.parquet").as_posix(),
                     handled_record_id=k,input_file=p,input_record_id=sid,
                     relation_type="PROJECT_DEFINITION" if sid is None else "SOURCE_RECORD"))
        pipeline["stages"].append({"stage":"input_validation","status":"PASS"})
        build_bus(records["bus_stops"],records["bus_routes"],emit)
        official_audit=None
        if args.seoul_stop_run:
            schemas.update(OUTPUT_SCHEMAS)
            official_audit=build_official(records["seoul_bus_stops"],tables["bus_route_node_master"],emit)
        candidates=build_rail(records["subway_stations"],emit)
        build_fares(records["bus_fare"],records["subway_fare"],candidates,emit,rule_paths,schemas)
        for n in schemas:
            tables.setdefault(n,[])
        expected={"bus_stop_master":len(records["bus_stops"]),"bus_route_stop":len(records["bus_routes"]),
                  "subway_station_master":len(records["subway_stations"]),"bus_base_fare":len(records["bus_fare"]),
                  "subway_fare_observation":len(records["subway_fare"]),
                  "bus_route_master":len({r["route_id"] for r in records["bus_routes"]}),
                  "bus_route_node_master":len({r["stop_id"] for r in records["bus_routes"]}),
                  "subway_line_master":len({(r["operator"],r["line_name"]) for r in records["subway_stations"]})}
        if args.seoul_stop_run:
            expected.update(seoul_bus_stop_master=len(records["seoul_bus_stops"]),seoul_bus_route_node_mapping=expected["bus_route_node_master"])
        ids={n:{r["handled_record_id"] for r in rows} for n,rows in tables.items()}; results={}
        stage.mkdir(parents=True,exist_ok=False)
        for name,rows in sorted(tables.items()):
            rows.sort(key=lambda r:r["handled_record_id"])
            t=pa.Table.from_pylist(rows,schema=schemas[name]); actual=t.to_pylist()
            refs={(c,):{(k,) for k in ids.get(parent,set())} for c,parent in FK.get(name,{}).items()}
            not_null=["handled_record_id",*NATURAL.get(name,())]
            if name=="bus_route_stop": not_null+=["route_key","route_node_key"]
            if name=="subway_station_master": not_null+=["line_key"]
            if name=="subway_transfer_declaration": not_null+=["station_key"]
            if name=="bus_stop_crosswalk_candidate":not_null+=["route_node_key","mapping_status"]
            ranges={c:(0,2**63-1) for c in t.column_names if c.endswith("_won") and c!="adult_discount_fare_won"}
            # Discounts are amounts, not necessarily prices; preserve source status and check all nonnegative amounts.
            if "adult_discount_fare_won" in t.column_names:ranges["adult_discount_fare_won"]=(0,2**63-1)
            if "stop_sequence" in t.column_names:ranges["stop_sequence"]=(1,2**63-1)
            if "lat" in t.column_names:ranges.update(lat=(-90,90),lon=(-180,180))
            res=validate_rows(actual,primary_key=("handled_record_id",),not_null=not_null,
                              references=refs,ranges=ranges,expected_count=expected.get(name,len(rows)))
            if name in NATURAL:
                nk=validate_rows(actual,primary_key=NATURAL[name],expected_count=len(rows))
                if nk["status"]!="PASS":res["status"]="FAIL";res["errors"]["natural_key"]=nk["errors"]
            require(res["status"]=="PASS",f"Output validation failed {name}: {res}")
            p=stage/f"{name}.parquet";pq.write_table(t,p,compression="zstd")
            require(pq.ParquetFile(p).read().equals(t), f"Parquet round trip failed: {name}")
            results[p.name]=res
        require({r["route_node_key"] for r in tables["bus_stop_crosswalk_candidate"]}==ids["bus_route_node_master"],"Missing crosswalk disposition")
        require(check_files(root,entries),"Input changed during handling")
        audit={
            "inputs":{n:len(r) for n,r in records.items()},
            "outputs":{n:len(r) for n,r in tables.items()},
            "bus_crosswalk_candidate_rows":dict(Counter(r["mapping_status"] for r in tables["bus_stop_crosswalk_candidate"])),
            "bus_route_node_status":dict(Counter(r["node_status"] for r in tables["bus_route_node_master"])),
            "rail_scope_status":dict(Counter(r["scope_status"] for r in tables["subway_station_master"])),
            "bus_rule_link_status":dict(Counter(r["rule_link_status"] for r in tables["bus_base_fare"])),
            "route_sequence_gap_count":sum(r["sequence_gap_count"] for r in tables["bus_route_master"]),
            "blocked":["authoritative_stop_crosswalk","verified_rail_transfer_topology","complete_rail_fare","GTFS_service_calendars_and_trips","admin_boundary_issue_81","route_to_fare_type_mapping","source_rights_and_independent_approval"]
        }
        if official_audit is not None:
            audit["official_seoul_stops"]=official_audit
            audit["official_seoul_identity_status"]=dict(Counter(r["identity_status"] for r in tables["seoul_bus_route_node_mapping"]))
            audit["official_seoul_coordinate_status"]=dict(Counter(r["coordinate_review_status"] for r in tables["seoul_bus_route_node_mapping"]))
            audit["blocked"].append("official_coordinate_conflict_and_outside_snapshot_review")
        else:
            audit["blocked"].append("official_seoul_stop_master_missing")
        if not rule_paths:audit["blocked"].append("bus_and_transfer_rule_csv_missing")
        context={"version":VERSION,"preprocess_run":args.preprocess_run,"python":platform.python_version(),
                 "pyarrow":pa.__version__,"implementation":{p.name:sha256_file(p) for p in sorted(Path(__file__).parent.glob("*.py"))},"inputs":entries}
        if args.previous_run:
            prior=root/"validation"/DATASET/"handling"/"runs"/token(args.previous_run)
            require(read_json(prior/"run_context.json")==context,"Previous run has different input/code/environment")
            require({Path(e["path"]).name for e in read_json(prior/"manifest.json")["outputs"]}==set(results)|{"lineage.parquet"},"Previous output set differs")
        test_status="NOT_RUN"
        if args.run_tests:
            rc=subprocess.run([sys.executable,"-m","pytest","-q",str(root/"tests/test_transport_handling.py")],cwd=root.parent).returncode
            test_status="PASS" if rc==0 else "FAIL"
        warnings=["All outputs staging-only, source rights/completeness and independent approval pending.",
                  "National stop and Seoul node IDs are different; crosswalk candidates not confirmed.",
                  "Rail transfer declarations are not traversable edges; scope review rows not service eligible.",
                  "Rail OD fare sample only; no interpolation, current fare certification or route-based fare quote.",
                  "Route IDs cannot determine fare type, and undisclosed rule effective dates remain NULL.",
                  "No GTFS, travel time, administrative mapping or aggregation in this stage."]
        if official_audit is not None:warnings.append("Official Seoul stop mapping uses exact NODE_ID; coordinates beyond 50m or missing snapshot need review; river stops must not count as ordinary bus stops.")
        if not rule_paths:warnings.append("Fare and transfer rule CSV missing; rule outputs not generated.")
        id_columns={sources[n].relative_to(root).as_posix():"record_id" for n in records}
        id_columns.update({(base/name).as_posix():"handled_record_id" for name in results})
        # Feature label is intentionally review-only; service IDs not yet assigned by integration owner.
        features={"TRANSIT_REFERENCE_REVIEW_ONLY":list(results)}
        pipeline["stages"].append({"stage":"handle","status":"PASS"})
        report=generate_metadata(DATASET,rid,[e["path"] for e in entries],list(results),
              id_columns=id_columns,relations=lineage,results=results,features=features,
              actor=args.actor,previous_run=args.previous_run,pytest_status=test_status,warnings=warnings,root=root,
              definitions=[("handled_record_id","원천 판본·자연키 기반 해시","동일 판본 재실행"),
                           ("mapping_status","후보 또는 미연결; 확정 매핑 아님","후속 검토"),
                           ("scope_status","공간 검증 전 원천 지역 상태","후속 행정동 매핑"),
                           ("coverage_status","OD 운임 관측 한정","전체 운임표 대체 금지")])
        write_json_atomic(management/"transport_quality_report.json",audit)
        write_json_atomic(management/"run_context.json",context)
        pipeline["stages"].append({"stage":"validate_metadata","status":report["status"]})
        pipeline["blocked_dependencies"]=audit["blocked"]
        pipeline["status"]="FAILED" if report["status"]=="FAIL" else "PENDING_VALIDATION" if test_status!="PASS" or report["reproducibility"]!="PASS" else "PENDING_REVIEW"
        print(DATASET,rid,pipeline["status"]);return pipeline
    except Exception as exc:
        pipeline["status"]="FAILED";pipeline["error_type"]=type(exc).__name__;raise
    finally:
        pipeline["finished_at"]=now_kst();write_json_atomic(reportfile,pipeline)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--preprocess-run",required=True);p.add_argument("--actor",required=True)
    p.add_argument("--seoul-stop-run");p.add_argument("--bus-rule",type=Path);p.add_argument("--transfer-rule",type=Path)
    p.add_argument("--run-id");p.add_argument("--previous-run");p.add_argument("--run-tests",action="store_true")
    a=p.parse_args();return int(run(a)["status"]=="FAILED")
if __name__=="__main__":raise SystemExit(main())
