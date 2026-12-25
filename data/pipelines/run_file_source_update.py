"""Verified S3 file snapshots -> existing D06/D07/D08 preprocessing.

No downloads for unchanged sources. Explicit initial-source/edition review,
local candidate artifacts only. Never collect, publish, or start Glue.
"""
from __future__ import annotations

import argparse
import csv
from datetime import date
import hashlib
import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath
import zipfile

from data.pipelines import plan_update_batch as planner, run_update_batch as batch

require = planner.require
SOURCES = {
    'bus_stops': ('transport', ('bus_stops',)),
    'crime_stats': ('safety', ('crime_district',)),
    'stores_package': ('amenities', ('stores',)),
    'medical_package': ('amenities', ('hospitals', 'pharmacies')),
}
MEMBERS = {
    'stores': r'상가.*서울.*\.csv',
    'hospitals': r'병원정보서비스.*\.csv',
    'pharmacies': r'약국정보서비스.*\.csv',
}
MAX_MEMBER = 4 * 1024**3
DISTRICTS = frozenset('종로구 중구 용산구 성동구 광진구 동대문구 중랑구 성북구 강북구 도봉구 노원구 은평구 서대문구 마포구 양천구 강서구 구로구 금천구 영등포구 동작구 관악구 서초구 강남구 송파구 강동구'.split())


def plan(config, baseline, current, *, sources=None):
    impact = planner.plan(config, baseline, current)
    rows = {}
    names = tuple(SOURCES) if sources is None else tuple(sources)
    require(bool(names) and len(set(names)) == len(names) and set(names) <= set(SOURCES), 'FILE_PLAN_SOURCE_SCOPE_INVALID')
    for source in names:
        domain, outputs = SOURCES[source]
        before, after = baseline['sources'][source], current['sources'][source]
        row = {'outputs': list(outputs)}
        if after['status'] != 'OBSERVED':
            row.update(status='BLOCKED', reason=after['status'])
        elif before['status'] == 'RAW_MISSING':
            fp, key = batch.select_latest(after, domain, source)
            row.update(status='INITIAL_REVIEW_REQUIRED', fingerprint=fp, key=key)
        elif source in impact['blocked_sources']:
            row.update(status='BLOCKED', reason=impact['blocked_sources'][source])
        else:
            fp, key = batch.select_latest(after, domain, source)
            old_fp, old_key = batch.select_latest(before, domain, source)
            if fp == old_fp:
                row.update(status='UNCHANGED', fingerprint=fp, key=key)
            else:
                require(key in impact['changed_sources'].get(source, {}).get(fp, [])
                        and batch.raw_stamp(key, domain, source) > batch.raw_stamp(old_key, domain, source),
                        'FILE_LATEST_CHANGE_NOT_VERIFIED')
                row.update(status='CHANGED_REVIEW_REQUIRED', fingerprint=fp, key=key)
        rows[source] = row
    return {'version': 1, 'scope': 'FILE_SOURCE_PREPROCESSING_NOT_SERVICE_RELEASE',
            'baseline_sha256': planner.digest(baseline), 'current_sha256': planner.digest(current),
            'sources': rows, 'ready_sources': [n for n, row in rows.items() if row['status'] in
                {'CHANGED_REVIEW_REQUIRED', 'INITIAL_REVIEW_REQUIRED'}],
            's3_written': False, 'rds_written': False, 'service_eligible': False,
            'glue_invocations': 0, 'checkpoint_advanced': False}


def verify_source(source, selected, current, registry, raw, audit):
    domain, outputs = SOURCES[source]
    require(selected['status'] in {'CHANGED_REVIEW_REQUIRED', 'INITIAL_REVIEW_REQUIRED'}, 'FILE_SOURCE_NOT_READY')
    row = registry.get(source, {})
    approval = row.get('approval_ref')
    require(row.get('domain') == domain and row.get('storage_policy') == 'allowed'
            and isinstance(approval, str) and approval.strip(), 'FILE_SOURCE_STORAGE_REVIEW_REQUIRED')
    live = planner.capture_source(source, registry, raw, audit, set())
    require(live == current['sources'][source] and batch.select_latest(live, domain, source) ==
            (selected['fingerprint'], selected['key']), 'FILE_LIVE_SOURCE_CHANGED')
    key = selected['key']; run = key.split('/')[-2]; prefix = f'raw/{domain}/{source}'
    require(audit.audit_run(raw, prefix, source, key, set())['status'] == 'VERIFIED', 'FILE_RAW_AUDIT_FAILED')
    doc = audit.read_manifest(raw, key)
    require(doc.get('dataset_id') == source and doc.get('run_id') == run
            and doc.get('status') == 'RAW_STORED' and doc.get('service_eligible') is False
            and doc.get('mode') == 'file_download' and doc.get('storage_approval_ref') == approval,
            'FILE_NATIVE_DOWNLOAD_REQUIRED')
    files = doc['files']
    require(len(files) == 1 and planner.fingerprint(files) == selected['fingerprint'], 'FILE_REFERENCE_SET_MISMATCH')
    ref = {k: files[0][k] for k in ('key', 'sha256', 'bytes')}
    audit.check_ref(raw, ref, prefix, run)
    filename = PurePosixPath(ref['key']).name
    require(re.fullmatch(row['filename_regex'], filename, flags=re.I) and '\\' not in filename
            and ':' not in filename, 'FILE_NAME_MISMATCH')
    validation = doc.get('source_validation', {})
    require(type(validation.get('bytes')) is int and validation['bytes'] == ref['bytes'], 'FILE_DOWNLOAD_VALIDATION_MISMATCH')
    if len(outputs) == 2 or source == 'stores_package':
        require(row['format'] == 'zip' and validation.get('archive_crc') == 'PASS', 'FILE_ARCHIVE_VALIDATION_REQUIRED')
        encoding = None
    else:
        encoding = validation.get('encoding')
        require(row['format'] == 'csv' and encoding in {'cp949', 'utf-8-sig'}
                and type(validation.get('sample_rows')) is int and validation['sample_rows'] > 0,
                'FILE_CSV_VALIDATION_REQUIRED')
    return {'source': source, 'raw_manifest_key': key, 'raw_manifest_sha256': planner.digest(doc),
            'fingerprint': selected['fingerprint'], 'raw_file': ref, 'storage_approval_ref': approval,
            'encoding': encoding, 'outputs': list(outputs)}


def validate_review(review, source, evidence, *, initial):
    require(isinstance(review, dict) and set(review) == {'raw_manifest_key', 'raw_sha256', 'reference_period',
            'reviewed_by', 'review_ref', 'allow_initial'}, 'FILE_REVIEW_CONTRACT_REQUIRED')
    require(review['raw_manifest_key'] == evidence['raw_manifest_key'] and review['raw_sha256'] == evidence['raw_file']['sha256'],
            'FILE_REVIEW_SOURCE_MISMATCH')
    require(type(review['allow_initial']) is bool and (not initial or review['allow_initial']), 'FILE_INITIAL_REVIEW_REQUIRED')
    require(all(isinstance(review[k], str) and 0 < len(review[k].strip()) <= n
                for k, n in (('reviewed_by', 100), ('review_ref', 500))), 'FILE_EDITION_REVIEW_REQUIRED')
    period = review['reference_period']
    if source == 'bus_stops':
        require(period is None, 'BUS_REFERENCE_FROM_SOURCE_ROWS')
    else:
        require(isinstance(period, str), 'FILE_REFERENCE_PERIOD_REQUIRED')
        try:
            valid = date.fromisoformat(period + '-01' if source in {'stores_package', 'medical_package'} else period)
        except ValueError as exc:
            raise ValueError('FILE_REFERENCE_PERIOD_INVALID') from exc
        require(period == (valid.isoformat()[:7] if source in {'stores_package', 'medical_package'} else valid.isoformat()),
                'FILE_REFERENCE_PERIOD_INVALID')
    return review


def sha_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check_download(path, ref):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size == ref['bytes']
            and sha_file(path) == ref['sha256'], 'FILE_DOWNLOAD_HASH_MISMATCH')


def stage_members(source, archive, folder):
    """Copy only exact reviewed CSV members; never extract arbitrary archive paths."""
    outputs = SOURCES[source][1]
    result = {}
    if source not in {'medical_package', 'stores_package'}:
        name = 'crime_stats' if source == 'crime_stats' else 'bus_stops'
        target = folder / 'raw' / name / archive.name
        target.parent.mkdir(parents=True)
        shutil.copyfile(archive, target)
        return {outputs[0]: (target, None)}
    with zipfile.ZipFile(archive) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        require(len(infos) <= 50000 and len({i.filename for i in infos}) == len(infos), 'FILE_ARCHIVE_MEMBER_SET_INVALID')
        for name in outputs:
            candidates = [i for i in infos if re.fullmatch(MEMBERS[name], PurePosixPath(i.filename).name, re.I)]
            require(len(candidates) == 1, 'FILE_ARCHIVE_MEMBER_MISSING_OR_AMBIGUOUS')
            info = candidates[0]; member = PurePosixPath(info.filename)
            require(not member.is_absolute() and '..' not in member.parts and '\\' not in info.filename
                    and ':' not in info.filename and not info.flag_bits & 1 and 0 < info.file_size <= MAX_MEMBER,
                    'FILE_ARCHIVE_MEMBER_UNSAFE')
            target = folder/'raw'/name/member.name
            target.parent.mkdir(parents=True)
            with z.open(info) as src, target.open('xb') as dest:
                shutil.copyfileobj(src, dest, length=1024**2)
            require(target.stat().st_size == info.file_size, 'FILE_ARCHIVE_MEMBER_SIZE_MISMATCH')
            result[name] = (target, info.filename)
    return result


def crime_columns(path, encoding):
    with path.open(encoding=encoding, newline='') as stream:
        header = next(csv.reader(stream), [])
    by_district = {}
    for col in header:
        compact = re.sub(r'\s+', '', col)
        district = compact.removeprefix('서울')
        if compact.startswith('서울') and district in DISTRICTS:
            require(district not in by_district, 'CRIME_DISTRICT_COLUMN_DUPLICATE')
            by_district[district] = col
    require(set(by_district) == DISTRICTS, 'CRIME_25_DISTRICT_COLUMNS_REQUIRED')
    return [by_district[d] for d in sorted(DISTRICTS)]


def replay(root, run, source, evidence, review, raw, *, download=None, processor=None):
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, verify, token
    from data.common.preprocessing_d06_d07_d08 import Source, process
    import pyarrow.parquet as pq
    token(run)
    processor = processor or process
    if download is None:
        from data.pipelines.run_raw_etl_pilot import download
    domain, outputs = SOURCES[source]
    base = safe(root, f'storage/interim/{domain}/d06_d07_d08/runs/{run}')
    rejected = safe(root, f'storage/rejected/{domain}/d06_d07_d08/runs/{run}')
    require(all(not (base/n).exists() and not (rejected/n).exists() for n in outputs), 'FILE_OUTPUT_ALREADY_EXISTS')
    results = {}
    with tempfile.TemporaryDirectory(prefix='eh-file-replay-') as directory:
        temp = Path(directory).resolve(); ref = evidence['raw_file']
        local = temp / PurePosixPath(ref['key']).name
        download(raw, ref, local); check_download(local, ref)
        staged = stage_members(source, local, temp/'selected')
        for name, (path, member) in staged.items():
            member_ref = file_entry(path, temp/'selected')
            view = Source(temp/'selected')
            overrides = {'reference': review['reference_period']}
            if evidence['encoding'] is not None:
                overrides['encoding'] = evidence['encoding']
            try:
                report = processor(view, name, base, 'parquet', rejected_out=rejected, run_id=run,
                                   source_overrides=overrides,
                                   crime_columns=crime_columns(path, evidence['encoding']) if name == 'crime_district' else None)
            finally:
                view.close()
            verify(temp/'selected', [member_ref])
            folder = base/name
            manifest = read_json(folder/'manifest.json')
            require(report['result'] in {'PASS', 'WARNING'} and report['limited_test'] is None
                    and report['reconciliation_difference'] == 0 and manifest['run_id'] == run
                    and manifest['source_sha256'] == member_ref['sha256']
                    and manifest['source_reference_period'] == review['reference_period'], 'FILE_PREPROCESS_VALIDATION_FAILED')
            verify(folder, manifest['files'])
            pf = pq.ParquetFile(folder/(name+'_cleaned.parquet'))
            require(pf.metadata.num_rows == report['output_records'] > 0, 'FILE_PREPROCESS_ROW_COUNT_MISMATCH')
            if name == 'crime_district':
                require(report['output_records'] == report['accepted'] * 25, 'CRIME_OUTPUT_COVERAGE_MISMATCH')
                ids = {re.sub(r'\s+', '', x).removeprefix('서울') for x in pf.read(columns=['region_name'])['region_name'].unique().to_pylist()}
                require(ids == DISTRICTS, 'CRIME_OUTPUT_DISTRICTS_MISMATCH')
            else:
                require(report['output_records'] == report['accepted'], 'FILE_OUTPUT_RECONCILIATION_FAILED')
            results[name] = {'run_id': run, 'rows': report['output_records'], 'quality': report['result'],
                             'source_member': member, 'source_member_sha256': member_ref['sha256'],
                             'manifest': file_entry(folder/'manifest.json', root)}
        check_download(local, ref)
    return results


def district_index(rows):
    """Exact names from a pinned Seoul region master; no dong inference."""
    names = {}
    for row in rows:
        name, code = row.get('sigungu_name'), row.get('sigungu_code')
        require(name in DISTRICTS and isinstance(code, str) and re.fullmatch(r'11\d{3}', code),
                'CRIME_DISTRICT_REFERENCE_INVALID')
        require(name not in names or names[name] == code, 'CRIME_DISTRICT_REFERENCE_CONFLICT')
        names[name] = code
    require(set(names) == DISTRICTS and len(set(names.values())) == 25, 'CRIME_DISTRICT_REFERENCE_INCOMPLETE')
    return names


def crime_reference_rows(rows, names, source_sha, reference_period):
    """Keep source cells (including unknown counts) independent. No safety score."""
    result, ids, cells, coverage = [], set(), set(), {}
    require(set(names) == DISTRICTS and len(set(names.values())) == 25, 'CRIME_DISTRICT_REFERENCE_INCOMPLETE')
    for r in rows:
        rid = r.get('record_id')
        require(isinstance(rid, str) and planner.SHA.fullmatch(rid) and rid not in ids
                and r.get('source_version') == 'sha256:' + source_sha
                and r.get('source_dataset_id') == 'crime_district'
                and r.get('region_level') == 'SIGUNGU'
                and r.get('quality_status') in ('PASS', 'WARNING'), 'CRIME_HANDLING_LINEAGE_INVALID')
        major, minor, label, locator = (r.get(k) for k in ('crime_major', 'crime_minor', 'region_name', 'source_locator'))
        require(all(isinstance(x, str) and x.strip() for x in (major, minor, label, locator)), 'CRIME_HANDLING_KEY_INVALID')
        district = re.sub(r'\s+', '', label).removeprefix('서울')
        require(label.startswith('서울') and district in names, 'CRIME_HANDLING_DISTRICT_INVALID')
        cell = (major, minor, district)
        require(cell not in cells, 'CRIME_HANDLING_DUPLICATE_CELL')
        ids.add(rid); cells.add(cell)
        coverage.setdefault((major, minor), set()).add(district)
        status, count = r.get('crime_count_status'), r.get('crime_count')
        require(status in ('VALID', 'NOT_PROVIDED', 'INVALID_VALUE', 'PARSE_FAILED'), 'CRIME_HANDLING_COUNT_STATUS_INVALID')
        require((type(count) is int and count >= 0) if status == 'VALID' else count is None,
                'CRIME_HANDLING_COUNT_INVALID')
        require(r.get('reference_period') in (None, reference_period), 'CRIME_HANDLING_REFERENCE_PERIOD_MISMATCH')
        result.append(dict(record_id=rid, crime_major=major, crime_minor=minor, region_name_raw=label,
                           sigungu_code_candidate=names[district], mapping_status='SNAPSHOT_NAME_CANDIDATE',
                           crime_count=count, crime_count_status=status, source_dataset_id='crime_district',
                           source_version=r['source_version'], source_locator=locator, reference_period=reference_period,
                           admin_dong_id=None, service_eligible=False, safety_score=None))
    require(result and all(districts == DISTRICTS for districts in coverage.values()), 'CRIME_HANDLING_COVERAGE_INCOMPLETE')
    return sorted(result, key=lambda r: r['record_id'])


def handle_crime(root, run, evidence, review, output, safety_reference_run):
    """Use the existing reviewed snapshot's geography and output schema.

    Only the district reference is regenerated. Never copy restricted safety raw
    files or claim that the other safety references were refreshed.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq
    from data.common.manifest import file_entry, read_json, write_json_atomic
    from data.common.promotion import safe, verify, token
    from data.pipelines import safety_snapshot_adapters as safety
    token(run); token(safety_reference_run)
    prior = safety.inspect_snapshot(root, safety_reference_run)
    folder = safe(root, f'storage/interim/safety/d06_d07_d08/runs/{run}/crime_district')
    manifest_path = folder/'manifest.json'
    entry = output['manifest']
    require(entry == file_entry(manifest_path, root), 'CRIME_PREPROCESS_MANIFEST_CHANGED')
    manifest = read_json(manifest_path)
    require(manifest['source_sha256'] == evidence['raw_file']['sha256']
            and manifest['source_reference_period'] == review['reference_period']
            and manifest['run_id'] == run and manifest['limit'] is None, 'CRIME_PREPROCESS_BINDING_MISMATCH')
    verify(folder, manifest['files'])
    master = next(e for e in prior['geography'] if Path(e['path']).name == 'admin_region_master.parquet')
    schema_ref = prior['results']['crime_district_reference']['output']
    inputs = [entry, master, schema_ref, prior['manifest'], *[e for e in prior['geography'] if e != master]]
    names = district_index(pq.read_table(safe(root, master['path']), columns=['sigungu_name','sigungu_code']).to_pylist())
    table = pq.read_table(folder/'crime_district_cleaned.parquet'); table.validate(full=True)
    require(table.num_rows == output['rows'], 'CRIME_PREPROCESS_COUNT_MISMATCH')
    rows = crime_reference_rows(table.to_pylist(), names, evidence['raw_file']['sha256'], review['reference_period'])
    schema = pq.ParquetFile(safe(root, schema_ref['path'])).schema_arrow
    require(set(schema.names) == set(rows[0]) and len(schema.names) == len(rows[0]), 'CRIME_EXISTING_SCHEMA_REVIEW_REQUIRED')
    result = pa.Table.from_pylist(rows, schema=schema)
    require(result.to_pylist() == rows, 'CRIME_OUTPUT_TYPE_MISMATCH')
    verify(root, inputs); verify(folder, manifest['files'])
    out = safe(root, f'storage/.runs/crime_district_update/{run}')
    require(not out.exists(), 'CRIME_HANDLING_OUTPUT_EXISTS')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='crime-', dir=out.parent) as temp:
        stage = Path(temp)/'result'; stage.mkdir()
        target = stage/'crime_district_reference.parquet'
        pq.write_table(result, target, compression='zstd')
        require(pq.read_table(target).equals(result), 'CRIME_HANDLING_READBACK_MISMATCH')
        ref = file_entry(target, root); ref['path'] = (out/target.name).relative_to(root).as_posix()
        report = {'status':'CRIME_DISTRICT_REFERENCE_PENDING_REVIEW','run_id':run,
                  'dataset_id':'crime_district_reference','source':evidence,'review':review,
                  'reference_run':safety_reference_run,'inputs':inputs,
                  'output':ref,'rows':len(rows),'districts':25,
                  'null_counts':sum(r['crime_count'] is None for r in rows),
                  'service_eligible':False,'s3_written':False,'rds_written':False,
                  'glue_invocations':0,'reproducibility':'NOT_RUN',
                  'excluded_datasets':['security_lights','street_lights']}
        write_json_atomic(stage/'report.json',report)
        verify(root, inputs); verify(folder, manifest['files'])
        stage.rename(out)
    return report


def execute(root, config, baseline, current, registry, raw, audit, *, reviews, run, save,
            verifier=verify_source, replayer=replay, safety_reference_run=None, crime_handler=handle_crime):
    result = plan(config, baseline, current)
    require(isinstance(reviews, dict) and set(reviews) <= set(SOURCES), 'FILE_REVIEW_SCOPE_INVALID')
    require(set(reviews) <= set(result['ready_sources']), 'FILE_REVIEW_NOT_READY')
    if safety_reference_run is not None:
        require('crime_stats' in reviews, 'CRIME_REVIEW_REQUIRED_FOR_HANDLING')
        require('admin_region_master' not in planner.plan(config, baseline, current)['affected_tasks'],
                'CRIME_GEOGRAPHY_CHANGED_REVIEW_REQUIRED')
    result.update(status='RUNNING', completed={}, blocked_sources=[n for n, r in result['sources'].items() if r['status']=='BLOCKED'])
    save(result)
    try:
        for source in sorted(reviews):
            selected = result['sources'][source]
            evidence = verifier(source, selected, current, registry, raw, audit)
            review = validate_review(reviews[source], source, evidence, initial=selected['status']=='INITIAL_REVIEW_REQUIRED')
            outputs = replayer(root, run, source, evidence, review, raw)
            require(set(outputs) == set(SOURCES[source][1]), 'FILE_OUTPUT_SET_MISMATCH')
            require(verifier(source, selected, current, registry, raw, audit) == evidence, 'FILE_SOURCE_CHANGED_DURING_PROCESSING')
            result['completed'][source] = {'source': evidence, 'review': review, 'outputs': outputs}
            if source == 'crime_stats' and safety_reference_run is not None:
                handled = crime_handler(root, run, evidence, review, outputs['crime_district'], safety_reference_run)
                require(handled['status'] == 'CRIME_DISTRICT_REFERENCE_PENDING_REVIEW'
                        and handled['service_eligible'] is False, 'CRIME_HANDLING_NOT_VERIFIED')
                require(verifier(source, selected, current, registry, raw, audit) == evidence, 'CRIME_SOURCE_CHANGED_DURING_HANDLING')
                result['completed'][source]['handling'] = handled
            save(result)
        result['status'] = 'FILE_PREPROCESSING_PENDING_HANDLING_REVIEW' if result['completed'] else 'NO_REVIEWED_FILE_SOURCE_READY'
    except Exception as exc:
        result.update(status='BLOCKED_REVIEW_REQUIRED', error_type=type(exc).__name__)
        save(result); raise
    result['pending_sources'] = sorted(set(result['ready_sources']) - set(result['completed']))
    save(result); return result


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline', required=True, type=Path); p.add_argument('--current', required=True, type=Path)
    p.add_argument('--reviews', type=Path, help='Exact private JSON of approved changed/initial files; omit for offline plan')
    p.add_argument('--safety-reference-run', help='Pinned existing safety run; handle reviewed changed crime only')
    a = p.parse_args(argv); root = planner.DATA
    if a.safety_reference_run and not a.reviews: p.error('--safety-reference-run requires --reviews')
    config = read_json(root/'configs/update_dependencies.json')
    baseline, current = map(read_json, (a.baseline, a.current))
    run = new_run_id(); path = root/'storage/.runs/file_source_update'/run/'report.json'
    save = lambda doc: write_json_atomic(path, doc)
    result = plan(config, baseline, current)
    save(result)
    if a.reviews:
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local, audit_raw_backfill as audit
        load_dotenv(root.parent/'.env', override=False)
        result = execute(root, config, baseline, current, local.registry(), local.storage_client(), audit,
                         reviews=read_json(a.reviews), run=run, save=save, safety_reference_run=a.safety_reference_run)
    for name, row in result['sources'].items(): print(name, '|', row['status'])
    print('PROCESSED SOURCES:', len(result.get('completed', {})))
    print('REPORT:', path)
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0\nSERVICE ELIGIBLE: False')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
