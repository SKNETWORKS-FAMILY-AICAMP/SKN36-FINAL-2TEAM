"""Find candidate source records for the 12 missing literal terms. Read-only."""
import argparse
import json
from pathlib import Path
from collections import Counter
import tempfile
from .audit_dictionary import load_config, normalize, require
from .query_dictionary import CONFIG, read_checked


def audit_variants(config, corpus):
    manifest, data = load_config(config)
    rules = read_checked(config, manifest, 'source_variants.json')
    terms = {r['term_id']: r['canonical'] for r in data['terms']}
    results = []
    for r in rules:
        require(terms[r['term_id']] == r['canonical'], 'Variant term mismatch')
        results.append({'term_id': r['term_id'], 'canonical': r['canonical'], 'phrase_count': 0,
                        'cooccurrence_only_count': 0, 'sources': Counter(), 'sample_record_ids': []})
    with corpus.open(encoding='utf-8-sig') as f:
        for line in f:
            if not line.strip():
                continue
            row = json.loads(line)
            fields = [normalize(row.get(k)) for k in ('original_text', 'article_title')]
            for rule, res in zip(rules, results):
                direct = any(normalize(v) in text for v in rule['phrase_candidates'] for text in fields)
                co = any(all(normalize(v) in text for v in group) for group in rule['cooccurrence_candidates'] for text in fields)
                if not (direct or co):
                    continue
                res['phrase_count' if direct else 'cooccurrence_only_count'] += 1
                res['sources'][row.get('law_name') or row.get('document_name') or 'UNKNOWN'] += 1
                rid = row.get('handled_record_id')
                if rid and len(res['sample_record_ids']) < 10:
                    res['sample_record_ids'].append(rid)
    for res in results:
        res['status'] = 'REVIEW_CANDIDATES' if res['phrase_count'] or res['cooccurrence_only_count'] else 'SOURCE_REVIEW_REQUIRED'
    return {'dictionary_version': manifest['dictionary_version'], 'source_run_id': manifest['source_run_id'], 'production_enabled': False, 'results': results}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path, default=CONFIG)
    p.add_argument('--corpus', type=Path, required=True)
    args = p.parse_args()
    try:
        report = audit_variants(args.config, args.corpus)
        out = Path(tempfile.gettempdir()) / 'escapehome_dictionary_v011_variant_audit.json'
        require(out.resolve() != args.corpus.resolve(), 'Output would overwrite corpus')
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(1, f'AUDIT FAILED: {exc}\n')
    print('=== SOURCE VARIANT AUDIT ===')
    for r in report['results']:
        print(f"{r['canonical']}: phrase={r['phrase_count']} cooccurrence_only={r['cooccurrence_only_count']} {r['status']}")
    print('PRODUCTION ENABLED: False')
    print('OUTPUT:', out)


if __name__ == '__main__':
    main()
