"""STEP 7-B: read-only expanded candidate review; no automatic approvals."""
import argparse, hashlib, json, sqlite3
from pathlib import Path
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import numpy as np
import pandas as pd
K='handled_record_id'
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def norm(s):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFKC',str(s)).casefold() if c.isalnum())
def dist(lat,lon,ys,xs):
    a=np.sin(np.radians(ys-lat)/2)**2+np.cos(np.radians(lat))*np.cos(np.radians(ys))*np.sin(np.radians(xs-lon)/2)**2
    return 6371000*2*np.arcsin(np.sqrt(np.clip(a,0,1)))
def checked(p,h):
    if sha(p)!=h: raise ValueError(f'Hash mismatch: {p}')
    return pd.read_parquet(p)
def review(rc,sc,rr,master,stops,routes,ev):
    rm=rc[rc.mapping_confirmed].set_index(K).gtfs_route_id.to_dict()
    sm=sc[sc.mapping_confirmed].set_index(K).gtfs_stop_id.to_dict()
    usedr=set(rm.values()); useds=set(sm.values())
    byroute=rr.groupby('route_key').official_master_key.agg(lambda x:set(x.dropna())).to_dict()
    bystop=rr.dropna(subset=['official_master_key']).groupby('official_master_key').route_key.agg(set).to_dict()
    inv=defaultdict(set)
    for sid,rs in ev.items():
        for rt in rs: inv[rt].add(sid)
    route_rows=[]; route_summary=[]
    for r in rc[~rc.mapping_confirmed].itertuples(index=False):
        k=getattr(r,K); ids={sm[s] for s in byroute.get(k,set()) if s in sm}; overlap=Counter(rt for s in ids for rt in ev.get(s,{}))
        cand=set(rt for rt,n in overlap.items() if n>=3)|set(routes.index[routes.route_short_name.map(norm).eq(norm(r.master_route_name))])
        if r.expected_gtfs_route_id in routes.index: cand.add(r.expected_gtfs_route_id)
        for rt in sorted(cand):
            n=overlap[rt]; total=len(inv[rt]); route_rows.append({K:k,'gtfs_route_id':rt,'source_name':r.master_route_name,'gtfs_name':routes.loc[rt,'route_short_name'],'expected_id':rt==r.expected_gtfs_route_id,'same_name':norm(r.master_route_name)==norm(routes.loc[rt,'route_short_name']),'shared_confirmed_stops':n,'confirmed_source_stops':len(ids),'source_official_stops':len(byroute.get(k,set())),'gtfs_stops':total,'source_overlap':n/len(ids) if ids else 0,'gtfs_overlap':n/total if total else 0,'collision':rt in usedr})
        route_summary.append({K:k,'source_name':r.master_route_name,'prior_status':r.mapping_status,'candidate_count':len(cand),'decision':'REVIEW_REQUIRED' if cand else 'NO_CANDIDATE'})
    stop_rows=[]; stop_summary=[]
    coords=stops[['stop_lat','stop_lon']].apply(pd.to_numeric,errors='coerce'); ys=coords.stop_lat.to_numpy(); xs=coords.stop_lon.to_numpy()
    master=master.set_index(K)
    for s in sc[sc.included_in_service_count & ~sc.mapping_confirmed].itertuples(index=False):
        k=getattr(s,K); m=master.loc[k]; cur={rm[r] for r in bystop.get(k,set()) if r in rm}; lat=float(m.final_effective_lat); lon=float(m.final_effective_lon)
        ds=dist(lat,lon,ys,xs); near=set(stops.index[np.isfinite(ds)&(ds<=200)]); direct=s.expected_gtfs_stop_id
        if direct in stops.index: near.add(direct)
        for sid in sorted(near):
            g=stops.loc[sid]; rs=ev.get(sid,{}); shared=cur&set(rs); p,d,cp,cd,occ=(sum(v[i] for v in rs.values()) for i in range(5)); gp,gd=(sum(rs[r][i] for r in shared) for i in (0,1)); dm=ds[stops.index.get_loc(sid)]
            stop_rows.append({K:k,'source_name':s.stop_name,'gtfs_stop_id':sid,'gtfs_name':g.stop_name,'expected_id':sid==direct,'same_name':norm(s.stop_name)==norm(g.stop_name),'name_similarity':SequenceMatcher(None,norm(s.stop_name),norm(g.stop_name)).ratio(),'distance_m':dm,'shared_confirmed_routes':len(shared),'source_confirmed_routes':len(cur),'gtfs_routes':len(rs),'regular_pickup':p,'regular_dropoff':d,'conditional_pickup':cp,'conditional_dropoff':cd,'occurrences':occ,'shared_regular_pickup':gp,'shared_regular_dropoff':gd,'collision':sid in useds,'access_status':'NO_SCHEDULE' if not occ else 'BOTH' if p and d else 'PICKUP_ONLY' if p else 'DROPOFF_ONLY' if d else 'CONDITIONAL_ONLY' if cp or cd else 'NO_ACCESS'})
        stop_summary.append({K:k,'source_name':s.stop_name,'prior_status':s.mapping_status,'candidate_count':len(near),'confirmed_source_routes':len(cur),'decision':'REVIEW_REQUIRED' if near else 'NO_CANDIDATE'})
    return [pd.DataFrame(x) for x in (route_rows,route_summary,stop_rows,stop_summary)]
def run(a):
    prior=a.step7/'bus_gtfs_final_validation_report.json'; p=json.loads(prior.read_text(encoding='utf-8-sig')); h=p['output_sha256']; ih=p['input_sha256']; assert p['status']=='STEP7_EXCEPTION_REVIEW_COMPLETE'
    rc,sc=[checked(a.step7/(n+'.parquet'),h[n+'.parquet']) for n in ['bus_route_gtfs_crosswalk_final','bus_stop_gtfs_crosswalk_final']]
    rr,master=[checked(a.bus/(n+'.parquet'),ih['master_files'][n+'.parquet']) for n in ['bus_route_stop_final','bus_stop_master_final']]
    assert (int(rc.mapping_confirmed.sum()),int(sc.mapping_confirmed.sum()),int((sc.included_in_service_count & ~sc.mapping_confirmed).sum()),int((~rc.mapping_confirmed).sum()))==(656,10183,823,59)
    db=a.step5/'gtfs_route_stop_evidence.sqlite'; st=a.step4/'corrected_gtfs'/'stops.txt'; rt=a.routes
    assert sha(db)==ih['cache'] and sha(st)==ih['corrected_stops']
    stops=pd.read_csv(st,dtype=str,encoding='utf-8-sig').set_index('stop_id'); stops=stops[stops.index.str.startswith('BS_')]; routes=pd.read_csv(rt,dtype=str,encoding='utf-8-sig').set_index('route_id'); routes=routes[routes.index.str.startswith('BR_')]; assert stops.index.is_unique and routes.index.is_unique
    ev=defaultdict(dict)
    with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as conn:
        for sid,r,*v in conn.execute("SELECT stop_id,route_id,regular_pickup,regular_dropoff,conditional_pickup,conditional_dropoff,occurrences FROM route_stop WHERE substr(route_id,1,3)='BR_'"):
            ev[sid][r]=tuple(map(int,v))
    frames=review(rc,sc,rr,master,stops,routes,ev); assert len(frames[1])==59 and len(frames[3])==823
    a.out.mkdir(parents=True,exist_ok=False)
    for n,f in zip(['route_candidate_evidence','route_review','stop_candidate_evidence','stop_review'],frames): f.to_csv(a.out/(n+'.csv'),index=False,encoding='utf-8-sig')
    report={'status':'STEP7B_REVIEW_ONLY','routes_reviewed':59,'stops_reviewed':823,'route_candidates':len(frames[0]),'stop_candidates':len(frames[2]),'prior_routes_preserved':656,'prior_stops_preserved':10183,'new_approvals':0,'input_sha256':{'step7_report':sha(prior),'routes_txt':sha(rt)},'output_sha256':{f.name:sha(f) for f in a.out.iterdir()},'limitations':['200m is a review radius only','routes.txt supplied separately; verify it belongs to same GTFS snapshot','no live service or trip-level access validation']}
    (a.out/'bus_gtfs_focused_validation_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8'); print(json.dumps(report,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for n in ['step4','step5','step7','bus','routes','out']: p.add_argument('--'+n,type=Path,required=True)
    run(p.parse_args())
