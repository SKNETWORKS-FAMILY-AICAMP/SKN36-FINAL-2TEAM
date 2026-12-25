"""Isolated local finance/law replay. No AWS, service promotion, or global output overwrite."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

TASKS = {
    'brokerage_fee_rules': ('preprocessing/preprocess_brokerage_laws.py',
                            'preprocessing/preprocess_brokerage_tables.py',
                            'handling/finance/handle_brokerage_fee.py'),
    'rental_law_snapshot': ('preprocessing/preprocess_rental_laws.py',
                            'handling/legal/handle_laws.py', 'handling/legal/common.py',
                            'common/manifest.py', 'common/promotion.py', 'common/validation.py',
                            'common/redaction.py'),
}
OUTPUTS = {'brokerage_fee_rules': {'brokerage_fee_rules.parquet'},
           'rental_law_snapshot': {'law_records.jsonl', 'law_article_nodes.jsonl'}}
STATUS = 'FINANCE_LEGAL_LOCAL_REPLAY_PENDING_REVIEW'


def require(ok, code):
    if not ok:
        raise ValueError(code)


def inputs(root, task, args):
    from data.common.manifest import file_entry, read_json
    from data.common.promotion import safe, verify
    require(task in TASKS, 'FINANCE_LEGAL_TASK_INVALID')
    if task == 'brokerage_fee_rules':
        files = [args.laws, args.tables]
    else:
        folder = args.source_folder
        require(folder.parent == root / 'storage/raw/legal/rental_laws/runs', 'RENTAL_LAW_SOURCE_SCOPE_INVALID')
        raw = safe(root, (folder / 'rental_laws.json').relative_to(root).as_posix())
        manifest = safe(root, (folder / 'manifest.json').relative_to(root).as_posix())
        doc = read_json(manifest)
        require(doc.get('dataset_id') == 'rental_laws' and doc.get('run_id') == folder.name
                and doc.get('status') == 'success', 'RENTAL_LAW_NATIVE_MANIFEST_INVALID')
        reference = doc.get('reference_date')
        require(isinstance(reference, str) and date.fromisoformat(reference).isoformat() == reference, 'RENTAL_LAW_REFERENCE_DATE_INVALID')
        entry = file_entry(raw, root)
        require(entry in doc.get('files', []), 'RENTAL_LAW_NATIVE_INPUT_MISMATCH')
        verify(root, [entry])
        files = [raw, manifest]
    files += [safe(root, name) for name in TASKS[task]]
    require(all(p.is_file() and not p.is_symlink() and p.stat().st_size > 0 for p in files), 'FINANCE_LEGAL_INPUT_MISSING')
    return sorted([file_entry(p, root) for p in files], key=lambda e: e['path'])


def read_rows(path):
    if path.suffix == '.parquet':
        import pyarrow.parquet as pq
        return pq.ParquetFile(path).read().to_pylist()
    return [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def validate_rows(task, folder, evidence):
    rows = {name: read_rows(folder / name) for name in OUTPUTS[task]}
    for name, records in rows.items():
        # Article nodes can be empty for an otherwise valid law; record output cannot.
        require(records or name == 'law_article_nodes.jsonl', 'FINANCE_LEGAL_OUTPUT_EMPTY')
        ids = [r.get('handled_record_id') for r in records]
        require(all(isinstance(x, str) and x for x in ids) and len(ids) == len(set(ids)), 'FINANCE_LEGAL_OUTPUT_ID_INVALID')
        require(all(r.get('handling_quality_status') in ('PASS', 'WARNING') and r.get('service_eligible', False) is False for r in records), 'FINANCE_LEGAL_OUTPUT_QUALITY_INVALID')
    hashes = {Path(e['path']).name: e['sha256'] for e in evidence}
    if task == 'brokerage_fee_rules':
        records = rows['brokerage_fee_rules.parquet']
        require(all(r.get('source_version') == hashes['brokerage_tables.json'] and r.get('legal_reference_status') == 'UNVERIFIED'
                    and r.get('legal_reference_candidate_ids') and r.get('input_record_id') == r.get('record_id') for r in records), 'BROKERAGE_OUTPUT_LINEAGE_INVALID')
    else:
        records = rows['law_records.jsonl']
        nodes = rows['law_article_nodes.jsonl']
        require(all(r.get('source_version') == hashes['rental_laws.json'] and r.get('input_record_id') == r.get('record_id') for r in records), 'RENTAL_LAW_LINEAGE_INVALID')
        article_ids = {r['handled_record_id'] for r in records if r.get('record_type') == 'article'}
        record_ids = {r['record_id'] for r in records}
        require(all(r.get('article_id') in article_ids and r.get('input_record_id') in record_ids for r in nodes), 'RENTAL_LAW_NODE_LINEAGE_INVALID')
    return {name: len(records) for name, records in rows.items()}


def invoke(repo, module, *args, code=None):
    command = [sys.executable, '-E', '-s', '-B'] + (['-c', code] if code is not None else ['-m', module]) + list(args)
    subprocess.run(command, cwd=repo, check=True, timeout=600, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run(root, task, args, run_id, out):
    from data.common.manifest import file_entry, read_json, write_json_atomic
    from data.common.promotion import verify
    evidence = inputs(root, task, args)
    verify(root, evidence)
    require(not out.exists(), 'FINANCE_LEGAL_OUTPUT_EXISTS')
    out.parent.mkdir(parents=True, exist_ok=True)
    # Keep the temporary repository on the same volume, but avoid nesting it
    # under the task-specific output path (Windows MAX_PATH compatibility).
    from data.common.promotion import safe
    work_parent = safe(root, 'storage/.runs')
    work_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='fl-', dir=work_parent) as tmp:
        work = Path(tmp)
        repo = work / 'repo'
        data = repo / 'data'
        # Keep original data and source paths out of the process's output directory.
        for name in TASKS[task]:
            dest = data / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / name, dest)
        for name in ('', 'preprocessing', 'handling', 'handling/finance', 'handling/legal', 'common'):
            folder = data / name
            folder.mkdir(parents=True, exist_ok=True)
            (folder / '__init__.py').touch()
        if task == 'brokerage_fee_rules':
            raw = data / 'storage/raw/legal'
            raw.mkdir(parents=True)
            shutil.copyfile(args.laws, raw / 'brokerage_laws.json')
            shutil.copyfile(args.tables, raw / 'brokerage_tables.json')
            copied = {args.laws: raw / 'brokerage_laws.json', args.tables: raw / 'brokerage_tables.json'}
            for src, dest in copied.items():
                expected = next(e for e in evidence if e['path'] == src.relative_to(root).as_posix())
                require(all(file_entry(dest, data)[k] == expected[k] for k in ('sha256', 'bytes')), 'FINANCE_LEGAL_COPY_MISMATCH')
            verify(data, [e for e in evidence if e['path'] in TASKS[task]])
            for rel in TASKS[task]:
                invoke(repo, 'data.' + rel[:-3].replace('/', '.'))
            source = data / 'storage/processed/.staging/finance_legal'
            reference = None
        else:
            relative = args.source_folder.relative_to(root)
            dest = data / relative
            dest.mkdir(parents=True)
            for name in ('rental_laws.json', 'manifest.json'):
                shutil.copyfile(args.source_folder / name, dest / name)
            verify(data, evidence)
            reference = read_json(dest / 'manifest.json')['reference_date']
            invoke(repo, 'data.preprocessing.preprocess_rental_laws', dest.name)
            manifests = list((data / 'storage/interim/legal/rental_laws/runs').glob('*/manifest.json'))
            require(len(manifests) == 1, 'RENTAL_LAW_PREPROCESS_RUN_NOT_UNIQUE')
            pre = read_json(manifests[0])
            require(pre.get('source_run_id') == dest.name and pre.get('reference_date') == reference and pre.get('status') == 'success', 'RENTAL_LAW_PREPROCESS_MANIFEST_INVALID')
            invoke(repo, None, reference, run_id, manifests[0].parent.name,
                   code='import sys; from datetime import date; from data.handling.legal.handle_laws import main; main(date.fromisoformat(sys.argv[1]), run_id=sys.argv[2], preprocess_run=sys.argv[3])')
            source = data / 'storage/processed/.staging/legal_rag/runs' / run_id
        result = work / 'result'
        result.mkdir()
        for name in OUTPUTS[task]:
            require((source / name).is_file(), 'FINANCE_LEGAL_OUTPUT_MISSING')
            shutil.copyfile(source / name, result / name)
        counts = validate_rows(task, result, evidence)
        verify(root, evidence)
        refs = []
        for name in sorted(OUTPUTS[task]):
            entry = file_entry(result / name, root)
            entry['path'] = (out / name).relative_to(root).as_posix()
            refs.append(entry)
        write_json_atomic(result / 'report.json', {'task': task, 'run_id': run_id, 'status': STATUS,
                          'reference_date': reference, 'inputs': evidence, 'outputs': refs, 'rows': counts,
                          'source_binding_verified': False, 'service_eligible': False,
                          'reproducibility': 'NOT_RUN', 'pytest_status': 'NOT_RUN', 'db_writes': 0})
        result.rename(out)
    return {'status': STATUS}


def validate(root, task, run_id, folder, expected_inputs):
    from data.common.manifest import read_json
    from data.common.promotion import verify
    report = read_json(folder / 'report.json')
    require(report.get('task') == task and report.get('run_id') == run_id and report.get('status') == STATUS
            and report.get('inputs') == expected_inputs and report.get('service_eligible') is False
            and report.get('source_binding_verified') is False and report.get('db_writes') == 0,
            'FINANCE_LEGAL_REPORT_INVALID')
    refs = report['outputs']
    require(len(refs) == len(OUTPUTS[task]) and {e['path'] for e in refs} == {(folder / name).relative_to(root).as_posix() for name in OUTPUTS[task]}, 'FINANCE_LEGAL_OUTPUT_SET_MISMATCH')
    verify(root, refs)
    require(report['rows'] == validate_rows(task, folder, expected_inputs), 'FINANCE_LEGAL_ROW_COUNT_MISMATCH')
    return {'status': STATUS, 'native_run_id': run_id, 'dataset_id': task, 'report': (folder / 'report.json').relative_to(root).as_posix(),
            'reproducibility': 'NOT_RUN', 'service_eligible': False}
