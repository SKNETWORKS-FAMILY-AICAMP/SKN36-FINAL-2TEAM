"""STEP 7-D: full-route directional evidence; preserve all approved links and counts."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata

import pandas as pd

K = "handled_record_id"


def require(condition, message):
    if not bool(condition):
        raise ValueError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def checked(path, expected):
    require(path.is_file(), f"Missing file: {path}")
    actual = sha(path)
    require(actual == expected, f"Input hash mismatch: {path}")
    return path


def route_name(value):
    # Preserve hyphens and letters: 600-2 != 6002; 6705A != 6705.
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value))).upper()


def stop_name(value):
    if pd.isna(value):
        return ""
    return re.sub(r"[\s.·ㆍ]+", "", unicodedata.normalize("NFKC", str(value))).casefold()


def meters(lat, lon, other_lat, other_lon):
    try:
        a, b, c, d = map(float, (lat, lon, other_lat, other_lon))
        if not all(math.isfinite(x) for x in (a, b, c, d)):
            return math.inf
        if not (-90 <= a <= 90 and -90 <= c <= 90 and -180 <= b <= 180 and -180 <= d <= 180):
            return math.inf
        x = math.sin(math.radians(c-a)/2)**2
        x += math.cos(math.radians(a))*math.cos(math.radians(c))*math.sin(math.radians(d-b)/2)**2
        return 6371000 * 2 * math.asin(math.sqrt(min(1, x)))
    except (TypeError, ValueError):
        return math.inf


def exact_anchor(gid, label, lat, lon, stops):
    row = stops.get(gid)
    if row is None or not stop_name(label) or stop_name(label) != stop_name(row.stop_name):
        return None
    ds = meters(lat, lon, row.stop_lat, row.stop_lon)
    return ds if ds <= 50 else None


def access(p, d, cp, cd):
    if p and d:
        return "REGULAR_PICKUP_AND_DROPOFF"
    if p:
        return "REGULAR_PICKUP_ONLY"
    if d:
        return "REGULAR_DROPOFF_ONLY"
    if cp or cd:
        return "CONDITIONAL_ONLY"
    return "NO_REGULAR_OR_CONDITIONAL_ACCESS"


def choose_pair(pair, names, source_name, used, physical_nodes, anchors, inverse):
    union = set().union(*(inverse.get(x, set()) for x in pair))
    anchors = set(anchors)
    shared = anchors & union
    per_direction = [len(anchors & inverse.get(x, set())) for x in sorted(pair)]
    coverage = len(shared)/max(1, len(physical_nodes))
    overlap = len(shared)/max(1, len(union))
    reasons = []
    if not pair <= names.keys():
        reasons.append("EXPECTED_DIRECTION_PAIR_ABSENT")
    elif not all(route_name(names[x]) == route_name(source_name) for x in pair):
        reasons.append("EXACT_ROUTE_NAME_MISMATCH")
    if pair & used:
        reasons.append("GTFS_ROUTE_ID_ALREADY_ASSIGNED")
    if len(shared) < 6:
        reasons.append("FEWER_THAN_6_SHARED_STOPS")
    if min(per_direction) < 3:
        reasons.append("FEWER_THAN_3_SHARED_STOPS_PER_DIRECTION")
    if coverage < .75:
        reasons.append("FULL_SOURCE_COVERAGE_BELOW_75_PERCENT")
    if overlap < .50:
        reasons.append("GTFS_UNION_COVERAGE_BELOW_50_PERCENT")
    return {
        "full_physical_source_nodes": len(physical_nodes),
        "independent_anchor_ids": len(anchors),
        "shared": len(shared), "source_overlap": coverage, "gtfs_overlap": overlap,
        "gtfs_union_stops": len(union), "min_direction_shared": min(per_direction),
        "decision": "PROPOSED" if not reasons else "REMAINS",
        "reason": "EXACT_PAIR_NAME_AND_FULL_ROUTE_EVIDENCE" if not reasons else "|".join(reasons)
    }


def run(a):
    require(not a.out.exists(), "Output folder already exists; specify a fresh --out path.")
    jpath = a.step7/"bus_gtfs_final_validation_report.json"
    fpath = a.focused/"bus_gtfs_focused_validation_report.json"
    dpath = a.directional/"bus_gtfs_directional_validation_report.json"
    bpath = a.bus/"bus_inventory_final_validation_report.json"
    j, f, d, b = map(read_json, (jpath, fpath, dpath, bpath))
    require(j["status"] == "STEP7_EXCEPTION_REVIEW_COMPLETE" and
            f["status"] == "STEP7B_REVIEW_ONLY" and d["status"] == "STEP7C_COMPLETE",
            "Incomplete preceding step")
    checked(jpath, f["input_sha256"]["step7_report"])
    require((d["master_routes_confirmed"], d["stops_confirmed"], d["service_count_unchanged"]) ==
            (669, 10296, 11006), "Unexpected STEP7-C baseline")
    used_inputs = {"step7_report": sha(jpath), "focused_report": sha(fpath),
                   "directional_report": sha(dpath), "inventory_report": sha(bpath)}

    def load(folder, name, hashes):
        path = checked(folder/name, hashes[name])
        used_inputs[name if folder != a.bus else "inventory/"+name] = hashes[name]
        return pd.read_parquet(path)

    bridge = load(a.directional, "bus_route_gtfs_directional_bridge.parquet", d["output_sha256"])
    sc = load(a.directional, "bus_stop_gtfs_crosswalk_final.parquet", d["output_sha256"])
    oldrel = load(a.directional, "bus_route_stop_gtfs_directional.parquet", d["output_sha256"])
    rc = load(a.step7, "bus_route_gtfs_crosswalk_final.parquet", j["output_sha256"])
    for name, expected in j["input_sha256"]["master_files"].items():
        require(b["output_sha256"][name] == expected, f"STEP7/inventory mismatch: {name}")
    master, rr, sup, cross = [load(a.bus, n+".parquet", b["output_sha256"]) for n in
        ("bus_stop_master_final", "bus_route_stop_final",
         "bus_stop_supplemental_candidates", "bus_stop_identifier_crosswalk")]
    db = checked(a.step5/"gtfs_route_stop_evidence.sqlite", j["input_sha256"]["cache"])
    stopfile = checked(a.step4/"corrected_gtfs"/"stops.txt", j["input_sha256"]["corrected_stops"])
    routefile = checked(a.routes, f["input_sha256"]["routes_txt"])
    used_inputs.update(cache=j["input_sha256"]["cache"], corrected_stops=j["input_sha256"]["corrected_stops"],
                       routes=f["input_sha256"]["routes_txt"])
    print("Input hashes checked; loading stop identities.", flush=True)
    stops_df = pd.read_csv(stopfile, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    routes_df = pd.read_csv(routefile, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    require(stops_df.stop_id.is_unique and routes_df.route_id.is_unique, "Duplicate GTFS identifiers")
    stops = {r.stop_id:r for r in stops_df.itertuples(index=False)}
    names = routes_df.set_index("route_id").route_short_name.to_dict()
    require(len(rc)==715 and len(sc)==11223 and len(rr)==41831 and len(cross)==12887,
            "Unexpected source inventory")
    require(rc[K].is_unique and sc[K].is_unique and master[K].is_unique and rr[K].is_unique and
            cross.route_node_key.is_unique and sup.route_node_key.is_unique,
            "Duplicate source identifier")
    require(set(sc[K])==set(master[K]) and set(rr.route_key)<=set(rc[K]), "Inventory join mismatch")
    require(set(rr.route_node_key)==set(cross.route_node_key), "Route node crosswalk mismatch")
    require(int(sc.included_in_service_count.sum())==11006 and int(sc.mapping_confirmed.sum())==10296
            and not sc.loc[~sc.included_in_service_count,"mapping_confirmed"].any(), "Stop baseline mismatch")
    require(bridge.gtfs_route_id.is_unique and len(bridge)==682 and bridge[K].nunique()==669,
            "Route bridge baseline mismatch")
    require(set(bridge[K])<=set(rc[K]) and set(bridge.gtfs_route_id)<=names.keys(), "Unknown bridge key")
    require(sc.loc[sc.mapping_confirmed,"gtfs_stop_id"].is_unique and
            sc.gtfs_stop_id.notna().eq(sc.mapping_confirmed).all(), "Invalid stop baseline")

    rm = bridge.groupby(K).gtfs_route_id.agg(set).to_dict()
    confirmed = sc[sc.mapping_confirmed].set_index(K).gtfs_stop_id.to_dict()
    used = set(bridge.gtfs_route_id)
    official_owner = {gid:k for k,gid in confirmed.items()}
    md = {getattr(r,K):r for r in master.itertuples(index=False)}
    sd = {r.route_node_key:r for r in sup.itertuples(index=False)}
    excluded = set(cross.loc[cross.exclude_from_physical_stop_candidates.fillna(False).eq(True),
                             "route_node_key"])
    # For pending routes, denominator includes ALL physical route nodes,
    # including unconfirmed official and nationwide/out-of-Seoul nodes.
    physical = rr[~rr.route_node_key.isin(excluded)]
    node_anchor = {}
    anchor_kind = {}
    pending_stop_anchors = {}
    pending_stop_keys = set(sc.loc[sc.included_in_service_count & ~sc.mapping_confirmed,K])
    for node, group in physical.groupby("route_node_key", sort=False):
        keys = set(group.official_master_key.dropna())
        if len(keys) > 1:
            continue
        if keys:
            key = next(iter(keys))
            if key in confirmed:
                node_anchor[node] = confirmed[key]
                anchor_kind[node] = "PREVIOUS_STOP_MAPPING"
            elif key in md:
                m = md[key]
                gid = "BS_TAGO_SEB"+str(m.node_id)
                ds = exact_anchor(gid,m.stop_name,m.final_effective_lat,m.final_effective_lon,stops)
                if ds is not None and gid not in official_owner:
                    node_anchor[node] = gid
                    anchor_kind[node] = "OFFICIAL_ID_NAME_WITHIN_50M"
                    if key in pending_stop_keys:
                        pending_stop_anchors[key] = (gid,ds)
        elif node in sd:
            s = sd[node]
            if pd.isna(s.national_stop_id):
                continue
            gid = "BS_TAGO_"+str(s.national_stop_id)
            ds = exact_anchor(gid,s.national_name,s.national_lat,s.national_lon,stops)
            if ds is not None and gid not in official_owner:
                node_anchor[node] = gid
                anchor_kind[node] = "NATIONAL_ID_NAME_WITHIN_50M"

    # Exclude ambiguous new official stop IDs from route evidence. Previous
    # approvals are authoritative and are never removed.
    duplicate = Counter(gid for gid,_ in pending_stop_anchors.values())
    bad_ids = {gid for gid,n in duplicate.items() if n>1}
    node_anchor = {node:gid for node,gid in node_anchor.items() if gid not in bad_ids}
    pending_rc = rc[~rc[K].isin(rm)]
    require(len(pending_rc)==46, "Unexpected pending route count")
    candidates = {k:{r.expected_gtfs_route_id+"_U",r.expected_gtfs_route_id+"_D"}
                  for r in pending_rc.itertuples(index=False) for k in [getattr(r,K)]}
    candidate_routes = set().union(*candidates.values())
    monitored = set(confirmed.values()) | set(node_anchor.values())
    ev = defaultdict(dict)
    inverse = defaultdict(set)
    print("Reading existing SQLite route-stop evidence (no stop_times rescan).", flush=True)
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro", uri=True) as conn:
        for sid,rt,p,dr,cp,cd,occ in conn.execute(
            "SELECT stop_id,route_id,regular_pickup,regular_dropoff,conditional_pickup,"
            "conditional_dropoff,occurrences FROM route_stop WHERE substr(route_id,1,3)='BR_'"):
            if rt in candidate_routes:
                inverse[rt].add(sid)
            if sid in monitored:
                ev[sid][rt] = tuple(map(int,(p,dr,cp,cd,occ)))

    route_nodes = physical.groupby("route_key").route_node_key.agg(set).to_dict()
    review = []
    proposals = {}
    for r in pending_rc.itertuples(index=False):
        key = getattr(r,K)
        pair = candidates[key]
        nodes = route_nodes.get(key,set())
        ids = {node_anchor[n] for n in nodes if n in node_anchor}
        record = {K:key,"source_name":r.master_route_name,"candidate_pair":"|".join(sorted(pair))}
        record.update(choose_pair(pair,names,r.master_route_name,used,nodes,ids,inverse))
        for kind in ("PREVIOUS_STOP_MAPPING","OFFICIAL_ID_NAME_WITHIN_50M","NATIONAL_ID_NAME_WITHIN_50M"):
            record[kind.lower()+"_nodes"] = sum(n in node_anchor and anchor_kind[n]==kind for n in nodes)
        if record["decision"]=="PROPOSED":
            proposals[key] = pair
        review.append(record)
    counts = Counter(x for pair in proposals.values() for x in pair)
    additions = []
    added_routes = set()
    for record in review:
        key = record[K]
        if key not in proposals:
            continue
        pair = proposals[key]
        if any(counts[r]!=1 for r in pair):
            record.update(decision="REMAINS",reason="GTFS_ROUTE_ID_COLLISION")
            continue
        record["decision"]="CONFIRMED"
        rm[key]=pair
        added_routes.add(key)
        additions.extend({K:key,"gtfs_route_id":v,"direction_suffix":v.rsplit("_",1)[1],
                          "mapping_status":"CONFIRMED_DIRECTION_PAIR_FULL_ROUTE_EVIDENCE"} for v in sorted(pair))
    newbridge = pd.concat([bridge,pd.DataFrame(additions,columns=bridge.columns)],ignore_index=True)
    require(newbridge.gtfs_route_id.is_unique, "New route collision")

    bystop = rr.dropna(subset=["official_master_key"]).groupby("official_master_key").route_key.agg(set).to_dict()
    before = sc.copy(deep=True)
    audits = []
    for idx,r in sc.loc[sc.included_in_service_count & ~sc.mapping_confirmed].iterrows():
        key = r[K]
        audit = {K:key,"source_name":r.stop_name,"proposed_id":None,"distance_m":None,
                 "new_shared_master_routes":0,"decision":"REMAINS","reason":"NO_EXACT_50M_ID_NAME_ANCHOR"}
        if key in pending_stop_anchors:
            gid,ds = pending_stop_anchors[key]
            shared = [rk for rk in bystop.get(key,set()) & added_routes if rm[rk] & ev.get(gid,{}).keys()]
            audit.update(proposed_id=gid,distance_m=ds,new_shared_master_routes=len(shared))
            if gid in bad_ids or gid in official_owner:
                audit["reason"]="GTFS_STOP_ID_COLLISION"
            elif not shared:
                audit["reason"]="NO_NEWLY_CONFIRMED_SHARED_ROUTE"
            else:
                sc.loc[idx,"gtfs_stop_id"]=gid
                sc.loc[idx,"mapping_confirmed"]=True
                sc.loc[idx,"mapping_status"]="CONFIRMED_FULL_ROUTE_DIRECTIONAL_EVIDENCE"
                totals = [sum(v[i] for v in ev[gid].values()) for i in range(4)]
                for col,value in zip(("gtfs_regular_pickup","gtfs_regular_dropoff",
                                      "gtfs_conditional_pickup","gtfs_conditional_dropoff"),totals):
                    sc.loc[idx,col]=value
                sc.loc[idx,"gtfs_access_status"]=access(*totals)
                official_owner[gid]=key
                audit.update(decision="CONFIRMED",reason="EXACT_ID_NAME_COORD_AND_NEW_SHARED_ROUTE")
        audits.append(audit)
    pd.testing.assert_frame_equal(before.loc[before.mapping_confirmed],
                                  sc.loc[before.mapping_confirmed],check_dtype=False)
    pd.testing.assert_series_equal(before.included_in_service_count,sc.included_in_service_count)
    require(sc.loc[sc.mapping_confirmed,"gtfs_stop_id"].is_unique and
            sc.gtfs_stop_id.notna().eq(sc.mapping_confirmed).all(), "Invalid stop mapping")
    sm = sc.loc[sc.mapping_confirmed].set_index(K).gtfs_stop_id.to_dict()

    rows=[]
    for r in rr.itertuples(index=False):
        sid=sm.get(r.official_master_key)
        route_ids=rm.get(r.route_key,set())
        observed=sorted(route_ids & ev.get(sid,{}).keys())
        for rt in observed or [None]:
            rows.append({K:getattr(r,K),"route_key":r.route_key,"route_node_key":r.route_node_key,
                         "official_master_key":r.official_master_key,"gtfs_route_id":rt,"gtfs_stop_id":sid,
                         "gtfs_pair_observed":rt is not None,
                         "gtfs_pair_access_status":access(*ev[sid][rt][:4]) if rt else None,
                         "mapping_status":"PAIR_OBSERVED_IN_GTFS" if rt else
                              "PAIR_NOT_IN_GTFS_SNAPSHOT" if route_ids and sid else "ENDPOINT_NOT_CONFIRMED"})
    rel = pd.DataFrame(rows,columns=oldrel.columns)
    keys=[K,"gtfs_route_id","gtfs_stop_id"]
    previous=oldrel.loc[oldrel.gtfs_pair_observed,keys]
    observed=rel.loc[rel.gtfs_pair_observed,keys]
    require(len(previous)==34937 and previous[K].nunique()==34924, "Unexpected relation baseline")
    require(not observed.duplicated().any() and len(previous.merge(observed,on=keys))==len(previous),
            "Previously confirmed relation lost")
    require(set(rel[K])==set(rr[K]), "Source route-stop row lost")
    require(len(before)==len(sc) and int(sc.included_in_service_count.sum())==11006, "Inventory changed")
    route_review=pd.DataFrame(review)
    stop_review=pd.DataFrame(audits)
    print("Writing validated new output folder.", flush=True)
    a.out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="step7d_",dir=a.out.parent) as tmp:
        out=Path(tmp)/"result";out.mkdir()
        for n,df in (("bus_route_gtfs_directional_bridge",newbridge),
                     ("bus_stop_gtfs_crosswalk_final",sc),("bus_route_stop_gtfs_directional",rel)):
            df.to_parquet(out/(n+".parquet"),index=False)
        route_review.to_csv(out/"route_full_evidence_review.csv",index=False,encoding="utf-8-sig")
        stop_review.to_csv(out/"stop_full_evidence_review.csv",index=False,encoding="utf-8-sig")
        report={
            "status":"STEP7D_COMPLETE","master_routes_confirmed":len(rm),
            "additional_master_routes":len(rm)-669,"directional_bridge_rows":len(newbridge),
            "route_remaining":715-len(rm),"stops_confirmed":len(sm),"additional_stops":len(sm)-10296,
            "stop_remaining":11006-len(sm),"service_count_unchanged":11006,
            "official_inventory_unchanged":11223,"source_route_stop_rows":len(rr),
            "source_relations_observed":int(observed[K].nunique()),
            "directional_observed_rows":len(observed),"prior_routes_preserved":669,
            "prior_stops_preserved":10296,"prior_observed_preserved":len(previous),
            "stop_times_rescanned":False,"master_rows_changed":0,
            "national_supplementals_added_to_count":0,
            "input_sha256":used_inputs,"output_sha256":{p.name:sha(p) for p in out.iterdir()},
            "limitations":["Exact expected U/D pair only; unmatched identities retained.",
                           "Full current physical source node set compared against entire GTFS directional union.",
                           "No direction-sequence, live operation, or trip-level validation.",
                           "Only existing counted official stops linked; national anchors are evidence, not new count targets.",
                           "GTFS-derived rows remain local until reuse permission is confirmed."]}
        (out/"bus_gtfs_full_evidence_validation_report.json").write_text(
            json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        out.rename(a.out)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("step4","step5","step7","focused","directional","bus","routes","out"):
        p.add_argument("--"+name,required=True,type=Path)
    run(p.parse_args())
