import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from data.pipelines import run_local_backfill as m


def setup_row(root):
    path=root/'source.json'; path.write_text('[{"x":1}]')
    row=dict(id='rental_laws',domain='legal',approval_sources=['rental_laws'],files=[dict(path=path.name,bytes=path.stat().st_size)],scope='historical',validator='metadata')
    sources={'rental_laws':dict(domain='legal',storage_policy='allowed',approval_ref='test only')}
    return row,sources


def test_actual_inventory():
    c=m.read_json(m.CONFIG)
    assert c['local_file_count']==762
    assert len(c['datasets'])==15
    assert sum(len(x['files']) for x in c['datasets'])==18
    assert all(x['id'] not in m.BLOCKED for x in c['datasets'])
    assert all('cctv' not in f['path'].lower() and 'emergency_bells' not in f['path'] for x in c['datasets'] for f in x['files'])
    sources=m.registry()
    for r in c['datasets']:
        for name in r['approval_sources']:
            assert sources[name]['domain']==r['domain']


def test_plan_and_policy(tmp_path):
    r,s=setup_row(tmp_path)
    c={'datasets':[r]}
    assert m.plan(c,tmp_path,s)[0]['status']=='READY_LOCAL'
    s['rental_laws']['storage_policy']='review_required'
    assert m.plan(c,tmp_path,s)[0]['status']=='BLOCKED'
    s['rental_laws']['storage_policy']='allowed'
    (tmp_path/'source.json').write_text('changed')
    assert m.plan(c,tmp_path,s)[0]['status']=='BLOCKED'


@pytest.mark.parametrize('path',['../secret','C:/other','a\\b','cctv/file.csv','안전비상벨.csv'])
def test_unsafe(tmp_path,path):
    with pytest.raises(ValueError):m.local_file(tmp_path,dict(path=path,bytes=1))


def test_publish(tmp_path):
    r,s=setup_row(tmp_path)
    work=tmp_path/'work';work.mkdir()
    storage=Mock(); storage.put.return_value='UPLOADED'
    key=m.publish(storage,tmp_path,r,s,work)
    manifest=json.loads((work/'manifest.json').read_text())
    assert storage.put.call_count==2 and key.endswith('/manifest.json')
    assert manifest['service_eligible'] is False
    assert manifest['scope']=='historical'
    assert manifest['files'][0]['key'].endswith('/source.json')


def test_failed_validation_no_upload(tmp_path):
    r,s=setup_row(tmp_path)
    (tmp_path/'source.json').write_text('invalid')
    r['files'][0]['bytes']=7
    work=tmp_path/'work';work.mkdir()
    storage=Mock()
    with pytest.raises(ValueError):m.publish(storage,tmp_path,r,s,work)
    storage.put.assert_not_called()


def test_partial_months(tmp_path):
    r,s=setup_row(tmp_path)
    refs=['rtms_Apt','rtms_RH','rtms_SH','rtms_Offi']
    r.update(id='molit_rent',domain='price',approval_sources=refs,available_months=['202512'],expected_months=['202511','202512'])
    s={k:dict(domain='price',storage_policy='allowed',approval_ref='test') for k in refs}
    p=m.plan({'datasets':[r]},tmp_path,s)[0]
    assert p['status']=='READY_LOCAL_PARTIAL' and p['missing_months']==['202511']
    s[refs[0]]['storage_policy']='restricted'
    assert m.plan({'datasets':[r]},tmp_path,s)[0]['status']=='BLOCKED'


def test_culture_requires_complete(tmp_path):
    p=tmp_path/'data.json';p.write_text('[{"seq":"1"}]')
    evidence=tmp_path/'summary.json'
    row=dict(id='culture_museum',validator='culture')
    summary=dict(test_mode=False,complete=True,facilities={'museum':dict(complete=True,api_total_count=1,collected_count=1,error=None)})
    evidence.write_text(json.dumps(summary))
    m.validate(row,p,{},evidence,{})
    summary['complete']=False;evidence.write_text(json.dumps(summary))
    with pytest.raises(ValueError):m.validate(row,p,{},evidence,{})


def test_secret_scan(tmp_path,monkeypatch):
    p=tmp_path/'x';p.write_bytes(b'a'*1048573+b'example-secret-key')
    monkeypatch.setenv('EXAMPLE_KEY','example-secret-key')
    with pytest.raises(ValueError,match='SECRET_IN_SOURCE'):m.check_secrets(p,['EXAMPLE_KEY'])


def test_notice_manifest(tmp_path):
    import hashlib
    items=[{'id':'1'}]
    semantic=hashlib.sha256(json.dumps(items,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    data=tmp_path/'data.json';data.write_text(json.dumps(dict(dataset_id='public_rental_notices',items=items,total_count=1,items_sha256=semantic)))
    sha,size=m.digest(data)
    manifest=tmp_path/'manifest.json'
    record=dict(status='success',dataset_id='public_rental_notices',run_id='run1',files=[dict(path='runs/run1/public_rental_notices.json',sha256=sha,bytes=size)],total_count=1,items_sha256=semantic)
    manifest.write_text(json.dumps(record))
    row=dict(id='public_rental_notices',validator='notice');entry={'path':'policy/public_rental_notices/runs/run1/public_rental_notices.json'}
    m.validate(row,data,entry,manifest,{})
    record['files'][0]['sha256']='wrong';manifest.write_text(json.dumps(record))
    with pytest.raises(ValueError):m.validate(row,data,entry,manifest,{})
