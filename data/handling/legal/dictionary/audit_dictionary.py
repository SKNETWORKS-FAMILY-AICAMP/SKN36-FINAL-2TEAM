"""Audit draft dictionary and local corpus without modifying source or approval state."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import tempfile
import unicodedata


def normalize(value):
    if not isinstance(value, str):
        return ""
    return "".join(unicodedata.normalize("NFC", value).casefold().split())


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load_config(config):
    manifest = read_json(config / "manifest.json")
    require(manifest["production_enabled"] is False, "Draft must be disabled")
    expected_files = {"terms.yaml", "aliases.yaml", "issues.yaml", "issue_evidence.yaml", "routing_hints.json", "source_variants.json"}
    require(set(manifest["files"]) == expected_files, "Manifest file set mismatch")
    for filename in sorted(expected_files):
        raw = (config / filename).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == manifest["files"][filename], f"Hash mismatch: {filename}")
    data = {}
    for name in ("terms", "aliases", "issues", "issue_evidence"):
        path = config / f"{name}.yaml"
        require(hashlib.sha256(path.read_bytes()).hexdigest() == manifest["files"][path.name], f"Hash mismatch: {path.name}")
        data[name] = read_json(path)
    terms, aliases, issues, evidence = (data[n] for n in ("terms", "aliases", "issues", "issue_evidence"))
    term_ids = {r["term_id"] for r in terms}
    issue_ids = {r["issue_id"] for r in issues}
    require(len(term_ids) == len(terms) == manifest["counts"]["terms"], "Invalid term IDs/count")
    require(len({normalize(r['canonical']) for r in terms}) == len(terms), "Duplicate canonical terms")
    require(len({r['alias_id'] for r in aliases}) == len(aliases) == manifest["counts"]["aliases"], "Invalid alias IDs/count")
    require(len({(r['term_id'], normalize(r['text'])) for r in aliases}) == len(aliases), "Duplicate alias mappings")
    require(len(issue_ids) == len(issues) == manifest["counts"]["issues"], "Invalid issue IDs/count")
    require(len(evidence) == len(issue_ids) and {r['issue_id'] for r in evidence} == issue_ids, "Evidence issue mismatch")
    require(all(r['term_id'] in term_ids and normalize(r['text']) and r['relation'] == 'QUERY_HINT' and r['review_status'] == 'PENDING' for r in aliases), "Invalid alias mapping")
    require(all(r['term_ids'] and set(r['term_ids']) <= term_ids for r in issues), "Invalid issue mapping")
    require(all(r['coverage_gate_enabled'] is False and not r['required_evidence'] and not r['optional_evidence'] for r in evidence), "Unverified evidence must remain disabled")
    return manifest, data


def audit(config, corpus, kiwi_path=None):
    manifest, data = load_config(config)
    terms = data['terms']
    aliases = defaultdict(set)
    for a in data['aliases']:
        aliases[normalize(a['text'])].add(a['term_id'])
    ambiguous = {a: sorted(ids) for a, ids in aliases.items() if len(ids) > 1}
    kiwi_df = {}
    if kiwi_path:
        kiwi = read_json(kiwi_path)
        require(kiwi.get('source_run_id') == manifest['source_run_id'], 'Kiwi source run mismatch')
        kiwi_df = {normalize(r['term']): r['document_frequency'] for r in kiwi['candidates']}
    needles = {t['term_id']: normalize(t['canonical']) for t in terms}
    counts = Counter()
    types = defaultdict(Counter)
    sources = defaultdict(Counter)
    record_count = 0
    with corpus.open(encoding='utf-8-sig') as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f'Invalid corpus JSON at line {line_no}') from exc
            record_count += 1
            fields = [normalize(row.get(k)) for k in ('original_text', 'article_title')]
            for tid, needle in needles.items():
                if any(needle in field for field in fields):
                    counts[tid] += 1
                    types[tid][row.get('record_type') or 'UNKNOWN'] += 1
                    sources[tid][row.get('law_name') or row.get('document_name') or 'UNKNOWN'] += 1
    require(record_count > 0, 'Empty corpus')
    results = []
    for t in terms:
        tid = t['term_id']
        results.append({'term_id': tid, 'canonical': t['canonical'], 'literal_record_count': counts[tid], 'kiwi_document_frequency': kiwi_df.get(needles[tid]) if kiwi_path else None, 'record_types': dict(types[tid]), 'source_counts': dict(sources[tid]), 'status': 'MATCH_CANDIDATE' if counts[tid] else 'NEEDS_VARIANT_OR_SOURCE_REVIEW'})
    return {'dictionary_version': manifest['dictionary_version'], 'source_run_id': manifest['source_run_id'], 'record_count': record_count, 'counts': manifest['counts'], 'canonical_literal_matched': sum(r['literal_record_count'] > 0 for r in results), 'canonical_literal_unmatched': sum(r['literal_record_count'] == 0 for r in results), 'kiwi_exact_overlap': sum(needles[t['term_id']] in kiwi_df for t in terms) if kiwi_path else None, 'ambiguous_aliases': ambiguous, 'terms': results, 'production_enabled': False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path, default=Path(__file__).resolve().parents[3] / 'configs' / 'legal_dictionary')
    p.add_argument('--corpus', type=Path, required=True)
    p.add_argument('--kiwi', type=Path)
    p.add_argument('--out', type=Path, default=Path(tempfile.gettempdir()) / 'escapehome_dictionary_v01_audit.json')
    args = p.parse_args()
    try:
        report = audit(args.config, args.corpus, args.kiwi)
        require(args.out.resolve() not in {args.corpus.resolve(), *(p.resolve() for p in args.config.glob('*'))}, 'Output would overwrite input')
        if args.kiwi:
            require(args.out.resolve() != args.kiwi.resolve(), 'Output would overwrite Kiwi input')
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(1, f'AUDIT FAILED: {exc}\n')
    print('=== DICTIONARY STRUCTURE: PASS ===')
    print('COUNTS:', report['counts'])
    print('CORPUS RECORDS:', report['record_count'])
    print('LITERAL MATCHED:', report['canonical_literal_matched'])
    print('LITERAL UNMATCHED:', report['canonical_literal_unmatched'])
    print('KIWI EXACT OVERLAP:', report['kiwi_exact_overlap'])
    print('AMBIGUOUS ALIASES:', len(report['ambiguous_aliases']))
    print('\n=== UNMATCHED TERMS ===')
    for r in report['terms']:
        if not r['literal_record_count']:
            print(r['canonical'])
    print('PRODUCTION ENABLED: False')
    print('OUTPUT:', args.out)


if __name__ == '__main__':
    main()
