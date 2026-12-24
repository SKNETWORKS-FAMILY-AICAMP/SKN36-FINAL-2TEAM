"""STEP 8: integrate the verified Seoul transit inventory and GTFS crosswalks.

No remapping, no timetable parsing, no DB or production overwrite.
Requires pandas and pyarrow. Run at the repository root.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

import pandas as pd

KEY = "handled_record_id"
# Lock to the six reports reviewed in this project. Folder names may differ.
REPORTS = {
    "bus": ("bus_inventory_final_validation_report.json", "88058c8617e176d3623b41663b0c1604410d58479583de4dce9bd66db42a6c17", "STAGING_VALIDATED"),
    "subway": ("subway_inventory_final_validation_report.json", "5255171b3f3071b05019493a8ce80bee363f998e6e0398c4559a35784b4f40b6", "SUBWAY_INVENTORY_POLICY_VALIDATED"),
    "structure": ("gtfs_structure_validation_report.json", "2cae74e0d5e5cf039880a76f0c5363a057a2ffb0d66922d0f635093629522ca7", "STEP4_DIAGNOSTIC_COMPLETE"),
    "scan": ("subway_gtfs_validation_report.json", "0b6a33cfe703b33094a9d8da73bafb82a36d18df7c36cfdb95813e59c55cec01", "STEP5_FULL_SCAN_COMPLETE"),
    "rail_map": ("subway_gtfs_final_validation_report.json", "2d81b2f550090786f99973acf5b62d4c69daa203da4d40d97e68ee363ba25a78", "FINAL_SNAPSHOT_CROSSWALK_VALIDATED"),
    "bus_map": ("bus_gtfs_full_evidence_validation_report.json", "725526443c5ec762178cc66aafd573d6bf87a7c2130cf4533004f70e4ebb22ae", "STEP7D_COMPLETE"),
}


def need(ok, message):
    if not bool(ok):
        raise ValueError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def json_read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def json_write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def checked(path, expected):
    need(path.is_file(), f"Missing file: {path}")
    actual = sha(path)
    need(actual == expected, f"SHA256 mismatch: {path}")
    return actual


def resolve_reports(runs):
    paths, reports = {}, {}
    for kind, (name, expected, status) in REPORTS.items():
        candidates = sorted(runs.glob("*/"+name))
        matches = [p for p in candidates if sha(p)==expected]
        need(len(matches)==1, f"Need exactly one reviewed {name} under {runs}; found {len(matches)} matching versions. Candidates: {candidates}")
        path=matches[0]
        d=json_read(path)
        need(d["status"]==status, f"Unexpected status: {path}")
        paths[kind], reports[kind] = path, d
    return paths,reports


def unique(df, key):
    need(df[key].notna().all() and df[key].is_unique, f"Invalid unique key: {key}")


def flag(df, name):
    need(df[name].notna().all() and df[name].isin([True, False]).all(), f"Invalid boolean: {name}")
    return df[name].astype(bool)


def val(v):
    return None if pd.isna(v) else v


def same(left, right, label):
    need([val(v) for v in left]==[val(v) for v in right], f"Value mismatch: {label}")


def lookup_by(df,key):
    unique(df,key)
    return df.set_index(key)


def access(p,d,cp,cd):
    if p and d: return "REGULAR_PICKUP_AND_DROPOFF"
    if p: return "REGULAR_PICKUP_ONLY"
    if d: return "REGULAR_DROPOFF_ONLY"
    if cp or cd: return "CONDITIONAL_ONLY"
    return "NO_REGULAR_OR_CONDITIONAL_ACCESS"


def validate_inventory(bm, rm, rr, nodes, supplemental, sm, physical, alias, boundary, previous_counts, b, s):
    for frame,key in [(bm,KEY),(bm,"node_id"),(rm,KEY),(rr,KEY),(nodes,"route_node_key"),
                      (supplemental,"route_node_key"),(supplemental,"national_candidate_key"),(sm,KEY),
                      (physical,"physical_station_id"),(boundary,"admin_dong_id"),(previous_counts,"admin_dong_id")]:
        unique(frame,key)
    need(len(bm)==b["official_inventory"] and len(rm)==b["route_count"]
         and len(rr)==b["route_stop_rows"] and len(nodes)==b["route_node_count"]
         and len(supplemental)==b["national_linked_candidates"], "Bus inventory total mismatch")
    need(set(rr.route_key)==set(rm[KEY]) and set(rr.route_node_key)==set(nodes.route_node_key),
         "Bus route or route-node foreign key missing")
    need(set(nodes.official_master_key.dropna())<=set(bm[KEY]), "Unknown official bus stop")
    need(set(nodes.national_candidate_key.dropna())==set(supplemental.national_candidate_key), "National candidate foreign key mismatch")
    node_lookup=nodes.set_index("route_node_key")
    for col in ("node_id","official_master_key","national_stop_id","national_candidate_key","mapping_classification","included_in_service_count"):
        same(rr[col],rr.route_node_key.map(node_lookup[col]),"route-stop "+col)
    counts=rr.groupby("route_key").size()
    same(rm.stop_count,rm[KEY].map(counts),"route stop_count")
    expected_route_count=rr.dropna(subset=["official_master_key"]).groupby("official_master_key").route_key.nunique()
    same(bm.observed_route_count,bm[KEY].map(expected_route_count).fillna(0),"bus observed_route_count")
    eligible=flag(bm,"included_in_service_count")
    need(eligible.eq(flag(bm,"prior_spatial_observed") & flag(bm,"route_link_confirmed")).all(),
         "Bus count policy mismatch")
    need(int(eligible.sum())==b["final_service_bus_stop_count"],"Bus count total changed")
    need(not flag(supplemental,"included_in_service_count").any(),"National candidate was counted")
    need(len(sm)==s["final_line_records"] and len(physical)==s["all_scope_station_complex_count"],
         "Subway inventory total mismatch")
    seoul=flag(sm,"included_in_seoul_line_inventory")
    phys_seoul=flag(physical,"included_in_seoul_physical_count")
    need(int(seoul.sum())==s["seoul_line_records"] and int(phys_seoul.sum())==s["seoul_station_complex_count"],
         "Subway count total changed")
    need(set(sm.physical_station_id)==set(physical.physical_station_id),"Subway complex FK mismatch")
    sm_idx=sm.set_index(KEY)
    need(set(physical.representative_station_key)<=set(sm[KEY]),"Unknown representative station")
    same(physical.physical_station_id,physical.representative_station_key.map(sm_idx.physical_station_id),"representative complex")
    same(physical.representative_lat,physical.representative_station_key.map(sm_idx.final_effective_lat),"representative lat")
    same(physical.representative_lon,physical.representative_station_key.map(sm_idx.final_effective_lon),"representative lon")
    g=sm.groupby("physical_station_id")
    same(physical.line_record_count,physical.physical_station_id.map(g.size()),"complex member count")
    same(physical.distinct_line_count,physical.physical_station_id.map(g.line_name.nunique()),"complex line count")
    same(phys_seoul,physical.physical_station_id.map(g.included_in_seoul_line_inventory.any()),"complex scope")
    need(g.final_admin_dong_id.nunique().le(1).all(),"Cross-dong complex")
    dongs=g.final_admin_dong_id.first()
    same(physical.admin_dong_id,physical.physical_station_id.map(dongs),"complex admin dong")
    need(set(alias[KEY])==set(sm[KEY]) and not alias.duplicated([KEY,"alias"]).any(),"Alias coverage/duplicate")
    same(alias.physical_station_id,alias[KEY].map(sm_idx.physical_station_id),"alias complex")
    need(int(alias.alias_type.eq("FORMER_NAME").sum())==s["former_name_aliases"],"Former aliases changed")
    codes=set(boundary.admin_dong_id)
    need(len(codes)==b["admin_dong_count"] and all(isinstance(x,str) and len(x)==10 and x.isdigit() for x in codes),
         "Invalid admin dong domain")
    need(set(bm.loc[eligible,"final_admin_dong_id"])<=codes and set(physical.loc[phys_seoul,"admin_dong_id"])<=codes,
         "Counted facility outside official admin dong set")
    need(set(previous_counts.admin_dong_id)==codes,"Old count table domain mismatch")
    recalc=bm[eligible].groupby("final_admin_dong_id").size()
    same(previous_counts.bus_stop_count,previous_counts.admin_dong_id.map(recalc).fillna(0),"previous bus dong count")


def build_facility(bm, physical, boundary):
    bus=pd.DataFrame({
        "facility_id":"BUS:"+bm[KEY].astype(str), "mode":"BUS", "source_master_key":bm[KEY],
        "facility_name":bm.stop_name, "admin_dong_id":bm.final_admin_dong_id,
        "lat":bm.final_effective_lat,"lon":bm.final_effective_lon,
        "included_in_service_count":flag(bm,"included_in_service_count"),
        "count_disposition":bm.count_disposition,
        "source_member_count":1,
    })
    rail=pd.DataFrame({
        "facility_id":"SUBWAY:"+physical.physical_station_id.astype(str),"mode":"SUBWAY",
        "source_master_key":physical.physical_station_id,"facility_name":physical.physical_station_name,
        "admin_dong_id":physical.admin_dong_id,"lat":physical.representative_lat,"lon":physical.representative_lon,
        "included_in_service_count":flag(physical,"included_in_seoul_physical_count"),
        "count_disposition":physical.physical_group_decision,
        "source_member_count":physical.line_record_count,
    })
    facilities=pd.concat([bus,rail],ignore_index=True)
    unique(facilities,"facility_id")
    included=facilities.included_in_service_count
    need(facilities.loc[included,"lat"].between(-90,90).all() and
         facilities.loc[included,"lon"].between(-180,180).all(),"Counted facility invalid coordinates")
    dong=boundary[["admin_dong_id"]].copy().sort_values("admin_dong_id").reset_index(drop=True)
    for mode,col in (("BUS","bus_stop_count"),("SUBWAY","subway_station_complex_count")):
        counts=facilities[included & facilities["mode"].eq(mode)].groupby("admin_dong_id").size()
        dong[col]=dong.admin_dong_id.map(counts).fillna(0).astype("int64")
    dong["transit_facility_count"]=dong.bus_stop_count+dong.subway_station_complex_count
    need(dong.transit_facility_count.sum()==included.sum(),"Admin dong total mismatch")
    return facilities,dong


def validate_mappings(bm,rm,rr,sm,bsc,br,rel,rsc,gtfs_stops,gtfs_routes,db,br_report,sr_report):
    unique(bsc,KEY); unique(rsc,KEY); unique(br,"gtfs_route_id")
    need(set(bsc[KEY])==set(bm[KEY]) and set(rsc[KEY])==set(sm[KEY]),"Stop crosswalk FK/coverage")
    need(set(br[KEY])<=set(rm[KEY]),"Route bridge FK")
    bus_ok=flag(bsc,"mapping_confirmed")
    rail_ok=flag(rsc,"mapping_confirmed")
    for d,ok in ((bsc,bus_ok),(rsc,rail_ok)):
        need(d.gtfs_stop_id.notna().eq(ok).all(),"Unapproved GTFS stop ID")
        need(set(d.loc[ok,"gtfs_stop_id"])<=set(gtfs_stops.stop_id),"Unknown GTFS stop")
    need(bsc.loc[bus_ok,"gtfs_stop_id"].is_unique,"Bus stop ID collision")
    need(not rsc.loc[rail_ok].duplicated(["expected_gtfs_line","gtfs_stop_id"]).any(),"Rail same-line ID collision")
    need(set(br.gtfs_route_id)<=set(gtfs_routes.route_id),"Unknown GTFS route")
    need(int(bus_ok.sum())==br_report["stops_confirmed"] and br[KEY].nunique()==br_report["master_routes_confirmed"] and len(br)==br_report["directional_bridge_rows"],"Bus mapping totals")
    need(int(rail_ok.sum())==sr_report["confirmed_total"],"Rail mapping totals")
    bidx=bm.set_index(KEY); sidx=sm.set_index(KEY)
    same(bsc.included_in_service_count,bsc[KEY].map(bidx.included_in_service_count),"bus count flags")
    same(rsc.in_seoul_inventory,rsc[KEY].map(sidx.included_in_seoul_line_inventory),"rail scope")
    same(rsc.physical_station_id,rsc[KEY].map(sidx.physical_station_id),"rail complex ID")
    same(rsc.line_name,rsc[KEY].map(sidx.line_name),"rail line name")
    need(not (bus_ok & ~flag(bsc,"included_in_service_count")).any(),"Excluded official stop was mapped")
    routes=br.groupby(KEY).gtfs_route_id.agg(set).to_dict()
    for route_ids in routes.values():
        if len(route_ids)>1:
            need(len(route_ids)==2 and {x.rsplit("_",1)[-1] for x in route_ids}=={"U","D"}
                 and len({x.rsplit("_",1)[0] for x in route_ids})==1,"Invalid directional pair")
    bus_stops=bsc.loc[bus_ok].set_index(KEY).gtfs_stop_id.to_dict()
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as conn:
        # Indexed queries against the existing validated cache; never parse stop_times again.
        cache={}
        for gid in br.gtfs_route_id:
            cache[gid]={sid:access(p,d,cp,cd) for sid,p,d,cp,cd in conn.execute(
                "SELECT stop_id,regular_pickup,regular_dropoff,conditional_pickup,conditional_dropoff FROM route_stop WHERE route_id=?",(gid,))}
            need(bool(cache[gid]),f"No cached service evidence for {gid}")
        rail_lines=defaultdict(set)
        names=gtfs_routes.set_index("route_id").route_short_name.to_dict()
        for rt,sid,p,d in conn.execute(
            "SELECT route_id,stop_id,regular_pickup,regular_dropoff FROM route_stop WHERE substr(route_id,1,8)='RR_ACC1_'"):
            if p or d:
                rail_lines[(sid,names[rt])].add(rt)
    # Rebuild only the relation key set to validate the prior mapping; no new approvals.
    expected=set()
    for r in rr.itertuples(index=False):
        k=getattr(r,KEY); sid=bus_stops.get(r.official_master_key)
        ids=routes.get(r.route_key,set())
        observed=[rt for rt in ids if sid in cache[rt]]
        for rt in observed or [None]:
            expected.add((k,r.route_key,r.route_node_key,val(r.official_master_key),rt,sid,rt is not None,
                          cache[rt][sid] if rt else None,
                          "PAIR_OBSERVED_IN_GTFS" if rt else "PAIR_NOT_IN_GTFS_SNAPSHOT" if ids and sid else "ENDPOINT_NOT_CONFIRMED"))
    cols=[KEY,"route_key","route_node_key","official_master_key","gtfs_route_id","gtfs_stop_id",
          "gtfs_pair_observed","gtfs_pair_access_status","mapping_status"]
    actual={tuple(val(x) for x in row) for row in rel[cols].itertuples(index=False,name=None)}
    need(len(actual)==len(rel) and expected==actual,"Bus route-stop relation differs from approved keys/cache")
    obs=rel[flag(rel,"gtfs_pair_observed")]
    need(len(obs)==br_report["directional_observed_rows"] and obs[KEY].nunique()==br_report["source_relations_observed"],
         "Observed pair totals changed")
    for r in rsc.loc[rail_ok].itertuples(index=False):
        need(bool(rail_lines[(r.gtfs_stop_id,r.expected_gtfs_line)]),f"No matching rail line evidence: {getattr(r,KEY)}")
    return routes


def make_stop_bridge(bsc,rsc,bm,sm):
    b=bsc.copy()
    s=rsc.copy()
    b=pd.DataFrame({"mode":"BUS","source_stop_key":b[KEY],"facility_id":"BUS:"+b[KEY].astype(str),
                    "gtfs_stop_id":b.gtfs_stop_id,"mapping_confirmed":b.mapping_confirmed,
                    "mapping_status":b.mapping_status,"source_line_key":None,"expected_gtfs_line":None,
                    "source_count_eligible":b.included_in_service_count,"source_name":b[KEY].map(bm.set_index(KEY).stop_name)})
    s=pd.DataFrame({"mode":"SUBWAY","source_stop_key":s[KEY],"facility_id":"SUBWAY:"+s.physical_station_id.astype(str),
                    "gtfs_stop_id":s.gtfs_stop_id,"mapping_confirmed":s.mapping_confirmed,
                    "mapping_status":s.mapping_status,"source_line_key":s[KEY].map(sm.set_index(KEY).line_key),
                    "expected_gtfs_line":s.expected_gtfs_line,"source_count_eligible":s.in_seoul_inventory,
                    "source_name":s.station_name})
    out=pd.concat([b,s],ignore_index=True)
    need(not out.duplicated(["mode","source_stop_key"]).any(),"Combined stop key collision")
    return out


def run(a):
    need(not a.out.exists(), "Output already exists. Choose a new run directory.")
    paths,reports=resolve_reports(a.runs)
    b,s,st,scan,rail,bus=[reports[x] for x in ("bus","subway","structure","scan","rail_map","bus_map")]
    for kind,p in paths.items(): print(f"{kind}: {p.parent}",flush=True)
    need(bus["input_sha256"]["inventory_report"]==sha(paths["bus"]) and rail["input_sha256"]["step5_report"]==sha(paths["scan"]),
         "Report chain mismatch")
    need(rail["input_sha256"]["master"]==s["output_sha256"]["subway_station_master_final.parquet"]==scan["input_sha256"]["master"]
         and bus["input_sha256"]["corrected_stops"]==scan["input_sha256"]["corrected_stops"]==rail["input_sha256"]["corrected_stops"]
         and bus["input_sha256"]["routes"]==scan["input_sha256"]["routes"]
         and bus["input_sha256"]["cache"]==scan["output_sha256"]["gtfs_route_stop_evidence.sqlite"],"Snapshot chain mismatch")
    used={}
    sources={}
    def load(kind,name,as_csv=False):
        file=paths[kind].parent/name
        expected=reports[kind]["output_sha256"][name]
        used[f"{kind}/{name}"]=checked(file,expected)
        sources[name]=file
        return pd.read_csv(file,dtype={"admin_dong_id":str},encoding="utf-8-sig") if as_csv else pd.read_parquet(file)
    bm,rm,rr,nodes,sup=[load("bus",x+".parquet") for x in
                       ("bus_stop_master_final","bus_route_master_final","bus_route_stop_final","bus_stop_identifier_crosswalk","bus_stop_supplemental_candidates")]
    old_dong=load("bus","bus_admin_dong_count_summary.csv",True)
    sm,physical,aliases=[load("subway",x+".parquet") for x in
                       ("subway_station_master_final","subway_physical_station_master","subway_station_alias")]
    bsc,br,rel=[load("bus_map",x+".parquet") for x in
               ("bus_stop_gtfs_crosswalk_final","bus_route_gtfs_directional_bridge","bus_route_stop_gtfs_directional")]
    rsc=load("rail_map","subway_gtfs_crosswalk_final.parquet")
    used["admin_region_boundary.parquet"]=checked(a.boundary,b["input_sha256"]["boundary"])
    boundary=pd.read_parquet(a.boundary,columns=["admin_dong_id"])
    for name in ("bus_stop_master_final.parquet","bus_route_stop_final.parquet",
                 "bus_stop_identifier_crosswalk.parquet","bus_stop_supplemental_candidates.parquet"):
        need(used["bus/"+name]==bus["input_sha256"]["inventory/"+name],"Bus map inventory hash mismatch")
    for label,kind,name in [("bus_stop","bus","bus_stop_master_final.parquet"),
                            ("bus_route","bus","bus_route_master_final.parquet"),
                            ("subway","subway","subway_station_master_final.parquet"),
                            ("alias","subway","subway_station_alias.parquet")]:
        need(st["master_sha256"][label]==used[kind+"/"+name],"STEP4 master mismatch")
    validate_inventory(bm,rm,rr,nodes,sup,sm,physical,aliases,boundary,old_dong,b,s)
    print("Inventory, count eligibility, and admin dong checks passed.",flush=True)
    facilities,dong=build_facility(bm,physical,boundary)
    corrected=paths["structure"].parent/"corrected_gtfs"
    db=paths["scan"].parent/"gtfs_route_stop_evidence.sqlite"
    used["cache"]=checked(db,scan["output_sha256"][db.name])
    manifest={}
    print("Checking GTFS file hashes (stop_times is hashed as bytes only; no parsing).",flush=True)
    for name in ("agency","calendar","routes","trips","stop_times","stops","transfers"):
        raw=a.gtfs/(name+".txt")
        need(raw.is_file() and raw.stat().st_size==st["gtfs_file_bytes"][name],f"Original GTFS size differs: {raw}")
        if name in ("stops","transfers"):
            checked(raw,st["gtfs_original_"+name+"_sha256"])
            actual=corrected/(name+".txt")
            h=checked(actual,scan["input_sha256"]["corrected_"+name])
        elif name in ("routes","trips","stop_times"):
            actual=raw
            h=checked(actual,scan["input_sha256"][name])
        else:
            actual=raw
            h=sha(actual)
        manifest[name+".txt"]={"path_from_repo_root":str(actual.resolve().relative_to(Path.cwd().resolve())) if actual.resolve().is_relative_to(Path.cwd().resolve()) else str(actual.resolve()),
                              "sha256":h,"bytes":actual.stat().st_size,
                              "source":"CORRECTED_STEP4" if name in ("stops","transfers") else "ORIGINAL_GTFS",
                              "previous_hash_verified":name not in ("agency","calendar")}
    stops=pd.read_csv(corrected/"stops.txt",dtype=str,encoding="utf-8-sig",keep_default_na=False)
    gtfs_routes=pd.read_csv(a.gtfs/"routes.txt",dtype=str,encoding="utf-8-sig",keep_default_na=False)
    unique(stops,"stop_id");unique(gtfs_routes,"route_id")
    validate_mappings(bm,rm,rr,sm,bsc,br,rel,rsc,stops,gtfs_routes,db,bus,rail)
    bridge=make_stop_bridge(bsc,rsc,bm,sm)
    need(set(bridge.facility_id)==set(facilities.facility_id),"Facility/stop bridge coverage mismatch")
    route_coverage=rm[[KEY,"route_id","route_name"]].copy()
    route_coverage["mapped_gtfs_route_count"]=route_coverage[KEY].map(br.groupby(KEY).size()).fillna(0).astype("int64")
    route_coverage["mapping_confirmed"]=route_coverage.mapped_gtfs_route_count.gt(0)
    route_coverage["mapping_status"]=route_coverage.mapping_confirmed.map({True:"CONFIRMED_SNAPSHOT_IDENTITY",False:"UNLINKED_TO_GTFS_SNAPSHOT"})
    print("Bus and rail GTFS foreign keys, route-stop evidence and coverage checks passed.",flush=True)
    a.out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="transit_step8_",dir=a.out.parent) as tmp:
        out=Path(tmp)/"result";out.mkdir()
        for folder in ("facility","reference","routing_local","audit"): (out/folder).mkdir()
        for n,df in [("transit_facility_master",facilities),("transit_admin_dong_features",dong)]:
            df.to_parquet(out/"facility"/(n+".parquet"),index=False)
        dong.to_csv(out/"facility"/"transit_admin_dong_features.csv",index=False,encoding="utf-8-sig")
        # Retain verified source inventories and mapping tables byte-for-byte.
        for n,p in sources.items():
            dest="routing_local" if n in {"bus_stop_gtfs_crosswalk_final.parquet","bus_route_gtfs_directional_bridge.parquet",
                "bus_route_stop_gtfs_directional.parquet","subway_gtfs_crosswalk_final.parquet"} else "reference"
            shutil.copyfile(p,out/dest/n)
            need(sha(out/dest/n)==sha(p),f"Copied source differs: {n}")
        bridge.to_parquet(out/"routing_local"/"transit_facility_gtfs_stop_bridge.parquet",index=False)
        route_coverage.to_parquet(out/"routing_local"/"bus_route_mapping_coverage.parquet",index=False)
        json_write(out/"routing_local"/"gtfs_input_manifest.json",{
            "gtfs_snapshot":"2025-03","files":manifest,"scope":"Full GTFS feed; never filter to matched Master IDs when building routing graph",
            "note":"Use trip-level stop_times, calendar and corrected transfers; this bridge is not a graph or timetable.",
            "redistribution":"PRIVATE_LOCAL_ONLY_PENDING_KTDB_PERMISSION"})
        for kind,p in paths.items(): shutil.copyfile(p,out/"audit"/p.name)
        summary=pd.DataFrame([
            ("bus_official_inventory",len(bm)),("bus_counted_stops",int(dong.bus_stop_count.sum())),
            ("bus_counted_stops_mapped",int(bsc.mapping_confirmed.sum())),("bus_counted_stops_unmapped",b["final_service_bus_stop_count"]-int(bsc.mapping_confirmed.sum())),
            ("bus_route_inventory",len(rm)),("bus_routes_mapped",int(route_coverage.mapping_confirmed.sum())),
            ("bus_directional_bridge_rows",len(br)),("bus_source_route_stop_rows",len(rr)),
            ("bus_source_route_stop_rows_observed",int(rel.loc[rel.gtfs_pair_observed,KEY].nunique())),
            ("subway_line_records",len(sm)),("subway_seoul_line_records",int(sm.included_in_seoul_line_inventory.sum())),
            ("subway_line_records_mapped",int(rsc.mapping_confirmed.sum())),
            ("subway_counted_complexes",int(dong.subway_station_complex_count.sum())),
            ("transit_facility_inventory",len(facilities)),("transit_counted_facilities",int(dong.transit_facility_count.sum())),
            ("admin_dongs",len(dong)),("national_supplementals_counted",0),
        ],columns=["metric","value"])
        summary.to_csv(out/"audit"/"transit_integration_summary.csv",index=False,encoding="utf-8-sig")
        report={"status":"STEP8_INTEGRATED_VALIDATED",
            "counts":dict(zip(summary.metric,summary.value.astype(int))),
            "input_report_sha256":{k:sha(p) for k,p in paths.items()},
            "input_sha256":used,"gtfs_input_manifest":manifest,
            "master_rows_changed":0,"new_mappings_approved":0,"stop_times_parsed":False,
            "gtfs_hash_verified":True,"facility_count_depends_on_gtfs_mapping":False,
            "routing_graph_created":False,"db_loaded":False,
            "output_sha256":{p.relative_to(out).as_posix():sha(p) for p in sorted(out.rglob("*")) if p.is_file()},
            "limitations":["Inventory and mappings retain their different source dates.",
                           "350 rail complexes follow the existing conservative count grouping, not verified platform/building identity.",
                           "Bus remaining unmapped records retained; 217 non-count targets are not counted.",
                           "Routing graph, calendar interpretation, trip-level access, and actual commute-time validation are separate.",
                           "GTFS row-level files and derived crosswalks stay local until reuse permission is confirmed.",
                           "Agency/calendar hashes are newly recorded; only their byte sizes could be compared to STEP4."]}
        json_write(out/"audit"/"transit_integration_validation_report.json",report)
        out.rename(a.out)
    print(json.dumps(report["counts"],ensure_ascii=False,indent=2))
    print(f"STEP8 complete: {a.out}")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("runs","gtfs","boundary","out"):
        p.add_argument("--"+name,required=True,type=Path)
    run(p.parse_args())
