from copy import deepcopy
import io
import hashlib
import base64
from pathlib import Path
from types import SimpleNamespace
import pytest
from data.pipelines import rtms_cloud_references as r


def fixture(tmp):
    p = dict(region_run='region1', building_run='building1', sgis_run='sgis1', annex_run='annex1', road_csv='storage/raw/전월세_실거래가/road.csv')
    ref = dict(enrichment_run='e1', parcel_run='p1', regional_run='r1', admin_run='a1', assembly_run='s1', parcel_parameters=dict(p, sgis_run=None, spatial_run=None), admin_parameters=p)
    def file(name, payload=b'abc'):
        path = tmp / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(payload)
        return r.entry(tmp, name)
    names = [*r.ENRICHMENT, r.HISTORY, r.ANNEX_ZIP, p['road_csv'], 'storage/interim/nav/juso_seoul_navigation_building_cleaned.parquet']
    for dataset, run, tables in (('region_master','region1',r.TABLES['region_master']),('region_master','sgis1',{'admin_region_boundary.parquet'}),('navigation_building_link','building1',r.TABLES['navigation_building_link'])):
        names.extend(f'validation/{dataset}/handling/runs/{run}/{n}' for n in r.CONTROL)
        names.extend(f'storage/processed/.staging/{dataset}/runs/{run}/{n}' for n in tables)
    annex = 'storage/interim/housing/annex1/'
    names.extend(annex+n for n in (r.CONTROL-{'manifest.json'})|{'building_annex_parcels.parquet'})
    entries = [file(n) for n in names]
    file(annex+'manifest.json',r.canonical({'run_id':'annex1','inputs':[e for e in entries if e['path'] in (r.ANNEX_ZIP,r.ENRICHMENT[0])],'outputs':[e for e in entries if e['path'].startswith(annex)]}))
    file('storage/.runs/rtms_enriched/e1/report.json',r.canonical({'status':'NATIVE_ENRICHED_INTERIM_REVIEW_REQUIRED','interim':'storage/interim/price/'+'b'*64,'inputs':[e for e in entries if e['path'] in r.ENRICHMENT]}))
    for d,run in (('rent_parcel_link','p1'),('admin_dong_rent','a1')):
        base=f'validation/{d}/handling/runs/{run}/'
        inputs=entries+([{'path':'storage/interim/price/'+'b'*64+'/old.parquet'}] if d=='rent_parcel_link' else [{'path':'storage/processed/.staging/regional_rent/runs/r1/old.parquet'}])
        file(base+'manifest.json',r.canonical(dict(run_id=run,dataset_id=d,status='PENDING_APPROVAL',inputs=inputs)))
        file(base+'validation_report.json',r.canonical(dict(run_id=run,dataset_id=d,status='PASS',file_integrity='PASS',lineage_integrity='PASS',pytest_status='PASS',reproducibility='PASS')))
    return ref


class Storage:
    def __init__(self):
        self.common={'Bucket':'private','ExpectedBucketOwner':'123456789012'}; self.objects={}; self.client=self
    def _head(self,key):
        if key in self.objects:
            data=self.objects[key]; return {'ContentLength':len(data),'ChecksumSHA256':base64.b64encode(hashlib.sha256(data).digest()).decode()}
    def put_object(self,**kw):
        assert kw['IfNoneMatch']=='*' and kw['Key'] not in self.objects
        data=kw['Body'].read(); assert len(data)==kw['ContentLength']; self.objects[kw['Key']]=data
    def get_object(self,**kw): return {'Body':io.BytesIO(self.objects[kw['Key']])}


def test_build_and_restore(tmp_path):
    ref=fixture(tmp_path); doc=r.build(tmp_path,ref)
    assert not any('/price/' in e['path'] or '/regional_rent/' in e['path'] for e in doc['files'])
    t=Storage(); key,sha=r.publish(tmp_path,t,doc,approved_sha=r.digest(doc),reviewer='reviewer',review_ref='approved inventory')
    assert len(t.objects)==len({e['sha256'] for e in doc['files']})+1
    assert (key,sha)==r.publish(tmp_path,t,doc,approved_sha=r.digest(doc),reviewer='reviewer',review_ref='approved inventory')
    import json
    target=tmp_path/'restore'; target.mkdir(); manifest=json.loads(t.objects[key]); r.restore(t,manifest,target,expected_sha=sha)
    assert all(r.entry(target,e['path'])==e for e in doc['files'])
    with pytest.raises(ValueError,match='REFERENCE_DESTINATION_EXISTS'): r.restore(t,manifest,target,expected_sha=sha)


def test_review_required(tmp_path):
    doc=r.build(tmp_path,fixture(tmp_path)); t=Storage()
    with pytest.raises(ValueError,match='EXACT_STORAGE_REVIEW_REQUIRED'): r.publish(tmp_path,t,doc,approved_sha='a'*64,reviewer='reviewer',review_ref='review')
    assert not t.objects


def test_reference_change(tmp_path):
    ref=fixture(tmp_path); (tmp_path/r.ENRICHMENT[0]).write_bytes(b'changed')
    with pytest.raises(ValueError,match='ENRICHMENT_REFERENCE_CHANGED'): r.build(tmp_path,ref)


@pytest.mark.parametrize('path',['storage/raw/security_lights.csv','storage/raw/../secret','storage/raw/cctv.csv','storage/raw/gtfs.zip','storage/raw/emergency_bells.csv','storage/raw/street_lights.csv','storage/raw/.env'])
def test_forbidden(tmp_path,path):
    doc=r.build(tmp_path,fixture(tmp_path)); doc['files'].append(dict(path=path,sha256='a'*64,bytes=1))
    with pytest.raises(ValueError): r.validate(doc)


def test_missing_reference(tmp_path):
    doc=r.build(tmp_path,fixture(tmp_path)); doc['files']=[e for e in doc['files'] if e['path']!=r.HISTORY]
    with pytest.raises(ValueError,match='REQUIRED_REFERENCE_MISSING'): r.validate(doc)


def test_remote_corruption(tmp_path):
    doc=r.build(tmp_path,fixture(tmp_path)); t=Storage(); key,sha=r.publish(tmp_path,t,doc,approved_sha=r.digest(doc),reviewer='reviewer',review_ref='review')
    t.objects[r.object_key(doc['files'][0])]=b'bad'
    import json
    dest=tmp_path/'restore'; dest.mkdir()
    with pytest.raises(ValueError,match='REFERENCE_REMOTE_MISMATCH'): r.restore(t,json.loads(t.objects[key]),dest,expected_sha=sha)
    assert not list(dest.iterdir())
