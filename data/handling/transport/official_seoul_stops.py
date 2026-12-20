"""Preprocess Seoul's official stop workbook; build a separate exact NODE_ID reference."""
import argparse
from collections import Counter
from datetime import date
from pathlib import Path
import math
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq
from data.common.manifest import file_entry, read_json, new_run_id, write_json_atomic, write_manifest
from data.common.promotion import DATA, require, token, safe
from data.handling.transport.contracts import S,F,B,I,D,schema
from data.handling.transport.handle_bus_network import distance, key, ars_code

DATASET="seoul_bus_stops"
HEAD=("NODE_ID","ARS_ID","정류소명","X좌표","Y좌표","정류소타입")
DICT_HEAD=("STDR_DE","NODE_ID","STTN_NO","STTN_NM","CRDNT_X","CRDNT_Y","STTN_TY")
PRE_SCHEMA=pa.schema([("record_id",S),("node_id",S),("ars_id",S),("stop_name",S),("lon",F),("lat",F),
                      ("stop_type",S),("coordinate_status",S),("reference_date",D),("source_version",S),("source_row_number",I)])
OUTPUT_SCHEMAS={
 "seoul_bus_stop_master":schema(node_id=S,ars_id=S,stop_name=S,lon=F,lat=F,stop_type=S,
       transport_mode=S,reference_date=D,source_version=S,source_record_id=S,route_observed=B),
 "seoul_bus_route_node_mapping":schema(node_id=S,route_node_key=S,seoul_stop_key=S,
       identity_status=S,coordinate_review_status=S,distance_m=F,ars_agrees=B,name_agrees=B,reference_date=D,
       route_reference_period=S,route_coordinate_status=S)
}

def identifier(v):
    if isinstance(v,int) and not isinstance(v,bool):v=str(v)
    require(isinstance(v,str) and v.strip(),"Invalid stop identifier")
    return v.strip()

def read_xlsx(source, dictionary, reference_date, version):
    with_dictionary=openpyxl.load_workbook(dictionary,read_only=True,data_only=True)
    try:
        require(tuple(next(with_dictionary.active.values))==DICT_HEAD,"Unexpected official dictionary")
    finally:with_dictionary.close()
    w=openpyxl.load_workbook(source,read_only=True,data_only=True)
    try:
        require("Data" in w.sheetnames,"Missing Data worksheet")
        it=w["Data"].values
        require(tuple(next(it))==HEAD,"Unexpected workbook headers")
        rows=[]
        for n,row in enumerate(it,2):
            if all(v is None for v in row):continue
            node,ars,name,lon,lat,kind=row
            node,ars=identifier(node),identifier(ars)
            require(node.isascii() and node.isdigit() and len(node)==9,"Invalid NODE_ID")
            # The workbook already uses 5-character ARS strings. Never strip a suffix or silently merge.
            if ars.isascii() and ars.isdigit() and len(ars)<5:ars=ars.zfill(5)
            require(isinstance(name,str) and name.strip() and isinstance(kind,str) and kind.strip(),"Missing stop name/type")
            require(type(lon) in (float,int) and type(lat) in (float,int) and math.isfinite(lon) and math.isfinite(lat)
                    and 124<=lon<=132 and 33<=lat<=39.5,"Coordinate differs from expected geographic degrees")
            rows.append(dict(record_id=key(DATASET,node,version),node_id=node,ars_id=ars,stop_name=name.strip(),
                     lon=float(lon),lat=float(lat),stop_type=kind.strip(),coordinate_status="VALID",
                     reference_date=reference_date,source_version=version,source_row_number=n))
        require(rows and len({r["node_id"] for r in rows})==len(rows),"Duplicated or empty official stop master")
        return sorted(rows,key=lambda r:r["node_id"])
    finally:w.close()

def preprocess(root,source,dictionary,reference_date,run):
    root=Path(root).resolve();run=token(run)
    source,dictionary=Path(source).resolve(),Path(dictionary).resolve()
    for p in (source,dictionary):
        require(p.is_relative_to(root/"storage"/"raw") and p.is_file(),"Put both Excel files in data/storage/raw")
    base=safe(root,f"storage/interim/transport/seoul_bus_stops/runs/{run}")
    require(not base.exists(),"Run already exists")
    inputs=[file_entry(p,root) for p in (source,dictionary)]
    rows=read_xlsx(source,dictionary,reference_date,"sha256:"+inputs[0]["sha256"])
    base.mkdir(parents=True)
    path=base/"seoul_bus_stops_cleaned.parquet"
    t=pa.Table.from_pylist(rows,schema=PRE_SCHEMA);pq.write_table(t,path,compression="zstd")
    require(pq.read_table(path).equals(t),"Parquet roundtrip failed")
    require(inputs==[file_entry(p,root) for p in (source,dictionary)],"Input changed during run")
    write_json_atomic(base/"schema.json",{"dataset_id":DATASET,"fields":[{"name":f.name,"type":str(f.type)} for f in t.schema],"reference_date":reference_date.isoformat(),"coordinate_interpretation":"geographic degree values; source CRS requires independent review"})
    write_json_atomic(base/"validation_report.json",{"dataset_id":DATASET,"run_id":run,"result":"WARNING","accepted":len(rows),"output_records":len(rows),"duplicate_node_id":0,"duplicate_ars_count":len(rows)-len({r['ars_id'] for r in rows}),"approval":"REVIEW_REQUIRED"})
    write_manifest(base/"manifest.json",{"dataset_id":DATASET,"run_id":run,"status":"partial","reference_date":reference_date.isoformat(),"inputs":inputs,
       "files":[file_entry(base/n,base) for n in ("seoul_bus_stops_cleaned.parquet","schema.json","validation_report.json")],"approval":"REVIEW_REQUIRED"})
    print(DATASET,run,len(rows))

def load_official(root,run):
    base=safe(root,f"storage/interim/transport/seoul_bus_stops/runs/{token(run)}")
    p=base/"seoul_bus_stops_cleaned.parquet"
    m,s,v=[read_json(base/n) for n in ("manifest.json","schema.json","validation_report.json")]
    require(m["run_id"]==v["run_id"]==run and all(x["dataset_id"]==DATASET for x in (m,s,v)),"Official stop metadata mismatch")
    declared={x["path"]:x for x in m["files"]}
    for f in (p,base/"schema.json",base/"validation_report.json"):
        require(file_entry(f,base)==declared[f.name],"Official stop hash mismatch")
    t=pq.read_table(p);require(t.schema==PRE_SCHEMA and len(t)==v["accepted"]==v["output_records"],"Official stop schema/count mismatch")
    rows=t.to_pylist();require(len({r["node_id"] for r in rows})==len(rows),"Official stop duplicated ID")
    return rows,p,[p,*(base/n for n in ("manifest.json","schema.json","validation_report.json"))]

def build_official(official,route_nodes,emit):
    nodes={r["node_id"]:r for r in route_nodes}
    official_by_id={r["node_id"]:r for r in official}
    keys={}
    for r in official:
        node=r["node_id"]; sk=key("official_seoul_stop",node,r["source_version"]);keys[node]=sk
        fields={c:r.get(c) for c in OUTPUT_SCHEMAS["seoul_bus_stop_master"].names}
        emit("seoul_bus_stop_master",sk,{**fields,"source_record_id":r["record_id"],"route_observed":node in nodes,
               "transport_mode":"RIVER_STOP_REVIEW" if r["stop_type"]=="한강선착장" else "BUS_STOP_SOURCE"},
             [(DATASET,r["record_id"])])
    for node,r in sorted(nodes.items()):
        o=official_by_id.get(node); dist=distance(r,o) if o else None
        ars_same=(r["ars_id"]==o["ars_id"] or (ars_code(r["ars_id"]) is not None and ars_code(r["ars_id"])==ars_code(o["ars_id"]))) if o else None
        name_same=r["stop_name"]==o["stop_name"] if o else None
        edition_agrees=o and r["reference_period"]==o["reference_date"].isoformat()
        identity=("OFFICIAL_NODE_MATCH" if ars_same and name_same and edition_agrees else "OFFICIAL_NODE_MATCH_REVIEW") if o else "NOT_IN_OFFICIAL_SNAPSHOT"
        coordinate="NO_OFFICIAL_MATCH" if not o else "COORDINATE_REVIEW" if dist is None or dist>50 or not edition_agrees or r["node_status"]!="CONSISTENT" else "WITHIN_REVIEW_THRESHOLD"
        emit("seoul_bus_route_node_mapping",key("official_route_map",r["handled_record_id"],keys.get(node)),
             dict(node_id=node,route_node_key=r["handled_record_id"],seoul_stop_key=keys.get(node),
             identity_status=identity,coordinate_review_status=coordinate,distance_m=dist,
             ars_agrees=ars_same,name_agrees=name_same,reference_date=o["reference_date"] if o else None,
             route_reference_period=r["reference_period"],route_coordinate_status=r["coordinate_status"]),
             [("bus_route_node_master",r["handled_record_id"])]+([("seoul_bus_stop_master",keys[node])] if o else []))
    return {"official_only":len(set(official_by_id)-set(nodes)),"direct_node_matches":len(set(official_by_id)&set(nodes)),
            "route_nodes_without_official":len(set(nodes)-set(official_by_id))}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",required=True,type=Path);p.add_argument("--dictionary",required=True,type=Path)
    p.add_argument("--reference-date",required=True,type=date.fromisoformat);p.add_argument("--run-id")
    a=p.parse_args();preprocess(DATA,a.input,a.dictionary,a.reference_date,a.run_id or new_run_id())
if __name__=="__main__":main()
