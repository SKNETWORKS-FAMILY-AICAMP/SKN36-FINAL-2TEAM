"""Unit tests for the adapter boundary; no native handling or AWS calls."""
import json
from pathlib import Path

import pytest

from data.pipelines import regional_assembly_adapters as a
from data.pipelines.publish_regional_candidates import TABLES
from test_native_update_adapters import manifest_stub, promotion_stub

RUN = '20261224T095711_2287'
SOURCES = {name: f'run{i}' for i, name in enumerate(a.SOURCE_ARGS)}


@pytest.fixture
def snapshot(tmp_path, manifest_stub):
    folder = tmp_path / 'storage/.runs/handling_integration' / RUN
    folder.mkdir(parents=True)
    tables = {}
    inputs = []
    outputs = []
    for task, (_, filename) in TABLES.items():
        path = folder / filename
        path.write_bytes(task.encode())
        ref = manifest_stub.file_entry(path, tmp_path)
        (outputs if task == 'admin_dong_features' else inputs).append(ref)
        tables[task] = {**ref, 'rows': 427, 'columns': 39, 'key': ['admin_dong_id']}
    doc = dict(dataset_id='regional_recommendation_candidates', run_id=RUN,
               status='REGIONAL_CANDIDATE_ASSEMBLED', service_eligible=False,
               scope='LOCAL_CANDIDATE_ASSEMBLY_NOT_SERVICE_RELEASE', housing_policy_status='DRAFT',
               promotion_performed=False, s3_written=False, rds_written=False,
               excluded_datasets=list(a.LIGHTS), rent_audit={'status':'VERIFIED_PENDING_APPROVAL'},
               inputs=inputs, outputs=outputs, candidate_tables=tables, rows=427, columns=39,
               source_runs={k:SOURCES[v] for k,v in a.SOURCE_MAP.items()})
    path = folder / 'manifest.json'
    path.write_text(json.dumps(doc))
    return tmp_path, path, doc


def test_existing_receipt(snapshot):
    root, _, _ = snapshot
    report = a.inspect(root, RUN, shape=lambda _: (427,39))
    assert report['candidate_tables'] == 9
    assert set(report['tasks']) == set(a.ASSEMBLY_TASKS)
    assert report['source_runs'] == SOURCES
    assert not any(report[k] for k in ('fresh_source_binding_verified','service_eligible','checkpoint_advanced','s3_written','rds_written','glue_invocations'))


def test_changed_file_blocks(snapshot):
    root, _, doc = snapshot
    (root / doc['inputs'][0]['path']).write_bytes(b'changed')
    with pytest.raises(ValueError, match='digest mismatch'):
        a.inspect(root, RUN, shape=lambda _: (427,39))


def test_wrong_parquet_shape_blocks(snapshot):
    root, _, _ = snapshot
    with pytest.raises(ValueError, match='ASSEMBLY_PARQUET_SHAPE_MISMATCH'):
        a.inspect(root, RUN, shape=lambda _: (426,39))


def test_missing_table_blocks(snapshot):
    root, path, doc = snapshot
    doc['candidate_tables'].pop('crime_city_reference')
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match='TABLE_SET_MISMATCH'):
        a.inspect(root, RUN, shape=lambda _: (427,39))


def test_excluded_evidence_blocks(snapshot):
    root, path, doc = snapshot
    doc['inputs'].append(dict(path='storage/raw/security_lights.csv', bytes=1, sha256='a'*64))
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match='ASSEMBLY_EXCLUDED_EVIDENCE'):
        a.inspect(root, RUN, shape=lambda _: (427,39))


def test_manual_single_call(tmp_path):
    seen = []
    def run(root, **sources):
        seen.append((root,sources))
        return dict(run_id=RUN,status='REGIONAL_CANDIDATE_ASSEMBLED',service_eligible=False)
    result = a.assemble(tmp_path, SOURCES, reviewed_by='reviewer', review_ref='local evidence', runner=run,
                        inspector=lambda *_: {'source_runs':SOURCES,'service_eligible':False})
    assert seen == [(tmp_path,SOURCES)] and result['service_eligible'] is False


def test_no_review_no_execution(tmp_path):
    with pytest.raises(ValueError, match='ASSEMBLY_LOCAL_INPUT_REVIEW_REQUIRED'):
        a.assemble(tmp_path,SOURCES,reviewed_by='',review_ref='x',runner=lambda *_: pytest.fail('called'))


def test_invalid_or_duplicate_source_run():
    with pytest.raises(ValueError, match='ASSEMBLY_SOURCE_RUN_INVALID'):
        a.validate_sources(dict(SOURCES, region_run='../bad'))
    with pytest.raises(ValueError, match='ASSEMBLY_DISTINCT_HOUSING_REPEAT_REQUIRED'):
        a.validate_sources(dict(SOURCES, housing_run=SOURCES['housing_first_run']))


def test_blocked_handler_no_receipt(tmp_path):
    with pytest.raises(ValueError, match='ASSEMBLY_HANDLER_BLOCKED'):
        a.assemble(tmp_path,SOURCES,reviewed_by='a',review_ref='b',runner=lambda *_,**kw:{'status':'FAILED'},
                   inspector=lambda *_: pytest.fail('called'))
