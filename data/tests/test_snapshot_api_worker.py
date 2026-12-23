import csv
import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from data.pipelines import snapshot_api_worker as api
from data.pipelines import run_snapshot_collectors as snapshots
from data.pipelines import run_collection_batch as batch

REFERENCE = date(2026, 12, 22)


def make_manifest(folder, name, paths, metadata):
    manifest = dict(dataset_id=name, status='success', files=[api.entry(p) for p in paths], **metadata)
    api.write_json(folder/'manifest.json', manifest)
    return manifest


@pytest.mark.parametrize('reference,expected', [
    (REFERENCE, ['202609','202610','202611']),
    (date(2027,1,1), ['202610','202611','202612']),
    (date(2027,2,1), ['202611','202612','202701']),
])
def test_completed_months(reference,expected):
    assert api.months(reference)==expected
    assert len(set(api.SEOUL))==25


@pytest.mark.parametrize('endpoint',api.CULTURE)
def test_culture_single_endpoint(tmp_path,endpoint):
    def collect(e, rows, stats):
        assert e==endpoint
        rows.append({'seq':'1','culName':'sample'})
        stats.update(api_total_count=1,pages_collected=1,complete=True)
    m=SimpleNamespace(collect_facilities=Mock(side_effect=collect), SESSION=Mock())
    files, metadata=api.collect_culture(m,endpoint,tmp_path)
    mp=tmp_path/'manifest.json'
    make_manifest(tmp_path,'culture_'+endpoint,files,metadata)
    assert snapshots.validate_api_outputs('culture_'+endpoint,tmp_path,REFERENCE)==(files,mp)
    m.collect_facilities.assert_called_once()
    m.SESSION.close.assert_called_once()
    assert m.TEST_MODE is False


@pytest.mark.parametrize('stats', [dict(complete=False, api_total_count=1),dict(complete=True,api_total_count=2)])
def test_culture_incomplete(tmp_path,stats):
    def collect(e, rows, values):
        rows.append({'seq':'1'});values.update(stats)
    m=SimpleNamespace(collect_facilities=collect,SESSION=Mock())
    with pytest.raises(ValueError, match='CULTURE_INCOMPLETE'):
        api.collect_culture(m,'museum',tmp_path)
    assert list(tmp_path.iterdir())==[]


def rent_mock(service):
    def partition(client, month, district, selected, page_size):
        assert selected==service and page_size==500
        if district != '11110':
            return []
        return [dict(sggCd=district,dealYear=month[:4],dealMonth=month[4:],extra='raw')]
    fields=('sggCd','dealYear','dealMonth')
    return SimpleNamespace(Client=Mock(),collect_partition=Mock(side_effect=partition),FIELDS=fields,
                           HEADER=('계약년월','LAWD_CD','주택유형',*fields,'기타필드_JSON'),
                           SERVICES={'Apt':'아파트','RH':'연립·다세대','SH':'단독·다가구','Offi':'오피스텔'})


@pytest.mark.parametrize('service',api.RTMS)
def test_rent_75_partitions(tmp_path,monkeypatch,service):
    monkeypatch.setenv('MOLIT_API_KEY','mock-only')
    m=rent_mock(service)
    files,metadata=api.collect_rent(m,service,tmp_path,REFERENCE)
    make_manifest(tmp_path,'rtms_'+service,files,metadata)
    assert m.collect_partition.call_count==75
    assert len({(c.args[1],c.args[2]) for c in m.collect_partition.call_args_list})==75
    assert snapshots.validate_api_outputs('rtms_'+service,tmp_path,REFERENCE)[0]==files
    m.Client.assert_called_once_with('mock-only',1000)


@pytest.mark.parametrize('failure', ['partition','count','checksum','foreign','partial'])
def test_invalid_rent_manifest(tmp_path,monkeypatch,failure):
    monkeypatch.setenv('MOLIT_API_KEY','mock-only')
    files,metadata=api.collect_rent(rent_mock('Apt'),'Apt',tmp_path,REFERENCE)
    m=make_manifest(tmp_path,'rtms_Apt',files,metadata)
    if failure=='partition':
        del m['partitions']['202609']['11140']
    elif failure=='count':
        m['partitions']['202609']['11110']=0
    elif failure=='partial':
        m['status']='partial'
    else:
        path=files[0]
        path.write_text(path.read_text(encoding='utf-8-sig').replace('11110','28110'),encoding='utf-8-sig')
        if failure=='foreign':
            m['files'][0]=api.entry(path)
    api.write_json(tmp_path/'manifest.json',m)
    with pytest.raises(ValueError):
        snapshots.validate_api_outputs('rtms_Apt',tmp_path,REFERENCE)


def test_new_registry_plan():
    rows=snapshots.load_sources()
    assert len(rows)==15
    for n in snapshots.API_DATASETS:
        rows[n].update(storage_policy='review_required',approval_ref=None)
    p={r['dataset_id']:r for r in batch.plan({}, {}, [], {},rows)}
    assert all(p[n]['status']=='APPROVAL_REQUIRED' for n in snapshots.API_DATASETS)
    assert p['rtms_Apt']['cadence']=='rolling_three_completed_months'
    assert len([r for r in p.values() if r['status']=='ADAPTER_REQUIRED'])==0


def test_culture_checksum_rejected(tmp_path):
    p=tmp_path/'museum.json'
    api.write_json(p,[{'seq':'1'}])
    make_manifest(tmp_path,'culture_museum',[p],dict(scope='national',total_count=1,pages=1))
    api.write_json(p,[{'seq':'2'}])
    with pytest.raises(ValueError,match='API_FILE_SET_MISMATCH'):
        snapshots.validate_api_outputs('culture_museum',tmp_path,REFERENCE)


def test_rent_abort_no_success_manifest(tmp_path,monkeypatch):
    monkeypatch.setenv('MOLIT_API_KEY','mock-only')
    m=rent_mock('Apt')
    m.collect_partition.side_effect=RuntimeError('API failure')
    with pytest.raises(RuntimeError):
        api.collect_rent(m,'Apt',tmp_path,REFERENCE)
    assert not (tmp_path/'manifest.json').exists()


@pytest.mark.parametrize('requested', [[], ['202511','202511'], ['202612'], ['202701'], ['202513'], ['20261'], ['abc']])
def test_historical_invalid(requested):
    with pytest.raises(ValueError, match='INVALID_HISTORICAL_MONTHS'):
        api.selected_months(REFERENCE, requested)


def test_historical_exact_months(tmp_path, monkeypatch):
    monkeypatch.setenv('MOLIT_API_KEY', 'mock-only')
    requested = ['202609','202511','202603']
    m = rent_mock('Apt')
    paths, metadata = api.collect_rent(m, 'Apt', tmp_path, REFERENCE, requested)
    assert sorted(metadata['partitions']) == sorted(requested)
    assert {c.args[1] for c in m.collect_partition.call_args_list} == set(requested)
    assert m.collect_partition.call_count == 75
    m.Client.assert_called_once_with('mock-only',1000)
    make_manifest(tmp_path, 'rtms_Apt', paths, metadata)
    assert snapshots.validate_api_outputs('rtms_Apt', tmp_path, REFERENCE, requested)[0] == paths
    with pytest.raises(ValueError):
        snapshots.validate_api_outputs('rtms_Apt', tmp_path, REFERENCE)


def test_historical_publish(tmp_path, monkeypatch):
    monkeypatch.setenv('MOLIT_API_KEY','mock-only')
    requested = ['202511','202601']
    paths, metadata = api.collect_rent(rent_mock('RH'),'RH',tmp_path,REFERENCE,requested)
    make_manifest(tmp_path,'rtms_RH',paths,metadata)
    mp=tmp_path/'manifest.json'
    script=tmp_path/'collector.py'; script.write_text('pass')
    (tmp_path/'snapshot_api_worker.py').write_text('pass')
    row={**snapshots.load_sources()['rtms_RH'],'storage_policy':'allowed','approval_ref':'test only'}
    s=Mock()
    with pytest.raises(ValueError, match='INVALID_HISTORICAL_PUBLISH'):
        snapshots.publish(s,row,paths,mp,script,tmp_path,['202512'])
    s.put.assert_not_called()
    snapshots.publish(s,row,paths,mp,script,tmp_path,requested)
    manifest=json.loads((tmp_path/'publish_manifest.json').read_text())
    assert manifest['mode']=='historical_backfill'
    assert manifest['requested_months']==requested
    assert manifest['scope']=='seoul' and manifest['service_eligible'] is False


def test_historical_rejected_for_culture(tmp_path):
    with pytest.raises(ValueError,match='MONTHS_ONLY_FOR_RTMS'):
        snapshots.collect({'id':'culture_museum'},tmp_path,['202511'])
    with pytest.raises(ValueError,match='MONTHS_ONLY_FOR_RTMS'):
        snapshots.validate_api_outputs('culture_museum',tmp_path,REFERENCE,['202511'])


@pytest.mark.parametrize('kind,message,reason,code', [
    ('DailyLimit','공식 API가 아파트의 일일 호출 한도 초과(22)를 반환했습니다.','UPSTREAM_DAILY_LIMIT','22'),
    ('DailyLimit','아파트의 이번 실행 호출 상한에 도달했습니다.','LOCAL_DAILY_LIMIT',None),
    ('CollectionError','공식 API가 요청을 처리하지 못했습니다(30).','UPSTREAM_API_ERROR','30'),
    ('CollectionError','응답에서 페이지 정보를 확인할 수 없습니다.','PAGE_METADATA_MISMATCH',None),
    ('RetryableError','공식 API의 일시적 오류가 반복되었습니다(HTTP 503).','UPSTREAM_RETRY_EXHAUSTED','HTTP 503'),
    ('CollectionError','secret-key https://example.test?serviceKey=secret-key','UNCLASSIFIED',None),
])
def test_safe_worker_failure(kind,message,reason,code):
    exc = type(kind,(Exception,),{})(message)
    record=api.classify_failure(exc,{'stage':'RTMS_PARTITION','month':'202511','district':'11110'})
    assert record['reason']==reason and record.get('api_code')==code
    text=api.format_failure(record)
    assert 'month=202511' in text and 'district=11110' in text
    assert 'secret-key' not in text and 'https://' not in text


def test_invalid_worker_diagnostic():
    assert api.format_failure({'error_type':'token-secret','reason':'UNCLASSIFIED','stage':'SETUP'})=='WORKER_DIAGNOSTIC_UNAVAILABLE'
    record={'error_type':'CollectionError','reason':'UNCLASSIFIED','stage':'SETUP','api_code':'secret','district':'secret','month':'secret'}
    assert 'secret' not in api.format_failure(record)


def test_worker_reports_failed_partition(tmp_path,monkeypatch):
    monkeypatch.setenv('MOLIT_API_KEY','test-only')
    source=tmp_path/'collector.py'
    source.write_text('''class CollectionError(Exception): pass
class Client:
    def __init__(self,*a): pass
HEADER=('header',)
FIELDS=()
SERVICES={'Apt':'Apt'}
def collect_partition(*args):
    raise CollectionError('secret should not be printed')
''',encoding='utf-8')
    out=tmp_path/'api_output'
    assert api.main(['rtms_Apt',str(source),str(out),'2026-12-22','202511'])==1
    record=json.loads((tmp_path/'worker_failure.json').read_text())
    assert record=={'error_type':'CollectionError','reason':'UNCLASSIFIED','stage':'RTMS_PARTITION','month':'202511','district':'11110'}
    assert not (out/'manifest.json').exists()


def test_parent_preserves_redacted_worker_diagnostic(tmp_path,monkeypatch,capsys):
    import subprocess
    root=tmp_path/'repo'
    collector=root/'data/collection/collect_molit_rent.py'
    collector.parent.mkdir(parents=True)
    collector.write_text('''class CollectionError(Exception): pass
class Client:
    def __init__(self,*a): pass
HEADER=('header',)
FIELDS=()
SERVICES={'Apt':'Apt'}
def collect_partition(*args):
    raise CollectionError('secret-token https://example.test')
''',encoding='utf-8')
    common=root/'data/common';common.mkdir()
    for name in ('manifest.py','redaction.py'):
        (common/name).write_text('',encoding='utf-8')
    monkeypatch.setattr(snapshots.raw,'ROOT',root)
    monkeypatch.setenv('MOLIT_API_KEY','secret-token')
    work=tmp_path/'work';work.mkdir()
    row=snapshots.load_sources()['rtms_Apt']
    with pytest.raises(subprocess.CalledProcessError):
        snapshots.collect(row,work,['202511'])
    err=capsys.readouterr().err
    assert 'WORKER FAILED:' in err and 'month=202511' in err and 'district=11110' in err
    assert 'secret-token' not in err and 'https://' not in err
    assert not (work/'api_output/manifest.json').exists()
