import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from data.pipelines import prepare_rtms_enriched_interim as p
from data.pipelines import run_rtms_source_replay as rt

RUN='20261224T125550_d3d8'


def put(base, rel, value='stub'):
    path=base/rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value,str) else json.dumps(value),encoding='utf-8')
    return path


@pytest.fixture
def replay(tmp_path):
    root=tmp_path.resolve(); base=root/'storage/.runs/rtms_source_replay'/RUN
    window=rt.months('202611'); selected=[]; spans=[]; validation=[]
    for m in window:
        raw=f'inputs/수도권_전월세_실거래가_{m}.csv'; overlay=f'inputs/서울특별시_전월세_실거래가_{m}_보강.csv'
        rows=[]
        for source in rt.SOURCES:
            entry={'source':source,'month':m,'manifest_key':f'{source}/{m}', 'ref':{'sha256':'a'*64,'bytes':1},'counts':{d:1 for d in rt.DISTRICTS}}
            selected.append(entry)
            rows.append(dict(source=source,month=m,manifest_key=entry['manifest_key'],source_ref=entry['ref'],rows=25))
        spans.append(dict(month=m,combined_path=raw,overlay_path=overlay,combined_raw=p.ref(put(base,raw)),identity_overlay=p.ref(put(base,overlay)),row_spans=rows,rows=100))
        validation.append(dict(reference_period=m[:4]+'-'+m[4:],input=100,accepted=100,reconciliation_difference=0))
    native='interim/'+'a'*64
    put(base,native+'/manifest.json',{'run_id':'a'*64,'records':1200})
    put(base,native+'/validation_report.json',{'run_id':'a'*64,'months':validation})
    for name in ('schema.json',p.PARQUET,'rejected/rejected_records.jsonl'): put(base,native+'/'+name)
    outputs=[dict(path=f.relative_to(base).as_posix(),**p.ref(f)) for f in (base/native).rglob('*') if f.is_file()]
    impl=[]
    for name in ('pipelines/run_rtms_source_replay.py','preprocessing/preprocess_seoul_rent.py','integration/enrich_rent.py'):
        impl.append(dict(path=name,**p.ref(put(root,name))))
    for key, name in p.REFERENCES.items():
        columns=sorted(p.REFERENCE_FIELDS[key])
        put(root,name,','.join(columns)+'\n'+','.join('1' for _ in columns)+'\n')
    put(root,'pipelines/prepare_rtms_enriched_interim.py')
    report=dict(status='SOURCE_BOUND_PREPROCESS_PREVIEW',scope='RTMS_REVIEW_ONLY_NO_ENRICHMENT',fresh_source_binding_verified=True,
                building_enrichment_performed=False,service_eligible=False,source_selection=dict(status='SOURCE_WINDOW_VERIFIED',months=window,partitions=48,selected=selected),
                row_spans=spans,outputs=outputs,implementation=impl,preprocess_run=native,records=1200)
    put(base,'report.json',report)
    return root,base,report


def test_inspect(replay):
    root,base,report=replay
    got,paths,evidence=p.inspect(root,RUN)
    assert got==report and len(paths)==12 and len(evidence)==37


@pytest.mark.parametrize('target',[ 'raw', 'overlay', 'output', 'implementation', 'reference'])
def test_missing_or_changed(replay,target):
    root,base,r=replay
    if target=='raw': path=base/r['row_spans'][0]['combined_path']
    elif target=='overlay': path=base/r['row_spans'][0]['overlay_path']
    elif target=='output': path=base/r['outputs'][0]['path']
    elif target=='implementation': path=root/r['implementation'][0]['path']
    else: path=root/p.REFERENCES['LEGAL']; path.unlink(); path=None
    if path: path.write_text('modified',encoding='utf-8')
    with pytest.raises(ValueError): p.inspect(root,RUN)


@pytest.mark.parametrize('target',['status','selection','lineage','period','count','output_set','traversal'])
def test_invalid_receipt(replay,target):
    root,base,r=replay
    if target=='status': r['service_eligible']=True
    elif target=='selection': r['source_selection']['selected'].pop()
    elif target=='lineage': r['row_spans'][0]['row_spans'][0]['rows']=26
    elif target=='period': r['source_selection']['months'][0]='202411'
    elif target=='count': r['records']=2
    elif target=='output_set': r['outputs'].pop()
    else: r['row_spans'][0]['combined_path']='../outside.csv'
    put(base,'report.json',r)
    with pytest.raises(ValueError): p.inspect(root,RUN)


@pytest.mark.parametrize('key', ['LEGAL', 'BASIC', 'TITLE'])
def test_reference_header(replay, key):
    root,_,_=replay
    put(root,p.REFERENCES[key],'invalid\n1\n')
    with pytest.raises(ValueError,match=f'REFERENCE_{key}_HEADER_INVALID'):
        p.inspect(root,RUN)


def test_reference_binding_restores_on_exception(replay):
    root,_,_=replay
    original={key:root/'old'/key for key in (*p.REFERENCES,'OUTPUT_DIR')}
    native=SimpleNamespace(**original)
    with pytest.raises(RuntimeError):
        with p.bound_references(native,root,root/'overlays'):
            assert native.TITLE == root/p.REFERENCES['TITLE']
            assert native.LEGAL == root/p.REFERENCES['LEGAL']
            assert native.OUTPUT_DIR == root/'overlays'
            raise RuntimeError('simulated failure')
    assert vars(native)==original
