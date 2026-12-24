from copy import deepcopy
import csv
from pathlib import Path
from types import SimpleNamespace
import pytest

from data.pipelines import run_rtms_source_replay as rt
from data.pipelines import plan_update_batch as planner


def fixture():
    cfg={'version':1,'tasks':{'rent_parcel_link':['raw:'+s for s in rt.SOURCES]}}
    obs={'version':1,'scope':'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT','graph_sha256':planner.digest(cfg),
         'sources':{s:{'status':'OBSERVED','snapshots':{'a'*64:[f'raw/price/{s}/runs/20261223T000000Z_'+ 'a'*32+'/manifest.json']}} for s in rt.SOURCES}}
    cur=deepcopy(obs)
    cur['sources']['rtms_Apt']['snapshots']['b'*64]=['raw/price/rtms_Apt/runs/20261224T000000Z_'+'b'*32+'/manifest.json']
    return cfg,obs,cur


def test_window_and_change():
    cfg,obs,cur=fixture()
    assert rt.months('202611')==['202512']+[f'2026{i:02d}' for i in range(1,12)]
    assert rt.select(cfg,obs,obs)['status']=='NO_OBSERVED_CHANGE'
    assert rt.select(cfg,obs,cur)['status']=='READY_FOR_REMOTE_PARTITION_VERIFICATION'
    cur['sources']['rtms_SH']={'status':'RAW_MISSING','snapshots':{}}
    assert rt.select(cfg,obs,cur)['status']=='BLOCKED'


@pytest.mark.parametrize('bad',['202613','20261','202600','199912','2020-11'])
def test_invalid_month(bad):
    with pytest.raises(ValueError): rt.months(bad)


def row(source,month,stamp,sha):
    return dict(source=source,month=month,stamp=stamp,manifest_key=stamp,ref={'sha256':sha,'bytes':2},counts={d:0 for d in rt.DISTRICTS})


def test_partition_not_whole_snapshot():
    older=row('rtms_Apt','202610','20261223','a'*64)
    recent=row('rtms_Apt','202611','20261224','b'*64)
    assert rt.latest([recent,older],['202610','202611'])==[older,recent]
    with pytest.raises(ValueError,match='RTMS_AMBIGUOUS_MONTH_EDITION'):
        rt.latest([recent,dict(recent,ref={'sha256':'c'*64,'bytes':2})],['202611'])


def test_source_selection_coverage(monkeypatch):
    cfg,obs,cur=fixture(); window=rt.months('202611')
    monkeypatch.setattr(planner,'capture_source',lambda s,*_:cur['sources'][s])
    registry={s:dict(domain='price',storage_policy='allowed',approval_ref='reviewed') for s in rt.SOURCES}
    def inspect(s,fp,key,*_):
        return [row(s,m,key.split('/')[-2][:16],fp) for m in window]
    monkeypatch.setattr(rt,'inspect_run',inspect)
    selected=rt.verify_selection(rt.select(cfg,obs,cur),obs,cur,registry,None,None,window)
    assert selected['status']=='SOURCE_WINDOW_VERIFIED' and selected['partitions']==48
    assert len(selected['changed_partitions'])==12
    monkeypatch.setattr(rt,'inspect_run',lambda s,fp,key,*_:inspect(s,fp,key,*_)[:-1])
    incomplete=rt.verify_selection(rt.select(cfg,obs,cur),obs,cur,registry,None,None,window)
    assert incomplete['status']=='BLOCKED_INCOMPLETE_WINDOW' and len(incomplete['missing'])==4


def make_csv(tmp_path,source,month='202611',count=1):
    p=tmp_path/(source+'.csv')
    values=dict.fromkeys(rt.HEADER,'')
    values.update({'계약년월':month,'LAWD_CD':'11110','주택유형':rt.TYPES[source[5:]],'sggCd':'11110','umdNm':'청운동',
                   'dealYear':month[:4],'dealMonth':month[4:],'dealDay':'1','deposit':'10000','monthlyRent':'0','contractType':'신규'})
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rt.HEADER); w.writeheader(); w.writerows([values]*count)
    return dict(source=source,month=month,ref=dict(key='raw/'+p.name,**rt.file_ref(p)),counts={d:count if d=='11110' else 0 for d in rt.DISTRICTS},manifest_key='m'),p


def test_identity_overlay_and_lineage(tmp_path):
    entries=[make_csv(tmp_path,s,count=2 if s=='rtms_Apt' else 1) for s in rt.SOURCES]
    info=rt.bridge('202611',entries,tmp_path/'merged.csv',tmp_path/'overlay.csv')
    assert info['rows']==5
    assert info['row_spans'][0]['combined_first_row']==1 and info['row_spans'][0]['combined_last_row']==2
    with (tmp_path/'overlay.csv').open(encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    assert [r['원본_행'] for r in rows]==list(map(str,range(1,6)))
    assert all(not r['보강_대장_사용승인연도'] and r['보강_판정_JSON']=='{}' for r in rows)


@pytest.mark.parametrize('bad',['hash','counts','month','missing_type'])
def test_bridge_fails_closed(tmp_path,bad):
    entries=[make_csv(tmp_path,s) for s in rt.SOURCES]
    if bad=='hash': entries[0][0]['ref']['sha256']='0'*64
    if bad=='counts': entries[0][0]['counts']['11110']=2
    if bad=='month': entries[0][0]['month']='202610'
    if bad=='missing_type': entries.pop()
    with pytest.raises(ValueError): rt.bridge('202611',entries,tmp_path/'merged.csv',tmp_path/'overlay.csv')


def test_existing_preprocessor_contract(tmp_path):
    # Full repository and its Arrow runtime are required; orchestration fixtures alone cannot prove this.
    pa=pytest.importorskip('pyarrow')
    pq=pytest.importorskip('pyarrow.parquet')
    pp=pytest.importorskip('data.preprocessing.preprocess_seoul_rent')
    entries=[make_csv(tmp_path,s) for s in rt.SOURCES]
    raw,overlay=tmp_path/'merged.csv',tmp_path/'overlay.csv'
    rt.bridge('202611',entries,raw,overlay)
    assert tuple(pp.SOURCE_FIELDS)==rt.HEADER and tuple(pp.EXTRA)==rt.EXTRA
    result=pp.run([('202611',overlay,raw)],tmp_path/'interim',pa,pq)
    rows=pq.read_table(result/'molit_seoul_rent_cleaned.parquet').to_pylist()
    assert len(rows)==4 and {r['housing_type'] for r in rows}=={'APARTMENT','DETACHED','MULTI_FAMILY','OFFICETEL'}
    assert all(r['deposit_won']==100_000_000 and r['contract_type']=='NEW' and r['approval_year'] is None for r in rows)


def test_native_manifest_binding(tmp_path):
    source='rtms_Apt'; month='202611'; meta,_=make_csv(tmp_path,source)
    ref=dict(meta['ref'],key=f"raw/price/{source}/objects/{meta['ref']['sha256']}/{source}_{month}.csv")
    run='20261224T000000Z_'+'a'*32
    key=f'raw/price/{source}/runs/{run}/manifest.json'
    side={'key':key.replace('manifest.json','source_manifest.json'),'sha256':'a'*64,'bytes':5}
    native={'dataset_id':source,'status':'success','scope':'seoul','service':'Apt','housing_type':rt.TYPES['Apt'],
            'header':list(rt.HEADER),'reference_date':'2026-12-24','partitions':{month:meta['counts']},
            'files':[{'path':f'{source}_{month}.csv','sha256':ref['sha256'],'bytes':ref['bytes']}]}
    manifest={'dataset_id':source,'run_id':run,'status':'RAW_STORED','mode':'collect','service_eligible':False,
              'storage_approval_ref':'reviewed','files':[ref],'source_manifest':side}
    audit=SimpleNamespace(audit_run=lambda *_:{'status':'VERIFIED'},check_ref=lambda *a,**k:None,
                          read_manifest=lambda _,k,*a:manifest if k==key else native)
    fp=planner.fingerprint([ref])
    rows=rt.inspect_run(source,fp,key,'reviewed',None,audit)
    assert rows[0]['ref']==ref and rows[0]['counts']==meta['counts']
    native['partitions'][month].pop('11110')
    with pytest.raises(ValueError,match='RTMS_PARTITION_COVERAGE_INVALID'):
        rt.inspect_run(source,fp,key,'reviewed',None,audit)


def test_same_content_does_not_schedule(monkeypatch):
    cfg,obs,_=fixture(); window=rt.months('202611')
    monkeypatch.setattr(planner,'capture_source',lambda s,*_:obs['sources'][s])
    monkeypatch.setattr(rt,'inspect_run',lambda s,fp,key,*_:[row(s,m,key.split('/')[-2][:16],fp) for m in window])
    registry={s:dict(domain='price',storage_policy='allowed',approval_ref='reviewed') for s in rt.SOURCES}
    report=rt.verify_selection(rt.select(cfg,obs,obs),obs,obs,registry,None,None,window)
    assert report['status']=='NO_SELECTED_PARTITION_CHANGE' and report['partitions']==48 and not report['changed_partitions']
