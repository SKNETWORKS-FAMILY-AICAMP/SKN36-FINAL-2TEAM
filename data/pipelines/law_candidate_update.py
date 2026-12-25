"""Source-bound rental-law candidate for the existing monthly worker.

No legal interpretation, corpus promotion, service approval, or child Glue job.
The first fresh replay uses the reviewed baseline; later runs pin a verified
candidate. Retain exact source evidence and output hashes in the manifest.
"""
from __future__ import annotations

import json
import hashlib
import io
import zipfile
import re
import tempfile
from pathlib import Path

from data.pipelines import plan_update_batch as planner, run_law_source_replay as replay
from data.pipelines import run_update_batch as batch

PREFIX = 'processed/candidates/legal/rental_law_snapshot'
SCOPE = 'SOURCE_BOUND_RENTAL_LAW_CANDIDATE_NOT_RAG_RELEASE'
FILES = ('law_article_nodes.jsonl', 'law_records.jsonl')
KEY = re.compile(re.escape(PREFIX) + r'/runs/\d{8}T\d{6}Z_[0-9a-f]{32}/manifest\.json')
require = planner.require


def validate_review(spec):
    require(isinstance(spec, dict) and set(spec) == {'prior', 'storage_review_ref'}, 'LAW_REVIEW_CONTRACT_INVALID')
    evidence = spec['storage_review_ref']
    require(isinstance(evidence, str) and 0 < len(evidence.strip()) <= 500, 'LAW_STORAGE_REVIEW_REQUIRED')
    prior = spec['prior']
    if prior is not None:
        require(isinstance(prior, dict) and set(prior) == {'candidate_key', 'candidate_sha256'}
                and isinstance(prior['candidate_key'], str) and KEY.fullmatch(prior['candidate_key'])
                and isinstance(prior['candidate_sha256'], str) and planner.SHA.fullmatch(prior['candidate_sha256']),
                'LAW_PRIOR_CANDIDATE_INVALID')


def load_candidate(target, audit, pin):
    validate_review({'prior': pin, 'storage_review_ref': 'verification only'})
    require(pin is not None, 'LAW_PRIOR_CANDIDATE_REQUIRED')
    key = pin['candidate_key']
    doc = audit.read_manifest(target, key)
    require(planner.digest(doc) == pin['candidate_sha256'] and doc.get('run_id') == key.split('/')[-2]
            and doc.get('dataset_id') == replay.TASK and doc.get('domain') == replay.DOMAIN
            and doc.get('status') == 'PROCESSED_CANDIDATE' and doc.get('validation_scope') == SCOPE
            and doc.get('service_eligible') is False, 'LAW_CANDIDATE_MISMATCH')
    files = doc['files']
    require(isinstance(files, list) and len(files) == len(FILES)
            and {Path(e['key']).name for e in files} == set(FILES), 'LAW_CANDIDATE_OUTPUT_SET_MISMATCH')
    for e in files:
        audit.check_ref(target, e, PREFIX, doc['run_id'])
    source = doc['source_evidence']
    require(doc['storage_approval_refs'] == {replay.SOURCE: source['storage_approval_ref']}
            and doc['rows'].keys() == set(FILES)
            and all(type(n) is int and n > 0 for n in doc['rows'].values()), 'LAW_CANDIDATE_EVIDENCE_INVALID')
    return doc


def preflight(config, baseline, current, registry, raw, target, audit, spec):
    validate_review(spec)
    choice = replay.select(config, baseline, current)
    require(choice['status'] != 'BLOCKED', 'LAW_SOURCE_BLOCKED')
    if spec['prior'] is not None:
        doc = load_candidate(target, audit, spec['prior'])
        old = doc['source_evidence']
        observed = current['sources'][replay.SOURCE]
        require(old['raw_manifest_key'] in observed['snapshots'].get(old['source_fingerprint'], []), 'LAW_PRIOR_SOURCE_NOT_OBSERVED')
        require(registry[replay.SOURCE]['approval_ref'] == old['storage_approval_ref'], 'LAW_STORAGE_APPROVAL_CHANGED')
        fp, key = batch.select_latest(observed, replay.DOMAIN, replay.SOURCE)
        if fp == old['source_fingerprint']:
            return {'action': 'UNCHANGED', 'source': None}
        require(choice['status'] == 'READY_FOR_REMOTE_SOURCE_VERIFICATION'
                and choice['raw_manifest_key'] == key
                and batch.raw_stamp(key, replay.DOMAIN, replay.SOURCE) > batch.raw_stamp(old['raw_manifest_key'], replay.DOMAIN, replay.SOURCE),
                'LAW_PRIOR_ORDER_OR_SOURCE_MISMATCH')
    if choice['status'] == 'NO_OBSERVED_CHANGE':
        return {'action': 'UNCHANGED', 'source': None}
    evidence = replay.verify_source(choice, current, registry, raw, audit)
    return {'action': 'RUN', 'source': evidence}


def publish(root, report, target, audit, *, expected_source, review, reference):
    from data.common.manifest import file_entry
    from data.common.promotion import safe, verify
    from datetime import datetime, timezone
    validate_review(reference)
    require(report.get('status') == 'SOURCE_BOUND_LOCAL_REPLAY_PENDING_REVIEW'
            and report.get('source_binding_verified') is True and report.get('service_eligible') is False
            and report.get('source') == expected_source and report.get('task') == replay.TASK,
            'LAW_REPLAY_EVIDENCE_MISMATCH')
    entries = report['outputs']; run = report['run_id']
    require(isinstance(run, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', run)
            and len(entries) == len(FILES)
            and {e['path'] for e in entries} == {f'storage/.runs/law_source_replay/{run}/{n}' for n in FILES},
            'LAW_OUTPUT_SET_MISMATCH')
    verify(root, entries)
    require(set(report['rows']) == set(FILES) and all(type(n) is int and n > 0 for n in report['rows'].values()), 'LAW_OUTPUT_EMPTY')
    folder = safe(root, f'storage/.runs/law_source_replay/{run}')
    require(replay.fl.validate_rows(replay.TASK, folder, [{'path': replay.NAME, 'sha256': expected_source['raw_file']['sha256']}]) == report['rows'], 'LAW_OUTPUT_LINEAGE_MISMATCH')
    pairs = []
    for e in sorted(entries, key=lambda x: x['path']):
        p = safe(root, e['path'])
        require(file_entry(p, root) == e and e['bytes'] > 0, 'LAW_OUTPUT_CHANGED')
        # Revalidate JSONL, row count and source binding before publication.
        rows = replay.fl.read_rows(p)
        require(len(rows) == report['rows'][p.name] and all(isinstance(r, dict) for r in rows), 'LAW_OUTPUT_COUNT_MISMATCH')
        pairs.append((p, {'key': f"{PREFIX}/objects/{e['sha256']}/{p.name}", 'sha256': e['sha256'], 'bytes': e['bytes']}))
    doc = {'dataset_id': replay.TASK, 'domain': replay.DOMAIN, 'status': 'PROCESSED_CANDIDATE',
           'validation_scope': SCOPE, 'service_eligible': False,
           'source_evidence': expected_source, 'implementation': report['implementation'],
           'rows': report['rows'], 'files': [e for _, e in pairs],
           'storage_approval_refs': {replay.SOURCE: expected_source['storage_approval_ref']},
           'storage_review': {'reviewer': review['reviewer'], 'review_ref': review['review_ref'], 'storage_review_ref': reference['storage_review_ref']},
           'validation': {'status': 'PENDING_APPROVAL', 'reproducibility': report['reproducibility'], 'rag_rebuilt': False},
           'source_selection': report['selection']}
    # Derive stable identity from exact evidence and the raw snapshot timestamp.
    stamp = batch.raw_stamp(expected_source['raw_manifest_key'], replay.DOMAIN, replay.SOURCE)
    doc['run_id'] = stamp + '_' + planner.digest(doc)[:32]
    key = f"{PREFIX}/runs/{doc['run_id']}/manifest.json"
    for p, e in pairs:
        target.put(e['key'], p, e['sha256'], e['bytes'])
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / 'manifest.json'
        payload = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        p.write_bytes(payload)
        target.put(key, p, planner.digest(doc), len(payload))
    pin = {'candidate_key': key, 'candidate_sha256': planner.digest(doc)}
    require(load_candidate(target, audit, pin) == doc, 'LAW_PUBLICATION_MISMATCH')
    return {'status': 'PROCESSED_CANDIDATE_STORED', **pin, 'service_eligible': False}


def verify_deployed_bundle(target, contract, artifacts):
    """Refuse a new claim against the previously deployed RTMS-only bundle."""
    require(contract['connections'] == [], 'LAW_S3_ONLY_DEPLOYMENT_REQUIRED')
    key, sha = artifacts(contract)['bundle_uri']
    limit = 16 * 1024 * 1024
    h = target._head(key)
    require(h and type(h.get('ContentLength')) is int and 0 < h['ContentLength'] <= limit, 'LAW_DEPLOYMENT_BUNDLE_INVALID')
    body = target.client.get_object(**target.common, Key=key, ChecksumMode='ENABLED')['Body']
    try:
        payload = body.read(limit + 1)
    finally:
        body.close()
    require(len(payload) == h['ContentLength'] and hashlib.sha256(payload).hexdigest() == sha, 'LAW_DEPLOYMENT_BUNDLE_HASH_MISMATCH')
    required = {'pipelines/law_candidate_update.py', 'pipelines/run_law_source_replay.py',
                'pipelines/run_monthly_glue_batch.py', 'pipelines/run_monthly_glue_worker.py',
                *replay.fl.TASKS[replay.TASK]}
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        require(sum(i.file_size for i in z.infolist()) <= limit and len(set(z.namelist())) == len(z.namelist()), 'LAW_DEPLOYMENT_BUNDLE_INVALID')
        require({f'data/{name}' for name in required} <= set(z.namelist()), 'LAW_WORKER_UPGRADE_REQUIRED')
        # Windows worktrees use CRLF; compare the reviewed source text, not line endings.
        for name in required:
            local = (planner.DATA / name).read_text(encoding='utf-8-sig')
            bundled = z.read('data/' + name).decode('utf-8-sig').replace('\r\n', '\n')
            require(bundled == local, 'LAW_WORKER_UPGRADE_REQUIRED')


def run(root, config, baseline, current, registry, raw, target, audit, *, review, expected, execute=replay.execute):
    from data.common.manifest import new_run_id
    spec = review['law']
    require(preflight(config, baseline, current, registry, raw, target, audit, spec) == expected
            and expected['action'] == 'RUN', 'LAW_CLAIM_SOURCE_CHANGED')
    choice = replay.select(config, baseline, current)
    rid = new_run_id()
    out = root / 'storage/.runs/law_source_replay' / rid
    report = execute(root, out, rid, choice, current, registry, raw, audit)
    require(replay.verify_source(choice, current, registry, raw, audit) == expected['source'], 'LAW_SOURCE_CHANGED_BEFORE_PUBLICATION')
    return publish(root, report, target, audit, expected_source=expected['source'], review=review, reference=spec)
