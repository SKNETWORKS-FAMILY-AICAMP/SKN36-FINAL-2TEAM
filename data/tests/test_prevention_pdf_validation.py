import json
import hashlib
from unittest.mock import Mock

import pytest
import yaml

from data.pipelines import prevention_pdf_validation as pdf
from data.pipelines import run_snapshot_collectors as snapshots
from data.pipelines import run_collection_batch as batch


def fixture(tmp):
    base = tmp/'pdfs'
    specs, docs, entries = [], [], []
    for name in ('a','b'):
        spec = dict(doc_id=name, filename=name+'.pdf', download_url=f'https://example.test/{name}.pdf', edition='2025', provider='test', post_url='https://example.test', title=name, published_date='2025-01-01', posted_date='2025-01-01', license='test only')
        specs.append(spec)
        data = b'%PDF-1.7\n'+name.encode()+b'\n%%EOF\n'
        sha = hashlib.sha256(data).hexdigest()
        rel = f'files/{name}/{sha[:12]}_{name}.pdf'
        path = base/rel
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        entry = dict(path=rel, sha256=sha, bytes=len(data))
        docs.append(dict(**spec, **entry, result='new'))
        entries.append(entry)
    config = tmp/'sources.yaml'
    config.write_text(yaml.safe_dump(dict(sources=[dict(source_id='prevention_official_pdfs',sharing_status='not_in_repo',params=dict(documents=specs,max_bytes=1024))])),encoding='utf-8')
    mp = base/'runs/run1/manifest.json'
    mp.parent.mkdir(parents=True)
    m = dict(status='success', source_id='prevention_official_pdfs', run_id='run1', expected_count=2,collected_count=2,failed_count=0,documents=docs,files=entries)
    mp.write_text(json.dumps(m),encoding='utf-8')
    return base, config, mp, m


def test_valid(tmp_path):
    base, cfg, mp, m = fixture(tmp_path)
    paths, manifest = pdf.validate(base,cfg)
    assert manifest==mp and len(paths)==2
    assert paths[0].name.endswith('_a.pdf')


@pytest.mark.parametrize('kind',['partial','missing','checksum','path','edition','duplicate','file_set','old_result','extra_file'])
def test_reject(tmp_path,kind):
    base,cfg,mp,m=fixture(tmp_path)
    if kind=='partial': m['status']='partial'
    if kind=='missing': (base/m['files'][0]['path']).unlink()
    if kind=='checksum': (base/m['files'][0]['path']).write_bytes(b'corrupted')
    if kind=='path': m['documents'][0]['path']='../bad.pdf'
    if kind=='edition': m['documents'][0]['edition']='wrong'
    if kind=='duplicate': m['documents'][1]=m['documents'][0]
    if kind=='file_set': m['files'].pop()
    if kind=='old_result': m['documents'][0]['result']='unchanged'
    if kind=='extra_file': (base/'files/extra.pdf').write_bytes(b'junk')
    mp.write_text(json.dumps(m),encoding='utf-8')
    with pytest.raises(ValueError): pdf.validate(base,cfg)


def test_query_types_blocked():
    rows=snapshots.load_sources()
    rows['prevention_official_pdfs'].update(storage_policy='review_required',approval_ref=None)
    p=batch.plan({}, {}, [], {}, rows)
    indexed={r['dataset_id']:r for r in p}
    assert indexed['prevention_official_pdfs']['status']=='APPROVAL_REQUIRED'
    assert indexed['prevention_api_check']['status']=='DIAGNOSTIC_ONLY'
    assert indexed['subway_fare']['status']=='ON_DEMAND'
    runner=Mock()
    r=batch.collect_selected(p,['prevention_official_pdfs','prevention_api_check','subway_fare'],True,runner)
    assert [x['status'] for x in r]==['SKIPPED_APPROVAL_REQUIRED','SKIPPED_DIAGNOSTIC_ONLY','SKIPPED_ON_DEMAND']
    runner.assert_not_called()
