"""STEP 6: bus Master-to-GTFS preliminary crosswalk and exception evidence.
Reuse STEP 5 SQLite route-stop cache. No stop_times re-read or master changes.
GTFS-derived detailed output is local only pending reuse terms.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import numpy as np
import pandas as pd
from review_gtfs_structure import sha, read, name, distance


def need(ok,msg):
    if not bool(ok):
        raise ValueError(msg)


def val(x):
    return str(x).strip() if pd.notna(x) else ""


def route_name(x):
    v=name(x)
    return str(int(v)) if v.isdecimal() else v


def batches(values,n=500):
    arr=sorted(set(values))
    for i in range(0,len(arr),n):
        yield arr[i:i+n]


def stop_evidence(conn,ids):
    result=defaultdict(dict)
    for group in batches(ids):
        marks=",".join("?" for _ in group)
        for st,rt,pu,dr,occ in conn.execute(
            f"SELECT stop_id,route_id,regular_pickup,regular_dropoff,occurrences "
            f"FROM route_stop WHERE stop_id IN ({marks}) AND substr(route_id,1,3)='BR_'",group):
            result[st][rt]=(int(pu),int(dr),int(occ))
    return result


def collision_hold(frame,id_col,key_col):
    hit=frame[frame.mapping_confirmed]
    duplicated=hit.duplicated(id_col,keep=False)
    keys=set(hit.loc[duplicated,key_col])
    affected=frame[key_col].isin(keys)
    frame.loc[affected,"mapping_status"]="REVIEW_GTFS_ID_COLLISION"
    frame.loc[affected,"mapping_confirmed"]=False
    frame.loc[affected,id_col]=None
    return len(keys)


def build(master,route_master,route_rows,identifier,supplemental,stops,routes,conn):
    K="handled_record_id"
    for d,k in [(master,K),(route_master,K),(identifier,"route_node_key"),(stops,"stop_id"),(routes,"route_id")]:
        need(d[k].notna().all() and d[k].is_unique,"Invalid unique key "+k)
    need(set(route_rows.route_key)==set(route_master[K]),"Route master mismatch")
    need(set(route_rows.route_node_key)==set(identifier.route_node_key),"Route node crosswalk mismatch")
    need(route_rows.official_master_key.dropna().isin(master[K]).all(),"Missing official key")
    need(master.included_in_service_count.isin([True,False]).all(),"Unknown service eligibility")
    bus_stops=stops[stops.stop_id.str.startswith("BS_")].copy()
    bus_routes=routes[routes.route_id.str.startswith("BR_")].copy()
    gs=bus_stops.set_index("stop_id")
    gr=bus_routes.set_index("route_id")
    stops_by_route=route_rows.groupby("route_key").route_node_key.agg(set)
    # Current node identity: direct Seoul ID first; national match as fallback only.
    # Never use virtual placeholders as evidence.
    node_gtfs={}
    for row in identifier.itertuples(index=False):
        if pd.notna(row.exclude_from_physical_stop_candidates) and bool(row.exclude_from_physical_stop_candidates):
            continue
        if pd.notna(row.official_master_key):
            expected="BS_TAGO_SEB"+val(row.node_id)
        elif pd.notna(row.national_stop_id):
            expected="BS_TAGO_"+val(row.national_stop_id)
        else:
            continue
        if expected in gs.index:
            node_gtfs[row.route_node_key]=expected
    node_ids=set(node_gtfs.values())
    node_ev=stop_evidence(conn,node_ids)
    route_sizes=dict(conn.execute("SELECT route_id,COUNT(*) FROM route_stop "
                                 "WHERE substr(route_id,1,3)='BR_' GROUP BY route_id"))
    by_name=defaultdict(set)
    for r in bus_routes.itertuples(index=False):
        by_name[route_name(r.route_short_name)].add(r.route_id)
    route_candidates=[]; rc=[]
    for r in route_master.itertuples(index=False):
        key=r.handled_record_id
        expected="BR_TAGO_SEB"+val(r.route_id)
        nodes=stops_by_route[key]
        matched={node_gtfs[n] for n in nodes if n in node_gtfs}
        overlap=Counter(rt for sid in matched for rt in node_ev.get(sid,{}))
        # Same name anywhere in feed, expected ID and high-overlap alternatives.
        same_name=by_name.get(route_name(r.route_name),set())
        candidates=set(same_name)
        candidates.update(rt for rt,c in overlap.items() if c>=3 and c/len(nodes)>=0.5)
        if expected in gr.index:
            candidates.add(expected)
        ev=[]
        for rt in sorted(candidates):
            if rt not in gr.index:continue
            c=overlap.get(rt,0); total=route_sizes.get(rt,0)
            n_agree=route_name(gr.loc[rt,"route_short_name"])==route_name(r.route_name)
            ev.append({K:key,"master_route_id":r.route_id,"master_route_name":r.route_name,
                       "gtfs_route_id":rt,"gtfs_route_name":gr.loc[rt,"route_short_name"],
                       "expected_id_agrees":rt==expected,"name_agrees":n_agree,
                       "shared_node_count":c,"master_distinct_nodes":len(nodes),
                       "gtfs_distinct_stops":total,"master_overlap_ratio":c/len(nodes),
                       "gtfs_overlap_ratio":c/total if total else 0})
        route_candidates.extend(ev)
        direct=next((x for x in ev if x["expected_id_agrees"]),None)
        status="REVIEW_NO_EXPECTED_ROUTE_ID"; chosen=None
        if direct:
            if not direct["name_agrees"]:status="REVIEW_ROUTE_NAME_DIFFERS"
            elif not direct["gtfs_distinct_stops"]:status="REVIEW_ROUTE_NO_SCHEDULE"
            elif direct["shared_node_count"]<min(3,len(nodes)) or min(direct["master_overlap_ratio"],direct["gtfs_overlap_ratio"])<0.5:
                status="REVIEW_ROUTE_STOP_OVERLAP_LOW"
            else:
                status="CONFIRMED_SNAPSHOT_ROUTE_IDENTITY"; chosen=direct
        alternatives=[x for x in ev if not x["expected_id_agrees"] and x["name_agrees"]
                      and x["shared_node_count"]>=3 and min(x["master_overlap_ratio"],x["gtfs_overlap_ratio"])>=0.5]
        rc.append({K:key,"master_route_id":r.route_id,"master_route_name":r.route_name,
                   "expected_gtfs_route_id":expected,"gtfs_route_id":chosen["gtfs_route_id"] if chosen else None,
                   "mapping_confirmed":chosen is not None,"mapping_status":status,
                   "candidate_count":len(ev),"strong_alternative_count":len(alternatives),
                   "direct_shared_node_count":direct["shared_node_count"] if direct else 0,
                   "direct_master_overlap_ratio":direct["master_overlap_ratio"] if direct else None,
                   "direct_gtfs_overlap_ratio":direct["gtfs_overlap_ratio"] if direct else None})
    rc=pd.DataFrame(rc)
    route_collision=collision_hold(rc,"gtfs_route_id",K)
    route_map=rc[rc.mapping_confirmed].set_index(K).gtfs_route_id.to_dict()
    # Service counts are fixed; route associations used only as matching evidence.
    official_routes=route_rows.dropna(subset=["official_master_key"]).groupby("official_master_key").route_key.agg(set).to_dict()
    # Spatial index for missing/conflicting direct identities. Candidates remain unapproved.
    grid=defaultdict(list)
    xy=gs[["stop_lat","stop_lon"]].apply(pd.to_numeric,errors="coerce")
    for sid,(lat,lon) in xy.iterrows():
        if pd.notna(lat) and pd.notna(lon) and -90<=lat<=90 and -180<=lon<=180:
            grid[(math.floor(lat*1000),math.floor(lon*1000))].append(sid)
    direct_ids={}
    all_ids=set()
    near_by_master={}
    for m in master.itertuples(index=False):
        k=m.handled_record_id; direct="BS_TAGO_SEB"+val(m.node_id)
        if direct in gs.index:
            direct_ids[k]=direct; all_ids.add(direct)
        if not m.included_in_service_count:continue
        lat,lon=m.final_effective_lat,m.final_effective_lon
        if not (pd.notna(lat) and pd.notna(lon)):continue
        if direct in gs.index:
            dlat,dlon=xy.loc[direct]
            dist=float(distance(lat,lon,np.array([dlat]),np.array([dlon]))[0])
            if name(m.stop_name)==name(gs.loc[direct,"stop_name"]) and dist<=50:
                # Any subsequent operational mismatch still reported. Nearby alternatives needed
                # only for geographic/identity exceptions.
                continue
        y,x=math.floor(lat*1000),math.floor(lon*1000)
        ids=[sid for dy in range(-2,3) for dx in range(-2,3) for sid in grid.get((y+dy,x+dx),[])]
        if ids:
            ids=list(dict.fromkeys(ids))
            coords=xy.loc[ids]
            ds=distance(lat,lon,coords.stop_lat.to_numpy(),coords.stop_lon.to_numpy())
            near={sid for sid,dm in zip(ids,ds) if dm<=100}
            near_by_master[k]=near
            all_ids.update(near)
    # Supplementals are reviewed separately and are never added to count automatically.
    for r in supplemental.itertuples(index=False):
        sid="BS_TAGO_"+val(r.national_stop_id)
        if sid in gs.index:all_ids.add(sid)
    stop_ev=stop_evidence(conn,all_ids)
    sc=[]; stop_candidates=[]
    for m in master.itertuples(index=False):
        k=m.handled_record_id; expected="BS_TAGO_SEB"+val(m.node_id)
        direct=direct_ids.get(k)
        current_routes=official_routes.get(k,set())
        mapped={route_map[rt] for rt in current_routes if rt in route_map}
        ids=set(near_by_master.get(k,set()))
        if direct:ids.add(direct)
        ev=[]
        for sid in sorted(ids):
            g=gs.loc[sid]; glat,glon=xy.loc[sid]
            d=None
            if all(pd.notna(x) for x in [m.final_effective_lat,m.final_effective_lon,glat,glon]):
                d=float(distance(m.final_effective_lat,m.final_effective_lon,np.array([glat]),np.array([glon]))[0])
            schedules=stop_ev.get(sid,{})
            shared=set(schedules)&mapped
            ev.append({K:k,"master_node_id":m.node_id,"master_stop_name":m.stop_name,
                       "gtfs_stop_id":sid,"gtfs_stop_name":g.stop_name,
                       "expected_id_agrees":sid==expected,"name_agrees":name(m.stop_name)==name(g.stop_name),
                       "distance_m":d,"gtfs_route_count":len(schedules),
                       "regular_pickup":sum(v[0] for v in schedules.values()),
                       "regular_dropoff":sum(v[1] for v in schedules.values()),
                       "shared_confirmed_route_count":len(shared),
                       "shared_regular_pickup":sum(schedules[rt][0] for rt in shared),
                       "shared_regular_dropoff":sum(schedules[rt][1] for rt in shared)})
        stop_candidates.extend(ev)
        d=next((x for x in ev if x["expected_id_agrees"]),None)
        chosen=None
        if not m.included_in_service_count: status="NOT_SERVICE_COUNT_TARGET"
        elif not d:status="REVIEW_NO_EXPECTED_STOP_ID"
        elif not d["name_agrees"]:status="REVIEW_STOP_NAME_DIFFERS"
        elif d["distance_m"] is None or not np.isfinite(d["distance_m"]) or d["distance_m"]>50:
            status="REVIEW_STOP_COORDINATE_DIFFERS"
        elif not d["gtfs_route_count"]:status="REVIEW_STOP_NO_GTFS_SCHEDULE"
        elif not d["regular_pickup"] or not d["regular_dropoff"]:status="REVIEW_STOP_BOARDING_ALIGHTING"
        elif not d["shared_confirmed_route_count"]:status="REVIEW_STOP_NO_SHARED_CONFIRMED_ROUTE"
        else:status="CONFIRMED_SNAPSHOT_STOP_IDENTITY";chosen=d
        alternatives=[x for x in ev if not x["expected_id_agrees"] and x["name_agrees"]
                      and x["distance_m"] is not None and x["distance_m"]<=50
                      and x["shared_confirmed_route_count"]>0 and x["regular_pickup"]>0 and x["regular_dropoff"]>0]
        sc.append({K:k,"node_id":m.node_id,"stop_name":m.stop_name,
                   "included_in_service_count":bool(m.included_in_service_count),
                   "expected_gtfs_stop_id":expected,"gtfs_stop_id":chosen["gtfs_stop_id"] if chosen else None,
                   "mapping_status":status,"mapping_confirmed":chosen is not None,
                   "candidate_count":len(ev),"strong_alternative_count":len(alternatives),
                   "current_confirmed_route_count":len(mapped),
                   "direct_name_agrees":d["name_agrees"] if d else False,
                   "direct_distance_m":d["distance_m"] if d else None,
                   "direct_shared_route_count":d["shared_confirmed_route_count"] if d else 0})
    sc=pd.DataFrame(sc)
    stop_collision=collision_hold(sc,"gtfs_stop_id",K)
    for df,field in [(rc,"gtfs_route_id"),(sc,"gtfs_stop_id")]:
        need(df[field].notna().eq(df.mapping_confirmed).all(),"Unapproved ID leaked")
        need(df.loc[df.mapping_confirmed,field].is_unique,"Confirmed ID collision")
    need(len(rc)==len(route_master) and len(sc)==len(master),"Coverage mismatch")
    # Separate supplemental boarding evidence. GTFS age is insufficient to change count policy.
    sup=[]
    for r in supplemental.itertuples(index=False):
        sid="BS_TAGO_"+val(r.national_stop_id)
        ev=stop_ev.get(sid,{})
        sup.append({"national_candidate_key":r.national_candidate_key,"national_stop_id":r.national_stop_id,
                    "supplemental_scope":r.supplemental_scope,"gtfs_id_present":sid in gs.index,
                    "gtfs_route_count":len(ev),"regular_pickup":sum(x[0] for x in ev.values()),
                    "regular_dropoff":sum(x[1] for x in ev.values()),
                    "prior_count_included":bool(r.included_in_service_count),
                    "count_policy":"UNCHANGED_REVIEW_ONLY"})
    supplemental_review=pd.DataFrame(sup)
    # Crosswalk for CURRENT observed route-stop pairs; only assert when both identities
    # and the actual GTFS route-stop relation have been verified.
    smap=sc.set_index(K).gtfs_stop_id.to_dict()
    rels=route_rows[["handled_record_id","route_key","route_node_key","official_master_key"]].copy()
    rels["gtfs_route_id"]=rels.route_key.map(route_map)
    rels["gtfs_stop_id"]=rels.official_master_key.map(smap)
    rels["gtfs_pair_observed"]=[pd.notna(rt) and pd.notna(st) and rt in stop_ev.get(st,{})
                                for rt,st in zip(rels.gtfs_route_id,rels.gtfs_stop_id)]
    rels["mapping_status"]=np.select([rels.gtfs_pair_observed,
                                     rels.gtfs_route_id.notna()&rels.gtfs_stop_id.notna()],
                                    ["PAIR_OBSERVED_IN_GTFS","PAIR_NOT_IN_GTFS_SNAPSHOT"],
                                    default="ENDPOINT_NOT_CONFIRMED")
    return rc,sc,pd.DataFrame(route_candidates),pd.DataFrame(stop_candidates),supplemental_review,rels,route_collision,stop_collision


def run(gtfs,step4,step5,bus,out):
    need(not out.exists(),"Use fresh output")
    prior=json.loads((step5/"subway_gtfs_validation_report.json").read_text(encoding="utf-8-sig"))
    br=json.loads((bus/"bus_inventory_final_validation_report.json").read_text(encoding="utf-8-sig"))
    need(prior["status"]=="STEP5_FULL_SCAN_COMPLETE" and br["status"]=="STAGING_VALIDATED","Invalid prior stage")
    names=["bus_stop_master_final.parquet","bus_route_master_final.parquet",
           "bus_route_stop_final.parquet","bus_stop_identifier_crosswalk.parquet",
           "bus_stop_supplemental_candidates.parquet"]
    paths=[bus/n for n in names]
    for p in paths:need(sha(p)==br["output_sha256"][p.name],"Bus input hash mismatch: "+p.name)
    db=step5/"gtfs_route_stop_evidence.sqlite"
    stops=step4/"corrected_gtfs"/"stops.txt"
    routes=gtfs/"routes.txt"
    need(sha(db)==prior["output_sha256"][db.name],"SQLite hash mismatch")
    need(sha(stops)==prior["input_sha256"]["corrected_stops"],"GTFS stops changed")
    need(sha(routes)==prior["input_sha256"]["routes"],"GTFS routes changed")
    master,rm,rr,ids,sup=[pd.read_parquet(p) for p in paths]
    need(len(master)==br["official_inventory"] and int(master.included_in_service_count.sum())==br["final_service_bus_stop_count"],
         "Service count mismatch")
    # Read-only URI ensures the shared cache cannot be changed.
    conn=sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)
    try:
        count=conn.execute("SELECT COUNT(*) FROM route_stop WHERE substr(route_id,1,3)='BR_'").fetchone()[0]
        need(count==prior["full_scan"]["bus_route_stop_pairs"],"Bus SQLite evidence count mismatch")
        rc,sc,rev,sev,sr,rels,rcol,scol=build(master,rm,rr,ids,sup,read(stops),read(routes),conn)
    finally:
        conn.close()
    summary=pd.concat([
        rc.groupby("mapping_status").size().reset_index(name="rows").assign(kind="BUS_ROUTE"),
        sc.groupby("mapping_status").size().reset_index(name="rows").assign(kind="BUS_STOP"),
        rels.groupby("mapping_status").size().reset_index(name="rows").assign(kind="BUS_ROUTE_STOP_RELATION")
    ],ignore_index=True)[["kind","mapping_status","rows"]]
    sr_summary=sr.assign(
        snapshot_regular_boarding_and_alighting=sr.regular_pickup.gt(0)&sr.regular_dropoff.gt(0)
    ).groupby(["supplemental_scope","gtfs_id_present","snapshot_regular_boarding_and_alighting"]).size().reset_index(name="rows")
    with tempfile.TemporaryDirectory(prefix="bus_gtfs_",dir=out.parent) as tmp:
        folder=Path(tmp)/"result";folder.mkdir()
        for n,d in [("bus_route_gtfs_crosswalk",rc),("bus_stop_gtfs_crosswalk",sc),
                    ("bus_route_gtfs_candidates",rev),("bus_stop_gtfs_candidates",sev),
                    ("bus_supplemental_gtfs_review",sr),("bus_route_stop_gtfs_crosswalk",rels)]:
            d.to_parquet(folder/(n+".parquet"),index=False)
        summary.to_csv(folder/"bus_gtfs_mapping_summary.csv",index=False,encoding="utf-8-sig")
        sr_summary.to_csv(folder/"bus_gtfs_supplemental_summary.csv",index=False,encoding="utf-8-sig")
        # Shareable diagnostic rows use ONLY existing master identities plus aggregate metrics:
        # no GTFS stop/route IDs, names, coordinates or schedule rows.
        sc.loc[sc.included_in_service_count & ~sc.mapping_confirmed,
               ["handled_record_id","node_id","stop_name","mapping_status","candidate_count","strong_alternative_count",
                "current_confirmed_route_count","direct_name_agrees","direct_distance_m","direct_shared_route_count"]
               ].to_csv(folder/"bus_gtfs_stop_pending_summary.csv",index=False,encoding="utf-8-sig")
        rc.loc[~rc.mapping_confirmed,["handled_record_id","master_route_id","master_route_name","mapping_status",
                    "candidate_count","strong_alternative_count","direct_shared_node_count",
                    "direct_master_overlap_ratio","direct_gtfs_overlap_ratio"]].to_csv(
                        folder/"bus_gtfs_route_pending_summary.csv",index=False,encoding="utf-8-sig")
        report={"status":"STEP6_BUS_PRELIMINARY_COMPLETE",
                "stop_times_rescanned":False,"bus_route_stop_pairs_in_cache":count,
                "official_inventory":len(sc),"service_count_unchanged":int(sc.included_in_service_count.sum()),
                "service_stop_confirmed":int((sc.included_in_service_count&sc.mapping_confirmed).sum()),
                "service_stop_pending":int((sc.included_in_service_count&~sc.mapping_confirmed).sum()),
                "not_service_count_target":int((~sc.included_in_service_count).sum()),
                "route_count":len(rc),"route_confirmed":int(rc.mapping_confirmed.sum()),
                "route_pending":int((~rc.mapping_confirmed).sum()),
                "current_route_stop_rows":len(rels),"observed_current_route_stop_pairs_rows":int(rels.gtfs_pair_observed.sum()),
                "route_collision_rows":rcol,"stop_collision_rows":scol,
                "candidate_summary":summary.to_dict("records"),
                "supplemental_summary":sr_summary.to_dict("records"),
                "seoul_supplemental_snapshot_evidence":sr.loc[sr.supplemental_scope.eq("SEOUL_UNIQUE"),
                          ["gtfs_id_present","gtfs_route_count","regular_pickup","regular_dropoff"]].to_dict("records"),
                "input_sha256":{"bus_files":{p.name:sha(p) for p in paths},"route_stop_cache":sha(db),
                                "corrected_stops":sha(stops),"routes":sha(routes)},
                "output_sha256":{p.name:sha(p) for p in folder.iterdir()},
                "limitations":["March 2025 GTFS vs 2026 master. Counts and inventory unchanged.",
                               "Route confirmation requires expected ID/name and >=50% stop overlap on both sides.",
                               "Stop confirmation requires expected ID/name, <=50m, regular boarding/alighting in feed and shared confirmed route.",
                               "Alternative identities and snapshot differences require subsequent review.",
                               "Official non-count targets and national supplemental candidates never automatically enabled.",
                               "Row-level GTFS output is local only until reuse terms confirmed."]}
        (folder/"bus_gtfs_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        folder.rename(out)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for opt in ["gtfs","step4","step5","bus","out"]:
        p.add_argument("--"+opt,type=Path,required=True)
    run(**vars(p.parse_args()))
