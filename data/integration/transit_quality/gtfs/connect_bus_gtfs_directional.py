"""STEP 7-C: directional bridge, conservative stop approvals, relation rebuild."""
import argparse,json,sqlite3,tempfile
from pathlib import Path
from collections import defaultdict,Counter
import pandas as pd
from finalize_bus_gtfs import sha, need, apply_proposals, add_access, access_status
K='handled_record_id'
def run(a):
    p=a.step7/'bus_gtfs_final_validation_report.json'; b=a.focused/'bus_gtfs_focused_validation_report.json'
    j=json.loads(p.read_text(encoding='utf-8-sig')); f=json.loads(b.read_text(encoding='utf-8-sig'))
    need(sha(p)==f['input_sha256']['step7_report'],'STEP7 report mismatch')
    def load(folder,n,h,csv=False):
        path=folder/n; need(sha(path)==h[n],'Hash mismatch '+n)
        return pd.read_csv(path,encoding='utf-8-sig',dtype={K:str}) if csv else pd.read_parquet(path)
    rc,sc,old=[load(a.step7,n+'.parquet',j['output_sha256']) for n in ['bus_route_gtfs_crosswalk_final','bus_stop_gtfs_crosswalk_final','bus_route_stop_gtfs_crosswalk_final']]
    rr=load(a.bus,'bus_route_stop_final.parquet',j['input_sha256']['master_files'])
    rev,sev=[load(a.focused,n+'.csv',f['output_sha256'],True) for n in ['route_candidate_evidence','stop_candidate_evidence']]
    need((int(rc.mapping_confirmed.sum()),int(sc.mapping_confirmed.sum()),int(sc.included_in_service_count.sum()))==(656,10183,11006),'Unexpected baseline')
    db=a.step5/'gtfs_route_stop_evidence.sqlite'; need(sha(db)==j['input_sha256']['cache'],'Cache mismatch')
    ev=defaultdict(dict); inv=defaultdict(set)
    with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as c:
        for sid,rt,*v in c.execute("SELECT stop_id,route_id,regular_pickup,regular_dropoff,conditional_pickup,conditional_dropoff,occurrences FROM route_stop WHERE substr(route_id,1,3)='BR_'"):
            ev[sid][rt]=tuple(map(int,v)); inv[rt].add(sid)
    rm={r.handled_record_id:{r.gtfs_route_id} for r in rc[rc.mapping_confirmed].itertuples()}; used=set().union(*rm.values())
    sm=sc[sc.mapping_confirmed].set_index(K).gtfs_stop_id.to_dict(); byroute=rr.groupby('route_key').official_master_key.agg(lambda x:set(x.dropna())).to_dict(); bystop=rr.dropna(subset=['official_master_key']).groupby('official_master_key').route_key.agg(set).to_dict()
    audit=[]; proposals={}
    for r in rc[~rc.mapping_confirmed].itertuples():
        k=r.handled_record_id; base=r.expected_gtfs_route_id; pair={base+'_U',base+'_D'}; g=rev[rev[K].eq(k)]; same=g[g.same_name.eq(True)]; ids={sm[s] for s in byroute.get(k,set()) if s in sm}; union=set().union(*(inv[x] for x in pair)); shared=len(ids&union); cov=shared/max(1,len(ids)); purity=shared/max(1,len(union)); each=min(len(ids&inv[x]) for x in pair)
        ok=pair<=set(same.gtfs_route_id) and not pair&used and each>=3 and shared>=6 and cov>=.75 and purity>=.50
        if ok: proposals[k]=pair
        audit.append({K:k,'source_name':r.master_route_name,'candidate_pair':'|'.join(sorted(pair)),'shared':shared,'source_overlap':cov,'gtfs_overlap':purity,'min_direction_shared':each,'decision':'PROPOSED' if ok else 'REMAINS'})
    counts=Counter(x for v in proposals.values() for x in v)
    for d in audit:
        k=d[K]
        if k in proposals and all(counts[x]==1 for x in proposals[k]): rm[k]=proposals[k]; d['decision']='CONFIRMED'
        elif k in proposals: d['decision']='COLLISION'
    bridge=pd.DataFrame([{K:k,'gtfs_route_id':x,'direction_suffix':x.rsplit('_',1)[-1] if x.endswith(('_U','_D')) else None,'mapping_status':'PRESERVED' if len(v)==1 else 'CONFIRMED_DIRECTION_PAIR'} for k,v in rm.items() for x in sorted(v)])
    need(bridge.gtfs_route_id.is_unique,'Route collision')
    props=[]
    for s in sc[sc.included_in_service_count & ~sc.mapping_confirmed].itertuples():
        k=s.handled_record_id; cur=set().union(*(rm.get(x,set()) for x in bystop.get(k,set()))); g=sev[sev[K].eq(k)]; cand=[]
        for x in g.itertuples():
            shared=len(cur & set(ev.get(x.gtfs_stop_id,{}))); dm=x.distance_m
            if not shared or pd.isna(dm): continue
            if x.expected_id and ((x.same_name and dm<=50) or (x.same_name and dm<=100 and shared>=2) or (dm<=50 and x.name_similarity>=.55) or (dm<=15 and shared>=2)):
                cand.append(x.gtfs_stop_id)
            elif not x.expected_id and x.same_name and dm<=30 and shared>=2: cand.append(x.gtfs_stop_id)
        cand=set(cand); props.append({K:k,'proposed_id':next(iter(cand)) if len(cand)==1 else None,'decision':'PROPOSED' if len(cand)==1 else 'REMAINS','reason':'DIRECTIONAL_ROUTE_AND_STOP_EVIDENCE' if len(cand)==1 else 'INSUFFICIENT_OR_AMBIGUOUS','candidate_count':len(cand)})
    sc,sa=apply_proposals(sc,props,'gtfs_stop_id','CONFIRMED_DIRECTIONAL_ROUTE_EVIDENCE'); sc=add_access(sc,ev); sm=sc[sc.mapping_confirmed].set_index(K).gtfs_stop_id.to_dict()
    rows=[]
    for r in rr.itertuples():
        sid=sm.get(r.official_master_key); routes=rm.get(r.route_key,set()); observed=[x for x in sorted(routes) if x in ev.get(sid,{})]
        for rt in observed or [None]:
            access=access_status(*ev[sid][rt][:4]) if rt else None
            rows.append({K:r.handled_record_id,'route_key':r.route_key,'route_node_key':r.route_node_key,'official_master_key':r.official_master_key,'gtfs_route_id':rt,'gtfs_stop_id':sid,'gtfs_pair_observed':rt is not None,'gtfs_pair_access_status':access,'mapping_status':'PAIR_OBSERVED_IN_GTFS' if rt else 'PAIR_NOT_IN_GTFS_SNAPSHOT' if routes and sid else 'ENDPOINT_NOT_CONFIRMED'})
    rel=pd.DataFrame(rows); cols=[K,'gtfs_route_id','gtfs_stop_id']; before=old[old.gtfs_pair_observed][cols]; after=rel[rel.gtfs_pair_observed][cols]; need(len(before.merge(after,on=cols))==len(before),'Prior relation lost'); need(rel[K].nunique()==len(rr),'Source relation lost')
    need(not a.out.exists(),'Use fresh output folder'); a.out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.out.parent) as t:
        out=Path(t)/'result';out.mkdir()
        for n,d in [('bus_route_gtfs_directional_bridge',bridge),('bus_stop_gtfs_crosswalk_final',sc),('bus_route_stop_gtfs_directional',rel)]: d.to_parquet(out/(n+'.parquet'),index=False)
        pd.DataFrame(audit).to_csv(out/'route_direction_review.csv',index=False,encoding='utf-8-sig'); sa.to_csv(out/'stop_direction_review.csv',index=False,encoding='utf-8-sig')
        report={'status':'STEP7C_COMPLETE','master_routes_confirmed':len(rm),'additional_master_routes':len(rm)-656,'directional_bridge_rows':len(bridge),'stops_confirmed':len(sm),'additional_stops':len(sm)-10183,'service_count_unchanged':11006,'source_relations_observed':int(after[K].nunique()),'directional_observed_rows':len(after),'prior_observed_preserved':len(before),'route_remaining':715-len(rm),'stop_remaining':11006-len(sm),'output_sha256':{x.name:sha(x) for x in out.iterdir()},'limitations':['Only exact expected base ID U/D pairs; no alternate base automatic approval','Stop-set evidence, not directional sequence or current operation validation','Original master and GTFS unchanged; bridge replaces scalar route mapping for consumers']}
        (out/'bus_gtfs_directional_validation_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');out.rename(a.out)
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for n in ['step5','step7','focused','bus','out']:p.add_argument('--'+n,type=Path,required=True)
    run(p.parse_args())
