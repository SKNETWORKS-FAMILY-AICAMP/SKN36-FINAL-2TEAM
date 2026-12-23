"""Approved raw S3 -> isolated dataset ETL -> optional S3 candidate (not promotion)."""
import argparse
import base64
import json
import re
import tempfile
from pathlib import Path

from dotenv import load_dotenv

from data.common.execution import execute_stage
from data.common.manifest import new_run_id, now_kst, write_json_atomic, git_commit
from data.common.registry import DatasetRegistry
from data.common.storage import create_run_workspace, describe_file, get_storage_root, verify_file
from data.pipelines import run_local_backfill as local
from data.pipelines import run_raw_etl_pilot as pilot
from data.pipelines import run_raw_pipeline as raw
from data.pipelines import run_processed_etl as processed
from data.pipelines.run_dataset import git_worktree_dirty

# Only this dataset's output and validation contract has been verified.
DATASET = 'bok_base_rate'
OUTPUT_DATASET = 'base_rate_history'
RAW_REL = 'raw/finance/bok_base_rate.csv'
INTERIM_REL = 'interim/finance/bok_base_rate_cleaned.parquet'
OUTPUT_REL = 'processed/.staging/finance_legal/base_rate_history.parquet'
PREFIX = 'raw/finance/bok_base_rate'
RUN_RE = r'\d{8}T\d{6}Z_[0-9a-f]{32}'
MANIFEST_LIMIT = 1024 * 1024


def require(ok, code):
    if not ok:
        raise ValueError(code)


def manifest_ref(storage, key):
    """Pin the manifest to the S3 checksum and bounded content length."""
    require(isinstance(key, str) and re.fullmatch(
        rf'{PREFIX}/runs/{RUN_RE}/manifest\.json', key
    ), 'RAW_MANIFEST_KEY_INVALID')
    head = storage._head(key)
    require(bool(head), 'RAW_MANIFEST_MISSING')
    size = head.get('ContentLength')
    require(type(size) is int and 0 < size <= MANIFEST_LIMIT, 'RAW_MANIFEST_SIZE_INVALID')
    try:
        sha = base64.b64decode(head.get('ChecksumSHA256', ''), validate=True)
    except (ValueError, TypeError):
        raise ValueError('RAW_MANIFEST_CHECKSUM_INVALID') from None
    require(len(sha) == 32, 'RAW_MANIFEST_CHECKSUM_INVALID')
    return {'key': key, 'sha256': sha.hex(), 'bytes': size}


def validate_manifest(manifest, key, row):
    """Only accept the collected, approved basis; historical backfills have a separate CLI."""
    raw.approved(row)
    require(isinstance(manifest, dict), 'RAW_MANIFEST_INVALID')
    require(manifest.get('dataset_id') == DATASET and row['id'] == DATASET
            and row['domain'] == 'finance', 'RAW_DATASET_MISMATCH')
    require(manifest.get('run_id') == key.split('/')[-2]
            and manifest.get('mode') == 'collect'
            and manifest.get('status') == 'RAW_STORED'
            and manifest.get('service_eligible') is False
            and manifest.get('source_validation') == 'COLLECTOR_EXIT_SUCCESS',
            'RAW_MANIFEST_STATUS_INVALID')
    require(manifest.get('storage_approval_ref') == row['approval_ref'],
            'RAW_STORAGE_APPROVAL_MISMATCH')
    files = manifest.get('files')
    require(isinstance(files, list) and len(files) == 1 and isinstance(files[0], dict),
            'RAW_FILE_SET_INVALID')
    ref = files[0]
    sha, size = ref.get('sha256'), ref.get('bytes')
    require(isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{64}', sha), 'RAW_SHA256_INVALID')
    require(type(size) is int and 0 < size <= pilot.MAX_INPUT, 'PILOT_SIZE_LIMIT')
    require(ref.get('key') == f'{PREFIX}/objects/{sha}/bok_base_rate.csv', 'RAW_OBJECT_KEY_INVALID')
    return ref


def validate_finance(workspace, source):
    """Reuse the historical pilot's validation contract without rerunning its ETL."""
    import pyarrow.parquet as pq

    cleaned = pq.read_table(workspace / INTERIM_REL)
    handled = pq.read_table(workspace / OUTPUT_REL)
    cleaned.validate(full=True)
    handled.validate(full=True)
    require(cleaned.num_rows == handled.num_rows > 0, 'FINANCE_ROW_COUNT_MISMATCH')
    require(set(handled['source_version'].to_pylist()) == {source['sha256']}, 'FINANCE_LINEAGE_MISMATCH')
    ids = handled['handled_record_id'].to_pylist()
    require(all(isinstance(i, str) and i for i in ids) and len(set(ids)) == handled.num_rows,
            'FINANCE_DUPLICATE_OR_INVALID_ID')
    require(set(handled['handling_quality_status'].to_pylist()) == {'PASS'}, 'FINANCE_QUALITY_FAIL')
    dates = handled['base_date'].to_pylist()
    require(all(d is not None for d in dates), 'FINANCE_DATE_NULL')
    missing = (max(dates) - min(dates)).days + 1 - len(set(dates))
    warnings = missing > 0 or 'WARNING' in handled['quality_status'].to_pylist()
    return dict(status='PASS_WITH_WARNINGS' if warnings else 'PASS',
                rows=handled.num_rows, columns=handled.num_columns,
                missing_dates=missing, output=OUTPUT_REL)


def run(*, manifest_key=None, collect=False, store_candidates=False, root=None):
    require(type(collect) is bool and collect != bool(manifest_key), 'SELECT_ONE_RAW_SOURCE')
    load_dotenv(raw.ROOT / '.env', override=False)
    registry = DatasetRegistry()
    config = registry.get(DATASET)
    require(registry.resolve_dependencies(DATASET) == [DATASET], 'DEPENDENCIES_NOT_SUPPORTED')
    stages = config['stages']
    require([s['name'] for s in stages] == ['collect', 'preprocess', 'handle'], 'STAGE_CONTRACT_CHANGED')
    require(stages[0]['outputs'] == [RAW_REL]
            and stages[1]['inputs'] == [RAW_REL] and stages[1]['outputs'] == [INTERIM_REL]
            and stages[2]['inputs'] == [INTERIM_REL] and stages[2]['outputs'] == [OUTPUT_REL],
            'ARTIFACT_CONTRACT_CHANGED')
    sources = raw.load_sources()
    row = sources[DATASET]
    raw.approved(row)
    storage = local.storage_client()
    storage.check()
    target = processed.processed_client(storage) if store_candidates else None
    run_id = new_run_id()
    workspace = create_run_workspace(DATASET, run_id, Path(root or get_storage_root()).resolve())
    report_path = workspace / 's3_pipeline_report.json'
    report = dict(dataset_id=DATASET, run_id=run_id, status='RUNNING', service_eligible=False,
                  eligibility_status='PENDING', started_at=now_kst(), stages=[], outputs=[],
                  git_commit=git_commit(raw.ROOT), git_worktree_dirty=git_worktree_dirty(),
                  raw_manifest_key=manifest_key, processed_manifest_key=None)
    stage = 'raw_collect' if collect else 'raw_manifest'
    write_json_atomic(report_path, report)
    try:
        if collect:
            with tempfile.TemporaryDirectory(prefix='escape-raw-') as tmp:
                manifest_key = raw.publish(storage, row, 'collect', work=Path(tmp))
            report['raw_manifest_key'] = manifest_key
            report['stages'].append(dict(stage='raw_collect', status='PASS'))
            write_json_atomic(report_path, report)
        stage = 'raw_manifest'
        mref = manifest_ref(storage, manifest_key)
        manifest_path = pilot.download(storage, mref, workspace / 'source_manifest.json', max_input=MANIFEST_LIMIT)
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        source = validate_manifest(manifest, manifest_key, row)
        report['source_manifest_sha256'] = mref['sha256']
        report['source'] = processed.source_info(DATASET, manifest_key, source)
        report['stages'].append(dict(stage=stage, status='PASS'))
        stage = 'raw_download'
        pilot.download(storage, source, workspace / RAW_REL)
        artifact = describe_file(workspace, RAW_REL)
        require(artifact['sha256'] == source['sha256'] and artifact['bytes'] == source['bytes'], 'RAW_FILE_MISMATCH')
        report['outputs'].append(artifact)
        report['stages'].append(dict(stage=stage, status='PASS'))
        write_json_atomic(report_path, report)
        # The verified S3 input replaces collection; never collect a second time.
        for spec in stages[1:]:
            stage = spec['name']
            result = execute_stage(spec, workspace)
            report['stages'].append(result)
            report['outputs'].extend(result['outputs'])
            write_json_atomic(report_path, report)
        stage = 'file_integrity'
        for artifact in report['outputs']:
            require(verify_file(workspace, artifact['path'], artifact['sha256']), 'ARTIFACT_INTEGRITY_FAIL')
        report['file_integrity'] = 'PASS'
        stage = 'candidate_validation'
        validation = validate_finance(workspace, source)
        report['validation'] = validation
        report['stages'].append(dict(stage=stage, status=validation['status']))
        if target is not None:
            stage = 'candidate_upload'
            report['processed_manifest_key'] = processed.publish(
                target, OUTPUT_DATASET, validation, [report['source']],
                [workspace / OUTPUT_REL], workspace, sources,
            )
            report['stages'].append(dict(stage=stage, status='PASS'))
        report['status'] = 'PENDING_VALIDATION'
        return report
    except Exception as exc:
        report['status'] = 'FAILED'
        report['error'] = dict(stage=stage, type=type(exc).__name__)
        raise
    finally:
        report['finished_at'] = now_kst()
        write_json_atomic(report_path, report)
        print(f"PIPELINE STATUS: {report['status']}")
        print(f"RAW MANIFEST: {report['raw_manifest_key']}")
        print(f"PROCESSED MANIFEST: {report['processed_manifest_key']}")
        print('SERVICE ELIGIBLE: False')
        print(f'REPORT: {report_path}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', choices=[DATASET], default=DATASET)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--collect', action='store_true')
    source.add_argument('--manifest-key')
    parser.add_argument('--store-candidates', action='store_true')
    args = parser.parse_args(argv)
    try:
        run(manifest_key=args.manifest_key, collect=args.collect, store_candidates=args.store_candidates)
        return 0
    except Exception as exc:
        print(f'PIPELINE FAILED: {type(exc).__name__}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
