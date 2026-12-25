from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from data.pipelines import run_law_source_replay as law
from data.pipelines import plan_update_batch as planner
from test_native_update_adapters import manifest_stub, promotion_stub


def fixture(monkeypatch):
    cfg = {'version': 1, 'tasks': {law.TASK: ['raw:rental_laws'], 'law_review_corpus': [law.TASK]}}
    def key(day):
        return f'{law.PREFIX}/runs/202612{day}T000000Z_' + 'a'*32 + '/manifest.json'
    old, new = key('23'), key('24')
    payload = json.dumps([{'law': n} for n in range(16)]).encode()
    def ref(key, body):
        return {'key': key, 'sha256': hashlib.sha256(body).hexdigest(), 'bytes': len(body)}
    raw = ref(f'{law.PREFIX}/objects/{hashlib.sha256(payload).hexdigest()}/{law.NAME}', payload)
    fp = planner.fingerprint([raw])
    base = {'version': 1, 'scope': 'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT', 'graph_sha256': planner.digest(cfg),
            'sources': {law.SOURCE: {'status': 'OBSERVED', 'snapshots': {'a'*64:[old]}}}}
    current = deepcopy(base)
    current['sources'][law.SOURCE]['snapshots'][fp] = [new]
    native = {'dataset_id': law.SOURCE, 'run_id': 'native1', 'status': 'success', 'reference_date': '2026-12-24',
              'expected_count': 16, 'collected_count': 16, 'failed_count': 0,
              'files': [{'path': f'storage/raw/legal/rental_laws/runs/native1/{law.NAME}', 'sha256': raw['sha256'], 'bytes': raw['bytes']}]}
    native_bytes = json.dumps(native).encode()
    side = ref(new.replace('manifest.json', 'source_manifest.json'), native_bytes)
    manifest = {'dataset_id': law.SOURCE, 'run_id': new.split('/')[-2], 'status': 'RAW_STORED',
                'mode': 'collect', 'service_eligible': False, 'storage_approval_ref': 'approved',
                'files': [raw], 'source_manifest': side}
    registry = {law.SOURCE: {'domain': law.DOMAIN, 'storage_policy': 'allowed', 'approval_ref': 'approved'}}
    audit = SimpleNamespace(audit_run=lambda *_: {'status': 'VERIFIED'}, check_ref=lambda *a, **k: None,
                            read_manifest=lambda _, k, *a: manifest if k == new else native)
    monkeypatch.setattr(planner, 'capture_source', lambda *_: current['sources'][law.SOURCE])
    return cfg, base, current, registry, audit, manifest, native, {raw['key']: payload, side['key']: native_bytes}


def test_unchanged_and_changed(monkeypatch):
    cfg, base, current, *_ = fixture(monkeypatch)
    assert law.select(cfg, base, base)['status'] == 'NO_OBSERVED_CHANGE'
    assert law.select(cfg, base, current)['status'] == 'READY_FOR_REMOTE_SOURCE_VERIFICATION'


@pytest.mark.parametrize('bad', ['approval', 'historical', 'missing_sidecar', 'wrong_native', 'count', 'stale', 'extra_raw'])
def test_fail_closed(monkeypatch, bad):
    cfg, base, current, reg, audit, manifest, native, _ = fixture(monkeypatch)
    selection = law.select(cfg, base, current)
    if bad == 'approval': reg[law.SOURCE]['storage_policy'] = 'review_required'
    elif bad == 'historical': manifest['mode'] = 'local_backfill'
    elif bad == 'missing_sidecar': manifest['source_manifest'] = None
    elif bad == 'wrong_native': native['files'][0]['path'] = 'elsewhere.json'
    elif bad == 'count': native['expected_count'] = 15
    elif bad == 'stale': monkeypatch.setattr(planner, 'capture_source', lambda *_: base['sources'][law.SOURCE])
    elif bad == 'extra_raw': manifest['files'].append(deepcopy(manifest['files'][0]))
    with pytest.raises(ValueError):
        law.verify_source(selection, current, reg, None, audit)


def test_source_bound(monkeypatch):
    cfg, base, current, reg, audit, _, _, _ = fixture(monkeypatch)
    result = law.verify_source(law.select(cfg, base, current), current, reg, None, audit)
    assert result['reference_date'] == '2026-12-24'
    assert result['native_run_id'] == 'native1'


def test_local_replay_receipt(monkeypatch, tmp_path, manifest_stub, promotion_stub):
    cfg, base, current, reg, audit, manifest, _, bodies = fixture(monkeypatch)
    for name in law.fl.TASKS[law.TASK]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('# mock code')
    manifest_stub.write_json_atomic = lambda p, d: p.write_text(json.dumps(d))
    def download(_, ref, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(bodies[ref['key']])
    def replay(root, task, args, run, output):
        assert root != tmp_path and args.source_folder.joinpath(law.NAME).is_file()
        output.mkdir(parents=True)
        record = {'handled_record_id': 'a', 'record_id': 'r', 'input_record_id': 'r', 'record_type': 'article',
                  'source_version': manifest['files'][0]['sha256'], 'handling_quality_status': 'WARNING', 'service_eligible': False}
        (output/'law_records.jsonl').write_text(json.dumps(record))
        (output/'law_article_nodes.jsonl').write_text('')
        evidence = law.fl.inputs(root, task, args)
        report = {'task': task, 'run_id': run, 'status': law.fl.STATUS, 'inputs': evidence,
                  'outputs':[manifest_stub.file_entry(output/n, root) for n in sorted(law.fl.OUTPUTS[task])],
                  'rows': {'law_records.jsonl':1,'law_article_nodes.jsonl':0}, 'service_eligible':False,
                  'source_binding_verified':False,'db_writes':0}
        (output/'report.json').write_text(json.dumps(report))
        return {'status': law.fl.STATUS}
    out = tmp_path / 'storage/.runs/law_source_replay/run1'
    result = law.execute(tmp_path, out, 'run1', law.select(cfg, base, current), current, reg, None, audit, download=download, replay=replay)
    assert result['source_binding_verified'] and not result['service_eligible'] and not result['checkpoint_advanced']
    assert not (tmp_path/'storage/raw').exists()
    assert (out/'law_records.jsonl').is_file()
    assert json.loads((out/'report.json').read_text()) == result
    with pytest.raises(ValueError, match='LAW_OUTPUT_SCOPE_INVALID'):
        law.execute(tmp_path, out, 'run1', law.select(cfg, base, current), current, reg, None, audit, download=download, replay=replay)
