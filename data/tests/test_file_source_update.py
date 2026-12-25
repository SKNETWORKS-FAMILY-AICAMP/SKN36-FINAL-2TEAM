from copy import deepcopy
import csv
import hashlib
from types import SimpleNamespace
import zipfile

import pytest
from data.pipelines import run_file_source_update as u, plan_update_batch as p


def case():
    config = {'version': 1, 'tasks': {'task_' + n: ['raw:' + n] for n in u.SOURCES}}
    base = {'version': 1, 'scope': 'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT',
            'graph_sha256': p.digest(config), 'sources': {}}
    def raw(name, day, sha):
        domain = u.SOURCES[name][0]
        prefix = f'raw/{domain}/{name}'
        key = f'{prefix}/runs/202612{day}T000000Z_' + 'a'*32 + '/manifest.json'
        file = {'key': f'{prefix}/objects/{sha}/test.csv', 'sha256': sha, 'bytes': 12}
        return key, file, p.fingerprint([file])
    for name in u.SOURCES:
        key, _, fp = raw(name, '23', 'a'*64)
        base['sources'][name] = {'status': 'OBSERVED', 'snapshots': {fp: [key]}}
    current = deepcopy(base)
    key, ref, fp = raw('crime_stats', '24', 'b'*64)
    current['sources']['crime_stats']['snapshots'][fp] = [key]
    return config, base, current, key, ref


def test_unchanged():
    cfg, base, *_ = case()
    assert not u.plan(cfg, base, base)['ready_sources']


def test_changed_and_initial():
    cfg, base, cur, *_ = case()
    base['sources']['medical_package'] = {'status':'RAW_MISSING','snapshots':{}}
    r = u.plan(cfg, base, cur)
    assert r['ready_sources'] == ['crime_stats', 'medical_package']
    assert r['sources']['medical_package']['status'] == 'INITIAL_REVIEW_REQUIRED'
    assert not r['service_eligible'] and not r['checkpoint_advanced']


def test_missing_and_history_removed_block():
    cfg, base, cur, *_ = case()
    cur['sources']['bus_stops'] = {'status':'RAW_MISSING','snapshots':{}}
    old = next(iter(base['sources']['crime_stats']['snapshots']))
    del cur['sources']['crime_stats']['snapshots'][old]
    r = u.plan(cfg, base, cur)
    assert r['sources']['crime_stats']['status'] == 'BLOCKED'
    assert r['sources']['bus_stops']['status'] == 'BLOCKED'


def source_case(monkeypatch):
    cfg, base, cur, key, ref = case()
    selected = u.plan(cfg, base, cur)['sources']['crime_stats']
    registry = {'crime_stats': {'domain':'safety','storage_policy':'allowed','approval_ref':'reviewed',
                                 'filename_regex':r'test\.csv','format':'csv'}}
    manifest = {'dataset_id':'crime_stats','run_id':key.split('/')[-2],'status':'RAW_STORED',
                'service_eligible':False,'mode':'file_download','storage_approval_ref':'reviewed',
                'source_validation':{'bytes':12,'encoding':'utf-8-sig','sample_rows':5},'files':[ref]}
    audit = SimpleNamespace(audit_run=lambda *a:{'status':'VERIFIED'},check_ref=lambda *a,**k:None,
                            read_manifest=lambda *a:manifest)
    monkeypatch.setattr(p, 'capture_source', lambda *a:cur['sources']['crime_stats'])
    return cur, selected, registry, audit, manifest


def test_verified_file(monkeypatch):
    cur, selected, registry, audit, _ = source_case(monkeypatch)
    r = u.verify_source('crime_stats', selected, cur, registry, None, audit)
    assert r['encoding'] == 'utf-8-sig' and r['outputs']==['crime_district']


@pytest.mark.parametrize('field,value', [('mode','local_backfill'),('service_eligible',True),('storage_approval_ref','old')])
def test_invalid_manifest(monkeypatch, field, value):
    cur, selected, registry, audit, m = source_case(monkeypatch)
    m[field] = value
    with pytest.raises(ValueError, match='FILE_NATIVE_DOWNLOAD_REQUIRED'):
        u.verify_source('crime_stats', selected, cur, registry, None, audit)


def test_review_pins():
    evidence = {'raw_manifest_key':'key','raw_file':{'sha256':'a'*64}}
    review = {'raw_manifest_key':'key','raw_sha256':'a'*64,'reference_period':'2026-09',
              'reviewed_by':'reviewer','review_ref':'edition evidence','allow_initial':True}
    assert u.validate_review(review,'medical_package',evidence,initial=True)==review
    with pytest.raises(ValueError, match='FILE_INITIAL_REVIEW_REQUIRED'):
        u.validate_review(dict(review, allow_initial=False),'medical_package',evidence,initial=True)
    with pytest.raises(ValueError, match='FILE_REVIEW_SOURCE_MISMATCH'):
        u.validate_review(dict(review, raw_sha256='b'*64),'medical_package',evidence,initial=False)
    with pytest.raises(ValueError, match='FILE_REFERENCE_PERIOD_INVALID'):
        u.validate_review(dict(review, reference_period='2026-19'),'medical_package',evidence,initial=False)


def test_zip_members_only(tmp_path):
    archive = tmp_path/'medical.zip'
    with zipfile.ZipFile(archive,'w') as z:
        z.writestr('a/병원정보서비스_202609.csv','hospital')
        z.writestr('b/약국정보서비스_202609.csv','pharmacy')
        z.writestr('other.txt','not selected')
    out = u.stage_members('medical_package',archive,tmp_path/'selected')
    assert set(out)=={'hospitals','pharmacies'}
    assert out['hospitals'][0].read_text()=='hospital' and out['hospitals'][1].startswith('a/')
    assert not (tmp_path/'selected/other.txt').exists()


@pytest.mark.parametrize('names', [['../상가_서울.csv'], ['a/상가_서울.csv','b/상가_서울.csv']])
def test_zip_unsafe_or_ambiguous(tmp_path, names):
    archive = tmp_path/'stores.zip'
    with zipfile.ZipFile(archive,'w') as z:
        for name in names:z.writestr(name,'test')
    with pytest.raises(ValueError,match='FILE_ARCHIVE_MEMBER_'):
        u.stage_members('stores_package',archive,tmp_path/'selected')


def test_crime_columns(tmp_path):
    f = tmp_path/'crime.csv'
    columns = ['서울'+d if i%2 else '서울 '+d for i,d in enumerate(sorted(u.DISTRICTS))]
    with f.open('w',encoding='utf-8-sig',newline='') as out:csv.writer(out).writerow(['범죄대분류','서울',*columns])
    assert set(u.crime_columns(f,'utf-8-sig'))==set(columns)
    with f.open('w',encoding='utf-8-sig',newline='') as out:csv.writer(out).writerow(columns[:-1])
    with pytest.raises(ValueError,match='CRIME_25_DISTRICT_COLUMNS_REQUIRED'):u.crime_columns(f,'utf-8-sig')


def test_hash_check(tmp_path):
    f=tmp_path/'test.csv';f.write_bytes(b'abc')
    u.check_download(f,{'bytes':3,'sha256':hashlib.sha256(b'abc').hexdigest()})
    with pytest.raises(ValueError,match='FILE_DOWNLOAD_HASH_MISMATCH'):u.check_download(f,{'bytes':3,'sha256':'a'*64})


def test_execution_unchanged_no_calls():
    cfg, base, *_ = case()
    def forbidden(*a, **kw): raise AssertionError('should not execute')
    r=u.execute(None,cfg,base,base,None,None,None,reviews={},run='run',save=lambda _:None,verifier=forbidden,replayer=forbidden)
    assert r['status']=='NO_REVIEWED_FILE_SOURCE_READY'


def test_execution_receipt_and_recheck(tmp_path):
    cfg,base,cur,key,ref=case(); evidence={'raw_manifest_key':key,'raw_file':ref}
    review={'raw_manifest_key':key,'raw_sha256':ref['sha256'],'reference_period':'2025-12-31',
            'reviewed_by':'reviewer','review_ref':'edition evidence','allow_initial':False}
    calls=[]
    def verify(*a):calls.append('verify');return evidence
    def replay(*a):calls.append('replay');return {'crime_district':{'run_id':'run','rows':950}}
    r=u.execute(tmp_path,cfg,base,cur,None,None,None,reviews={'crime_stats':review},run='run',save=lambda _:None,verifier=verify,replayer=replay)
    assert calls==['verify','replay','verify'] and r['status']=='FILE_PREPROCESSING_PENDING_HANDLING_REVIEW'
    assert not r['s3_written'] and not r['service_eligible']


def crime_case():
    names = {d: f'11{i:03d}' for i,d in enumerate(sorted(u.DISTRICTS),1)}
    rows = [dict(record_id=f'{i:064x}', source_version='sha256:'+'a'*64,
                 source_dataset_id='crime_district', region_level='SIGUNGU',
                 quality_status='WARNING', crime_major='major', crime_minor='minor',
                 region_name=('서울 ' if i%2 else '서울')+d, source_locator=f'csv:{i}',
                 crime_count=i if i else None, crime_count_status='VALID' if i else 'NOT_PROVIDED',
                 reference_period=None) for i,d in enumerate(sorted(names))]
    return names, rows


def test_crime_handling_keeps_all_cells_and_nulls():
    names,rows=crime_case()
    assert u.district_index([{'sigungu_name':d,'sigungu_code':c} for d,c in names.items()])==names
    result=u.crime_reference_rows(rows,names,'a'*64,'2025-12-31')
    assert len(result)==25 and sum(r['crime_count'] is None for r in result)==1
    assert {r['sigungu_code_candidate'] for r in result}==set(names.values())
    assert all(r['admin_dong_id'] is None and r['safety_score'] is None and r['service_eligible'] is False for r in result)
    assert {r['reference_period'] for r in result}=={'2025-12-31'}


@pytest.mark.parametrize('bad', ['missing','duplicate','hash','negative','unknown_count','date','district'])
def test_crime_handling_blocks_bad_inputs(bad):
    names,rows=crime_case()
    if bad=='missing': rows.pop()
    elif bad=='duplicate':rows.append(dict(rows[0],record_id='f'*64))
    elif bad=='hash':rows[0]['source_version']='sha256:'+'b'*64
    elif bad=='negative':rows[1]['crime_count']=-1
    elif bad=='unknown_count':rows[0]['crime_count']=3
    elif bad=='date':rows[0]['reference_period']='2024-12-31'
    elif bad=='district':rows[0]['region_name']='서울가짜구'
    with pytest.raises(ValueError,match='CRIME_HANDLING_'):
        u.crime_reference_rows(rows,names,'a'*64,'2025-12-31')


def test_crime_execution_chains_handler(tmp_path):
    cfg,base,cur,key,ref=case(); evidence={'raw_manifest_key':key,'raw_file':ref}
    review={'raw_manifest_key':key,'raw_sha256':ref['sha256'],'reference_period':'2025-12-31',
            'reviewed_by':'reviewer','review_ref':'edition and geography evidence','allow_initial':False}
    calls=[]
    def verify(*a):calls.append('verify');return evidence
    def replay(*a):calls.append('replay');return {'crime_district':{'run_id':'run','rows':950}}
    def handle(root,run,e,r,output,prior):
        calls.append('handle');assert prior=='prior' and output['rows']==950
        return {'status':'CRIME_DISTRICT_REFERENCE_PENDING_REVIEW','service_eligible':False}
    r=u.execute(tmp_path,cfg,base,cur,None,None,None,reviews={'crime_stats':review},run='run',save=lambda _:None,
                verifier=verify,replayer=replay,safety_reference_run='prior',crime_handler=handle)
    assert calls==['verify','replay','verify','handle','verify']
    assert r['completed']['crime_stats']['handling']['service_eligible'] is False
