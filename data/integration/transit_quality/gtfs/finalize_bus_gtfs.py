"""STEP 7: targeted bus GTFS exception resolution, preserve all prior confirmed identities.
Reuses STEP 5 SQLite and STEP 6 candidate tables. No master edits or timetable rescan.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import json
from pathlib import Path
import sqlite3
import tempfile
import numpy as np
import pandas as pd
from review_gtfs_structure import sha, read, name, distance
from connect_bus_gtfs import batches


K="handled_record_id"
def need(ok,msg):
    if not bool(ok):raise ValueError(msg)


def apply_proposals(cross,proposals,field,label):
    """Never change previous approvals; reject all newly proposed ID collisions."""
    baseline=cross.copy(deep=True)
    old=set(cross.loc[cross.mapping_confirmed,field])
    counts=Counter(d["proposed_id"] for d in proposals if d["decision"]=="PROPOSED")
    for d in proposals:
        if d["decision"]!="PROPOSED":continue
        gid=d["proposed_id"]
        if gid in old or counts[gid]>1:
            d.update(decision="REMAINS",reason="GTFS_ID_COLLISION")
            continue
        idx=cross.index[cross[K].eq(d[K])]
        need(len(idx)==1 and not bool(cross.loc[idx,"mapping_confirmed"].iloc[0]),"Unexpected proposal source")
        cross.loc[idx,field]=gid
        cross.loc[idx,"mapping_confirmed"]=True
        cross.loc[idx,"mapping_status"]=label
        d["decision"]="CONFIRMED"
    pd.testing.assert_frame_equal(baseline.loc[baseline.mapping_confirmed],
                                  cross.loc[baseline.mapping_confirmed],check_dtype=False)
    need(cross[field].notna().eq(cross.mapping_confirmed).all(),"Unapproved GTFS ID present")
    need(cross.loc[cross.mapping_confirmed,field].is_unique,"GTFS ID collision")
    return cross,pd.DataFrame(proposals)


def route_resolution(rc,rev):
    group={k:g for k,g in rev.groupby(K,sort=False)}
    proposals=[]
    for r in rc.loc[~rc.mapping_confirmed].itertuples(index=False):
        g=group.get(r.handled_record_id,rev.iloc[0:0])
        d={K:r.handled_record_id,"master_route_id":r.master_route_id,"source_name":r.master_route_name,
           "prior_status":r.mapping_status,"proposed_id":None,"decision":"REMAINS","reason":"INSUFFICIENT_ROUTE_EVIDENCE"}
        direct=g[g.expected_id_agrees]
        strong=g[g.name_agrees & g.shared_node_count.ge(5) &
                 g.master_overlap_ratio.ge(.75)&g.gtfs_overlap_ratio.ge(.75)]
        plausible=g[g.name_agrees & g.shared_node_count.ge(3)&
                    g.master_overlap_ratio.ge(.60)&g.gtfs_overlap_ratio.ge(.60)]
        candidate=None; reason=None
        if len(direct)==1:
            x=direct.iloc[0]
            competing=plausible[plausible.gtfs_route_id.ne(x.gtfs_route_id)]
            # Same persistent ID plus substantial exact node evidence; do not use a
            # competing named route. Lower-overlap case limited to exact ID/name.
            if competing.empty and x.shared_node_count>=5 and min(x.master_overlap_ratio,x.gtfs_overlap_ratio)>=.75:
                candidate=x;reason="EXACT_ID_HIGH_BIDIRECTIONAL_STOP_SET_OVERLAP"
            elif competing.empty and bool(x.name_agrees) and x.shared_node_count>=10 and min(
                    x.master_overlap_ratio,x.gtfs_overlap_ratio)>=.35:
                candidate=x;reason="EXACT_ID_NAME_WITH_SUBSTANTIAL_STOP_OVERLAP"
        elif direct.empty and len(strong)==1 and len(plausible)==1:
            candidate=strong.iloc[0];reason="UNIQUE_SAME_NAME_HIGH_STOP_SET_OVERLAP"
        if candidate is not None:
            d.update(proposed_id=candidate.gtfs_route_id,decision="PROPOSED",reason=reason,
                     shared_node_count=int(candidate.shared_node_count),
                     master_overlap_ratio=float(candidate.master_overlap_ratio),
                     gtfs_overlap_ratio=float(candidate.gtfs_overlap_ratio))
        proposals.append(d)
    return apply_proposals(rc,proposals,"gtfs_route_id","CONFIRMED_SNAPSHOT_ROUTE_IDENTITY_EXCEPTION")


def cached_evidence(conn, ids):
    out=defaultdict(dict)
    for group in batches(ids):
        marks=",".join("?" for _ in group)
        for sid,rt,pu,dr,cpu,cdr,occ in conn.execute(
            f"SELECT stop_id,route_id,regular_pickup,regular_dropoff,conditional_pickup,"
            f"conditional_dropoff,occurrences FROM route_stop "
            f"WHERE stop_id IN ({marks}) AND substr(route_id,1,3)='BR_'",group):
            out[sid][rt]=tuple(map(int,(pu,dr,cpu,cdr,occ)))
    return out


def totals(ev):
    return tuple(sum(v[i] for v in ev.values()) for i in range(5))


def similarity(a,b):
    a,b=name(a),name(b)
    if not a or not b:return 0.
    if min(len(a),len(b))>=3 and (a in b or b in a):return 1.
    return SequenceMatcher(None,a,b,autojunk=False).ratio()


def stop_resolution(sc,sev,rc,rr,ev):
    confirmed_routes=rc.loc[rc.mapping_confirmed].set_index(K).gtfs_route_id.to_dict()
    current=rr.dropna(subset=["official_master_key"]).groupby("official_master_key").route_key.agg(set).to_dict()
    group={k:g for k,g in sev.groupby(K,sort=False)}
    proposals=[]
    for s in sc.loc[sc.included_in_service_count & ~sc.mapping_confirmed].itertuples(index=False):
        k=s.handled_record_id
        g=group.get(k,sev.iloc[0:0])
        cur={confirmed_routes[r] for r in current.get(k,set()) if r in confirmed_routes}
        candidates=[]
        for x in g.itertuples(index=False):
            schedules=ev.get(x.gtfs_stop_id,{})
            shared=set(schedules)&cur
            ds=float(x.distance_m) if pd.notna(x.distance_m) else float("inf")
            # No nomination based only on geometry; a shared confirmed route is required.
            candidates.append({"id":x.gtfs_stop_id,"direct":bool(x.expected_id_agrees),"same_name":bool(x.name_agrees),
                               "distance":ds,"shared":len(shared),"similarity":similarity(s.stop_name,x.gtfs_stop_name),
                               "route_count":len(schedules),"regular_pickup":totals(schedules)[0],
                               "regular_dropoff":totals(schedules)[1]})
        direct=[x for x in candidates if x["direct"]]
        d=direct[0] if len(direct)==1 else None
        plausible=[x for x in candidates if x["same_name"] and x["distance"]<=50 and x["shared"]>=1]
        choice=None; reason=None
        # Identity does not require BOTH boarding and alighting. Access permissions
        # are added separately from the actual GTFS flags, including pass-through.
        if d and d["shared"]>=1 and d["route_count"]>0:
            competing=[x for x in plausible if x["id"]!=d["id"]]
            if not competing:
                if d["same_name"] and d["distance"]<=50:
                    choice=d;reason="EXACT_ID_NAME_LOCATION_AND_SHARED_ROUTE"
                elif d["same_name"] and d["distance"]<=100 and d["shared"]>=2:
                    choice=d;reason="EXACT_ID_NAME_WITHIN_100M_AND_MULTIPLE_SHARED_ROUTES"
                elif not d["same_name"] and d["distance"]<=50 and d["similarity"]>=.55:
                    choice=d;reason="EXACT_ID_CLOSE_LOCATION_RELATED_NAME_AND_SHARED_ROUTE"
                elif not d["same_name"] and d["distance"]<=15 and d["shared"]>=2:
                    choice=d;reason="EXACT_ID_VERY_CLOSE_LOCATION_AND_MULTIPLE_SHARED_ROUTES"
        if choice is None and d is None:
            # Changed ID needs a unique candidate with exact name, tight proximity
            # and at least two shared mapped routes (or a single-route stop).
            near=[x for x in plausible if x["distance"]<=30 and
                  (x["shared"]>=2 or (len(current.get(k,set()))==1 and x["shared"]==1))]
            if len(near)==1 and len(plausible)==1:
                choice=near[0];reason="UNIQUE_ALTERNATE_ID_NAME_LOCATION_AND_SHARED_ROUTES"
        record={K:k,"master_node_id":s.node_id,"source_name":s.stop_name,
                "prior_status":s.mapping_status,"proposed_id":None,"decision":"REMAINS",
                "reason":"INSUFFICIENT_OR_AMBIGUOUS_STOP_IDENTITY_EVIDENCE",
                "current_confirmed_route_count":len(cur),"plausible_candidate_count":len(plausible)}
        if choice is not None:
            record.update(proposed_id=choice["id"],decision="PROPOSED",reason=reason,
                          distance_m=choice["distance"],shared_confirmed_route_count=choice["shared"],
                          name_similarity=choice["similarity"],regular_pickup=choice["regular_pickup"],
                          regular_dropoff=choice["regular_dropoff"])
        elif d:
            record.update(proposed_id=d["id"],distance_m=d["distance"],
                          shared_confirmed_route_count=d["shared"],name_similarity=d["similarity"],
                          regular_pickup=d["regular_pickup"],regular_dropoff=d["regular_dropoff"])
        proposals.append(record)
    return apply_proposals(sc,proposals,"gtfs_stop_id","CONFIRMED_SNAPSHOT_STOP_IDENTITY_EXCEPTION")


def access_status(p,d,cp,cd):
    if p and d:return "REGULAR_PICKUP_AND_DROPOFF"
    if p:return "REGULAR_PICKUP_ONLY"
    if d:return "REGULAR_DROPOFF_ONLY"
    if cp or cd:return "CONDITIONAL_ONLY"
    return "NO_REGULAR_OR_CONDITIONAL_ACCESS"


def add_access(sc,ev):
    vals=[]
    for r in sc.itertuples(index=False):
        if not r.mapping_confirmed:
            vals.append((None,None,None,None,"IDENTITY_NOT_CONFIRMED"));continue
        p,d,cp,cd,_=totals(ev.get(r.gtfs_stop_id,{}))
        vals.append((p,d,cp,cd,access_status(p,d,cp,cd)))
    for i,n in enumerate(["gtfs_regular_pickup","gtfs_regular_dropoff","gtfs_conditional_pickup",
                          "gtfs_conditional_dropoff","gtfs_access_status"]):
        sc[n]=[v[i] for v in vals]
    return sc


def relation_crosswalk(rr,rc,sc,ev):
    a=rc.set_index(K).gtfs_route_id.to_dict();b=sc.set_index(K).gtfs_stop_id.to_dict()
    out=rr[["handled_record_id","route_key","route_node_key","official_master_key"]].copy()
    out["gtfs_route_id"]=out.route_key.map(a)
    out["gtfs_stop_id"]=out.official_master_key.map(b)
    obs=[];status=[];access=[]
    for rt,st in zip(out.gtfs_route_id,out.gtfs_stop_id):
        if pd.isna(rt) or pd.isna(st):
            status.append("ENDPOINT_NOT_CONFIRMED");obs.append(False);access.append(None)
        elif rt not in ev.get(st,{}):
            status.append("PAIR_NOT_IN_GTFS_SNAPSHOT");obs.append(False);access.append(None)
        else:
            p,d,cp,cd,_=ev[st][rt]
            status.append("PAIR_OBSERVED_IN_GTFS");obs.append(True);access.append(access_status(p,d,cp,cd))
    out["gtfs_pair_observed"]=obs;out["mapping_status"]=status
    out["gtfs_pair_access_status"]=access
    return out


def supplemental_review(sup,master,rr,rc,sc,stops,ev):
    # Only the single previously identified Seoul candidate, not a new master row.
    out=[]
    actual=rc.loc[rc.mapping_confirmed].set_index(K).gtfs_route_id.to_dict()
    lookup=stops.set_index("stop_id")
    mm=master.loc[master.final_effective_lat.notna()&master.final_effective_lon.notna()].copy()
    for r in sup.loc[sup.supplemental_scope.eq("SEOUL_UNIQUE")].itertuples(index=False):
        gid="BS_TAGO_"+str(r.national_stop_id)
        schedules=ev.get(gid,{})
        p,d,cp,cd,_=totals(schedules)
        keys=set(rr.loc[rr.route_node_key.eq(r.route_node_key),"route_key"])
        shared={actual[k] for k in keys if k in actual}&set(schedules)
        ds=distance(float(r.national_lat),float(r.national_lon),mm.final_effective_lat.to_numpy(),
                    mm.final_effective_lon.to_numpy())
        nearest=mm.iloc[int(np.argmin(ds))]
        gtfs_dist=None
        if gid in lookup.index:
            g=lookup.loc[gid]
            gtfs_dist=float(distance(float(r.national_lat),float(r.national_lon),
                                    np.array([float(g.stop_lat)]),np.array([float(g.stop_lon)]))[0])
        collision=gid in set(sc.loc[sc.mapping_confirmed,"gtfs_stop_id"])
        out.append({"source_name":r.national_name,"national_stop_id":r.national_stop_id,
                    "master_count_unchanged":True,"gtfs_id_present":gid in lookup.index,
                    "national_to_gtfs_distance_m":gtfs_dist,"current_route_count":len(keys),
                    "gtfs_route_count":len(schedules),"shared_confirmed_route_count":len(shared),
                    "regular_pickup":p,"regular_dropoff":d,"conditional_pickup":cp,"conditional_dropoff":cd,
                    "nearest_official_stop_name":nearest.stop_name,"nearest_official_node_id":nearest.node_id,
                    "nearest_official_distance_m":float(np.min(ds)),
                    "nearest_official_ars":nearest.ars_id,"supplemental_ars":r.route_ars_id,
                    "gtfs_id_collision_with_confirmed_official":bool(collision),
                    "decision":"MANUAL_COUNT_POLICY_REVIEW_NOT_ADDED"})
    return out


def run(step4,step5,step6,bus,out):
    need(not out.exists(),"Use fresh output folder")
    prior_path=step6/"bus_gtfs_validation_report.json"
    prior=json.loads(prior_path.read_text(encoding="utf-8-sig"))
    need(prior["status"]=="STEP6_BUS_PRELIMINARY_COMPLETE","STEP6 not complete")
    need(prior["service_stop_confirmed"]==9537 and prior["route_confirmed"]==652,"Unexpected prior counts")
    files={n:step6/(n+".parquet") for n in ["bus_route_gtfs_crosswalk","bus_stop_gtfs_crosswalk",
             "bus_route_gtfs_candidates","bus_stop_gtfs_candidates"]}
    for f in files.values():need(sha(f)==prior["output_sha256"][f.name],"STEP6 hash mismatch: "+f.name)
    bases={n:bus/(n+".parquet") for n in ["bus_stop_master_final","bus_route_stop_final",
                                          "bus_stop_supplemental_candidates"]}
    for f in bases.values():need(sha(f)==prior["input_sha256"]["bus_files"][f.name],"Master hash mismatch: "+f.name)
    db=step5/"gtfs_route_stop_evidence.sqlite";stops=step4/"corrected_gtfs"/"stops.txt"
    need(sha(db)==prior["input_sha256"]["route_stop_cache"],"SQLite evidence changed")
    need(sha(stops)==prior["input_sha256"]["corrected_stops"],"Corrected GTFS changed")
    rc,sc,rev,sev=[pd.read_parquet(f) for f in files.values()]
    master,rr,sup=[pd.read_parquet(f) for f in bases.values()]
    need(len(sc)==11223 and len(rc)==715 and sc[K].is_unique and rc[K].is_unique,"Unexpected crosswalk inventory")
    need(int(sc.included_in_service_count.sum())==11006 and set(sc[K])==set(master[K]),"Inventory policy changed")
    need(int(sc.mapping_confirmed.sum())==9537 and int(rc.mapping_confirmed.sum())==652,"Baseline approvals changed")
    rc,ra=route_resolution(rc,rev)
    ids=set(sev.gtfs_stop_id.dropna())|set(sc.gtfs_stop_id.dropna())|{"BS_TAGO_"+str(x) for x in sup.national_stop_id.dropna()}
    conn=sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)
    try:ev=cached_evidence(conn,ids)
    finally:conn.close()
    sc,sa=stop_resolution(sc,sev,rc,rr,ev)
    sc=add_access(sc,ev)
    rel=relation_crosswalk(rr,rc,sc,ev)
    prior_rel_path=step6/"bus_route_stop_gtfs_crosswalk.parquet"
    need(sha(prior_rel_path)==prior["output_sha256"][prior_rel_path.name],"Prior relation hash mismatch")
    old_pairs=pd.read_parquet(prior_rel_path)
    old_observed=old_pairs.loc[old_pairs.gtfs_pair_observed,[K,"gtfs_route_id","gtfs_stop_id"]]
    now_observed=rel.loc[rel.gtfs_pair_observed,[K,"gtfs_route_id","gtfs_stop_id"]]
    need(old_observed.merge(now_observed,on=[K,"gtfs_route_id","gtfs_stop_id"]).shape[0]==len(old_observed),
         "Previously verified route-stop link changed")
    supplemental=supplemental_review(sup,master,rr,rc,sc,read(stops),ev)
    # Non-service records are not automatically approved or counted.
    need(not sc.loc[~sc.included_in_service_count,"mapping_confirmed"].any(),"Non-target automatically approved")
    need(int(sc.included_in_service_count.sum())==11006 and len(rel)==41831,"Count/route rows changed")
    route_pending=rc.loc[~rc.mapping_confirmed].copy()
    stop_pending=sc.loc[sc.included_in_service_count & ~sc.mapping_confirmed].copy()
    summary=pd.concat([rc.groupby("mapping_status").size().reset_index(name="rows").assign(kind="BUS_ROUTE"),
        sc.groupby("mapping_status").size().reset_index(name="rows").assign(kind="BUS_STOP"),
        rel.groupby("mapping_status").size().reset_index(name="rows").assign(kind="BUS_ROUTE_STOP_RELATION")],
        ignore_index=True)[["kind","mapping_status","rows"]]
    with tempfile.TemporaryDirectory(prefix="bus_final_",dir=out.parent) as tmp:
        folder=Path(tmp)/"result";folder.mkdir()
        for n,d in [("bus_route_gtfs_crosswalk_final",rc),("bus_stop_gtfs_crosswalk_final",sc),
                    ("bus_route_stop_gtfs_crosswalk_final",rel)]:
            d.to_parquet(folder/(n+".parquet"),index=False)
        for n,d in [("bus_route_exception_decisions",ra),("bus_stop_exception_decisions",sa),
                    ("bus_gtfs_final_summary",summary)]:
            d.to_csv(folder/(n+".csv"),index=False,encoding="utf-8-sig")
        # Remaining source identities and decision reasons only (no raw GTFS identifiers).
        route_pending[[K,"master_route_id","master_route_name","mapping_status"]].merge(
            ra[[K,"reason"]],on=K,how="left").to_csv(folder/"bus_route_pending_final.csv",index=False,encoding="utf-8-sig")
        stop_pending[[K,"node_id","stop_name","mapping_status"]].merge(
            sa[[K,"reason"]],on=K,how="left").to_csv(folder/"bus_stop_pending_final.csv",index=False,encoding="utf-8-sig")
        report={"status":"STEP7_EXCEPTION_REVIEW_COMPLETE",
            "inventory_count":len(sc),"service_count_unchanged":int(sc.included_in_service_count.sum()),
            "route_count":len(rc),"previous_routes_preserved":652,"previous_stops_preserved":9537,
            "route_additional_confirmed":int(ra.decision.eq("CONFIRMED").sum()),
            "stop_additional_confirmed":int(sa.decision.eq("CONFIRMED").sum()),
            "route_confirmed":int(rc.mapping_confirmed.sum()),"route_remaining":len(route_pending),
            "service_stop_confirmed":int(sc.mapping_confirmed.sum()),"service_stop_remaining":len(stop_pending),
            "not_service_target":int((~sc.included_in_service_count).sum()),
            "route_exception_counts":ra.groupby(["decision","reason"]).size().reset_index(name="rows").to_dict("records"),
            "stop_exception_counts":sa.groupby(["decision","reason"]).size().reset_index(name="rows").to_dict("records"),
            "confirmed_stop_access_counts":sc.loc[sc.mapping_confirmed,"gtfs_access_status"].value_counts().to_dict(),
            "route_stop_rows":len(rel),"prior_observed_pair_rows_preserved":len(old_observed),"confirmed_pair_observed":int(rel.gtfs_pair_observed.sum()),
            "pair_not_in_snapshot":int(rel.mapping_status.eq("PAIR_NOT_IN_GTFS_SNAPSHOT").sum()),
            "pair_endpoint_unconfirmed":int(rel.mapping_status.eq("ENDPOINT_NOT_CONFIRMED").sum()),
            "seoul_supplemental_review":supplemental,"master_rows_changed":0,"stop_times_rescanned":False,
            "input_sha256":{"step6_report":sha(prior_path),"candidate_files":{f.name:sha(f) for f in files.values()},
                            "master_files":{f.name:sha(f) for f in bases.values()},"cache":sha(db),"corrected_stops":sha(stops)},
            "output_sha256":{p.name:sha(p) for p in folder.iterdir()},
            "limitations":["Snapshot identity, not present-day route availability.",
                           "Evidence uses stop sets, not directional stop sequences; route identity is conservative.",
                           "Unresolved source records remain unlinked, not deleted or treated as closed.",
                           "GTFS access flags are observations; retain trip-level original restrictions for routing.",
                           "Supplemental count remains unchanged pending explicit review.",
                           "Do not publish row-level GTFS-derived files until reuse terms confirmed."]}
        (folder/"bus_gtfs_final_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        folder.rename(out)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for opt in ["step4","step5","step6","bus","out"]:
        p.add_argument("--"+opt,type=Path,required=True)
    run(**vars(p.parse_args()))
