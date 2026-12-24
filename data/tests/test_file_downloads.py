import json
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from openpyxl import Workbook
from data.pipelines import run_file_downloads as m


def row(name):
    return m.load_sources()[name]


def test_registry():
    rows = m.load_sources()
    assert set(rows) == m.PILOTS
    assert all(r['storage_policy'] in ('allowed', 'restricted', 'review_required')
               for r in rows.values())


@pytest.mark.parametrize('url',['http://www.data.go.kr/x','https://evil.com/x','https://www.data.go.kr.evil.com/x','https://u:p@www.data.go.kr/x','https://www.data.go.kr:123/x'])
def test_url_rejected(url):
    with pytest.raises(ValueError): m.require_url(url)


@pytest.mark.parametrize('name',['../abc.csv','a\\b.csv','bad.exe','x.csv:evil'])
def test_filename_rejected(name):
    with pytest.raises(ValueError): m.safe_name(name,row('crime_stats'))


def test_latest():
    pattern=row('seoul_bus_routes')['filename_regex']
    assert m.choose_seoul(['서울시버스노선별정류소정보(20261015).xlsx','컬럼정의.xlsx','서울시버스노선별정류소정보(20261102).xlsx'],pattern)==(2,'서울시버스노선별정류소정보(20261102).xlsx')


def test_ambiguous():
    pattern=row('seoul_bus_routes')['filename_regex']
    with pytest.raises(ValueError,match='AMBIGUOUS'): m.choose_seoul(['서울시버스노선별정류소정보(20261102).xlsx']*2,pattern)


def test_csv_five(tmp_path):
    p=tmp_path/'source.csv'
    p.write_text('범죄대분류,범죄중분류,서울 종로구\n'+'a,b,3\n'*10,encoding='utf-8-sig')
    assert m.inspect_file(p,row('crime_stats'))['sample_rows']==5


def test_csv_cp949(tmp_path):
    p=tmp_path/'source.csv'
    p.write_text('정류장번호,정류장명,위도,경도\n1,서울역,37,127\n',encoding='cp949')
    assert m.inspect_file(p,row('bus_stops'))['encoding']=='cp949'


def test_csv_html(tmp_path):
    p=tmp_path/'error.csv'; p.write_text('<html>403</html>')
    with pytest.raises(ValueError): m.inspect_file(p,row('crime_stats'))


def test_xlsx(tmp_path):
    p=tmp_path/'source.xlsx'; w=Workbook(); w.active.append(['ROUTE_ID','NODE_ID'])
    for i in range(8): w.active.append([1,i])
    w.save(p)
    assert m.inspect_file(p,row('seoul_bus_routes'))['sample_rows']==5


def test_zip_expected_members(tmp_path):
    p=tmp_path/'source.zip'
    with zipfile.ZipFile(p,'w') as z:
        z.writestr('병원정보서비스.csv','a,b\n1,2'); z.writestr('약국정보서비스.csv','a,b\n1,2')
    assert m.inspect_file(p,row('medical_package'))['members']==2


def test_zip_missing_member(tmp_path):
    p=tmp_path/'source.zip'
    with zipfile.ZipFile(p,'w') as z: z.writestr('병원정보서비스.csv','a,b\n1,2')
    with pytest.raises(ValueError,match='member missing'): m.inspect_file(p,row('medical_package'))


def test_pbf_prefix():
    m.pbf_prefix(b'\x00\x00\x00\x10\x0a\x09OSMHeader'+b'0'*20)
    with pytest.raises(ValueError): m.pbf_prefix(b'<html>error</html>')


def test_sample_large_never_download(monkeypatch,tmp_path):
    fake=Mock(return_value=(None,{})); monkeypatch.setattr(m,'browser_file',fake)
    assert m.run(row('medical_package'),'sample',tmp_path)[0]=='PROBE_PASS'
    assert fake.call_args.args[-1] is False


def test_unapproved_collect_stops_before_network(monkeypatch,tmp_path):
    fake=Mock(); monkeypatch.setattr(m,'browser_file',fake)
    unapproved = {**row('crime_stats'), 'storage_policy': 'review_required', 'approval_ref': None}
    with pytest.raises(ValueError,match='STORAGE_APPROVAL_REQUIRED'):
        m.run(unapproved,'collect',tmp_path)
    fake.assert_not_called()


def test_approved_download_source_allowed():
    approved = {**row('crime_stats'), 'storage_policy': 'allowed', 'approval_ref': 'test only'}
    m.approval(approved)


def test_sample_never_publish(monkeypatch,tmp_path):
    p=tmp_path/'crime.csv'; p.write_text('범죄대분류,범죄중분류,서울 종로구\na,b,3\n',encoding='utf-8')
    monkeypatch.setattr(m,'browser_file',lambda *a:(p,{}))
    fake=Mock(); monkeypatch.setattr(m,'publish',fake)
    assert m.run(row('crime_stats'),'sample',tmp_path)[0]=='SAMPLE_PASS'
    fake.assert_not_called()


def test_range_ignoring_server_rejected(monkeypatch,tmp_path):
    response=Mock(status_code=200); response.__enter__=Mock(return_value=response); response.__exit__=Mock(return_value=False)
    monkeypatch.setattr(m.requests,'get',lambda *a,**kw:response)
    with pytest.raises(ValueError,match='DOWNLOAD_HTTP_200'): m.direct_file(row('osm'),tmp_path,False)
    response.raw.read.assert_not_called()


def response(status, headers=None, data=b''):
    r = Mock(status_code=status, headers=headers or {})
    r.__enter__ = Mock(return_value=r)
    r.__exit__ = Mock(return_value=False)
    r.raw.read.return_value = data
    return r


def test_osm_official_redirect(monkeypatch, tmp_path):
    data = b'\x00\x00\x00\x10\x0a\x09OSMHeader' + b'0'*20
    first = response(301, {'Location':'south-korea-261221.osm.pbf'})
    second = response(206, {'Content-Range':f'bytes 0-{len(data)-1}/100000'}, data)
    get = Mock(side_effect=[first,second])
    monkeypatch.setattr(m.requests,'get',get)
    path, info = m.direct_file(row('osm'),tmp_path,False)
    assert path is None and info['attachment']=='south-korea-261221.osm.pbf'
    assert info['redirect_count']==1
    assert get.call_args_list[1].args[0]=='https://download.geofabrik.de/asia/south-korea/south-korea-261221.osm.pbf'
    assert all(c.kwargs['headers']['Range']=='bytes=0-65535' and not c.kwargs['allow_redirects'] for c in get.call_args_list)
    first.raw.read.assert_not_called()


@pytest.mark.parametrize('target',['https://evil.com/asia/south-korea-261221.osm.pbf','http://download.geofabrik.de/asia/south-korea-261221.osm.pbf','/asia/japan-261221.osm.pbf','/asia/south-korea-261221.osm.pbf?x=1'])
def test_osm_bad_redirect(monkeypatch,tmp_path,target):
    get=Mock(return_value=response(301,{'Location':target})); monkeypatch.setattr(m.requests,'get',get)
    with pytest.raises(ValueError): m.direct_file(row('osm'),tmp_path,False)
    assert get.call_count==1


def test_osm_redirect_loop(monkeypatch,tmp_path):
    get=Mock(return_value=response(301,{'Location':'south-korea-latest.osm.pbf'})); monkeypatch.setattr(m.requests,'get',get)
    with pytest.raises(ValueError,match='OSM_REDIRECT_LOOP'): m.direct_file(row('osm'),tmp_path,False)
    assert get.call_count==1


def test_transient_page_retry():
    page=Mock(url=row('seoul_bus_routes')['page']); page.goto.side_effect=[Mock(status=503), Mock(status=200)]
    sleep=Mock(); m.open_public_page(page,page.url,sleep=sleep)
    assert page.goto.call_count==2; sleep.assert_called_once_with(2)


def test_page_403_no_retry():
    page=Mock(url=row('seoul_bus_routes')['page']); page.goto.return_value=Mock(status=403)
    sleep=Mock()
    with pytest.raises(ValueError,match='PAGE_HTTP_403'): m.open_public_page(page,page.url,sleep=sleep)
    assert page.goto.call_count==1; sleep.assert_not_called()


def test_filename_encoded():
    from urllib.parse import quote
    name='경찰청_범죄 발생 지역별 통계_20251231.csv'
    assert m.browser_name(quote(name),row('crime_stats'))==name
    with pytest.raises(ValueError): m.browser_name(quote('../'+name,safe=''),row('crime_stats'))


def test_header_diagnostic(tmp_path):
    p=tmp_path/'source.csv'; p.write_text('범죄대분류,secret_column\na,b\n',encoding='utf-8')
    with pytest.raises(ValueError) as exc: m.inspect_file(p,row('crime_stats'))
    info=m.failure_details(exc.value)
    assert info['reason']=='CSV_HEADER_MISMATCH'
    assert '범죄중분류' in info['missing_headers'] and 'secret_column' not in str(info)


def test_filename_diagnostic_no_untrusted_value():
    with pytest.raises(ValueError) as exc: m.safe_name('secret_token.csv',row('crime_stats'))
    info=m.failure_details(exc.value)
    assert info['reason']=='UNEXPECTED_FILENAME' and 'secret_token' not in str(info)


@pytest.mark.parametrize('dataset, filename', [
    ('crime_stats','경찰청_범죄 발생 지역별 통계_20251231.csv'),
    ('bus_stops','국토교통부_전국 버스정류장 위치정보_20261109.csv'),
])
def test_verified_drive_source_filenames(dataset,filename):
    assert m.safe_name(filename,row(dataset))==filename
    with pytest.raises(ValueError): m.safe_name('unknown_'+filename,row(dataset))


@pytest.mark.parametrize('path', [
    '/asia/south-korea-261221.osm.pbf',
    '/asia/south-korea/south-korea-261221.osm.pbf',
    '/asia/south-korea/south-korea-latest.osm.pbf',
])
def test_osm_region_paths(path):
    url = 'https://download.geofabrik.de' + path
    assert m.osm_url(url) == url


def test_osm_nested_redirect(monkeypatch, tmp_path):
    data = b'\x00\x00\x00\x10\x0a\x09OSMHeader' + b'0'*20
    first = response(301, {'Location':'/asia/south-korea/south-korea-261221.osm.pbf'})
    second = response(206, {'Content-Range':f'bytes 0-{len(data)-1}/100000'}, data)
    get = Mock(side_effect=[first,second])
    monkeypatch.setattr(m.requests, 'get', get)
    legacy = {**row('osm'), 'url':'https://download.geofabrik.de/asia/south-korea-latest.osm.pbf'}
    path, info = m.direct_file(legacy,tmp_path,False)
    assert path is None and info['sample_bytes']==len(data)
    assert get.call_args_list[1].args[0].endswith('/south-korea/south-korea-261221.osm.pbf')


def test_osm_reject_wrong_nested_region():
    with pytest.raises(m.DownloadValidationError) as exc:
        m.osm_url('https://download.geofabrik.de/asia/japan/south-korea-261221.osm.pbf')
    assert m.failure_details(exc.value)['category']=='PATH'


def test_page_navigation_timeout_then_success():
    page = Mock(url=row('seoul_bus_routes')['page'])
    page.goto.side_effect = [TimeoutError('private detail'), Mock(status=200)]
    sleep = Mock()
    m.open_public_page(page, page.url, sleep=sleep)
    assert page.goto.call_count == 2
    sleep.assert_called_once_with(2)


def test_page_navigation_timeout_diagnostic():
    page = Mock(url=row('seoul_bus_routes')['page'])
    page.goto.side_effect = TimeoutError('private detail')
    with pytest.raises(m.DownloadValidationError) as exc:
        m.open_public_page(page, page.url, sleep=Mock())
    assert page.goto.call_count == 3
    assert m.failure_details(exc.value)['reason']=='PAGE_NAVIGATION_TIMEOUT'
    assert 'private detail' not in str(m.failure_details(exc.value))
