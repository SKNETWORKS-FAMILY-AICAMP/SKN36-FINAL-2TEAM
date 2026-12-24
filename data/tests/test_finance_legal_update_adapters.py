from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from data.pipelines import finance_legal_local_adapters as fl
from data.pipelines import finance_legal_candidate_references as refs
from data.pipelines import native_update_adapters as n
from data.pipelines import plan_update_batch as planner
from test_native_update_adapters import full_fixture, manifest_stub, promotion_stub


def test_finance_legal_inventory_change():
    cfg, old, cp = full_fixture()
    for source in ('brokerage_laws', 'rental_laws', 'legal_conversion_articles'):
        old['sources'][source] = {'status':'OBSERVED','snapshots':{'a'*64:['old']}}
    cp['observation_sha256'] = planner.digest(old)
    cur = deepcopy(old)
    for source in ('brokerage_laws', 'rental_laws', 'legal_conversion_articles'):
        cur['sources'][source]['snapshots']['b'*64] = ['new']
    rows = n.inventory(cfg, old, cur, cp)['tasks']
    for task in fl.TASKS:
        assert rows[task]['mode'] == 'NATIVE_LOCAL'
        assert rows[task]['status'] == 'REVIEWED_LOCAL_BINDING_REQUIRED'
    for task in refs.REFERENCE_TASKS:
        assert rows[task]['mode'] == 'S3_CANDIDATE_REFERENCE'
        assert rows[task]['status'] == 'BLOCKED_FRESH_RECOMPUTE_REQUIRED'
        with pytest.raises(ValueError, match='NATIVE_ADAPTER_REQUIRED'):
            n.selection({'affected_tasks':[task]}, task)


def create(root, rel, content='test'):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding='utf-8')
    return p


def test_brokerage_explicit_input_paths(manifest_stub, tmp_path):
    task = 'brokerage_fee_rules'
    paths = {name: create(tmp_path, 'storage/raw/legal/' + filename).relative_to(tmp_path).as_posix()
             for name, filename in [('laws','brokerage_laws.json'), ('tables','brokerage_tables.json')]}
    for name in fl.TASKS[task]:
        create(tmp_path, name)
    args = SimpleNamespace(**n.normalize(tmp_path, task, paths))
    assert len(fl.inputs(tmp_path, task, args)) == 5
    with pytest.raises(ValueError, match='NATIVE_INPUT_PATH_INVALID'):
        n.normalize(tmp_path, task, {**paths,'tables': paths['laws']})


def test_native_rental_manifest_binding(manifest_stub, tmp_path):
    task = 'rental_law_snapshot'
    raw = create(tmp_path, 'storage/raw/legal/rental_laws/runs/edition/rental_laws.json', '[]')
    meta = {'dataset_id':'rental_laws','run_id':'edition','status':'success','reference_date':'2026-12-18','files':[manifest_stub.file_entry(raw,tmp_path)]}
    create(tmp_path, (raw.parent/'manifest.json').relative_to(tmp_path), json.dumps(meta))
    for name in fl.TASKS[task]:
        create(tmp_path, name)
    args = SimpleNamespace(source_folder=raw.parent)
    assert len(fl.inputs(tmp_path, task, args)) == len(fl.TASKS[task])+2
    raw.write_text('[1]')
    with pytest.raises(ValueError, match='RENTAL_LAW_NATIVE_INPUT_MISMATCH'):
        fl.inputs(tmp_path, task, args)


def test_rental_output_lineage(tmp_path):
    digest = 'a'*64
    records = [{'handled_record_id':'article','input_record_id':'original','record_id':'original','source_version':digest,
                'record_type':'article','handling_quality_status':'WARNING','service_eligible':False}]
    nodes = [{'handled_record_id':'node','article_id':'article','input_record_id':'original','handling_quality_status':'WARNING','service_eligible':False}]
    for name, rows in [('law_records.jsonl',records),('law_article_nodes.jsonl',nodes)]:
        create(tmp_path, name, '\n'.join(map(json.dumps,rows)))
    evidence = [{'path':'rental_laws.json','sha256':digest}]
    assert fl.validate_rows('rental_law_snapshot', tmp_path, evidence) == {'law_records.jsonl':1,'law_article_nodes.jsonl':1}
    nodes[0]['article_id']='bad'
    create(tmp_path,'law_article_nodes.jsonl',json.dumps(nodes[0]))
    with pytest.raises(ValueError,match='RENTAL_LAW_NODE_LINEAGE_INVALID'):
        fl.validate_rows('rental_law_snapshot', tmp_path, evidence)


def test_brokerage_lineage_and_approval(tmp_path, monkeypatch):
    row = {'handled_record_id':'a','record_id':'b','input_record_id':'b','source_version':'a'*64,
           'legal_reference_status':'UNVERIFIED','legal_reference_candidate_ids':['c'],'handling_quality_status':'WARNING'}
    monkeypatch.setattr(fl,'read_rows',lambda _: [row])
    evidence = [{'path':'brokerage_tables.json','sha256':'a'*64}]
    assert fl.validate_rows('brokerage_fee_rules',tmp_path,evidence) == {'brokerage_fee_rules.parquet':1}
    row['service_eligible']=True
    with pytest.raises(ValueError,match='FINANCE_LEGAL_OUTPUT_QUALITY_INVALID'):
        fl.validate_rows('brokerage_fee_rules',tmp_path,evidence)


def keys():
    return [f'processed/candidates/{domain}/{task}/runs/20261222T000000Z_'+'a'*32+'/manifest.json' for task,domain in refs.REFERENCE_TASKS.items()]


def test_ref_selection_rejects_missing_and_duplicate():
    assert set(refs.select(keys())) == set(refs.REFERENCE_TASKS)
    for bad in (keys()[:1],keys()+keys()[:1]):
        with pytest.raises(ValueError,match='CANDIDATE_NOT_UNIQUE'):
            refs.select(bad)


def verify(key):
    _,_,domain,task,*_ = key.split('/')
    return dict(dataset_id=task,domain=domain,processed_manifest_key=key,storage_status='EXISTING_CANDIDATE_VERIFIED',
                service_eligible=False,source_approval_revalidated=False,service_approval_revalidated=False,
                files=[{'key':key.rsplit('/runs/',1)[0]+'/objects/'+'b'*64+'/'+task+'.jsonl'}])


def test_ref_inspect_no_fresh_binding():
    result=refs.inspect(keys(),verify)
    assert len(result)==2 and all(r['service_eligible'] is False and r['fresh_source_binding_verified'] is False for r in result.values())


def test_ref_inspect_blocks_wrong_status():
    with pytest.raises(ValueError,match='CANDIDATE_BLOCKED'):
        refs.inspect(keys(),lambda key:{**verify(key),'service_eligible':True})


def test_replay_isolated_and_receipt(tmp_path, manifest_stub, monkeypatch):
    task='brokerage_fee_rules'
    laws=create(tmp_path,'storage/raw/legal/brokerage_laws.json','[]')
    tables=create(tmp_path,'storage/raw/legal/brokerage_tables.json','[]')
    for name in fl.TASKS[task]:
        create(tmp_path,name,'# test stub')
    args=SimpleNamespace(laws=laws,tables=tables)
    manifest_stub.write_json_atomic=lambda p,d:p.write_text(json.dumps(d))
    calls=[]
    def invoke(repo,module,*args,**kwargs):
        calls.append(module)
        assert repo.parent.parent == tmp_path / 'storage/.runs'
        assert (repo/'data/storage/raw/legal/brokerage_laws.json').read_bytes()==laws.read_bytes()
        if module.endswith('handle_brokerage_fee'):
            create(repo/'data','storage/processed/.staging/finance_legal/brokerage_fee_rules.parquet','mock parquet')
    monkeypatch.setattr(fl,'invoke',invoke)
    monkeypatch.setattr(fl,'validate_rows',lambda *_:{'brokerage_fee_rules.parquet':1})
    out=n.special_folder(tmp_path,task,'run1')
    assert fl.run(tmp_path,task,args,'run1',out)['status']==fl.STATUS
    assert len(calls)==3 and not (tmp_path/'storage/processed/.staging/finance_legal').exists()
    assert not list((tmp_path / 'storage/.runs').glob('fl-*'))
    result=fl.validate(tmp_path,task,'run1',out,fl.inputs(tmp_path,task,args))
    assert result['service_eligible'] is False
    (out/'brokerage_fee_rules.parquet').write_text('changed')
    with pytest.raises(ValueError,match='digest mismatch'):
        fl.validate(tmp_path,task,'run1',out,fl.inputs(tmp_path,task,args))
