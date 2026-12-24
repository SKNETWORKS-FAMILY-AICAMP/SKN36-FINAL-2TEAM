import json
from unittest.mock import Mock

import pytest
from data.pipelines import run_drive_backfill as p


def row():
    return dict(id='test_source',domain='legal',kind='raw_candidate',folder='source',drive_folder_id='test',
                storage_policy='allowed',approval_ref='test fixture only',files=[dict(name='a.csv',bytes=3),dict(name='b.csv',bytes=3)])


def prepare(root):
    (root/'source').mkdir()
    for n in ('a.csv','b.csv'):
        (root/'source'/n).write_bytes(b'abc')


def test_plan():
    plan=p.load_plan()
    assert len(plan['datasets']) == 29
    assert sum(len(x['files']) for x in plan['datasets']) == 87
    assert not {x['id'] for x in plan['datasets']} & p.EXCLUDED


@pytest.mark.parametrize('change',[{'kind':'excluded'},{'storage_policy':'review_required'},{'approval_ref':None},{'id':'youth_life_survey'}, *[{'id':name} for name in sorted(p.EXCLUDED)]])
def test_approval(change):
    with pytest.raises(ValueError,match='blocked'):
        p.require_approval({**row(),**change})


def test_inventory(tmp_path):
    prepare(tmp_path)
    (tmp_path/'source'/'b.csv').write_bytes(b'wrong')
    r=p.inventory(tmp_path,dict(version=1,datasets=[row()],unresolved=[]))
    assert [f['status'] for f in r['datasets'][0]['files']]==['FOUND_SIZE_MATCH','SIZE_MISMATCH']


def test_publish(tmp_path):
    prepare(tmp_path)
    work=tmp_path/'work';work.mkdir()
    s=Mock();s.put.return_value='UPLOADED'
    p.publish(s,tmp_path,row(),work)
    m=json.loads((work/'manifest.json').read_text())
    assert s.put.call_count==3 and len(m['files'])==2
    assert m['mode']=='drive_backfill' and m['service_eligible'] is False
    assert m['files'][0]['sha256']==m['files'][1]['sha256']
    assert m['files'][0]['key'].endswith('/a.csv')


def test_partial_blocked(tmp_path):
    prepare(tmp_path)
    (tmp_path/'source'/'b.csv').unlink()
    s=Mock()
    with pytest.raises(ValueError,match='incomplete'):
        p.publish(s,tmp_path,row(),tmp_path)
    s.put.assert_not_called()


def test_failed_upload_no_manifest(tmp_path):
    prepare(tmp_path)
    work=tmp_path/'work';work.mkdir()
    s=Mock();s.put.side_effect=['UPLOADED',ValueError('bad')]
    with pytest.raises(ValueError,match='bad'):
        p.publish(s,tmp_path,row(),work)
    assert not (work/'manifest.json').exists()
    assert s.put.call_count==2


@pytest.mark.parametrize('name',['..','x/y','x\\y','C:foo',''])
def test_path_component(name):
    with pytest.raises(ValueError):p.component(name)


@pytest.mark.parametrize('name',sorted(p.EXCLUDED))
def test_excluded_dataset_cannot_be_registered(tmp_path,name):
    plan=p.load_plan(); plan['datasets'].append({**row(),'id':name})
    path=tmp_path/'plan.json'; path.write_text(json.dumps(plan))
    with pytest.raises(ValueError,match='Invalid, duplicate or restricted source'):
        p.load_plan(path)
