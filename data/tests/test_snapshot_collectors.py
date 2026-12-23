import hashlib
import json
from unittest.mock import Mock

import pytest

from data.pipelines import run_snapshot_collectors as snapshots
from data.pipelines import run_collection_batch as batch
from data.pipelines.raw_storage import digest


def make_run(tmp_path, name, payload, **fields):
    base = tmp_path / 'data/storage/raw'
    domain = snapshots.SPECS[name][0]
    dataset = base / domain / name
    run = dataset / 'runs/run1'
    run.mkdir(parents=True)
    path = run / (name + '.json')
    path.write_text(json.dumps(payload), encoding='utf-8')
    sha, size = digest(path)
    root = base.parent.parent if name == 'rental_laws' else dataset
    manifest = dict(dataset_id=name, run_id='run1', status='success', files=[dict(path=path.relative_to(root).as_posix(), sha256=sha, bytes=size)], **fields)
    mp = run/'manifest.json'
    mp.write_text(json.dumps(manifest), encoding='utf-8')
    return base, path, mp


def test_law_success(tmp_path):
    base, path, mp = make_run(tmp_path, 'rental_laws', [{'law': i} for i in range(16)], expected_count=16,collected_count=16,failed_count=0)
    assert snapshots.validate_outputs('rental_laws', base) == ([path], mp)


@pytest.mark.parametrize('failure', ['partial','checksum','coverage'])
def test_law_fail(tmp_path, failure):
    base, path, mp = make_run(tmp_path,'rental_laws',[{'law':i} for i in range(15 if failure=='coverage' else 16)],expected_count=16,collected_count=16,failed_count=0)
    if failure=='partial':
        m=json.loads(mp.read_text());m['status']='partial';mp.write_text(json.dumps(m))
    elif failure=='checksum':
        path.write_text('[]')
    with pytest.raises(ValueError):
        snapshots.validate_outputs('rental_laws',base)


@pytest.mark.parametrize('items',[[],[{'notice':'1'}]])
def test_notices(tmp_path,items):
    sha=hashlib.sha256(json.dumps(items,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    payload=dict(dataset_id='public_rental_notices',items=items,total_count=len(items),items_sha256=sha)
    base,path,mp=make_run(tmp_path,'public_rental_notices',payload,total_count=len(items),items_sha256=sha)
    assert snapshots.validate_outputs('public_rental_notices',base)==([path],mp)


def test_bad_notice_digest(tmp_path):
    base,_,_=make_run(tmp_path,'public_rental_notices',dict(dataset_id='public_rental_notices',items=[{'id':1}],total_count=1,items_sha256='bad'),total_count=1,items_sha256='bad')
    with pytest.raises(ValueError,match='NOTICE_DIGEST'):
        snapshots.validate_outputs('public_rental_notices',base)


@pytest.mark.parametrize('name',['rental_documents','rental_guidelines','standard_contracts'])
def test_pdf_set(tmp_path,name):
    names=snapshots.SPECS[name][3]
    for n in names:
        (tmp_path/n).write_bytes(b'%PDF-1.7\n%%EOF\n')
    assert len(snapshots.validate_outputs(name,tmp_path)[0])==len(names)
    (tmp_path/names[0]).write_bytes(b'%PDF-1.7\n')
    with pytest.raises(ValueError,match='INVALID_PDF_EOF'):
        snapshots.validate_outputs(name,tmp_path)
    (tmp_path/names[0]).unlink()
    with pytest.raises(ValueError,match='PDF_SET_MISMATCH'):
        snapshots.validate_outputs(name,tmp_path)


def test_plan_new_adapters():
    rows=snapshots.load_sources()
    rows['rental_laws'].update(storage_policy='review_required', approval_ref=None)
    p=batch.plan({}, {}, [], {}, rows)
    indexed={r['dataset_id']:r for r in p}
    assert len(p)==20 # 17 sample entries + 1 deferred + 2 exclusions
    assert indexed['rental_laws']['status']=='APPROVAL_REQUIRED'
    assert indexed['rental_documents']['cadence']=='fixed_edition'
    rows['rental_laws'].update(storage_policy='allowed',approval_ref='test only')
    assert next(r for r in batch.plan({}, {}, [], {},rows) if r['dataset_id']=='rental_laws')['status']=='MISSING_ENV'
    assert next(r for r in batch.plan({}, {}, [], {'LAW_API_OC':'test'},rows) if r['dataset_id']=='rental_laws')['status']=='READY'


def test_publish_order(tmp_path):
    row={**snapshots.load_sources()['standard_contracts'],'storage_policy':'allowed','approval_ref':'test only'}
    files=[]
    for name in snapshots.SPECS['standard_contracts'][3]:
        path=tmp_path/name;path.write_bytes(b'%PDF-1.7\n%%EOF\n');files.append(path)
    script=tmp_path/'collector.py';script.write_text('pass')
    calls=[]
    store=Mock()
    def put(key,path,sha,size):
        calls.append((key,path.read_bytes()))
    store.put.side_effect=put
    key=snapshots.publish(store,row,files,None,script,tmp_path)
    assert len(calls)==4 and calls[-1][0]==key
    manifest=json.loads(calls[-1][1]);assert manifest['service_eligible'] is False and len(manifest['files'])==3
    store.reset_mock();row['storage_policy']='review_required'
    with pytest.raises(ValueError):
        snapshots.publish(store,row,files,None,script,tmp_path)
    store.put.assert_not_called()


def test_partial_upload_no_commit(tmp_path):
    row={**snapshots.load_sources()['rental_documents'],'storage_policy':'allowed','approval_ref':'test only'}
    files=[]
    for n in snapshots.SPECS['rental_documents'][3]:
        p=tmp_path/n;p.write_bytes(b'pdf');files.append(p)
    script=tmp_path/'collector.py';script.write_text('pass')
    store=Mock();store.put.side_effect=['UPLOADED',OSError('upload failure')]
    with pytest.raises(OSError):
        snapshots.publish(store,row,files,None,script,tmp_path)
    assert store.put.call_count==2 and all('/objects/' in c.args[0] for c in store.put.call_args_list)
