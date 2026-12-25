"""Read-only reference to the existing processed candidate index; never an update receipt."""
from pathlib import Path
import argparse
import re

from data.pipelines import plan_update_batch as planner

REFERENCE_TASKS = {'legal_conversion_rules': 'finance', 'law_review_corpus': 'legal'}


def require(ok, code):
    if not ok:
        raise ValueError(code)


def select(keys):
    selected = {}
    for task, domain in REFERENCE_TASKS.items():
        pattern = rf'processed/candidates/{domain}/{task}/runs/\d{{8}}T\d{{6}}Z_[0-9a-f]{{32}}/manifest\.json'
        matches = [key for key in keys if isinstance(key, str) and re.fullmatch(pattern, key)]
        require(len(matches) == 1, 'FINANCE_LEGAL_CANDIDATE_NOT_UNIQUE:' + task)
        selected[task] = matches[0]
    return selected


def inspect(keys, verify):
    result = {}
    for task, key in select(keys).items():
        row = verify(key)
        require(row.get('storage_status') == 'EXISTING_CANDIDATE_VERIFIED' and row.get('dataset_id') == task
                and row.get('domain') == REFERENCE_TASKS[task] and row.get('processed_manifest_key') == key
                and row.get('service_eligible') is False and row.get('source_approval_revalidated') is False
                and row.get('service_approval_revalidated') is False, 'FINANCE_LEGAL_CANDIDATE_BLOCKED:' + task)
        files = row.get('files')
        require(isinstance(files, list) and files, 'FINANCE_LEGAL_CANDIDATE_EMPTY')
        if task == 'legal_conversion_rules':
            require([Path(f['key']).name for f in files] == ['legal_conversion_rules.jsonl'], 'CONVERSION_OUTPUT_SET_MISMATCH')
        result[task] = {'status': 'EXISTING_S3_CANDIDATE_REFERENCE_VERIFIED', 'manifest_key': key,
                        'files': files, 'fresh_source_binding_verified': False, 'service_eligible': False}
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    p.add_argument('--verify-existing', action='store_true', help='Explicit S3 read-only verification; no Glue')
    a = p.parse_args(argv)
    from data.pipelines import run_handling_integration as existing
    root = a.data_root.resolve()
    keys = existing.candidate_keys(root)
    try:
        if a.verify_existing:
            from dotenv import load_dotenv
            from data.pipelines import run_local_backfill as local, run_processed_etl as etl, audit_raw_backfill as audit
            load_dotenv(root.parent / '.env', override=False)
            target = etl.processed_client(local.storage_client())
            rows = inspect(keys, lambda key: existing.verify_existing_candidate(target, key, read_manifest=audit.read_manifest, check_ref=audit.check_ref))
            for task, row in rows.items():
                print(task, '|', row['status'], '| FILES:', len(row['files']))
        else:
            for task, key in select(keys).items():
                print(task, '| PINNED_CANDIDATE_NOT_REVERIFIED |', key)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(1, 'FINANCE LEGAL REFERENCE BLOCKED: ' + type(exc).__name__ + '\n')
    print('FRESH SOURCE BINDING VERIFIED: False\nPROCESSORS EXECUTED: 0\nSERVICE ELIGIBLE: False')
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
