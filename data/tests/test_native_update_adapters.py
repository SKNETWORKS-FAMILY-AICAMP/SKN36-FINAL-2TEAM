from copy import deepcopy
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

from data.pipelines import native_update_adapters as n
from data.pipelines import plan_update_batch as planner


def full_fixture():
    config = json.loads((Path(__file__).resolve().parents[1] / 'configs/update_dependencies.json').read_text())
    sources, order = planner.graph(config)
    rows = {s: {'status': 'SOURCE_NOT_REGISTERED', 'snapshots': {}} for s in sources}
    cp_tasks = {t: {'status': 'ADAPTER_OR_DEPENDENCY_BINDING_REQUIRED'} for t in order}
    for task, domain, source in [('base_rate_history', 'finance', 'bok_base_rate'), ('public_rental_notices', 'policy', 'public_rental_notices')]:
        key = f'raw/{domain}/{source}/runs/20261223T000000Z_' + 'a'*32 + '/manifest.json'
        fp = 'b'*64
        rows[source] = {'status': 'OBSERVED', 'snapshots': {fp: [key]}}
        cp_tasks[task] = {'status': 'CANDIDATE_CHECKPOINT_BOUND', 'task': task, 'source_id': source,
                          'service_eligible': False, 'raw_manifest_key': key, 'source_fingerprint': fp,
                          'candidate_manifest_key': 'previous'}
    baseline = {'version': 1, 'scope': 'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT', 'graph_sha256': planner.digest(config), 'sources': rows}
    cp = {'version': 1, 'scope': 'CANDIDATE_CHECKPOINTS_NOT_APPLIED_SERVICE_STATE', 'graph_sha256': planner.digest(config),
          'observation_sha256': planner.digest(baseline), 'service_eligible': False, 's3_written': False, 'tasks': cp_tasks}
    return config, baseline, cp


def test_inventory_all_tasks_no_execution():
    cfg, obs, cp = full_fixture()
    result = n.inventory(cfg, obs, obs, cp)
    assert len(result['tasks']) == 21
    assert result['native_local_adapters'] == 11 and result['direct_pilot_adapters'] == 2 and result['not_connected'] == 0 and result['local_assembly_adapters'] == 2 and result['local_snapshot_adapters'] == 4 and result['s3_candidate_references'] == 2 and result['fresh_handler_unconnected'] == 8
    assert not result['s3_written'] and not result['rds_written'] and result['glue_invocations'] == 0
    assert all(not r['affected'] for r in result['tasks'].values())
    assert result['tasks']['admin_dong_rent_stats']['status'] == 'NOT_SELECTED_NO_OBSERVED_CHANGE'


def test_inventory_changed_source_marks_rent_chain_and_assembly():
    cfg, old, cp = full_fixture()
    source = 'rtms_Apt'
    old['sources'][source] = {'status': 'OBSERVED', 'snapshots': {'a'*64: ['old']}}
    cp['observation_sha256'] = planner.digest(old)
    cur = deepcopy(old)
    cur['sources'][source]['snapshots']['c'*64] = ['new']
    result = n.inventory(cfg, old, cur, cp)
    assert all(result['tasks'][t]['status'] == 'REVIEWED_LOCAL_BINDING_REQUIRED' for t in n.CHAIN)
    assert result['tasks']['regional_recommendation_candidates']['status'] == 'BLOCKED_FRESH_DEPENDENCY_BINDING_REQUIRED'


def test_no_observed_change_rejects_binding(tmp_path):
    with pytest.raises(ValueError, match='NO_OBSERVED_CHANGE_FOR_TASK'):
        n.build_binding(tmp_path, {'affected_tasks': []}, 'regional_rent', {}, reviewer='a', reference='r')


def test_no_unsupported_task():
    with pytest.raises(ValueError, match='NATIVE_ADAPTER_REQUIRED'):
        n.selection({'affected_tasks': ['law_review_corpus']}, 'law_review_corpus')


@pytest.fixture
def promotion_stub(monkeypatch):
    # For orchestration unit tests only. Production uses the existing native verifier.
    pkg = ModuleType('data.common')
    module = ModuleType('data.common.promotion')
    def safe(root, rel):
        p = root / rel
        if p.resolve() != p or not p.is_relative_to(root):
            raise ValueError('unsafe')
        return p
    def verify(root, entries):
        import hashlib
        for e in entries:
            data = safe(root, e['path']).read_bytes()
            if hashlib.sha256(data).hexdigest() != e['sha256'] or len(data) != e['bytes']:
                raise ValueError('digest mismatch')
    module.safe = safe
    module.verify = verify
    module.token = lambda x: x
    pkg.promotion = module
    monkeypatch.setitem(sys.modules, 'data.common', pkg)
    monkeypatch.setitem(sys.modules, 'data.common.promotion', module)
    return module


def plan():
    return {'affected_tasks': ['regional_rent'], 'tasks': {'regional_rent': {'status': 'ADAPTER_REQUIRED'}}}


def binding_fixture(tmp_path):
    import hashlib
    path = tmp_path / 'input.parquet'
    path.write_bytes(b'input')
    entries = [{'path': path.name, 'bytes': 5, 'sha256': hashlib.sha256(b'input').hexdigest()}]
    inputs = lambda *_: entries
    doc = n.build_binding(tmp_path, plan(), 'regional_rent', {'rent_run': 'rent83', 'region_run': 'region79'}, reviewer='reviewer', reference='review record', inputs=inputs)
    return doc, inputs


def test_exact_local_binding(promotion_stub, tmp_path):
    doc, inputs = binding_fixture(tmp_path)
    calls = []
    def caller(root, task, args, run):
        calls.append((task, args.rent_run, args.region_run, args.min_sample, args.run_tests, run))
        return {'status': 'PENDING_VALIDATION'}
    outcome = n.execute_binding(tmp_path, plan(), doc, 'newrun', inputs=inputs, caller=caller,
                                validator=lambda *a: {'status': 'NATIVE_LOCAL_PREPARED_PENDING_REPRODUCIBILITY'})
    assert calls == [('regional_rent', 'rent83', 'region79', 30, True, 'newrun')]
    assert outcome['status'] == 'NATIVE_LOCAL_PREPARED_PENDING_REPRODUCIBILITY'


def test_tampered_input_never_executes(promotion_stub, tmp_path):
    doc, inputs = binding_fixture(tmp_path)
    (tmp_path / 'input.parquet').write_bytes(b'tampered')
    with pytest.raises(ValueError, match='digest mismatch'):
        n.execute_binding(tmp_path, plan(), doc, 'newrun', inputs=inputs, caller=lambda *_: pytest.fail('called'))


def test_tampered_binding_never_executes(promotion_stub, tmp_path):
    doc, inputs = binding_fixture(tmp_path)
    doc['plan_sha256'] = 'bad'
    with pytest.raises(ValueError, match='LOCAL_BINDING_CHANGED'):
        n.execute_binding(tmp_path, plan(), doc, 'newrun', inputs=inputs, caller=lambda *_: pytest.fail('called'))


def test_failed_native_never_advances(promotion_stub, tmp_path):
    doc, inputs = binding_fixture(tmp_path)
    with pytest.raises(ValueError, match='NATIVE_HANDLER_FAILED'):
        n.execute_binding(tmp_path, plan(), doc, 'newrun', inputs=inputs,
                          caller=lambda *_: {'status': 'FAILED'}, validator=lambda *_: pytest.fail('called'))


def test_explicit_review_required(tmp_path):
    with pytest.raises(ValueError, match='LOCAL_INPUT_REVIEW_REQUIRED'):
        n.build_binding(tmp_path, plan(), 'regional_rent', {}, reviewer='', reference='')


def test_no_unexpected_parameters(tmp_path):
    with pytest.raises(ValueError, match='NATIVE_PARAMETER_SET_MISMATCH'):
        n.normalize(tmp_path, 'regional_rent', {'rent_run': 'x', 'region_run': 'y', 'module': 'evil'})


def test_traversal_run_id_rejected(tmp_path):
    with pytest.raises(ValueError, match='NATIVE_RUN_ID_INVALID'):
        n.normalize(tmp_path, 'regional_rent', {'rent_run': '../x', 'region_run': 'y'})


def test_forbidden_road_csv_rejected(promotion_stub, tmp_path):
    params = dict(price_run='p', rent_run='r', region_run='g', sgis_run='s', building_run='b', road_csv='storage/raw/cctv.csv')
    with pytest.raises(ValueError, match='EXCLUDED_INPUT_PATH'):
        n.normalize(tmp_path, 'admin_dong_rent_stats', params)


def test_spatial_args_paired(promotion_stub, tmp_path):
    p = tmp_path / 'storage/interim/price/rent'; p.mkdir(parents=True)
    params = dict(rent=p.relative_to(tmp_path).as_posix(), annex_run='a', building_run='b', region_run='r', sgis_run='s', spatial_run=None)
    with pytest.raises(ValueError, match='SPATIAL_AND_SGIS_RUN_PAIR_REQUIRED'):
        n.normalize(tmp_path, 'rent_parcel_link', params)

@pytest.mark.parametrize('task,leaf,method', [
    ('rent_parcel_link', 'run_rent_parcel_link', 'build_run'),
    ('regional_rent', 'run_seoul_rent_benchmarks', 'run'),
    ('admin_dong_rent_stats', 'run_seoul_admin_dong_rent_stats', 'run'),
])
def test_fixed_native_entrypoint_dispatch(monkeypatch, tmp_path, task, leaf, method):
    housing = ModuleType('data.handling')
    price = ModuleType('data.handling.price')
    module = ModuleType(f'data.handling.price.{leaf}')
    seen = []
    def invoke(*args, **kwargs):
        seen.append((args, kwargs))
        return {'status': 'PENDING_VALIDATION'}
    setattr(module, method, invoke)
    setattr(price, leaf, module)
    setattr(housing, 'price', price)
    monkeypatch.setitem(sys.modules, 'data.handling', housing)
    monkeypatch.setitem(sys.modules, 'data.handling.price', price)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    args = SimpleNamespace()
    assert n.call_native(tmp_path, task, args, 'newrun')['status'] == 'PENDING_VALIDATION'
    expected = ((args, tmp_path, 'newrun'), {}) if method == 'build_run' else ((args, 'newrun'), {'root': tmp_path})
    assert seen == [expected]


@pytest.mark.parametrize('task,pkg,leaf,keyword_root', [
    ('admin_region_master','region','run_region_master',False),
    ('admin_region_boundary','region','run_sgis_admin_mapping',True),
    ('navigation_building_link','housing','run_navigation_building_link',False),
])
def test_region_housing_entrypoint(monkeypatch,tmp_path,task,pkg,leaf,keyword_root):
    parent = ModuleType('data.handling')
    group = ModuleType(f'data.handling.{pkg}')
    mod = ModuleType(f'data.handling.{pkg}.{leaf}')
    calls = []
    def invoke(*a, **kw):
        calls.append((a,kw))
        return {'status': 'PENDING_VALIDATION'}
    mod.build_run = invoke
    setattr(group,leaf,mod)
    setattr(parent,pkg,group)
    for m in (parent,group,mod):
        monkeypatch.setitem(sys.modules,m.__name__,m)
    args = SimpleNamespace()
    n.call_native(tmp_path,task,args,'newrun')
    assert calls == ([((args,'newrun'),{'root':tmp_path})] if keyword_root else [((args,tmp_path,'newrun'),{})])


def test_region_paths(promotion_stub,tmp_path):
    params = {}
    for key,(base,name) in n.PATHS['admin_region_master'].items():
        path=tmp_path/base/'run'/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'input')
        params[key]=path.relative_to(tmp_path).as_posix()
    values=n.normalize(tmp_path,'admin_region_master',params)
    assert all(isinstance(v,Path) for v in values.values())
    params['admin']=params['legal']
    with pytest.raises(ValueError,match='NATIVE_INPUT_PATH_INVALID'):
        n.normalize(tmp_path,'admin_region_master',params)


def test_housing_explicit_master_required(promotion_stub,tmp_path):
    p=tmp_path/'storage/interim/housing/run';p.mkdir(parents=True)
    params={k:p.relative_to(tmp_path).as_posix() for k in ('navigation','basic','title')}
    params['region_master_run']=''
    with pytest.raises(ValueError,match='NATIVE_PARAMETER_REQUIRED'):
        n.normalize(tmp_path,'navigation_building_link',params)


def test_changed_boundary_impacts_connected_tasks():
    cfg,old,cp=full_fixture()
    old['sources']['sgis_boundaries']={'status':'OBSERVED','snapshots':{'a'*64:['old']}}
    cp['observation_sha256']=planner.digest(old)
    cur=deepcopy(old)
    cur['sources']['sgis_boundaries']['snapshots']['b'*64]=['new']
    rows=n.inventory(cfg,old,cur,cp)['tasks']
    assert rows['admin_region_boundary']['status']=='REVIEWED_LOCAL_BINDING_REQUIRED'
    assert rows['navigation_building_link']['status']=='REVIEWED_LOCAL_BINDING_REQUIRED'
    assert rows['admin_region_master']['status']=='NOT_SELECTED_NO_OBSERVED_CHANGE'
    assert rows['building_composition_age']['status']=='REVIEWED_LOCAL_BINDING_REQUIRED'


@pytest.fixture
def manifest_stub(monkeypatch, promotion_stub):
    import hashlib
    module = ModuleType('data.common.manifest')
    def entry(p, root):
        data = p.read_bytes()
        return dict(path=p.relative_to(root).as_posix(), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    module.file_entry = entry
    module.read_json = lambda p: json.loads(p.read_text())
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


def register_module(monkeypatch, full_name, **attrs):
    parts = full_name.split('.')
    for i in range(2, len(parts)+1):
        name = '.'.join(parts[:i])
        module = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, module)
        if i > 2:
            setattr(sys.modules['.'.join(parts[:i-1])], parts[i-1], module)
    for k,v in attrs.items():
        setattr(module,k,v)
    return module


def test_building_preview_dispatch(monkeypatch, tmp_path):
    seen = []
    register_module(monkeypatch, 'data.handling.housing.run_building_composition_age',
                    run_preview=lambda root, args: seen.append((root,args.run_id)) or {'status':'PREVIEW_COMPLETE'})
    args = SimpleNamespace(navigation_run='nav', region_run='region', sgis_run='sgis')
    assert n.call_native(tmp_path,'building_composition_age',args,'run1')['status']=='PREVIEW_COMPLETE'
    assert seen == [(tmp_path,'run1')]


def test_amenity_finalizer_dispatch(monkeypatch, promotion_stub, tmp_path):
    calls=[]
    register_module(monkeypatch,'data.integration.amenity_quality.finalize_amenity_handling',
                    run=lambda *args: calls.append(args) or {'status':'AMENITY_FINAL_HANDLING_VALIDATED'})
    args=SimpleNamespace(previous=tmp_path/'step4', classified_run=tmp_path/'step3')
    n.call_native(tmp_path,'amenity_dong_feature_quality',args,'run1')
    assert calls==[(args.previous,args.classified_run,tmp_path/'storage/.runs/native_update_artifacts/amenity_dong_feature_quality/run1')]


def test_building_draft_not_promoted(promotion_stub, tmp_path):
    plan={'affected_tasks':['building_composition_age'],'tasks':{'building_composition_age':{'status':'ADAPTER_REQUIRED'}}}
    params=dict(navigation_run='n',region_run='r',sgis_run='s')
    inputs=lambda *_: []
    binding=n.build_binding(tmp_path,plan,'building_composition_age',params,reviewer='a',reference='r',inputs=inputs)
    assert binding['service_eligible'] is False and binding['cloud_source_binding_verified'] is False
    with pytest.raises(ValueError,match='SPECIAL_ADAPTER_REPRODUCIBILITY_REVIEW_REQUIRED'):
        n.execute_binding(tmp_path,plan,binding,'new',previous_run='old',inputs=inputs,caller=lambda *_:pytest.fail('called'))


def test_amenity_hash_chain(manifest_stub,tmp_path):
    args=SimpleNamespace(previous=tmp_path/'storage/step4',classified_run=tmp_path/'storage/step3')
    args.previous.mkdir(parents=True);args.classified_run.mkdir(parents=True)
    paths={k:getattr(args,folder)/name for k,(folder,name) in n.AMENITY_FILES.items()}
    for k in ('wide','long','classified'):paths[k].write_bytes(k.encode())
    def sha(k):return manifest_stub.file_entry(paths[k],tmp_path)['sha256']
    paths['step3_report'].write_text(json.dumps({'status':'AMENITY_STEP3_CLASSIFICATION_VALIDATED','output_sha256':{paths['classified'].name:sha('classified')}}))
    paths['step4_report'].write_text(json.dumps({'status':'AMENITY_STEP4_FEATURES_VALIDATED','output_sha256':{paths[k].name:sha(k) for k in ('wide','long')},'input_sha256':{'prior_report':sha('step3_report'),'classified':sha('classified')}}))
    assert set(n.amenity_evidence(tmp_path,args))==set(paths)
    paths['classified'].write_bytes(b'changed')
    with pytest.raises(ValueError,match='AMENITY_REPORT_CHAIN_MISMATCH'):n.amenity_evidence(tmp_path,args)


def test_transit_pinned_report_and_boundary(monkeypatch,manifest_stub,tmp_path):
    args=SimpleNamespace(bus_run=tmp_path/'storage/bus',subway_run=tmp_path/'storage/subway',boundary=tmp_path/'storage/boundary.parquet')
    args.bus_run.mkdir(parents=True);args.subway_run.mkdir();args.boundary.write_bytes(b'boundary')
    sha=lambda p:manifest_stub.file_entry(p,tmp_path)['sha256']
    pins={}
    for kind,names in n.TRANSIT_FILES.items():
        folder=getattr(args,kind+'_run'); files={}
        for name in names:
            p=folder/name;p.write_bytes(name.encode());files[name]=sha(p)
        report=folder/'report.json';report.write_text(json.dumps({'status':'VALIDATED','output_sha256':files,'input_sha256':{'boundary':sha(args.boundary)}}))
        pins[kind]=(report.name,sha(report),'VALIDATED')
    register_module(monkeypatch,'data.integration.transit_quality.gtfs.build_transit_service_bundle',REPORTS=pins)
    entries,_=n.transit_evidence(tmp_path,args)
    assert len(entries)==12
    assert all(not any(x in e['path'] for x in ('gtfs','cctv','emergency_bells')) for e in entries.values())
    args.boundary.write_bytes(b'different')
    with pytest.raises(ValueError,match='TRANSIT_BOUNDARY_HASH_MISMATCH'):n.transit_evidence(tmp_path,args)
    (args.bus_run/'report.json').write_text('{}')
    with pytest.raises(ValueError,match='TRANSIT_UNREVIEWED_INVENTORY_EDITION'):n.transit_evidence(tmp_path,args)


@pytest.mark.parametrize('path',['storage/gtfs/run','storage/security_lights/run','storage/street_lights/run'])
def test_special_excluded_input_paths(promotion_stub,tmp_path,path):
    with pytest.raises(ValueError,match='EXCLUDED_INPUT_PATH'):
        n.normalize(tmp_path,'amenity_dong_feature_quality',dict(previous=path,classified_run=path))


def test_transit_dispatch_never_calls_gtfs_bundle(monkeypatch,promotion_stub,tmp_path):
    calls=[]
    monkeypatch.setattr(n,'execute_transit',lambda *a:calls.append(a) or {'status':'FACILITY_ONLY_LOCAL_VALIDATED'})
    args=SimpleNamespace()
    n.call_native(tmp_path,'transit_facility_features',args,'run1')
    assert calls==[(tmp_path,args,tmp_path/'storage/.runs/native_update_artifacts/transit_facility_features/run1')]


def test_safety_snapshot_affected_but_not_executable():
    cfg, old, cp = full_fixture()
    old['sources']['crime_stats'] = {'status':'OBSERVED','snapshots':{'a'*64:['old']}}
    cp['observation_sha256'] = planner.digest(old)
    current = deepcopy(old)
    current['sources']['crime_stats']['snapshots']['c'*64] = ['new']
    rows = n.inventory(cfg, old, current, cp)['tasks']
    assert rows['crime_district_reference']['mode'] == 'LOCAL_SNAPSHOT'
    assert rows['crime_district_reference']['status'] == 'BLOCKED_FRESH_RECOMPUTE_REQUIRED'
    with pytest.raises(ValueError, match='NATIVE_ADAPTER_REQUIRED'):
        n.selection({'affected_tasks':['crime_district_reference']}, 'crime_district_reference')


@pytest.fixture
def safety_fixture(manifest_stub, tmp_path):
    from data.pipelines import safety_snapshot_adapters as s
    root = tmp_path
    folder = root/'storage/.runs/safety_handling/run1'
    folder.mkdir(parents=True)
    data = {}
    def add(path, cols):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(path.name.encode())
        data[path.name] = cols
        return manifest_stub.file_entry(path, root)
    ids = [f'11{i:08d}' for i in range(427)]
    base = root/'storage/processed/.staging/region_master/runs'
    geo = [add(base/rid/name, {'admin_dong_id':ids.copy()}) for rid,name in zip(('master','boundary'),s.GEOGRAPHY)]
    refs=[]
    for task,name in s.SNAPSHOT_TASKS.items():
        cols = ({'admin_dong_id':ids.copy(), **{c:[1]*427 for c in s.COUNT_COLS}}
                if task=='safety_aggregate_features' else {'record_id':['a','b'],'admin_dong_id':[None,None], 'service_eligible':[False,False]})
        refs.append(add(folder/name,cols))
    raw = {'path':'storage/raw/cctv/NOT_PRESENT.csv','bytes':100,'sha256':'a'*64}
    doc = {'dataset_id':'safety_reference_candidate','run_id':'run1','status':'PREVIEW_COMPLETE',
           'service_eligible':False,'excluded_datasets':sorted(s.LIGHTS),'inputs':[*geo,raw], 'outputs':refs}
    manifest=folder/'manifest.json'
    def save():manifest.write_text(json.dumps(doc))
    save()
    calls=[]
    def reader(path):
        calls.append(path.name)
        return data[path.name]
    return SimpleNamespace(root=root, folder=folder, data=data, doc=doc, save=save, calls=calls, reader=reader, module=s)


def test_safety_snapshot_only_checks_selected_refs(safety_fixture):
    f=safety_fixture
    result=f.module.inspect_snapshot(f.root,'run1',reader=f.reader)
    assert len(result['results'])==4 and len(f.calls)==6
    assert result['results']['safety_aggregate_features']['rows']==427
    assert not result['raw_inputs_read'] and not result['full_ancestral_verification']
    assert not result['service_eligible'] and result['processors_executed']==0
    assert all(not x['fresh_source_binding_verified'] for x in result['results'].values())


@pytest.mark.parametrize('path',['storage/raw/security_lights.csv','storage/raw/street_lights.csv','storage/raw/gtfs.zip'])
def test_safety_excluded_inputs_fail_closed(safety_fixture,path):
    f=safety_fixture
    f.doc['inputs'].append({'path':path,'bytes':1,'sha256':'a'*64});f.save()
    with pytest.raises(ValueError,match='SAFETY_EXCLUDED_DATASET'):
        f.module.inspect_snapshot(f.root,'run1',reader=f.reader)
    assert not f.calls


def test_safety_snapshot_tampered_file(safety_fixture):
    f=safety_fixture
    (f.folder/'crime_city_reference.parquet').write_bytes(b'tampered')
    with pytest.raises(ValueError):f.module.inspect_snapshot(f.root,'run1',reader=f.reader)
    assert not f.calls


def test_safety_snapshot_dong_domain_mismatch(safety_fixture):
    f=safety_fixture
    f.data['admin_region_boundary.parquet']['admin_dong_id'][-1]='1199999999'
    with pytest.raises(ValueError,match='SAFETY_BOUNDARY_MASTER_MISMATCH'):
        f.module.inspect_snapshot(f.root,'run1',reader=f.reader)


def test_safety_snapshot_no_dong_crime_score(safety_fixture):
    f=safety_fixture
    f.data['crime_district_reference.parquet']['safety_score']=[1,None]
    with pytest.raises(ValueError,match='SAFETY_UNVERIFIED_DONG_OR_SCORE'):
        f.module.inspect_snapshot(f.root,'run1',reader=f.reader)


def test_safety_snapshot_invalid_counts(safety_fixture):
    f=safety_fixture
    f.data['safety_dong_features_candidate.parquet']['cctv_observed_record_count'][0]=-1
    with pytest.raises(ValueError,match='SAFETY_AGGREGATE_COUNT_INVALID'):
        f.module.inspect_snapshot(f.root,'run1',reader=f.reader)


def test_safety_snapshot_wrong_manifest_status(safety_fixture):
    f=safety_fixture
    f.doc['service_eligible']=True;f.save()
    with pytest.raises(ValueError,match='SAFETY_SNAPSHOT_INVALID'):
        f.module.inspect_snapshot(f.root,'run1',reader=f.reader)


def test_safety_snapshot_duplicate_keys(safety_fixture):
    f=safety_fixture
    f.data['police_district_reference.parquet']['record_id']=['a','a']
    with pytest.raises(ValueError,match='SAFETY_REFERENCE_KEY_INVALID'):
        f.module.inspect_snapshot(f.root,'run1',reader=f.reader)
