"""#98 STEP 1: incremental subway inventory coverage; prior fixes untouched."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tempfile
import re
import unicodedata
import pandas as pd

REF_SHA="f6a1eb4282660041ce791ef9391848f320a3b8f7ea7ffbd4365372ea6e5b1608"
BOUNDARY_SHA="a0b0dae4c0c989519afebd10d457a87f3f9d20b0be282f88333ef42ee8d9303e"
REF_URL="https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=36"
SAMSUNG_URL="https://mediahub.seoul.go.kr/archives/2020438"
CHEONG_URL="https://www.data.go.kr/data/15041188/fileData.do; https://www.data.go.kr/data/15041284/fileData.do"
ALIASES={"당고개":"불암산","뚝섬유원지":"자양","화전":"한국항공대","초성리":"청산",
         "서구청":"서해구청","운동장·송담대":"용인중앙시장"}
LINE_FAMILIES={
    "경부선":("1호선",),"경인선":("1호선",),"장항선":("1호선",),
    "경원선":("1호선","경의중앙선","경춘선"),"중앙선":("경의중앙선","경춘선"),
    "일산선":("3호선",),"과천선":("4호선",),"안산선":("4호선",),"진접선":("4호선",),
    "별내선":("8호선",),"7호선(인천)":("7호선",),"9호선(연장)":("9호선",),
    "수인선":("분당선",),"수인분당선":("분당선",),"수인분당":("분당선",),
    "공항철도1호선":("공항철도선",),"신분당선(연장)":("신분당선",),"신분당선(연장2)":("신분당선",),
    "수도권 광역급행철도":("GTX-A",),"의정부선":("의정부경전철",),"에버라인선":("용인경전철",),
}
OTHER_OPERATORS={"대구교통공사","대전교통공사","부산교통공사","광주교통공사"}


def need(ok,msg):
    if not ok: raise ValueError(msg)


def sha(path):
    with path.open("rb") as f: return hashlib.file_digest(f,"sha256").hexdigest()


def norm(v):
    return unicodedata.normalize("NFKC",str(v)).strip() if pd.notna(v) else ""


def name(v,alias=False):
    s=re.sub(r"\([^()]*\)","",norm(v))
    s=re.sub(r"\s+","",s)
    if s.endswith("역"): s=s[:-1]
    return ALIASES.get(s,s) if alias else s


def distance(lon,lat,x,y):
    if not all(pd.notna(v) and math.isfinite(float(v)) for v in (lon,lat,x,y)): return None
    lon,lat,x,y=map(math.radians,map(float,(lon,lat,x,y)))
    h=math.sin((lat-y)/2)**2+math.cos(lat)*math.cos(y)*math.sin((lon-x)/2)**2
    return 12742000*math.asin(math.sqrt(min(1,max(0,h))))


def prepare_reference(path):
    a=pd.read_csv(path,dtype=str,encoding="utf-8-sig").rename(columns={
       "외구간_역_수":"reference_code","역한글명칭":"reference_name","호선명칭":"reference_line",
       "환승역X좌표":"reference_lon","환승역Y좌표":"reference_lat"})
    a["reference_row"]=range(1,len(a)+1)
    for c in ("reference_lon","reference_lat"): a[c]=pd.to_numeric(a[c],errors="coerce")
    return a


def reference_scope(ref,boundary):
    from shapely import from_wkb,Point
    from shapely.strtree import STRtree
    shapes=from_wkb(pd.read_parquet(boundary,columns=["geometry"]).geometry.to_numpy())
    tree=STRtree(shapes)
    out=[]
    for row in ref.itertuples():
        if not (pd.notna(row.reference_lon) and pd.notna(row.reference_lat)
                and -180<=row.reference_lon<=180 and -90<=row.reference_lat<=90):
            out.append("REFERENCE_COORDINATE_INVALID");continue
        p=Point(row.reference_lon,row.reference_lat)
        # Only screen whether within any adopted polygon; no new dong allocation.
        hits=tree.query(p,predicate="intersects")
        out.append("REFERENCE_IN_SEOUL_BOUNDARY" if len(hits) else "REFERENCE_OUTSIDE_BOUNDARY")
    return out


def audit(stations,ref):
    m=stations.copy()
    m["_name"]=m.station_name.map(name)
    m["_alias"]=m.station_name.map(lambda x:name(x,True))
    m["_family"]=m.line_name.map(lambda x:LINE_FAMILIES.get(norm(x),(norm(x),))[0])
    in_area=m.included_in_observed_count
    candidates=m.loc[~m.operator.isin(OTHER_OPERATORS)].copy()
    out=[]; represented=set()
    for r in ref.itertuples(index=False):
        family=LINE_FAMILIES.get(norm(r.reference_line),(norm(r.reference_line),))
        line=candidates.loc[candidates["_family"].isin(family)]
        same=line.loc[line["_name"].eq(name(r.reference_name))]
        alias=line.loc[line["_alias"].eq(name(r.reference_name,True))]
        if len(same):
            pool=same; match_kind="EXACT_NORMALIZED_NAME"
        else:
            pool=alias; match_kind="ALIAS_NAME"
        # Code equality only within name and family; code formats are source-specific.
        code=pool.loc[pool.station_code.astype(str).eq(norm(r.reference_code))]
        if len(code)==1: pool=code
        elif len(code)>1: pool=code
        picked=None; dist=None
        if len(pool)==1:
            picked=pool.iloc[0]
            dist=distance(r.reference_lon,r.reference_lat,picked.effective_lon,picked.effective_lat)
            represented.add(picked.handled_record_id)
            if len(family)>1: status="FAMILY_AMBIGUITY_REVIEW"
            elif match_kind=="ALIAS_NAME": status="NAME_ALIAS_REVIEW"
            elif picked.included_in_observed_count and r.reference_scope=="REFERENCE_IN_SEOUL_BOUNDARY":
                status="PRESENT_IN_SEOUL_MASTER"
            else: status="PRESENT_SCOPE_COMPARISON"
        elif len(pool)>1:
            status="MULTIPLE_EXISTING_RECORDS_REVIEW"
            represented.update(pool.handled_record_id)
        else:
            status="NO_LINE_NAME_MATCH_IN_SEOUL" if r.reference_scope=="REFERENCE_IN_SEOUL_BOUNDARY" else "NO_MATCH_OTHER_SCOPE"
        evidence_url=REF_URL
        if status=="NO_LINE_NAME_MATCH_IN_SEOUL" and norm(r.reference_code)=="9006" and name(r.reference_name)=="삼성" and norm(r.reference_line)=="수도권 광역급행철도":
            status="NOT_OPEN_FOR_PASSENGER_SERVICE_20261223"
            evidence_url=REF_URL+"; "+SAMSUNG_URL
        out.append(dict(reference_row=r.reference_row,reference_code=r.reference_code,
           reference_name=r.reference_name,reference_line=r.reference_line,reference_lon=r.reference_lon,
           reference_lat=r.reference_lat,reference_scope=r.reference_scope,
           family_candidates="|".join(family),candidate_count=len(pool),coverage_status=status,
           matched_station_key=None if picked is None else picked.handled_record_id,
           matched_station_name=None if picked is None else picked.station_name,
           matched_line=None if picked is None else picked.line_name,
           matched_station_code=None if picked is None else picked.station_code,
           matched_admin_dong_id=None if picked is None else picked.admin_dong_id,
           distance_m=dist,source_url=evidence_url))
    a=pd.DataFrame(out)
    reverse=m.loc[in_area&~m.handled_record_id.isin(represented),
         ["handled_record_id","operator","line_name","station_code","station_name","admin_dong_id"]].copy()
    reverse["reason"]="NOT_REPRESENTED_BY_UNIQUE_OR_MULTIPLE_REFERENCE_NAME_FAMILY_MATCH"
    # Separate independently documented line membership; the TAIMS file itself
    # does not have a distinct Bundang Cheongnyangni code. Never invent one.
    independent=pd.DataFrame([dict(station_name="청량리",operator="코레일",line_name="분당선",
          status="OFFICIAL_LINE_MEMBERSHIP_CONFIRMED_NEEDS_STATION_IDENTIFIER_AND_COORDINATE",
          source_url=CHEONG_URL,notes="Official platform/segment-distance sources list Suin-Bundang Cheongnyangni; no independent station ID/coordinate here.",
          station_code=None,lat=None,lon=None)])
    found=candidates.loc[candidates["_name"].eq("청량리")&candidates["_family"].eq("분당선")]
    if not found.empty: independent["status"]="ALREADY_PRESENT_IN_MASTER"
    return a,reverse,independent


def run(subway_final,reference,boundary,out):
    need(not out.exists(),"Use a new output folder")
    report_path=subway_final/"subway_handling_final_validation_report.json"
    station_path=subway_final/"subway_station_master.parquet"
    assignment_path=subway_final/"subway_station_admin_dong_assignment.parquet"
    paths={"previous_report":report_path,"station_master":station_path,"assignment":assignment_path,
           "reference":reference,"boundary":boundary}
    hashes={k:sha(v) for k,v in paths.items()}
    prev=json.loads(report_path.read_text(encoding="utf-8-sig"))
    need(prev["status"]=="SUBWAY_HANDLING_FINAL_VALIDATED" and prev["coordinate_overrides"]==47,"Prior run mismatch")
    for k in ("station_master","assignment"):
        need(hashes[k]==prev["output_sha256"][paths[k].name],"Prior file hash mismatch: "+k)
    need(hashes["reference"]==REF_SHA and hashes["boundary"]==BOUNDARY_SHA,"Reference snapshot mismatch")
    m=pd.read_parquet(station_path)
    s=pd.read_parquet(assignment_path,columns=["handled_record_id","admin_dong_id","included_in_observed_count","effective_lon","effective_lat"])
    need(len(m)==len(s)==445 and m.handled_record_id.is_unique and s.handled_record_id.is_unique and
         set(m.handled_record_id)==set(s.handled_record_id),"Prior station coverage mismatch")
    need(int(s.included_in_observed_count.sum())==410,"Prior count changed")
    # Source spatial snapshot supplies effective coordinates; no station rows reallocated.
    base=m[["handled_record_id","operator","line_name","station_code","station_name"]].merge(s,on="handled_record_id",validate="one_to_one")
    ref=prepare_reference(reference)
    need(len(ref)==784,"Reference count mismatch")
    ref["reference_scope"]=reference_scope(ref,boundary)
    a,reverse,independent=audit(base,ref)
    gaps=a.loc[a.reference_scope.eq("REFERENCE_IN_SEOUL_BOUNDARY")&~a.coverage_status.eq("PRESENT_IN_SEOUL_MASTER")].copy()
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".subway_coverage_") as tmp:
        folder=Path(tmp)
        for f,d in {"subway_reference_coverage.csv":a,"subway_master_gap_review.csv":gaps,
                    "subway_master_without_reference.csv":reverse,"subway_independent_missing_evidence.csv":independent}.items():
            d.to_csv(folder/f,index=False,encoding="utf-8-sig")
        need(all(sha(p)==hashes[k] for k,p in paths.items()),"Prior inputs changed")
        result=dict(status="SUBWAY_MASTER_COVERAGE_AUDIT_VALIDATED",approval="REVIEW_CANDIDATES_BEFORE_MASTER_ADDITION",
             previous_station_records=len(m),previous_observed_records=410,previous_coordinate_overrides=47,
             reference_records=len(ref),reference_scope_counts=ref.reference_scope.value_counts().to_dict(),
             coverage_status_counts=a.coverage_status.value_counts().to_dict(),
             seoul_reference_review_rows=len(gaps),seoul_review_reason_counts=gaps.coverage_status.value_counts().to_dict(),
             prior_seoul_master_without_reference=len(reverse),
             independent_official_evidence_rows=len(independent),
             station_records_added=0,station_records_deleted=0,coordinate_overrides_added=0,administrative_reassignments=0,
             input_sha256=hashes,output_sha256={p.name:sha(p) for p in folder.iterdir()},
             notes=["TAIMS coordinate and line/name coverage audit, not GTFS identity matching or exhaustive operational station list.",
                    "Reference coordinates screen Seoul scope; no official assignment is changed.",
                    "Alias and broad line-family matches are review candidates; no name or code replacement.",
                    "Independent confirmed service membership does not establish station ID/coordinate. No missing station fabricated.",
                    "Recent openings or closures not represented by either snapshot require further operator evidence."])
        (folder/"subway_master_coverage_validation_report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("subway-final","reference","boundary","out"): p.add_argument("--"+n,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
