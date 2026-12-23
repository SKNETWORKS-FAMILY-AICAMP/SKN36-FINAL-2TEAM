"""STEP 4: GTFS structure and initial identifier compatibility review.
Read only original inputs; retain candidates locally. Not a routing crosswalk.
stop_times is NOT scanned fully in this step; route-stop membership is STEP 5/6.
"""
import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd
from apply_gtfs_corrections import apply_corrections


def need(ok, message):
    if not bool(ok):
        raise ValueError(message)


def sha(p):
    with open(p, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(p, **kwargs):
    return pd.read_csv(p, dtype=str, keep_default_na=False, encoding="utf-8-sig", **kwargs)


def check_key(df, col):
    need(df[col].ne("").all() and df[col].is_unique, f"Invalid unique key {col}")


def normalize(v):
    return unicodedata.normalize("NFKC", str(v)).strip() if pd.notna(v) else ""


def name(v):
    return re.sub(r"[\W_]", "", normalize(v)).casefold()


def rail_name(v):
    s = re.sub(r"\([^()]*\)", "", normalize(v))
    s = name(s)
    return s[:-1] if s.endswith("역") else s


def distance(lat, lon, lats, lons):
    lat, lon = float(lat), float(lon)
    x, y = np.radians(lats), np.radians(lons)
    h = np.sin((x-np.radians(lat))/2)**2 + np.cos(x)*np.cos(np.radians(lat))*np.sin((y-np.radians(lon))/2)**2
    return 12742000*np.arcsin(np.sqrt(np.clip(h,0,1)))


def id_review(master, gtfs, master_id, prefix, master_name, gtfs_id, gtfs_name, coords=False):
    m = master.copy()
    m["expected_gtfs_id"] = prefix + m[master_id].map(normalize)
    fields = [gtfs_id, gtfs_name] + (["stop_lat","stop_lon"] if coords else [])
    g = gtfs[fields].rename(columns={gtfs_id:"gtfs_id", gtfs_name:"gtfs_name"})
    rows = m.merge(g, left_on="expected_gtfs_id", right_on="gtfs_id", how="left", validate="one_to_one")
    rows["name_agrees"] = rows[master_name].map(name).eq(rows.gtfs_name.map(name)) & rows.gtfs_id.notna()
    rows["identifier_candidate"] = rows.gtfs_id.notna()
    if coords:
        rows["distance_m"] = distance_series(rows)
    cols = ["handled_record_id", master_id, master_name,"expected_gtfs_id","gtfs_id","gtfs_name",
            "identifier_candidate","name_agrees"]
    if coords:
        cols += ["distance_m"]
    return rows[cols]


def distance_series(rows):
    lat, lon, x, y = (np.radians(pd.to_numeric(rows[col],errors="coerce"))
                      for col in ["final_effective_lat","final_effective_lon","stop_lat","stop_lon"])
    h = np.sin((lat-x)/2)**2 + np.cos(lat)*np.cos(x)*np.sin((lon-y)/2)**2
    return 12742000*np.arcsin(np.sqrt(np.clip(h,0,1)))


def rail_review(master, aliases, rail):
    rail = rail.copy()
    rail["base"] = rail.stop_name.map(rail_name)
    rail["suffix"] = rail.stop_id.str.rsplit("-",n=1).str[-1]
    by_name = rail.groupby("base").indices
    by_code = rail.groupby("suffix").indices
    alias_by_key = aliases.groupby("handled_record_id").alias.agg(list)
    rows = []
    for r in master.itertuples(index=False):
        names = {rail_name(s) for s in [r.station_name,*alias_by_key.get(r.handled_record_id,[])]} - {""}
        codes = {normalize(r.station_code), normalize(getattr(r,"external_station_code_candidate",None))} - {""}
        codes = codes | {c.zfill(4) for c in codes if c.isdigit()}
        indices = set()
        for n in names:
            indices.update(by_name.get(n,[]))
        for c in codes:
            indices.update(by_code.get(c,[]))
        # Nearby-only candidates also retained locally, never auto-confirmed.
        distances = distance(r.final_effective_lat,r.final_effective_lon,rail.stop_lat.to_numpy(),rail.stop_lon.to_numpy()) \
            if pd.notna(r.final_effective_lat) and pd.notna(r.final_effective_lon) else np.full(len(rail),np.nan)
        indices.update(np.flatnonzero(distances<=200))
        if not indices:
            rows.append({"handled_record_id":r.handled_record_id,"line_name":r.line_name,
                         "station_name":r.station_name,"gtfs_id":None,"gtfs_name":None,
                         "name_agrees":False,"code_suffix_agrees":False,"distance_m":None,
                         "candidate_status":"NO_CANDIDATE"})
        for idx in sorted(indices):
            g=rail.iloc[idx]
            rows.append({"handled_record_id":r.handled_record_id,"line_name":r.line_name,
                         "station_name":r.station_name,"gtfs_id":g.stop_id,"gtfs_name":g.stop_name,
                         "name_agrees":g.base in names,"code_suffix_agrees":g.suffix in codes,
                         "distance_m":float(distances[idx]),
                         "candidate_status":"PRELIMINARY_ONLY"})
    return pd.DataFrame(rows)


def run(gtfs, bus, subway, out):
    need(not out.exists(),"Choose a fresh output directory")
    required=["agency","calendar","routes","trips","stops","transfers","stop_times"]
    files={k:gtfs/(k+".txt") for k in required}
    need(all(p.is_file() for p in files.values()),"Missing GTFS file(s): "+str([str(p) for p in files.values() if not p.is_file()]))
    # Verify exact original stops/transfers against the team's correction table.
    out.mkdir(parents=True)
    corrected=out/"corrected_gtfs"
    corrected_count,before,after=apply_corrections(gtfs,corrected)
    datasets={k:read(files[k]) for k in ["agency","calendar","routes","trips"]}
    datasets["stops"]=read(corrected/"stops.txt")
    datasets["transfers"]=read(corrected/"transfers.txt")
    trips,routes,stops,transfers=(datasets[k] for k in ["trips","routes","stops","transfers"])
    for k,c in [("stops","stop_id"),("routes","route_id"),("trips","trip_id"),("agency","agency_id"),("calendar","service_id")]:
        check_key(datasets[k],c)
    checks={
        "trips_missing_route":int((~trips.route_id.isin(routes.route_id)).sum()),
        "trips_missing_service":int((~trips.service_id.isin(datasets["calendar"].service_id)).sum()),
        "routes_missing_agency":int((~routes.agency_id.isin(datasets["agency"].agency_id)).sum()),
        "transfer_missing_from":int((~transfers.from_stop_id.isin(stops.stop_id)).sum()),
        "transfer_missing_to":int((~transfers.to_stop_id.isin(stops.stop_id)).sum()),
    }
    sample=read(files["stop_times"],nrows=10000)
    need({"trip_id","stop_id","stop_sequence","arrival_time","departure_time","pickup_type","drop_off_type"}.issubset(sample.columns),
         "Unexpected stop_times schema")
    checks["stop_times_sample_missing_trip"]=int((~sample.trip_id.isin(trips.trip_id)).sum())
    checks["stop_times_sample_missing_stop"]=int((~sample.stop_id.isin(stops.stop_id)).sum())
    # Input masters must match their validated inventory reports.
    paths={
        "bus_stop":bus/"bus_stop_master_final.parquet",
        "bus_route":bus/"bus_route_master_final.parquet",
        "subway":subway/"subway_station_master_final.parquet",
        "alias":subway/"subway_station_alias.parquet",
    }
    for folder,report_name,keys in [(bus,"bus_inventory_final_validation_report.json",["bus_stop","bus_route"]),
                                      (subway,"subway_inventory_final_validation_report.json",["subway","alias"])]:
        report=json.loads((folder/report_name).read_text(encoding="utf-8-sig"))
        for key in keys:
            p=paths[key]
            need(sha(p)==report["output_sha256"][p.name],f"Master hash mismatch: {p}")
    m={k:pd.read_parquet(p) for k,p in paths.items()}
    # Dataset prefixes based on actual KTDB 202503 feed, not generic route_type.
    bs=id_review(m["bus_stop"],stops,"node_id","BS_TAGO_SEB","stop_name","stop_id","stop_name",True)
    br=id_review(m["bus_route"],routes,"route_id","BR_TAGO_SEB","route_name","route_id","route_short_name")
    rail=stops[stops.stop_id.str.startswith("RS_")].copy()
    rail["stop_lat"]=pd.to_numeric(rail.stop_lat,errors="coerce")
    rail["stop_lon"]=pd.to_numeric(rail.stop_lon,errors="coerce")
    rr=rail_review(m["subway"],m["alias"],rail)
    def summary_id(df, kind):
        status=np.select([~df.identifier_candidate, df.name_agrees],["NO_EXPECTED_ID","ID_AND_NAME"],default="ID_NAME_DIFFERS")
        return pd.DataFrame({"kind":kind,"status":status}).value_counts().reset_index(name="rows")
    summary=pd.concat([summary_id(bs,"BUS_STOP"),summary_id(br,"BUS_ROUTE")],ignore_index=True)
    rail_count=rr.groupby("handled_record_id").gtfs_id.count()
    rail_status=np.select([rail_count.eq(0),rail_count.eq(1)],["NO_CANDIDATE","ONE_CANDIDATE"],default="MULTIPLE_CANDIDATES")
    rail_summary=pd.DataFrame({"kind":"SUBWAY_STATION","status":rail_status}).value_counts().reset_index(name="rows")
    summary=pd.concat([summary,rail_summary],ignore_index=True)
    for fn,frame in [("bus_stop_gtfs_candidates",bs),("bus_route_gtfs_candidates",br),("subway_gtfs_candidates",rr)]:
        frame.to_parquet(out/(fn+".parquet"),index=False)
    summary.to_csv(out/"gtfs_candidate_summary.csv",index=False,encoding="utf-8-sig")
    # Only aggregate summaries intended for sharing; GTFS-derived row data stays local.
    rail_stats=rr[rr.gtfs_id.notna()].groupby("handled_record_id").agg(
        name=("name_agrees","any"),code=("code_suffix_agrees","any"),min_distance=("distance_m","min"))
    report={
        "status":"STEP4_DIAGNOSTIC_COMPLETE" if not any(checks.values()) else "STEP4_DIAGNOSTIC_WITH_ISSUES",
        "corrections":{"stop_coordinates":corrected_count,"transfer_rows_before":before,"transfer_rows_after":after},
        "gtfs_file_bytes":{k:p.stat().st_size for k,p in files.items()},
        "gtfs_columns":{**{k:list(v.columns) for k,v in datasets.items()},"stop_times":list(sample.columns)},
        "gtfs_rows":{k:len(v) for k,v in datasets.items()},
        "gtfs_stop_prefix_counts":stops.stop_id.str.split("_").str[:2].str.join("_").value_counts().to_dict(),
        "gtfs_route_prefix_counts":routes.route_id.str.split("_").str[:2].str.join("_").value_counts().to_dict(),
        "reference_checks":checks,
        "stop_times_sample_rows":len(sample),
        "stop_times_full_scan":False,
        "master_counts":{k:len(v) for k,v in m.items()},
        "bus_stop_expected_id_match":int(bs.identifier_candidate.sum()),
        "bus_stop_id_and_name_match":int(bs.name_agrees.sum()),
        "bus_stop_id_within_50m":int(bs.distance_m.le(50).sum()),
        "bus_route_expected_id_match":int(br.identifier_candidate.sum()),
        "rail_stations_with_name_candidate":int(rail_stats.name.sum()),
        "rail_stations_with_code_suffix_candidate":int(rail_stats.code.sum()),
        "rail_stations_with_candidate_within_200m":int(rail_stats.min_distance.le(200).sum()),
        "candidate_summary":summary.to_dict("records"),
        "master_sha256":{k:sha(p) for k,p in paths.items()},
        "gtfs_original_stops_sha256":sha(files["stops"]),
        "gtfs_original_transfers_sha256":sha(files["transfers"]),
        "confirmed_mapping_count":0,
        "limitations":["Raw GTFS is March 2025; master snapshots differ.",
                       "Expected TAGO prefix, rail suffix, name and distance only generate candidates, not confirmed links.",
                       "Stop_times sampled only; route membership and pickup/dropoff need full streamed scan in subsequent mapping step.",
                       "Do not publish raw or row-level GTFS-derived files without confirmed reuse terms."],
    }
    (out/"gtfs_structure_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    print("Saved:",out)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for opt in ["gtfs","bus","subway","out"]:
        parser.add_argument("--"+opt,type=Path,required=True)
    run(**vars(parser.parse_args()))
