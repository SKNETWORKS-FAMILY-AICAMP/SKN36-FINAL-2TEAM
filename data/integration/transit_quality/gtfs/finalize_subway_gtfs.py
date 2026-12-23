"""Resolve the 28 STEP 5 subway exceptions without changing existing master or 418 matches.
Uses the hashed STEP 5 candidate evidence and local Seoul TAIMS reference.
Does not parse stop_times again. All GTFS row-level results remain local.
"""
from __future__ import annotations
import argparse
import json
import tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from review_gtfs_structure import sha, read, rail_name, distance
from connect_subway_gtfs import expected_line


REFERENCE_SHA="f6a1eb4282660041ce791ef9391848f320a3b8f7ea7ffbd4365372ea6e5b1608"
REFERENCE_URL="https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=36"
# Targeted decisions from the already reviewed 28 source identities.
# code is the KTDB/TAIMS four-digit suffix, NOT a replacement master station_code.
# For high-distance candidates, require the exact listed official reference line.
PLAN=[
 ("경의중앙선","이촌","1008","NEAR",None),
 ("9호선","고속터미널","4123","NEAR",None),
 ("9호선","마곡나루(서울식물원)","4105","REFERENCE","9호선"),
 ("GTX-A","수서역","9007","NEAR",None),
 ("경의중앙선","청량리역","1014","NEAR",None),
 ("9호선","한성백제","4135","REFERENCE","9호선(연장)"),
 ("9호선","둔촌오륜","4137","NEAR",None),
 ("1호선","서울역","0150","REFERENCE_SEOUL_UNDERGROUND","1호선"),
 ("경춘선","상봉","1309","NEAR",None),
 ("9호선","김포공항","4102","NEAR",None),
 ("경의중앙선","홍대입구","1264","REFERENCE","경의중앙선"),
 ("9호선","노량진","4117","NEAR",None),
 ("분당선","왕십리역","1845","NEAR",None),
 ("9호선","동작(현충원)","4120","NEAR",None),
 ("1호선","구로역","1701","NEAR",None),
 ("공항철도선","디지털미디어시티","4204","NEAR",None),
 ("우이신설선","신설동","4713","NEAR",None),
 ("공항철도선","서울역","4201","REFERENCE","공항철도1호선"),
 ("1호선","시청","0151","REFERENCE","1호선"),
 ("경춘선","청량리역","1014","NEAR",None),
 ("경의중앙선","서빙고역","1009","NEAR",None),
 ("5호선","마곡","2515","REFERENCE","5호선"),
 ("경춘선","망우역","1310","NEAR",None),
 ("9호선","증미","4108","NEAR",None),
 ("경의중앙선","왕십리역","1013","REFERENCE","경원선"),
 ("8호선","동구릉","2807","REFERENCE_CODE_CONFLICT","별내선"),
 ("7호선","이수","2738","ALIAS","7호선"),
 ("분당선","청량리","1014","NEAR",None),
]


def need(ok,msg):
    if not bool(ok):
        raise ValueError(msg)


def meters(y,x,y2,x2):
    vals=list(map(float,[y,x,y2,x2]))
    need(all(np.isfinite(vals)),"Non-finite coordinate")
    return float(distance(vals[0],vals[1],np.array([vals[2]]),np.array([vals[3]]))[0])


def resolve(master, cross, evidence, stops, reference):
    key="handled_record_id"
    need(master[key].is_unique and cross[key].is_unique and set(master[key])==set(cross[key]),
         "Master/crosswalk coverage mismatch")
    prior=cross.copy(deep=True)
    pending=cross.loc[~cross.mapping_confirmed].copy()
    need(len(pending)==len(PLAN)==28 and int(cross.mapping_confirmed.sum())==418,
         "Unexpected STEP 5 mapping counts")
    need(not pending.duplicated(["line_name","station_name"]).any(),"Pending station names not unique per line")
    need(set(zip(pending.line_name,pending.station_name))=={(l,n) for l,n,*_ in PLAN},
         "Pending identities differ from reviewed plan")
    need(stops.stop_id.is_unique,"Duplicate GTFS stop ID")
    master=master.set_index(key); gt=stops.set_index("stop_id")
    comparisons=[]
    provisional={}
    for line,name,code,policy,ref_line in PLAN:
        p=pending.loc[pending.line_name.eq(line)&pending.station_name.eq(name)].iloc[0]
        k=p[key]
        m=master.loc[k]
        expected=expected_line(str(m.operator),str(m.line_name))
        g_id="RS_ACC1_S-1-"+code
        gset=evidence.loc[evidence[key].eq(k)].copy()
        match=gset[gset.gtfs_stop_id.eq(g_id)]
        rec={key:k,"line_name":line,"station_name":name,"policy":policy,
             "proposed_gtfs_stop_id":g_id,"master_station_code":m.station_code,
             "reference_station_code":None,"reference_line":ref_line,"reference_url":None,
             "master_gtfs_distance_m":None,"reference_gtfs_distance_m":None,
             "reference_master_distance_m":None,"expected_gtfs_line":expected,
             "decision":"REVIEW_REMAINS","reason":None}
        try:
            need(len(match)==1 and g_id in gt.index,"Expected candidate missing or duplicated")
            e=match.iloc[0]; g=gt.loc[g_id]
            need(expected==p.expected_gtfs_line==e.expected_gtfs_line and
                 str(e.line_name)==line and str(e.station_name)==name,"Line/master mismatch")
            need(bool(e.line_membership) and int(e.regular_pickup)>0 and int(e.regular_dropoff)>0,
                 "No regular boarding/alighting on expected GTFS line")
            need(str(e.gtfs_stop_name)==str(g.stop_name),"GTFS candidate name changed")
            d=meters(m.final_effective_lat,m.final_effective_lon,g.stop_lat,g.stop_lon)
            rec["master_gtfs_distance_m"]=d
            need(pd.notna(e.distance_m) and abs(float(e.distance_m)-d)<0.01,"Cached distance mismatch")
            # Recheck same-line named competitors, including those over 200m.
            competitors=gset[gset.line_membership.eq(True)&gset.name_agrees.eq(True)&
                             gset.gtfs_stop_id.ne(g_id)]
            if policy=="NEAR":
                need(bool(e.name_agrees) and rail_name(name)==rail_name(g.stop_name),
                     "Expected normalized name differs")
                need(d<=200,"Distance exceeds 200m")
                need(competitors.empty,"Another same-line/name candidate")
                reason="UNIQUE_ACTUAL_LINE_EXACT_NAME_WITHIN_200M"
            else:
                anchor=reference.loc[reference["외구간_역_수"].eq(code)&
                                     reference["호선명칭"].eq(ref_line)]
                need(len(anchor)==1,"Official station reference missing or ambiguous")
                a=anchor.iloc[0]
                need(rail_name(a["역한글명칭"])==rail_name(name),"Reference station name differs")
                rd=meters(a["환승역Y좌표"],a["환승역X좌표"],g.stop_lat,g.stop_lon)
                md=meters(a["환승역Y좌표"],a["환승역X좌표"],m.final_effective_lat,m.final_effective_lon)
                rec.update(reference_station_code=code,reference_url=REFERENCE_URL,
                           reference_gtfs_distance_m=rd,reference_master_distance_m=md)
                need(rd<=200,"Reference-to-GTFS distance exceeds 200m")
                need(d<=600 and md<=650,"Master location differs beyond explicit review range")
                if policy=="ALIAS":
                    need(line=="7호선" and name=="이수" and rail_name(g.stop_name)=="총신대입구"
                         and str(m.station_code)==code and d<=50,"Isu alias conditions not met")
                    need(competitors.empty,"Competing same-line station")
                    reason="OFFICIAL_ISU_NAME_EXPLICIT_ALIAS_CODE_AND_LINE"
                else:
                    need(bool(e.name_agrees) and rail_name(name)==rail_name(g.stop_name),
                         "GTFS normalized name differs")
                    if policy=="REFERENCE_SEOUL_UNDERGROUND":
                        need(str(m.operator)=="서울교통공사" and str(m.station_code)==code and
                             g.stop_name=="서울(지하)","Seoul underground identity not verified")
                        # Above-ground 1001 intentionally not selected by same source code/operator.
                        need(set(competitors.gtfs_stop_id).issubset({"RS_ACC1_S-1-1001"}),
                             "Unexpected Seoul station competitor")
                        reason="SEOUL_UNDERGROUND_OFFICIAL_CODE_AND_OPERATOR"
                    elif policy=="REFERENCE_CODE_CONFLICT":
                        need(name=="동구릉" and str(m.operator)=="구리도시공사" and
                             str(m.station_code)=="2806" and code=="2807",
                             "Unexpected Donggureung code conflict")
                        need(competitors.empty,"Competing same-line station name")
                        # Preserve source code, compare conflicting suffix directly.
                        other=gset[gset.gtfs_stop_id.eq("RS_ACC1_S-1-2806")]
                        need(len(other)==1 and rail_name(other.iloc[0].gtfs_stop_name)=="다산",
                             "Conflicting source code not independently identified")
                        reason="DONGGUREUNG_REFERENCE_NAME_LINE_CODE_CONFLICT_PRESERVED"
                    else:
                        need(competitors.empty,"Another same-line/name candidate")
                        reason="OFFICIAL_REFERENCE_CODE_NAME_AND_ACTUAL_LINE"
            rec.update(decision="VERIFIED_PROPOSED",reason=reason)
            provisional[k]=(g_id,g.stop_name,d,expected)
        except (ValueError,TypeError,KeyError) as ex:
            rec["reason"]=str(ex)
        comparisons.append(rec)
    # Do not alter ANY previously confirmed row; reject newly introduced same-line collisions.
    occupied=set(zip(prior.loc[prior.mapping_confirmed,"expected_gtfs_line"],
                     prior.loc[prior.mapping_confirmed,"gtfs_stop_id"]))
    counts={}
    for g_id,_,_,line in provisional.values():
        counts[(line,g_id)]=counts.get((line,g_id),0)+1
    records={x[key]:x for x in comparisons}
    for k,(gid,gname,d,line) in provisional.items():
        if (line,gid) in occupied or counts[(line,gid)]>1:
            records[k].update(decision="REVIEW_REMAINS",reason="SAME_LINE_GTFS_ID_COLLISION")
            continue
        idx=cross.index[cross[key].eq(k)]
        cross.loc[idx,"gtfs_stop_id"]=gid
        cross.loc[idx,"gtfs_stop_name"]=gname
        cross.loc[idx,"distance_m"]=d
        cross.loc[idx,"mapping_status"]="CONFIRMED_SNAPSHOT_IDENTITY_EXCEPTION"
        cross.loc[idx,"mapping_confirmed"]=True
        records[k]["decision"]="CONFIRMED"
    prior_mask=prior.mapping_confirmed
    pd.testing.assert_frame_equal(prior.loc[prior_mask],cross.loc[prior_mask],check_dtype=False)
    need(cross.gtfs_stop_id.notna().eq(cross.mapping_confirmed).all(),"Unconfirmed ID leaked")
    need(not cross.loc[cross.mapping_confirmed].duplicated(["expected_gtfs_line","gtfs_stop_id"]).any(),
         "Confirmed same-line collision")
    return cross,pd.DataFrame(comparisons)


def run(step4,step5,subway,reference,out):
    need(not out.exists(),"Choose fresh output directory")
    report_file=step5/"subway_gtfs_validation_report.json"
    prior=json.loads(report_file.read_text(encoding="utf-8-sig"))
    need(prior["status"]=="STEP5_FULL_SCAN_COMPLETE" and
         prior["confirmed_snapshot_mapping"]==418 and prior["pending_review_count"]==28,"Unexpected STEP 5 state")
    path1=step5/"subway_gtfs_crosswalk.parquet"
    path2=step5/"subway_gtfs_candidate_evidence.parquet"
    for p in [path1,path2]:
        need(sha(p)==prior["output_sha256"][p.name],"STEP 5 output hash mismatch: "+p.name)
    mp=subway/"subway_station_master_final.parquet"
    cp=step4/"corrected_gtfs"/"stops.txt"
    need(sha(mp)==prior["input_sha256"]["master"],"Master changed")
    need(sha(cp)==prior["input_sha256"]["corrected_stops"],"Corrected GTFS changed")
    need(sha(reference)==REFERENCE_SHA,"Reference differs from previously reviewed TAIMS file")
    master=pd.read_parquet(mp); cross=pd.read_parquet(path1)
    evidence=pd.read_parquet(path2)
    final,audit=resolve(master,cross,evidence,read(cp),read(reference))
    pending=final[~final.mapping_confirmed]
    by_line=final.groupby(["line_name","mapping_status"],dropna=False).size().reset_index(name="station_count")
    summary=final.groupby(["in_seoul_inventory","mapping_status"],dropna=False).size().reset_index(name="station_count")
    with tempfile.TemporaryDirectory(prefix="subway_gtfs_close_",dir=out.parent) as tmp:
        folder=Path(tmp)/"result"; folder.mkdir()
        final.to_parquet(folder/"subway_gtfs_crosswalk_final.parquet",index=False)
        audit.to_csv(folder/"subway_gtfs_exception_decisions.csv",index=False,encoding="utf-8-sig")
        pending.to_csv(folder/"subway_gtfs_pending_review_final.csv",index=False,encoding="utf-8-sig")
        summary.to_csv(folder/"subway_gtfs_final_summary.csv",index=False,encoding="utf-8-sig")
        by_line.to_csv(folder/"subway_gtfs_final_line_summary.csv",index=False,encoding="utf-8-sig")
        result={"status":"FINAL_SNAPSHOT_CROSSWALK_VALIDATED" if pending.empty else "EXCEPTION_REVIEW_REMAINING",
                "master_station_count":len(final),"prior_confirmed_preserved":418,
                "additional_confirmed":int(audit.decision.eq("CONFIRMED").sum()),
                "confirmed_total":int(final.mapping_confirmed.sum()),
                "confirmed_seoul":int((final.mapping_confirmed&final.in_seoul_inventory).sum()),
                "seoul_total":int(final.in_seoul_inventory.sum()),
                "remaining":len(pending),"master_rows_changed":0,"stop_times_rescanned":False,
                "exception_policy_counts":audit.groupby(["policy","decision"]).size().reset_index(name="rows").to_dict("records"),
                "unresolved_source_stations":audit.loc[audit.decision.ne("CONFIRMED"),
                    ["line_name","station_name","policy","reason"]].to_dict("records"),
                "input_sha256":{"step5_report":sha(report_file),"crosswalk":sha(path1),"candidate_evidence":sha(path2),
                                "master":sha(mp),"corrected_stops":sha(cp),"reference":sha(reference)},
                "output_sha256":{p.name:sha(p) for p in folder.iterdir()},
                "limitations":["Targeted identity resolution, not live routing validation.",
                               "Master coordinates, codes, aliases, counts and grouping unchanged.",
                               "Unique same-line/name <=200m evidence accepted for targeted exceptions.",
                               "Reference-supported distances are not a generalized matching threshold.",
                               "Do not publish row-level GTFS-derived data until reuse terms verified."]}
        (folder/"subway_gtfs_final_validation_report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        folder.rename(out)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for opt in ["step4","step5","subway","reference","out"]:
        p.add_argument("--"+opt,type=Path,required=True)
    run(**vars(p.parse_args()))
