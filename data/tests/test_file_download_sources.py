import json
import zipfile
from datetime import date
from unittest.mock import Mock

import pytest

from data.pipelines import run_file_downloads as core
from data.pipelines import file_download_sources as extra


def row(name):
    return core.load_sources()[name]


def test_new_registry_and_pending():
    assert len(core.PHASE4)==7
    rows=core.load_sources()
    assert core.PHASE4 <= rows.keys()
    assert len([r for r in rows.values() if r['adapter']=='catalog'])==3
    raw=json.loads(core.REGISTRY.read_text(encoding='utf-8-sig'))
    assert {'youth_life_survey','household_income_expenditure_survey'} <= {r['id'] for r in raw['pending']}


def test_external_host_mismatch(tmp_path):
    raw=json.loads(core.REGISTRY.read_text(encoding='utf-8-sig'))
    next(r for r in raw['datasets'] if r['id']=='subway_stations')['page']='https://www.data.go.kr/data/1/fileData.do'
    p=tmp_path/'config.json'; p.write_text(json.dumps(raw))
    with pytest.raises(ValueError,match='Unapproved HTTPS'): core.load_sources(p)


@pytest.mark.parametrize('name,filename,header',[
    ('legal_dong_codes','국토교통부_전국 법정동_20260630.csv','법정동코드,시도명,시군구명,읍면동명'),
    ('police_station_addresses','경찰청_전국 지구대 파출소 주소 현황_20251231.csv','시도청,경찰서,관서명,구분,주소'),
])
def test_csv_new_sources(tmp_path,name,filename,header):
    r=row(name)
    p=tmp_path/core.safe_name(filename,r)
    p.write_text(header+'\n'+(','.join('1' for _ in header.split(','))+'\n')*6,encoding='cp949')
    assert core.inspect_file(p,r)['sample_rows']==5


@pytest.mark.parametrize('name,filename',[
    ('seoul_subway_coordinates','컬럼정의.csv'),
    ('subway_stations','컬럼정의.xlsx'),
    ('administrative_code_bundle','jscode20261026(말소코드포함).zip'),
])
def test_unrelated_files_rejected(name,filename):
    with pytest.raises(ValueError): core.safe_name(filename,row(name))


def test_latest_by_version_not_post_order():
    found=[('older post','jscode20261026.zip'),('later post','jscode20261023.zip'),('future','jscode20270101.zip')]
    assert extra.select_kik(found,'20261026',date(2026,12,22))==found[0]


def test_kik_prevents_downgrade():
    with pytest.raises(ValueError,match='KIK_NO_CURRENT_ARCHIVE'):
        extra.select_kik([('old','jscode20260701.zip')],'20261026',date(2026,12,22))


def test_kik_rejects_ambiguous_latest():
    with pytest.raises(ValueError,match='KIK_AMBIGUOUS_ARCHIVE'):
        extra.select_kik([('one','jscode20261026.zip'),('two','jscode20261026.zip')],'20261026',date(2026,12,22))


@pytest.mark.parametrize('different',[False,True])
def test_kik_member_versions(tmp_path,different):
    r=row('administrative_code_bundle'); p=tmp_path/'jscode20261026.zip'
    with zipfile.ZipFile(p,'w') as z:
        for stem in ('KiKcd_H','KiKcd_B','KiKmix'):
            suffix='20261023' if different and stem=='KiKmix' else '20261026'
            z.writestr(stem+'.'+suffix+'.txt','fixture')
    assert core.inspect_file(p,r)['archive_crc']=='PASS'
    if different:
        with pytest.raises(ValueError,match='KIK_MEMBER_VERSION_MISMATCH'): extra.validate_kik(p,r)
    else:
        assert extra.validate_kik(p,r)['source_version']=='20261026'


def test_building_active_only():
    text='폐쇄말소대장\n표제부 (2026년 12월)\n건축물대장\n총괄표제부 (2026년 11월)\n건축물대장\n표제부 (2026년 10월)\n건축물대장\n표제부 (2026년 11월)'
    assert extra.catalog_versions(text,'표제부')==['2026-11','2026-10']


def test_catalog_cannot_collect(monkeypatch,tmp_path):
    r={**row('building_basic'),'storage_policy':'allowed','approval_ref':'test'}
    fake=Mock(); monkeypatch.setattr(extra,'catalog_probe',fake)
    with pytest.raises(ValueError,match='CATALOG_ONLY_COLLECTION_BLOCKED'): core.run(r,'collect',tmp_path)
    fake.assert_not_called()


def test_catalog_does_not_claim_sample(monkeypatch,tmp_path):
    monkeypatch.setattr(extra,'catalog_probe',lambda r: {'scope':'listing only'})
    fake=Mock(); monkeypatch.setattr(core,'publish',fake)
    assert core.run(row('building_title'),'sample',tmp_path,True)[0]=='CATALOG_PASS'
    fake.assert_not_called()


@pytest.mark.parametrize('name', sorted(core.EXCLUDED))
def test_excluded_sources_cannot_run(name, monkeypatch, tmp_path):
    fake=Mock(); monkeypatch.setattr(core,'browser_file',fake)
    assert name not in core.load_sources()
    with pytest.raises(ValueError,match='PROJECT_SCOPE_EXCLUDED'):
        core.run({**row('crime_stats'),'id':name,'storage_policy':'allowed','approval_ref':'fixture'},'collect',tmp_path)
    fake.assert_not_called()


@pytest.mark.parametrize('name', ['cctv_seoul','emergency_bells_seoul'])
def test_excluded_sources_cannot_be_reregistered(name,tmp_path):
    raw=json.loads(core.REGISTRY.read_text(encoding='utf-8-sig'))
    raw['datasets'].append({**row('crime_stats'),'id':name})
    p=tmp_path/'config.json'; p.write_text(json.dumps(raw))
    with pytest.raises(ValueError,match='Unknown or duplicate dataset'): core.load_sources(p)


def test_subway_alternative_stays_separate():
    original=row('subway_stations'); alternative=row('seoul_subway_coordinates')
    assert original['adapter']=='external' and alternative['adapter']=='external'
    assert alternative['storage_policy'] in ('review_required','allowed','restricted')
    assert alternative['id'] not in core.PHASE4


def test_extended_samples_do_not_publish(monkeypatch,tmp_path):
    r=row('administrative_code_bundle'); p=tmp_path/'jscode20261026.zip'
    with zipfile.ZipFile(p,'w') as z:
        for stem in ('KiKcd_H','KiKcd_B','KiKmix'): z.writestr(stem+'.20261026','fixture')
    monkeypatch.setattr(extra,'browser_file',lambda *args:(p,{}))
    fake=Mock(); monkeypatch.setattr(core,'publish',fake)
    status,detail=core.run(r,'sample',tmp_path)
    assert status=='SAMPLE_PASS' and detail['source_version']=='20261026'
    fake.assert_not_called()


@pytest.mark.parametrize('encoding',['utf-8-sig','cp949'])
def test_tdata_zip_sample(tmp_path,encoding):
    r=row('seoul_subway_coordinates')
    p=tmp_path/core.safe_name('서울특별시_20261222_20261130.zip',r)
    with zipfile.ZipFile(p,'w') as z:
        z.writestr('station.csv',('역한글명칭,호선명칭,환승역X좌표,환승역Y좌표\n'+'서울역,1호선,1,2\n'*6).encode(encoding))
    assert core.inspect_file(p,r)['archive_crc']=='PASS'
    assert extra.validate_subway_archive(p,r)['sample_rows']==5


def test_tdata_latest_reference_date():
    names=['서울시_20261222_20261001.zip','서울시_20261221_20261130.zip','서울시_20270101_20261231.zip']
    assert extra.tdata_versions(names,row('seoul_subway_coordinates')['filename_regex'],date(2026,12,22))==names[1]


def test_tdata_ambiguous_versions():
    with pytest.raises(ValueError,match='TDATA_ATTACHMENT_AMBIGUOUS'):
        extra.tdata_versions(['a_20261222_20261130.zip','b_20261222_20261130.zip'],row('seoul_subway_coordinates')['filename_regex'],date(2026,12,22))


def test_tdata_reject_wrong_csv(tmp_path):
    r=row('seoul_subway_coordinates'); p=tmp_path/'서울시_20261222_20261130.zip'
    with zipfile.ZipFile(p,'w') as z:
        z.writestr('station.csv','a,b\n1,2\n')
    with pytest.raises(ValueError,match='TDATA_CSV_HEADER_MISMATCH'):
        extra.validate_subway_archive(p,r)


def test_tdata_sample_no_publish(monkeypatch,tmp_path):
    r=row('seoul_subway_coordinates'); p=tmp_path/'서울시_20261222_20261130.zip'
    with zipfile.ZipFile(p,'w') as z:
        z.writestr('station.csv','역한글명칭,호선명칭,환승역X좌표,환승역Y좌표\n서울역,1호선,1,2\n')
    monkeypatch.setattr(extra,'browser_file',lambda *args:(p,{}))
    fake=Mock(); monkeypatch.setattr(core,'publish',fake)
    assert core.run(r,'sample',tmp_path)[0]=='SAMPLE_PASS'
    fake.assert_not_called()
