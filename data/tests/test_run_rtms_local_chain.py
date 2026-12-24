from copy import deepcopy
import json
from pathlib import Path
from types import ModuleType
import sys

import pytest
from data.pipelines import run_rtms_local_chain as c


def reference():
    return json.loads((Path(__file__).resolve().parents[1]/'configs/rtms_local_chain_reference.json').read_text(encoding='utf-8'))


def selection():
    months = c.replay.months('202611')
    selected = [dict(month=m, source=s, manifest_key=f'{s}/{m}', fingerprint='a'*64,
                     ref={'sha256':'b'*64,'bytes':10}, counts={'11110':1}) for m in months for s in c.replay.SOURCES]
    obs = {'sources':{s:{'status':'OBSERVED','snapshots':{'a'*64:[p['manifest_key'] for p in selected if p['source']==s]}} for s in c.replay.SOURCES}}
    return dict(status='SOURCE_WINDOW_VERIFIED',months=months,partitions=48,selected=selected),obs


def test_reference_and_parameters():
    ref = c.validate_reference(reference())
    p = c.parameters(ref,'storage/interim/price/new','parcel','regional',{'rent_run':'old'})
    assert p['rent_parcel_link']['rent'].endswith('/new')
    assert p['regional_rent']['rent_run'] == p['admin_dong_rent_stats']['rent_run'] == 'parcel'
    assert p['admin_dong_rent_stats']['price_run'] == 'regional'
    assert p['assembly']['rent_run'] == ref['admin_run']


@pytest.mark.parametrize('mutation', ['bad_id','bad_keys','geography'])
def test_invalid_reference(mutation):
    ref = reference()
    if mutation=='bad_id': ref['parcel_run']='../bad'
    elif mutation=='bad_keys': ref['extra']='bad'
    else: ref['admin_parameters']['region_run']='different'
    with pytest.raises(ValueError): c.validate_reference(ref)


def test_observed_partitions_and_content():
    s,o=selection(); c.check_selection(s,o,'202611')
    new=deepcopy(s); new['selected'][0]['manifest_key']='different'
    assert c.same_content(s,new)
    with pytest.raises(ValueError,match='SOURCE_NOT_IN_CURRENT'): c.check_selection(new,o,'202611')
    new['selected'][0]['ref']['sha256']='c'*64
    assert not c.same_content(s,new)


@pytest.mark.parametrize('mutation',['month','duplicate','missing'])
def test_invalid_window(mutation):
    s,o=selection()
    if mutation=='month': s['months'][0]='202511'
    elif mutation=='duplicate': s['selected'][0]=s['selected'][1]
    else: s['selected'].pop()
    with pytest.raises(ValueError): c.check_selection(s,o,'202611')


def test_scope(monkeypatch):
    cfg=json.loads((Path(__file__).resolve().parents[1]/'configs/update_dependencies.json').read_text(encoding='utf-8'))
    monkeypatch.setattr(c.replay,'select',lambda *a:{'status':'READY_FOR_REMOTE_PARTITION_VERIFICATION'})
    monkeypatch.setattr(c.planner,'plan',lambda *a:{'changed_sources':{}})
    assert c.check_scope(cfg, {}, {}, {'affected_tasks':list(c.TASKS)})
    assert c.check_scope(cfg, {}, {}, {'affected_tasks':[*c.TASKS,'base_rate_history','legal_conversion_rules','public_rental_notices','rental_law_snapshot','law_review_corpus']})
    for task in ('admin_region_master','amenity_dong_feature_quality','transit_facility_features','safety_aggregate_features','crime_district_reference'):
        with pytest.raises(ValueError,match='OTHER_CHANGED'): c.check_scope(cfg, {}, {}, {'affected_tasks':[*c.TASKS,task]})
    with pytest.raises(ValueError,match='RTMS_AFFECTED_CHAIN_INCOMPLETE'):
        c.check_scope(cfg, {}, {}, {'affected_tasks':list(c.TASKS[:-1])})
    monkeypatch.setattr(c.replay,'select',lambda *a:{'status':'NO_OBSERVED_CHANGE'})
    assert not c.check_scope(cfg, {}, {}, {})


def test_scope_rejects_changed_direct_reference(monkeypatch):
    cfg=json.loads((Path(__file__).resolve().parents[1]/'configs/update_dependencies.json').read_text(encoding='utf-8'))
    monkeypatch.setattr(c.replay,'select',lambda *a:{'status':'READY_FOR_REMOTE_PARTITION_VERIFICATION'})
    monkeypatch.setattr(c.planner,'plan',lambda *a:{'changed_sources':{'rtms_Apt':{},'detached_road_csv':{}}})
    with pytest.raises(ValueError,match='OTHER_CHANGED'):
        c.check_scope(cfg, {}, {}, {'affected_tasks':list(c.TASKS)})


@pytest.fixture
def stub_manifest(monkeypatch):
    pkg=ModuleType('data.common'); manifest=ModuleType('data.common.manifest')
    seq=iter(f'run{i}' for i in range(100))
    manifest.new_run_id=lambda:next(seq)
    def write(path, value):
        path.write_text(json.dumps(value),encoding='utf-8'); return path
    manifest.write_json_atomic=write
    monkeypatch.setitem(sys.modules,'data.common',pkg)
    monkeypatch.setitem(sys.modules,'data.common.manifest',manifest)


def test_adopt_without_processors(tmp_path,monkeypatch,stub_manifest):
    s,o=selection()
    monkeypatch.setattr(c.batch,'build',lambda *a:{'affected_tasks':list(c.TASKS)})
    monkeypatch.setattr(c,'inspect_reference',lambda *a:({'records':123},{'source_selection':s},{'candidate_tables':9},{}))
    def forbidden(*a,**k): raise AssertionError('processor called')
    monkeypatch.setattr(c.replay,'execute',forbidden)
    monkeypatch.setattr(c.native,'execute_binding',forbidden)
    result,path=c.run_chain(tmp_path,reference(),{}, {},o,{},'202611')
    assert result['status']=='EXISTING_LOCAL_CHAIN_VERIFIED_PENDING_REVIEW'
    assert not result['processors_executed'] and not result['live_source_rechecked'] and not result['service_eligible']
    assert json.loads(path.read_text())==result


def test_no_change_no_preflight(tmp_path,monkeypatch,stub_manifest):
    monkeypatch.setattr(c.batch,'build',lambda *a:{})
    monkeypatch.setattr(c,'check_scope',lambda *a:False)
    result,path=c.run_chain(tmp_path,reference(),{}, {},{}, {},'202611',execute=True)
    assert result['status']=='NO_RTMS_OBSERVED_CHANGE' and path is None
    assert not (tmp_path/'storage').exists()


def test_repeat_only_admin(tmp_path,monkeypatch,stub_manifest):
    monkeypatch.setattr(c.native,'build_binding',lambda *a,**k:{'task':'admin_dong_rent_stats'})
    calls=[]; logs=[]
    def run(root,plan,binding,rid,previous_run=None):
        calls.append(previous_run)
        return {'native_run_id':rid,'reproducibility':'PASS' if previous_run else 'NOT_RUN'}
    monkeypatch.setattr(c.native,'execute_binding',run)
    result=c.execute_native(tmp_path,{},'admin_dong_rent_stats',{},'a','r',repeat=True,save=lambda *a:logs.append(a))
    assert calls==[None,'run0'] and result['native_run_id']=='run1' and len(logs)==3


def test_repeat_failure_blocks(tmp_path,monkeypatch,stub_manifest):
    monkeypatch.setattr(c.native,'build_binding',lambda *a,**k:{})
    monkeypatch.setattr(c.native,'execute_binding',lambda *a,**k:{'native_run_id':'r','reproducibility':'NOT_RUN'})
    with pytest.raises(ValueError,match='ADMIN_REPRODUCIBILITY_FAILED'):
        c.execute_native(tmp_path,{},'admin_dong_rent_stats',{},'a','r',repeat=True,save=lambda *a:None)
