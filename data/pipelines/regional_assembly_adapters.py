"""One local assembly invocation for two DAG nodes. No cloud/approval/checkpoint writes.

Existing immutable snapshots only; no inference of fresh-source equivalence.
The default CLI verifies an existing receipt. Explicit local assembly delegates
once to the existing reviewed-snapshot assembler, without publishing its result.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

ASSEMBLY_TASKS = ('admin_dong_features', 'regional_recommendation_candidates')
SOURCE_ARGS = ('region_run', 'safety_run', 'housing_first_run', 'housing_run', 'rent_run')
SOURCE_MAP = dict(zip(('region', 'safety', 'housing_first', 'housing_repeat', 'rent'), SOURCE_ARGS))
LIGHTS = ('security_lights', 'street_lights')
RUN_RE = re.compile(r'[A-Za-z0-9_-]{1,150}')


def require(ok, code):
    if not ok:
        raise ValueError(code)


def validate_sources(sources):
    require(isinstance(sources, dict) and set(sources) == set(SOURCE_ARGS), 'ASSEMBLY_SOURCE_SET_INVALID')
    require(all(isinstance(v, str) and RUN_RE.fullmatch(v) and not any(t in v.casefold() for t in LIGHTS)
                for v in sources.values()), 'ASSEMBLY_SOURCE_RUN_INVALID')
    require(sources['housing_first_run'] != sources['housing_run'], 'ASSEMBLY_DISTINCT_HOUSING_REPEAT_REQUIRED')
    return sources


def parquet_shape(path):
    import pyarrow.parquet as pq
    meta = pq.ParquetFile(path).metadata
    return meta.num_rows, meta.num_columns


def inspect(root, run, *, shape=parquet_shape):
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, verify
    from data.pipelines.publish_regional_candidates import snapshot_plan, RUN_PATTERN

    root = Path(root).resolve()
    require(isinstance(run, str) and re.fullmatch(RUN_PATTERN, run), 'ASSEMBLY_RUN_INVALID')
    path = safe(root, f'storage/.runs/handling_integration/{run}/manifest.json')
    control = file_entry(path, root)
    doc = read_json(path)
    rows = snapshot_plan(doc, run, include_safety_aggregates=False)
    require(doc.get('scope') == 'LOCAL_CANDIDATE_ASSEMBLY_NOT_SERVICE_RELEASE'
            and doc.get('housing_policy_status') == 'DRAFT', 'ASSEMBLY_POLICY_REVIEW_REQUIRED')
    src = doc.get('source_runs')
    require(isinstance(src, dict) and set(src) == set(SOURCE_MAP), 'ASSEMBLY_SOURCE_SET_INVALID')
    sources = validate_sources({v: src[k] for k, v in SOURCE_MAP.items()})
    entries = doc['inputs'] + doc['outputs']
    require(len({e['path'] for e in entries}) == len(entries), 'ASSEMBLY_DUPLICATE_EVIDENCE')
    require(all(not any(t in e['path'].casefold() for t in LIGHTS) for e in entries), 'ASSEMBLY_EXCLUDED_EVIDENCE')
    require(not any(e['path'].startswith('storage/raw/') for e in entries), 'ASSEMBLY_RAW_DIRECT_EVIDENCE_BLOCKED')
    wide = doc['candidate_tables']['admin_dong_features']
    require(doc['outputs'] == [{k: wide[k] for k in ('path', 'sha256', 'bytes')}]
            and wide['path'] == f'storage/.runs/handling_integration/{run}/admin_dong_features_candidate.parquet'
            and (doc['rows'], doc['columns']) == (wide['rows'], wide['columns']) == (427, 39), 'ASSEMBLY_WIDE_OUTPUT_MISMATCH')
    verify(root, [*entries, control])
    for row in rows:
        require(shape(safe(root, row['path'])) == (row['rows'], row['columns']), 'ASSEMBLY_PARQUET_SHAPE_MISMATCH')
    # Do not treat a reference audit as a fresh raw-input or approval audit.
    verify(root, [*entries, control])
    return {'status': 'LOCAL_ASSEMBLY_REFERENCE_VERIFIED', 'assembly_run_id': run,
            'assembly_manifest': control, 'source_runs': sources, 'candidate_tables': len(rows),
            'tasks': {'admin_dong_features': {'rows': wide['rows'], 'columns': wide['columns']},
                      'regional_recommendation_candidates': {'tables': len(rows)}},
            'fresh_source_binding_verified': False, 'service_eligible': False,
            'checkpoint_advanced': False, 's3_written': False, 'rds_written': False, 'glue_invocations': 0}


def assemble(root, sources, *, reviewed_by, review_ref, runner=None, inspector=inspect):
    """Manual local assembly; not callable from the monthly Glue dispatcher."""
    sources = validate_sources(sources)
    require(isinstance(reviewed_by, str) and 0 < len(reviewed_by.strip()) <= 100
            and isinstance(review_ref, str) and 0 < len(review_ref.strip()) <= 500,
            'ASSEMBLY_LOCAL_INPUT_REVIEW_REQUIRED')
    if runner is None:
        from data.pipelines.assemble_regional_candidates import run as runner
    # Reuse #122's actual assembler, its geography/lineage checks and immutable output directory.
    result = runner(root, **sources)
    require(result.get('status') == 'REGIONAL_CANDIDATE_ASSEMBLED' and result.get('service_eligible') is False,
            'ASSEMBLY_HANDLER_BLOCKED')
    checked = inspector(root, result['run_id'])
    require(checked['source_runs'] == sources, 'ASSEMBLY_SOURCE_BINDING_MISMATCH')
    return checked


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=Path(__file__).resolve().parents[1])
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--assembly-run', help='Read-only verification of existing local assembly')
    mode.add_argument('--assemble-local', action='store_true', help='Explicit manual replay/assembly with reviewed input run IDs')
    for key in SOURCE_ARGS:
        p.add_argument('--' + key.replace('_', '-'))
    p.add_argument('--reviewed-by')
    p.add_argument('--review-ref')
    a = p.parse_args(argv)
    sources = {k: getattr(a, k) for k in SOURCE_ARGS}
    try:
        if a.assembly_run:
            require(not any(sources.values()) and not a.reviewed_by and not a.review_ref, 'ASSEMBLY_UNEXPECTED_ARGUMENT')
            result = inspect(a.data_root, a.assembly_run)
            processors = 0
        else:
            result = assemble(a.data_root, sources, reviewed_by=a.reviewed_by, review_ref=a.review_ref)
            processors = 1
        for task, info in result['tasks'].items():
            print(task, '|', result['status'], '|', ' | '.join(f'{k.upper()}: {v}' for k, v in info.items()))
        print('ASSEMBLY RUN:', result['assembly_run_id'])
        print('PROCESSORS EXECUTED:', processors)
    except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        code = str(exc)
        p.exit(1, 'REGIONAL ASSEMBLY BLOCKED: ' + (code if re.fullmatch(r'[A-Z0-9_]{3,120}', code) else type(exc).__name__) + '\n')
    print('FRESH SOURCE BINDING VERIFIED: False\nSERVICE ELIGIBLE: False\nCHECKPOINT ADVANCED: False')
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
