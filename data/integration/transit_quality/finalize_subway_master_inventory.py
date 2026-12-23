"""#98: finalize line inventory + conservative station-complex count overlay.

Uses the prior final transfer registry as identity evidence, never as routing edges.
Source records are preserved. A confirmed supplemental service record is explicit.
"""
import argparse
from collections import defaultdict
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import tempfile
import unicodedata
import pandas as pd

KEY="handled_record_id"
OFFICIAL="https://www.data.go.kr/data/15041188/fileData.do; https://www.data.go.kr/data/15041284/fileData.do"
CODE_EVIDENCE="https://metro.peoplentools.com/i/청량리-수인분당선; https://subway.bebop81.com/서울/수인분당선/"
ALIAS_EVIDENCE="https://mediahub.seoul.go.kr/archives/2014269"
ANCHORS={"2f6f6b626e4c087db9d44cb8c919ea7963fdc1947f637f90e78494abfd64b55a",
         "cb9f77dab6f8c50af7d0ba9ba970f4b334261d09b2e0d22f6329315bf87c17ff"}
FORMER_NAMES=[("4호선","불암산","당고개"),("7호선","자양","뚝섬유원지")]

def need(ok,msg):
    if not ok: raise ValueError(msg)

def sha(p):
    with p.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()

def norm(v):
    return unicodedata.normalize("NFKC",str(v)).strip() if pd.notna(v) else ""

def name(v):
    s=re.sub(r"\([^()]*\)","",norm(v))
    s=re.sub(r"\s+","",s)
    return s[:-1] if s.endswith("역") else s

def distance(a,b):
    v=[a.final_effective_lat,a.final_effective_lon,b.final_effective_lat,b.final_effective_lon]
    if not all(pd.notna(x) and math.isfinite(float(x)) for x in v):return math.inf
    x,y,z,w=map(math.radians,map(float,v))
    h=math.sin((x-z)/2)**2+math.cos(x)*math.cos(z)*math.sin((y-w)/2)**2
    return 12742000*math.asin(math.sqrt(min(1,max(0,h))))

def id_hash(*parts):
    return hashlib.sha256("|".join(parts).encode()).hexdigest()

def equal_original(a,b):
    pd.testing.assert_frame_equal(a.isna(),b.isna())
    pd.testing.assert_frame_equal(a.astype(object).where(a.notna(),None),
                                  b.astype(object).where(b.notna(),None),check_dtype=False,check_exact=True)

def enrich(master,assignment):
    need(len(master)==len(assignment)==445 and master[KEY].is_unique and assignment[KEY].is_unique and
         set(master[KEY])==set(assignment[KEY]),"Prior key coverage mismatch")
    a=assignment.set_index(KEY)
    o=master.copy()
    for new,old in (("final_admin_dong_id","admin_dong_id"),("final_effective_lat","effective_lat"),
                    ("final_effective_lon","effective_lon"),("included_in_seoul_line_inventory","included_in_observed_count")):
        o[new]=o[KEY].map(a[old])
    need(o.included_in_seoul_line_inventory.notna().all() and int(o.included_in_seoul_line_inventory.sum())==410,"Prior scope mismatch")
    o["record_origin"]="ORIGINAL_CORRECTED_MASTER"
    o["final_coordinate_basis"]="PRIOR_EFFECTIVE_COORDINATE"
    o["external_station_code_candidate"]=None
    o["source_evidence_url"]=None
    o["external_code_status"]="SOURCE_CODE_PRESERVED"
    o["routing_identity_confirmed"]=False
    o["physical_location_anchor_key"]=None
    # Confirmed served line membership; common Korail station anchor supplies a
    # representative location, not a newly verified platform coordinate.
    anchors=o.loc[o[KEY].isin(ANCHORS)].copy()
    need(len(anchors)==2 and anchors.operator.eq("코레일").all() and anchors.station_name.map(name).eq("청량리").all() and
         set(anchors.line_name)=={"경의중앙선","경춘선"},"Cheongnyangni anchor mismatch")
    need(anchors.included_in_seoul_line_inventory.all() and anchors.final_admin_dong_id.notna().all() and
         all(anchors[c].nunique()==1 for c in ["final_admin_dong_id","final_effective_lat","final_effective_lon"]),"Shared anchor disagreement")
    line=o.loc[o.operator.eq("코레일")&o.line_name.eq("분당선"),"line_key"].dropna().unique()
    need(len(line)==1 and not ((o.line_name.eq("분당선"))&o.station_name.map(name).eq("청량리")).any(),"Bundang membership already present or line ambiguous")
    anchor=anchors.sort_values(KEY).iloc[0]
    row={c:None for c in o.columns}
    k=id_hash("supplement-station-v1","코레일","분당선","청량리")
    row.update({KEY:k,"line_key":line[0],"operator":"코레일","line_name":"분당선","station_name":"청량리",
        "record_origin":"OFFICIAL_SERVICE_MEMBERSHIP_SUPPLEMENT","external_station_code_candidate":"K209",
        "external_code_status":"SECONDARY_SOURCE_ONLY_NOT_OFFICIAL_SOURCE_ID","source_evidence_url":OFFICIAL+"; "+CODE_EVIDENCE,
        "final_effective_lat":anchor.final_effective_lat,"final_effective_lon":anchor.final_effective_lon,
        "final_coordinate_basis":"SHARED_KORAIL_HISTORIC_STATION_REPRESENTATIVE_NOT_PLATFORM",
        "final_admin_dong_id":anchor.final_admin_dong_id,"included_in_seoul_line_inventory":True,
        "physical_location_anchor_key":anchor[KEY],"routing_identity_confirmed":False})
    # Raw station_code/lat/lon/source_record_id and unknown fields remain null.
    result=pd.concat([o,pd.DataFrame([row])],ignore_index=True)
    equal_original(result.loc[:len(master)-1,master.columns].reset_index(drop=True),master.reset_index(drop=True))
    return result,k

def grouping(stations,registry,supplement_key):
    need(len(registry)==240 and not registry.duplicated(["source_station_key","target_station_key"]).any(),"Prior candidate registry mismatch")
    need(not registry.routing_eligible.any(),"Unexpected routing-approved relation")
    e=set(zip(registry.source_station_key,registry.target_station_key))
    need(all((b,a) in e for a,b in e),"Asymmetric prior relation")
    lookup=stations.set_index(KEY)
    need(set(registry.source_station_key).union(registry.target_station_key).issubset(lookup.index),"Unknown candidate endpoint")
    within=stations.loc[stations.included_in_seoul_line_inventory.astype(bool)].copy()
    within["_base"]=within.station_name.map(name)
    result={};audit=[]
    for base,g in within.groupby("_base",sort=True):
        ids=sorted(g[KEY]); edges=set();maxdist=0.0
        for x,y in itertools.combinations(ids,2):
            a,b=lookup.loc[x],lookup.loc[y]
            d=distance(a,b);maxdist=max(maxdist,d)
            shared_code=(norm(a.operator)==norm(b.operator) and norm(a.station_code).upper()!="" and
                         norm(a.station_code).upper()==norm(b.station_code).upper() and
                         bool(norm(a.road_address)) and norm(a.road_address)==norm(b.road_address) and d<=30)
            supplemental=(supplement_key in (x,y) and (x in ANCHORS or y in ANCHORS))
            if (x,y) in e or shared_code or supplemental:edges.add((x,y))
        graph=defaultdict(set)
        for x,y in edges:graph[x].add(y);graph[y].add(x)
        stack=[ids[0]];seen=set()
        while stack:
            x=stack.pop()
            if x in seen:continue
            seen.add(x);stack.extend(graph[x]-seen)
        one_dong=g.final_admin_dong_id.notna().all() and g.final_admin_dong_id.nunique()==1
        if len(ids)==1:state="SINGLE_RECORD"
        elif not one_dong:state="KEEP_SEPARATE_ADMIN_DONG_CONFLICT"
        elif maxdist>300:state="KEEP_SEPARATE_DISTANCE_CONFLICT"
        elif len(seen)!=len(ids):state="KEEP_SEPARATE_INSUFFICIENT_RELATION_EVIDENCE"
        else:state="GROUPED_STATION_COMPLEX_COUNT_POLICY"
        # If the new confirmed service record shares the same Korail location
        # with both old anchors, keep it in that existing complex even if the
        # wider same-name group cannot be safely merged.
        groups=[ids] if state in ("SINGLE_RECORD","GROUPED_STATION_COMPLEX_COUNT_POLICY") else [[x] for x in ids]
        if supplement_key in ids and len(groups)>1:
            anchor_set=set(ids)&(ANCHORS|{supplement_key})
            need(len(anchor_set)==3,"Missing shared Korail location")
            groups=[sorted(anchor_set)]+[[x] for x in ids if x not in anchor_set]
            state="PARTIAL_SHARED_KORAIL_LOCATION_OTHER_MEMBERS_RETAINED"
        for members in groups:
            pid=id_hash("station-complex-v1",*members)
            for k in members:result[k]=(pid,state)
        if len(ids)>1:
            audit.append(dict(normalized_name=base,source_member_count=len(ids),complex_count=len(groups),
                 existing_evidence_edges=len(edges),maximum_distance_m=None if not math.isfinite(maxdist) else maxdist,
                 admin_dong_codes="|".join(sorted(set(g.final_admin_dong_id.dropna()))),
                 decision=state,station_keys="|".join(ids)))
    for k in stations.loc[~stations.included_in_seoul_line_inventory.astype(bool),KEY]:
        result[k]=(id_hash("station-complex-v1",k),"OUTSIDE_SEOUL_INVENTORY")
    stations=stations.copy()
    stations["physical_station_id"]=stations[KEY].map(lambda k:result[k][0])
    stations["physical_group_decision"]=stations[KEY].map(lambda k:result[k][1])
    station_rows=[]
    for pid,g in stations.groupby("physical_station_id",sort=True):
        rep=g.sort_values(KEY).iloc[0]
        dongs=g.final_admin_dong_id.dropna().unique()
        need(len(dongs)<=1,"Unresolved cross-dong assignment in grouped complex")
        station_rows.append(dict(physical_station_id=pid,physical_station_name=name(rep.station_name),
             admin_dong_id=dongs[0] if len(dongs) else None,representative_station_key=rep[KEY],
             representative_lat=rep.final_effective_lat,representative_lon=rep.final_effective_lon,
             line_record_count=len(g),distinct_line_count=g.line_name.nunique(),
             line_names="|".join(sorted(g.line_name.unique())),
             included_in_seoul_physical_count=bool(g.included_in_seoul_line_inventory.any()),
             physical_group_decision=rep.physical_group_decision))
    p=pd.DataFrame(station_rows)
    need(stations[KEY].is_unique and p.physical_station_id.is_unique and p.line_record_count.sum()==len(stations),"Group reconciliation failed")
    need(stations.loc[stations[KEY].isin(ANCHORS|{supplement_key}),"physical_station_id"].nunique()==1,"Supplement created extra physical location")
    return stations,p,pd.DataFrame(audit)

def aliases(stations):
    rows=[]
    for r in stations.itertuples(index=False):
        for val,kind in [(norm(r.station_name),"SOURCE_DISPLAY_NAME"),(name(r.station_name),"NORMALIZED_SEARCH_NAME")]:
            if val: rows.append({KEY:getattr(r,KEY),"physical_station_id":r.physical_station_id,"line_name":r.line_name,
                                "alias":val,"alias_type":kind,"evidence_url":None})
    for line,current,old in FORMER_NAMES:
        hits=stations.loc[stations.line_name.eq(line)&stations.station_name.map(name).eq(current)]
        need(len(hits)==1,"Former-name anchor ambiguous or missing: "+old)
        r=hits.iloc[0]
        rows.append({KEY:r[KEY],"physical_station_id":r.physical_station_id,"line_name":line,
                     "alias":old,"alias_type":"FORMER_NAME","evidence_url":ALIAS_EVIDENCE})
    d=pd.DataFrame(rows).drop_duplicates([KEY,"alias"],keep="first")
    need(set(d[KEY])==set(stations[KEY]),"Missing search identity")
    return d

def run(subway_final,coverage,out):
    need(not out.exists(),"Choose fresh output")
    paths={"prior":subway_final/"subway_handling_final_validation_report.json",
       "master":subway_final/"subway_station_master.parquet",
       "assignment":subway_final/"subway_station_admin_dong_assignment.parquet",
       "registry":subway_final/"subway_transfer_candidate_registry.parquet",
       "coverage":coverage/"subway_master_coverage_validation_report.json"}
    hashes={k:sha(v) for k,v in paths.items()}
    prior=json.loads(paths["prior"].read_text(encoding="utf-8-sig"))
    cov=json.loads(paths["coverage"].read_text(encoding="utf-8-sig"))
    need(prior["status"]=="SUBWAY_HANDLING_FINAL_VALIDATED" and prior["coordinate_overrides"]==47,"Prior master version mismatch")
    need(cov["status"]=="SUBWAY_MASTER_COVERAGE_AUDIT_VALIDATED" and cov["input_sha256"]["previous_report"]==hashes["prior"],"Coverage audit mismatch")
    for k in ("master","assignment","registry"):
        need(hashes[k]==prior["output_sha256"][paths[k].name],"Upstream file mismatch: "+k)
    master=pd.read_parquet(paths["master"])
    ass=pd.read_parquet(paths["assignment"])
    registry=pd.read_parquet(paths["registry"])
    result,supp=enrich(master,ass)
    result,physical,audit=grouping(result,registry,supp)
    alias=aliases(result)
    need(len(result)==446 and result.included_in_seoul_line_inventory.astype(bool).sum()==411,"Supplement coverage mismatch")
    equal_original(result.loc[:444,master.columns].reset_index(drop=True),master.reset_index(drop=True))
    need(int(physical.included_in_seoul_physical_count.sum())<=410,"Supplement unexpectedly added physical location")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".subway_inventory_") as tmp:
        folder=Path(tmp)
        for f,d in {"subway_station_master_final.parquet":result,"subway_physical_station_master.parquet":physical,
                    "subway_station_alias.parquet":alias}.items():d.to_parquet(folder/f,index=False)
        audit.to_csv(folder/"subway_physical_group_review.csv",index=False,encoding="utf-8-sig")
        physical.to_csv(folder/"subway_physical_station_summary.csv",index=False,encoding="utf-8-sig")
        result.loc[result[KEY].eq(supp),[KEY,"line_name","station_name","station_code","external_station_code_candidate",
                    "external_code_status","final_effective_lat","final_effective_lon","final_coordinate_basis",
                    "final_admin_dong_id","physical_station_id","source_evidence_url"]].to_csv(folder/"subway_supplemental_station_evidence.csv",index=False,encoding="utf-8-sig")
        need(all(sha(v)==hashes[k] for k,v in paths.items()),"Prior source changed")
        report=dict(status="SUBWAY_INVENTORY_POLICY_VALIDATED",service_approval="PENDING_GTFS_CROSSWALK",
             original_records=len(master),supplemented_line_records=1,final_line_records=len(result),
             seoul_line_records=int(result.included_in_seoul_line_inventory.astype(bool).sum()),
             seoul_station_complex_count=int(physical.included_in_seoul_physical_count.sum()),
             all_scope_station_complex_count=len(physical),prior_coordinates_changed=0,prior_admin_assignments_changed=0,
             original_records_deleted=0,former_name_aliases=int(alias.alias_type.eq("FORMER_NAME").sum()),
             grouped_name_candidates=audit.decision.value_counts().to_dict(),
             routing_identity_confirmed=0,gtfs_crosswalk_created=False,input_sha256=hashes,
             output_sha256={p.name:sha(p) for p in folder.iterdir()},
             limitations=["Count policy defines conservative same-name station complexes, not platform consolidation or independently verified buildings.",
              "Ambiguous/cross-dong/long-distance groups kept apart. Existing candidate transfer edges are never enabled for routing.",
              "Bundang Cheongnyangni service membership confirmed by official platform/distance sources. K209 is a secondary-source candidate only; original station_code and raw coordinates remain null. Representative location inherited from two agreeing Korail records.",
              "No final GTFS identifier or operational timetable verification. Outside Seoul records retained separately."])
        (folder/"subway_inventory_final_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report

if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    for n in ("subway-final","coverage","out"):ap.add_argument("--"+n,type=Path,required=True)
    print(json.dumps(run(**vars(ap.parse_args())),ensure_ascii=False,indent=2))
