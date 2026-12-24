import json
from unittest.mock import Mock
import pytest
from data.pipelines import run_local_backfill_phase15 as m


def sample(root):
    p=root/'stops.csv';p.write_text('name,address\nexample,Seoul\n',encoding='utf-8')
    return dict(id='seoul_bus_stops',domain='transport',approval_mode='reviewed',source_url='https://example.invalid',license='unrestricted',scope='test',files=[dict(path=p.name,bytes=p.stat().st_size,format='csv',headers=['name','address'])])


def test_inventory():
    c=m.read_config()
    assert len(c['datasets'])==10
    assert sum(len(r['files']) for r in c['datasets'])==17
    assert not {r['id'] for r in c['datasets']} & m.local.BLOCKED
    assert not {r['id'] for r in c['datasets']} & {r['id'] for r in m.local.read_json(m.local.CONFIG)['datasets']}


def test_approval(tmp_path):
    r=sample(tmp_path)
    assert m.plan({'datasets':[r]},tmp_path,{},set(),'')[0]['status']=='APPROVAL_REQUIRED'
    assert m.plan({'datasets':[r]},tmp_path,{}, {r['id']}, 'test')[0]['status']=='READY_LOCAL'
    r['registry_id']='crime_stats'
    with pytest.raises(ValueError,match='SOURCE_MAPPING_MISMATCH'): m.approval(r,{}, {r['id']},'test')


def test_medical_requires_original_and_registry():
    r=next(r for r in m.read_config()['datasets'] if r['id']=='hospitals')
    s={'medical_package':dict(domain='amenities',storage_policy='allowed',approval_ref='test')}
    with pytest.raises(ValueError): m.approval(r,s,set(),'')
    assert m.approval(r,s,{'hospitals'},'original')
    s['medical_package']['storage_policy']='restricted'
    with pytest.raises(ValueError): m.approval(r,s,{'hospitals'},'original')


def test_publish(tmp_path):
    r=sample(tmp_path);work=tmp_path/'tmp';work.mkdir();storage=Mock();storage.put.return_value='UPLOADED'
    key=m.publish(storage,tmp_path,r,{}, {r['id']},'test',work)
    assert storage.put.call_count==2 and key.endswith('/manifest.json')
    data=json.loads((work/'manifest.json').read_text())
    assert data['service_eligible'] is False and data['storage_approval_refs']['local_source_confirmation']=='test'


def test_bad_second_file_no_put(tmp_path):
    r=sample(tmp_path);p=tmp_path/'bad.pdf';p.write_bytes(b'invalid')
    r['files'].append(dict(path=p.name,bytes=p.stat().st_size,format='pdf',headers=[]))
    work=tmp_path/'tmp';work.mkdir();storage=Mock()
    with pytest.raises(ValueError):m.publish(storage,tmp_path,r,{}, {r['id']},'test',work)
    storage.put.assert_not_called()


def test_registry_approval(tmp_path):
    r=next(r for r in m.read_config()['datasets'] if r['id']=='standard_contracts')
    s={'standard_contracts':dict(domain='legal',storage_policy='review_required',approval_ref=None)}
    with pytest.raises(ValueError):m.approval(r,s,set(),'')
    s['standard_contracts'].update(storage_policy='allowed',approval_ref='test')
    assert m.approval(r,s,set(),'')['standard_contracts']=='test'


def test_pbf_dispatch(tmp_path,monkeypatch):
    fake=Mock(return_value={'nodes':1,'ways':1,'relations':1})
    monkeypatch.setattr(m,'validate_pbf',fake)
    assert m.validate(tmp_path/'test.pbf',{'format':'pbf'})['nodes']==1
    fake.assert_called_once()


def test_bad_path(tmp_path):
    r=sample(tmp_path);r['files'][0]['path']='../stops.csv'
    assert m.plan({'datasets':[r]},tmp_path,{}, {r['id']},'test')[0]['status']=='BLOCKED'


def test_osm_missing_dependency(tmp_path,monkeypatch):
    r=sample(tmp_path);r['id']='osm'
    monkeypatch.setattr(m.importlib.util,'find_spec',lambda name:None)
    assert m.plan({'datasets':[r]},tmp_path,{}, {'osm'},'test')[0]['status']=='DEPENDENCY_REQUIRED'
