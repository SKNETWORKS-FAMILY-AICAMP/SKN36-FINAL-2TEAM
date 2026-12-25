import copy
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from data.pipelines import run_region_housing_update as m

CFG=json.loads((Path(__file__).resolve().parents[1]/'configs/update_dependencies.json').read_text(encoding='utf-8'))


def obs():
    return {'version':1,'scope':'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT','graph_sha256':m.planner.digest(CFG),
            'sources':{n:{'status':'OBSERVED','snapshots':{'a'*64:['old']}} for n in m.planner.graph(CFG)[0]}}


def decision(source=None,manual=()):
    a=obs(); b=copy.deepcopy(a)
    if source:b['sources'][source]['snapshots']['b'*64]=['new']
    return m.plan(CFG,a,b,manual)


@pytest.mark.parametrize('source,expected',[(None,()),('bok_base_rate',()),('legal_dong_codes',m.ORDER),('sgis_boundaries',m.ORDER[1:]),('building_basic',m.ORDER[2:]),('navigation_db',m.ORDER[2:])])
def test_impact(source,expected):
    assert decision(source)['selected']==list(expected)


def test_manual_selection():
    assert decision(manual=[m.NAV])['selected']==[m.NAV,m.HOUSING]
    with pytest.raises(ValueError):decision(manual=[m.HOUSING])
    with pytest.raises(ValueError):decision(manual=[m.NAV,m.NAV])


def test_unsupported():
    assert decision('building_private_common_area')['unsupported_changes']==['building_private_common_area']


def ref(path, version='a'):
    return dict(path=path,sha256=version*64,bytes=1)


def test_merge():
    assert m.merge_entries([ref('x')],[ref('x')])==[ref('x')]
    with pytest.raises(ValueError,match='CONFLICTING'):m.merge_entries([ref('x')],[ref('x','b')])
    with pytest.raises(ValueError,match='INVALID_CHAIN_EVIDENCE'):m.merge_entries([ref('street_lights/x')])
    with pytest.raises(ValueError,match='UNREVIEWED'):m.require_subset([ref('x','b')],[ref('x')])


def test_actions():
    old=[ref('x')]; new=[ref('x','b')]; d=decision('building_basic')
    assert m.change_action(m.MASTER,d,old,old)=='REUSE'
    assert m.change_action(m.NAV,d,old,new)=='RUN'
    assert m.change_action(m.HOUSING,d,old,old)=='REUSE'
    with pytest.raises(ValueError,match='UNREVIEWED'):m.change_action(m.MASTER,d,old,new)
    with pytest.raises(ValueError,match='CHANGED_SOURCE'):m.change_action(m.NAV,d,old,old)


NAMES={m.MASTER:'admin_region_master.parquet',m.BOUNDARY:'admin_region_boundary.parquet',m.NAV:'building_registry.parquet',m.HOUSING:'building_composition_age.parquet'}


def output(task,run):
    dataset=m.DATASETS.get(task,task)
    return ref(f'storage/processed/.staging/{dataset}/runs/{run}/{NAMES[task]}')


class Fake:
    def __init__(self,spec):
        self.spec=spec;self.runs=spec['prior'];self.executed=[];self.prior={};self.changed=set()
        self.promotion=SimpleNamespace(verify=lambda root,entries:None)
        for t in m.ORDER:
            run=self.runs[t];entries=self.inputs(t,m.params_for(t,spec,self.runs)); o=output(t,run)
            self.prior[t]={'run_id':run,'inputs':entries,'outputs':[o],'evidence':[o]}
        o=output(m.HOUSING,self.runs['housing_first'])
        self.prior['housing_first']={**self.prior[m.HOUSING],'run_id':self.runs['housing_first'],'outputs':[o],'evidence':[o]}
    def inputs(self,t,params):
        if t==m.MASTER:return [ref('master_source','b' if t in self.changed else 'a')]
        if t==m.BOUNDARY:return m.merge_entries([ref('boundary_source','b' if t in self.changed else 'a'),ref(params['admin_master'])])
        if t==m.NAV:return m.merge_entries([ref('nav_source','b' if t in self.changed else 'a'),output(m.MASTER,params['region_master_run'])])
        return m.merge_entries([output(m.MASTER,params['region_run']),output(m.BOUNDARY,params['sgis_run']),output(m.NAV,params['navigation_run'])])
    def implementation(self):return [ref('pipeline.py')]
    def inspect(self,t,run):return next(x for x in self.prior.values() if x['run_id']==run)
    def execute(self,t,params,inputs,actor):
        self.executed.append(t)
        run='new_'+t;o=output(t,run);result={'run_id':run,'inputs':inputs,'outputs':[o],'evidence':[o]}
        first=None
        if t==m.HOUSING:
            a=output(t,'new_first');first={**result,'run_id':'new_first','outputs':[a],'evidence':[a]}
        return result,first


@pytest.fixture
def setup():
    spec={'parameters':{t:{k:k for k in keys} for t,keys in m.PARAMS.items()},'prior':{t:'old_'+t for t in (*m.ORDER,'housing_first')},'manual_tasks':[]}
    return spec,Fake(spec)


@pytest.mark.parametrize('source,changed,expected',[('building_basic',m.NAV,[m.NAV,m.HOUSING]),('sgis_boundaries',m.BOUNDARY,[m.BOUNDARY,m.HOUSING]),('legal_dong_codes',m.MASTER,list(m.ORDER))])
def test_chain(setup,source,changed,expected,tmp_path):
    spec,native=setup;native.changed.add(changed);d=decision(source);b=m.prepare(tmp_path,d,spec,native)
    snapshots=[];r=m.execute(tmp_path,d,b,native,reviewer='operator',review_ref='local input review',save=lambda x:snapshots.append(copy.deepcopy(x)))
    assert native.executed==expected
    assert r['status']=='LOCAL_CHAIN_PENDING_REVIEW' and r['service_eligible'] is False and r['glue_invocations']==0
    assert r['runs']['housing_first']=='new_first'
    assert snapshots[-1]['status']==r['status']


def test_direct_change_needs_new_inputs(setup,tmp_path):
    spec,native=setup
    with pytest.raises(ValueError,match='CHANGED_SOURCE'):m.prepare(tmp_path,decision('building_basic'),spec,native)
    assert native.executed==[]


def test_changed_unreviewed_inputs(setup,tmp_path):
    spec,native=setup;native.changed.update([m.NAV,m.MASTER])
    with pytest.raises(ValueError,match='UNREVIEWED'):m.prepare(tmp_path,decision('building_basic'),spec,native)


def test_binding_mutation(setup,tmp_path):
    spec,native=setup;native.changed.add(m.NAV);d=decision('building_basic');b=m.prepare(tmp_path,d,spec,native)
    b['evidence'][0]['sha256']='c'*64
    with pytest.raises(ValueError,match='CHAIN_BINDING_CHANGED'):m.execute(tmp_path,d,b,native,reviewer='a',review_ref='b',save=lambda x:None)
    assert not native.executed


def test_prior_repeat(setup):
    spec,native=setup;native.prior['housing_first']['outputs'][0]['sha256']='b'*64
    with pytest.raises(ValueError,match='REPEAT_OUTPUT'):m.verify_relationships(native.prior)


def test_prior_wrong_parent(setup):
    spec,native=setup;native.prior[m.NAV]['inputs']=[ref('other')]
    with pytest.raises(ValueError,match='UNREVIEWED'):m.verify_relationships(native.prior)


def test_unobserved_preserved():
    a=obs();b=copy.deepcopy(a);b['sources']['building_basic']={'status':'SOURCE_STORAGE_REVIEW_REQUIRED','snapshots':{}}
    d=m.plan(CFG,a,b)
    assert d['selected']==[] and d['unobserved_sources']['building_basic']=='SOURCE_STORAGE_REVIEW_REQUIRED'


def test_stage_failure_stops_chain(setup,tmp_path):
    spec,native=setup;native.changed.add(m.MASTER);d=decision('legal_dong_codes');b=m.prepare(tmp_path,d,spec,native)
    original=native.execute
    def fail(t,*args):
        if t==m.BOUNDARY:raise ValueError('boundary failure')
        return original(t,*args)
    native.execute=fail;reports=[]
    with pytest.raises(ValueError,match='boundary failure'):
        m.execute(tmp_path,d,b,native,reviewer='a',review_ref='b',save=lambda x:reports.append(copy.deepcopy(x)))
    assert native.executed==[m.MASTER]
    assert reports[-1]['status']=='BLOCKED_REVIEW_REQUIRED'
    assert list(reports[-1]['stages'])==[m.MASTER]
