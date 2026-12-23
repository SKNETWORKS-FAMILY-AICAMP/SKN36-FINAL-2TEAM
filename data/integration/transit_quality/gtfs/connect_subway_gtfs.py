"""STEP 5: build full GTFS route-stop evidence once and conservative subway crosswalk.
Run alongside the STEP 4 scripts. Requires pandas, numpy, pyarrow.
All outputs containing GTFS IDs stay local until reuse terms are verified.
"""
from __future__ import annotations
import argparse
import json
import re
import sqlite3
import tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from review_gtfs_structure import sha, read, rail_name, distance
from apply_gtfs_corrections import (read_rows, correct_stops, add_transfers,
                                    STOP_CORRECTIONS, TRANSFER_ADDITIONS)


def need(ok, message):
    if not bool(ok):
        raise ValueError(message)


def expected_line(operator, line):
    line = str(line).strip()
    if re.fullmatch(r"[1-9]호선", line):
        if "대구" in operator:
            return "대구"+line
        if "대전" in operator:
            return "대전"+line
        if operator in {"서울교통공사","서울시메트로9호선㈜","코레일","구리도시공사"}:
            return "서울"+line
        return None
    return {"공항철도선":"공항철도","김포골드라인":"김포도시철도",
            "분당선":"수인분당선","우이신설선":"우이신설경전철",
            "신림선":"신림선","신분당선":"신분당선","GTX-A":"GTX-A",
            "경의중앙선":"경의중앙선","경춘선":"경춘선","서해선":"서해선"}.get(line)


def verify_team_corrections(raw, corrected):
    sc, stops = read_rows(raw/"stops.txt")
    tc, transfers = read_rows(raw/"transfers.txt")
    _, coords = read_rows(STOP_CORRECTIONS)
    _, add = read_rows(TRANSFER_ADDITIONS)
    correct_stops(stops, coords)
    add_transfers(transfers, add, {s["stop_id"] for s in stops})
    cs, s = read_rows(corrected/"stops.txt")
    ct, t = read_rows(corrected/"transfers.txt")
    need(sc == cs and stops == s and tc == ct and transfers == t,
         "STEP 4 corrected files differ from team correction rules")


def build_evidence(stop_times, routes, trips, stops, db_path, chunksize):
    trip_route=trips.set_index("trip_id").route_id
    known_stops=set(stops.stop_id)
    known_routes=set(routes.route_id)
    need(trip_route.index.is_unique and routes.route_id.is_unique and stops.stop_id.is_unique,
         "Duplicate GTFS primary key")
    need(trips.route_id.isin(known_routes).all(),"Trip references unknown route")
    stats={"rows":0,"missing_trip":0,"missing_stop":0,"invalid_pickup":0,"invalid_dropoff":0,
           "invalid_stop_sequence":0,"rows_used":0}
    sql="""INSERT INTO route_stop VALUES (?,?,?,?,?,?,?)
      ON CONFLICT(route_id,stop_id) DO UPDATE SET
       occurrences=occurrences+excluded.occurrences,
       regular_pickup=regular_pickup+excluded.regular_pickup,
       regular_dropoff=regular_dropoff+excluded.regular_dropoff,
       conditional_pickup=conditional_pickup+excluded.conditional_pickup,
       conditional_dropoff=conditional_dropoff+excluded.conditional_dropoff"""
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE route_stop(route_id TEXT NOT NULL,stop_id TEXT NOT NULL,"
                     "occurrences INTEGER NOT NULL,regular_pickup INTEGER NOT NULL,"
                     "regular_dropoff INTEGER NOT NULL,conditional_pickup INTEGER NOT NULL,"
                     "conditional_dropoff INTEGER NOT NULL,PRIMARY KEY(route_id,stop_id)) WITHOUT ROWID")
        for i,d in enumerate(read(stop_times,chunksize=chunksize,usecols=[
            "trip_id","stop_id","stop_sequence","pickup_type","drop_off_type"])):
            stats["rows"]+=len(d)
            d["route_id"]=d.trip_id.map(trip_route)
            stop_ok=d.stop_id.isin(known_stops)
            seq=pd.to_numeric(d.stop_sequence,errors="coerce")
            seq_ok=seq.notna() & seq.ge(0) & seq.mod(1).eq(0)
            # Blank is default regular pickup/dropoff. Other values are never treated as regular.
            pu=d.pickup_type.replace("","0")
            dr=d.drop_off_type.replace("","0")
            p_ok=pu.isin(["0","1","2","3"])
            d_ok=dr.isin(["0","1","2","3"])
            for k,v in [("missing_trip",d.route_id.isna()),("missing_stop",~stop_ok),
                        ("invalid_pickup",~p_ok),("invalid_dropoff",~d_ok),("invalid_stop_sequence",~seq_ok)]:
                stats[k]+=int(v.sum())
            valid=d.route_id.notna() & stop_ok & seq_ok & p_ok & d_ok
            d=d.loc[valid,["route_id","stop_id"]].copy()
            d["occurrences"]=1
            d["regular_pickup"]=pu.loc[valid].eq("0").astype("int64")
            d["regular_dropoff"]=dr.loc[valid].eq("0").astype("int64")
            d["conditional_pickup"]=pu.loc[valid].isin(["2","3"]).astype("int64")
            d["conditional_dropoff"]=dr.loc[valid].isin(["2","3"]).astype("int64")
            g=d.groupby(["route_id","stop_id"],sort=False).sum().reset_index()
            conn.executemany(sql,g.itertuples(index=False,name=None))
            conn.commit()
            stats["rows_used"]+=len(d)
            if i%10==0:
                print(f"stop_times rows scanned: {stats['rows']:,}",flush=True)
        conn.execute("CREATE INDEX route_stop_by_stop ON route_stop(stop_id,route_id)")
        count,total=conn.execute("SELECT COUNT(*),COALESCE(SUM(occurrences),0) FROM route_stop").fetchone()
        need(total==stats["rows_used"],"Occurrence reconciliation failed")
        stats["distinct_route_stop_pairs"]=count
        stats["all_rows_scanned"]=True
        rail=pd.read_sql_query("SELECT * FROM route_stop WHERE substr(route_id,1,8)='RR_ACC1_'",conn)
        stats["metro_route_stop_pairs"]=len(rail)
        stats["bus_route_stop_pairs"]=conn.execute(
            "SELECT COUNT(*) FROM route_stop WHERE substr(route_id,1,3)='BR_'").fetchone()[0]
    conn.close()
    return stats, rail


def build_crosswalk(master, aliases, candidates, stops, routes, rail):
    key="handled_record_id"
    need(master[key].is_unique and set(candidates[key])==set(master[key]),"Candidate/master key mismatch")
    need(not candidates.loc[candidates.gtfs_id.notna()].duplicated([key,"gtfs_id"]).any(),
         "Duplicate candidate pair")
    need(candidates.gtfs_id.dropna().isin(stops.stop_id).all(),"Unknown candidate GTFS stop")
    rail=rail.merge(routes[["route_id","route_short_name"]],on="route_id",validate="many_to_one")
    rail=rail.groupby(["stop_id","route_short_name"],as_index=False).agg(
        occurrences=("occurrences","sum"), regular_pickup=("regular_pickup","sum"),
        regular_dropoff=("regular_dropoff","sum"), conditional_pickup=("conditional_pickup","sum"),
        conditional_dropoff=("conditional_dropoff","sum"),
        gtfs_route_count=("route_id","nunique"))
    stop_lookup=stops.set_index("stop_id")
    members={(r.stop_id,r.route_short_name):r for r in rail.itertuples(index=False)}
    alias_lookup=aliases.groupby(key).alias.agg(list)
    master_lookup=master.set_index(key)
    details=[]
    for c in candidates.itertuples(index=False):
        m=master_lookup.loc[c.handled_record_id]
        line=expected_line(str(m.operator),str(m.line_name))
        row={key:c.handled_record_id,"operator":m.operator,"line_name":m.line_name,
             "station_name":m.station_name,"expected_gtfs_line":line,
             "gtfs_stop_id":c.gtfs_id,"gtfs_stop_name":None,"distance_m":None,
             "name_agrees":False,"code_suffix_agrees":bool(c.code_suffix_agrees),
             "line_membership":False,"regular_pickup":0,"regular_dropoff":0,
             "conditional_pickup":0,"conditional_dropoff":0,"gtfs_route_count":0,
             "strong_candidate":False,"plausible_competitor":False}
        if pd.notna(c.gtfs_id):
            g=stop_lookup.loc[c.gtfs_id]
            names={rail_name(s) for s in [m.station_name,*alias_lookup.get(c.handled_record_id,[])]}-{""}
            row["gtfs_stop_name"]=g.stop_name
            row["name_agrees"]=rail_name(g.stop_name) in names
            # Read actual corrected coordinates rather than rely on saved distances.
            if pd.notna(m.final_effective_lat) and pd.notna(m.final_effective_lon):
                x=pd.to_numeric(g.stop_lat,errors="coerce")
                y=pd.to_numeric(g.stop_lon,errors="coerce")
                if pd.notna(x) and pd.notna(y):
                    row["distance_m"]=float(distance(m.final_effective_lat,m.final_effective_lon,
                                                      np.array([x]),np.array([y]))[0])
            e=members.get((c.gtfs_id,line))
            if e is not None:
                row["line_membership"]=True
                for field in ["regular_pickup","regular_dropoff","conditional_pickup","conditional_dropoff","gtfs_route_count"]:
                    row[field]=int(getattr(e,field))
                d=row["distance_m"]
                near=d is not None and np.isfinite(d)
                # Need actual metro service, reliable name and location. A 100-200m
                # candidate also needs supporting station code evidence.
                board=row["regular_pickup"]>0 and row["regular_dropoff"]>0
                row["strong_candidate"]=bool(board and row["name_agrees"] and near and
                    (d<=100 or (d<=200 and row["code_suffix_agrees"])))
                row["plausible_competitor"]=bool(near and d<=200 and
                    (row["name_agrees"] or row["code_suffix_agrees"]))
        details.append(row)
    audit=pd.DataFrame(details)
    rows=[]
    for k,g in audit.groupby(key,sort=False):
        m=master_lookup.loc[k]
        strong=g[g.strong_candidate]
        plausible=g[g.plausible_competitor]
        actual=g[g.line_membership]
        chosen=None
        if len(strong)==1 and len(plausible)==1:
            chosen=strong.iloc[0]
            status="CONFIRMED_SNAPSHOT_IDENTITY"
        elif len(strong)>1 or (len(strong)==1 and len(plausible)>1):
            status="REVIEW_MULTIPLE_PLAUSIBLE_GTFS_STOPS"
        elif g.expected_gtfs_line.isna().all():
            status="REVIEW_UNKNOWN_LINE_LABEL"
        elif not g.gtfs_stop_id.notna().any():
            status="REVIEW_NO_CANDIDATE"
        elif actual.empty:
            status="REVIEW_NO_COMPATIBLE_LINE_MEMBERSHIP"
        elif not ((actual.regular_pickup>0)&(actual.regular_dropoff>0)).any():
            status="REVIEW_NO_REGULAR_BOARDING_AND_ALIGHTING"
        else:
            status="REVIEW_NAME_COORDINATE_OR_CODE_EVIDENCE"
        rows.append({key:k,"physical_station_id":m.physical_station_id,
                     "operator":m.operator,"line_name":m.line_name,"station_name":m.station_name,
                     "in_seoul_inventory":bool(m.included_in_seoul_line_inventory),
                     "expected_gtfs_line":g.expected_gtfs_line.iloc[0],
                     "gtfs_stop_id":None if chosen is None else chosen.gtfs_stop_id,
                     "gtfs_stop_name":None if chosen is None else chosen.gtfs_stop_name,
                     "distance_m":None if chosen is None else chosen.distance_m,
                     "candidate_count":int(g.gtfs_stop_id.notna().sum()),
                     "line_candidate_count":len(actual),"strong_candidate_count":len(strong),
                     "mapping_status":status})
    cross=pd.DataFrame(rows)
    # Same stop ID may legitimately serve different lines. A collision on the
    # same expected line is not approved automatically.
    confirmed=cross[cross.mapping_status.eq("CONFIRMED_SNAPSHOT_IDENTITY")]
    duplicate=confirmed.duplicated(["expected_gtfs_line","gtfs_stop_id"],keep=False)
    conflicts=confirmed.loc[duplicate,key]
    cross.loc[cross[key].isin(conflicts),"mapping_status"]="REVIEW_SAME_LINE_GTFS_ID_COLLISION"
    cross.loc[cross[key].isin(conflicts),["gtfs_stop_id","gtfs_stop_name","distance_m"]]=None
    cross["mapping_confirmed"]=cross.mapping_status.eq("CONFIRMED_SNAPSHOT_IDENTITY")
    need(cross[key].is_unique and set(cross[key])==set(master[key]),"Crosswalk coverage mismatch")
    need(cross.gtfs_stop_id.notna().eq(cross.mapping_confirmed).all(),"Unapproved candidate in active crosswalk")
    return cross, audit


def run(gtfs,step4,subway,out,chunksize):
    need(not out.exists(),"Choose a fresh output directory")
    need(chunksize>0,"chunksize must be positive")
    prior=json.loads((step4/"gtfs_structure_validation_report.json").read_text(encoding="utf-8-sig"))
    need(prior["status"]=="STEP4_DIAGNOSTIC_COMPLETE","STEP 4 not validated")
    corrected=step4/"corrected_gtfs"
    for name in ["stops","transfers"]:
        need(sha(gtfs/(name+".txt"))==prior["gtfs_original_"+name+"_sha256"],"Original GTFS changed")
    for name in ["routes","trips","stop_times"]:
        need((gtfs/(name+".txt")).stat().st_size==prior["gtfs_file_bytes"][name],"GTFS file size changed: "+name)
    verify_team_corrections(gtfs,corrected)
    master_path=subway/"subway_station_master_final.parquet"
    alias_path=subway/"subway_station_alias.parquet"
    need(sha(master_path)==prior["master_sha256"]["subway"] and
         sha(alias_path)==prior["master_sha256"]["alias"],"Master changed since STEP 4")
    master=pd.read_parquet(master_path)
    aliases=pd.read_parquet(alias_path)
    candidates=pd.read_parquet(step4/"subway_gtfs_candidates.parquet")
    stops=read(corrected/"stops.txt"); routes=read(gtfs/"routes.txt"); trips=read(gtfs/"trips.txt")
    need(out.parent.exists(),"Output parent must exist")
    with tempfile.TemporaryDirectory(prefix="gtfs_step5_",dir=out.parent) as tmp:
        folder=Path(tmp)/"result"; folder.mkdir()
        db=folder/"gtfs_route_stop_evidence.sqlite"
        stats,rail=build_evidence(gtfs/"stop_times.txt",routes,trips,stops,db,chunksize)
        # Fail closed if full scan discovers invalid references / invalid stop fields.
        invalid=sum(stats[k] for k in ["missing_trip","missing_stop","invalid_pickup","invalid_dropoff","invalid_stop_sequence"])
        cross,audit=build_crosswalk(master,aliases,candidates,stops,routes,rail)
        if invalid:
            affected=cross.mapping_confirmed
            cross.loc[affected,"mapping_status"]="REVIEW_GTFS_FULL_SCAN_ISSUES"
            cross.loc[affected,["gtfs_stop_id","gtfs_stop_name","distance_m"]]=None
            cross.loc[affected,"mapping_confirmed"]=False
        cross.to_parquet(folder/"subway_gtfs_crosswalk.parquet",index=False)
        audit.to_parquet(folder/"subway_gtfs_candidate_evidence.parquet",index=False)
        pending=cross[~cross.mapping_confirmed]
        pending.to_csv(folder/"subway_gtfs_pending_review.csv",index=False,encoding="utf-8-sig")
        summary=cross.groupby(["in_seoul_inventory","mapping_status"],dropna=False).size().reset_index(name="station_count")
        summary.to_csv(folder/"subway_gtfs_mapping_summary.csv",index=False,encoding="utf-8-sig")
        by_line=cross.groupby(["line_name","mapping_status"],dropna=False).size().reset_index(name="station_count")
        by_line.to_csv(folder/"subway_gtfs_line_summary.csv",index=False,encoding="utf-8-sig")
        report={"status":"STEP5_FULL_SCAN_COMPLETE" if not invalid else "STEP5_FULL_SCAN_WITH_ISSUES",
                "full_scan":stats,"master_station_count":len(master),
                "seoul_station_count":int(cross.in_seoul_inventory.sum()),
                "confirmed_snapshot_mapping":int(cross.mapping_confirmed.sum()),
                "confirmed_seoul_mapping":int((cross.mapping_confirmed & cross.in_seoul_inventory).sum()),
                "pending_review_count":len(pending),
                "status_counts":cross.mapping_status.value_counts().to_dict(),
                "input_sha256":{"master":sha(master_path),"alias":sha(alias_path),
                    "routes":sha(gtfs/"routes.txt"),"trips":sha(gtfs/"trips.txt"),
                    "stop_times":sha(gtfs/"stop_times.txt"),"corrected_stops":sha(corrected/"stops.txt"),
                    "corrected_transfers":sha(corrected/"transfers.txt"),
                    "step4_candidates":sha(step4/"subway_gtfs_candidates.parquet")},
                "output_sha256":{p.name:sha(p) for p in folder.iterdir()},
                "limitations":["Confirmed means conservative identity in March 2025 GTFS, not live operation.",
                               "No current-day timetable testing or path construction.",
                               "Regular pickup and dropoff observed in matching line, not necessarily same trip.",
                               "Unconfirmed mappings preserved without active GTFS IDs; master unchanged.",
                               "SQLite caches all mode route-stop pairs for bus step; do not publish row-level GTFS-derived files."]}
        (folder/"subway_gtfs_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        folder.rename(out)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for opt in ["gtfs","step4","subway","out"]:
        p.add_argument("--"+opt,type=Path,required=True)
    p.add_argument("--chunksize",type=int,default=400000)
    run(**vars(p.parse_args()))
