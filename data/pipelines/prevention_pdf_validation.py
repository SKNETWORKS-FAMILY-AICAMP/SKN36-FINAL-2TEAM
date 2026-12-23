"""Fail-closed validation of the native prevention PDF collector's fresh run."""
import json
import re
from pathlib import Path

import yaml

from data.pipelines.raw_storage import MAX_BYTES

SAFE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*\Z')


def validate(base: Path, config: Path):
    from data.pipelines.run_snapshot_collectors import safe_file

    source = yaml.safe_load(config.read_text(encoding='utf-8'))
    candidates = [s for s in source['sources'] if s['source_id'] == 'prevention_official_pdfs']
    if len(candidates) != 1 or candidates[0].get('sharing_status') != 'not_in_repo':
        raise ValueError('PREVENTION_SOURCE_INVALID')
    params = candidates[0]['params']
    limit = params['max_bytes']
    if type(limit) is not int or not 0 < limit <= MAX_BYTES:
        raise ValueError('PREVENTION_SIZE_LIMIT_INVALID')
    specs = params['documents']
    if not isinstance(specs, list) or not specs:
        raise ValueError('PREVENTION_CONFIG_EMPTY')
    expected = {}
    for doc in specs:
        name, filename = doc['doc_id'], doc['filename']
        if not SAFE.fullmatch(name) or not SAFE.fullmatch(filename) or not filename.endswith('.pdf') or name in expected:
            raise ValueError('PREVENTION_CONFIG_INVALID')
        expected[name] = doc

    manifests = list(base.glob('runs/*/manifest.json'))
    if len(manifests) != 1:
        raise ValueError('EXPECTED_ONE_FRESH_RUN')
    mp = manifests[0]
    safe_file(mp, base)
    manifest = json.loads(mp.read_text(encoding='utf-8'))
    if (manifest.get('status') != 'success' or manifest.get('source_id') != 'prevention_official_pdfs'
            or manifest.get('run_id') != mp.parent.name or manifest.get('expected_count') != len(expected)
            or manifest.get('collected_count') != len(expected) or manifest.get('failed_count') != 0):
        raise ValueError('PREVENTION_MANIFEST_NOT_SUCCESS')
    docs = manifest['documents']
    if len(docs) != len(expected) or {d['doc_id'] for d in docs} != set(expected):
        raise ValueError('PREVENTION_COVERAGE_MISMATCH')
    paths, files = [], []
    for doc in docs:
        spec = expected[doc['doc_id']]
        for key in ('filename', 'download_url', 'edition', 'provider', 'post_url', 'title', 'published_date', 'posted_date', 'license'):
            if key not in spec or doc.get(key) != spec[key]:
                raise ValueError('PREVENTION_PROVENANCE_MISMATCH')
        sha = doc['sha256']
        if not re.fullmatch('[0-9a-f]{64}', sha) or doc.get('result') != 'new':
            raise ValueError('PREVENTION_FRESH_RESULT_INVALID')
        rel = f"files/{doc['doc_id']}/{sha[:12]}_{spec['filename']}"
        if doc['path'] != rel:
            raise ValueError('PREVENTION_PATH_MISMATCH')
        path = base / rel
        actual, size = safe_file(path, base)
        if actual != sha or size != doc['bytes'] or size > limit:
            raise ValueError('PREVENTION_DIGEST_MISMATCH')
        with path.open('rb') as f:
            if f.read(5) != b'%PDF-':
                raise ValueError('INVALID_PDF_HEADER')
            f.seek(max(0, size - 2048))
            if b'%%EOF' not in f.read():
                raise ValueError('INVALID_PDF_EOF')
        paths.append(path)
        files.append(dict(path=rel, sha256=actual, bytes=size))
    if manifest.get('files') != files or len({p.name for p in paths}) != len(paths):
        raise ValueError('PREVENTION_FILE_SET_MISMATCH')
    if {p.relative_to(base).as_posix() for p in (base / 'files').rglob('*.pdf')} != {e['path'] for e in files}:
        raise ValueError('PREVENTION_FILE_SET_MISMATCH')
    return paths, mp
