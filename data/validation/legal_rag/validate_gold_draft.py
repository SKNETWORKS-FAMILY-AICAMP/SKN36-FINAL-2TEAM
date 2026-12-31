"""Validate DEV candidate selection; never approve gold or production sources."""
import argparse
import json
import unicodedata
from collections import Counter
from pathlib import Path

from data.validation.legal_rag.export_gold_review import build_packet
from data.validation.legal_rag.map_gold_sources import read_jsonl, sha256


def unique_index(rows, key):
    result = {}
    for row in rows:
        value = row[key]
        if not isinstance(value, str) or not value or value in result:
            raise ValueError(f'Invalid or duplicate {key}')
        result[value] = row
    return result


def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def audit_split(dev, holdout):
    def check(rows, split):
        ids = set(unique_index(rows, 'question_id'))
        if not ids or any(r['split'] != split for r in rows):
            raise ValueError('Empty or invalid split')
        groups = {r['scenario_group'] for r in rows}
        questions = [normalized(r['question']) for r in rows]
        if not all(groups) or not all(questions) or len(set(questions)) != len(rows):
            raise ValueError('Missing groups/questions or duplicate questions within split')
        return ids, groups, set(questions)
    a, b = check(dev, 'DEV'), check(holdout, 'HOLDOUT')
    overlaps = [len(x & y) for x, y in zip(a, b, strict=True)]
    if any(overlaps):
        raise ValueError(f'Split leakage: id/group/normalized exact overlaps={overlaps}')
    return {'dev_count': len(dev), 'holdout_count': len(holdout), 'id_overlap': 0,
            'scenario_group_overlap': 0, 'normalized_question_overlap': 0}


def unapproved(row):
    if row.get('gold_verified') is not False or row.get('service_approved') is not False:
        raise ValueError('Unexpected approval state')


SPAN_KEYS = ('corpus_record_id', 'source_span', 'original_text_sha256', 'corpus_content_hash',
             'record_type', 'source_locator', 'law_mst', 'law_edition_id', 'effective_from',
             'effective_to', 'article_effective_from', 'document_version', 'source_url',
             'page_number', 'block_order', 'node_number')
ASSESSMENTS = {'TEXT_CANDIDATE_SUPPORTED', 'VISUAL_REVIEW_REQUIRED', 'FIXTURE_VALIDATION_REQUIRED'}


def validate_selection(packet, draft):
    originals, selections = unique_index(packet, 'review_id'), unique_index(draft, 'review_id')
    if originals.keys() != selections.keys():
        raise ValueError('Missing or extra review items')
    counts = Counter()
    output = []
    for rid, original in originals.items():
        row = selections[rid]
        for item in (original, row):
            unapproved(item)
            if item['split'] != 'DEV' or item['review_status'] != 'PENDING':
                raise ValueError('Only pending DEV review allowed')
        for key in ('question_id', 'question', 'expected_status', 'expected_answer_points',
                    'check_conditions', 'contract_clause', 'as_of_date', 'fixture',
                    'evidence_field', 'mapping_status'):
            if row[key] != original[key]:
                raise ValueError(f'Review metadata mismatch: {rid}/{key}')
        for key in ('source_key', 'locator'):
            if row[key] != original['evidence'][key]:
                raise ValueError(f'Evidence mismatch: {rid}/{key}')
        candidates = original['candidates']
        if row['candidate_count'] != len(candidates):
            raise ValueError('Candidate count mismatch')
        def fingerprint(span):
            return json.dumps({key: span[key] for key in SPAN_KEYS}, sort_keys=True, ensure_ascii=False)
        allowed = {fingerprint(c) for c in candidates}
        picked = row['selected_spans']
        keys = [fingerprint(c) for c in picked]
        if not keys or len(keys) != len(set(keys)) or not set(keys) <= allowed:
            raise ValueError(f'Empty, duplicate or changed selected spans: {rid}')
        assessment = row['assessment']
        if assessment not in ASSESSMENTS:
            raise ValueError('Unknown assessment')
        counts[assessment] += 1
        output.append({'review_id': rid, 'question_id': row['question_id'],
                       'evidence_field': row['evidence_field'], 'assessment': assessment,
                       'selected_spans': [{k: span[k] for k in SPAN_KEYS} for span in picked]})
    return {'review_items': len(output), 'candidate_spans': sum(len(x['candidates']) for x in packet),
            'selected_spans': sum(len(x['selected_spans']) for x in output),
            'assessment_counts': dict(counts), 'items': output, 'split': 'DEV',
            'gold_verified': False, 'service_approved': False, 'evaluation_mode': 'DRAFT_DIAGNOSTIC'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('corpus', 'dev', 'holdout', 'mapping', 'packet', 'draft', 'out'):
        parser.add_argument(f'--{name}', required=True, type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[3]
    if args.out.resolve().is_relative_to(repo) or args.out.exists():
        parser.error('Output must be a new file outside the repository')
    inputs = {name: getattr(args, name) for name in ('corpus', 'dev', 'holdout', 'mapping', 'packet', 'draft')}
    hashes = {name: sha256(path) for name, path in inputs.items()}
    mapping = json.loads(args.mapping.read_text(encoding='utf-8-sig'))
    if (hashes['corpus'], hashes['dev']) != (mapping['corpus_sha256'], mapping['gold_sha256']):
        raise ValueError('Mapping input hash mismatch')
    dev = read_jsonl(args.dev)
    split = audit_split(dev, read_jsonl(args.holdout))
    packet = build_packet(dev, read_jsonl(args.corpus), mapping)
    if packet != read_jsonl(args.packet):
        raise ValueError('Review packet differs from regenerated corpus evidence')
    result = validate_selection(packet, read_jsonl(args.draft))
    result.update(split_audit=split, input_sha256=hashes)
    if hashes != {name: sha256(path) for name, path in inputs.items()}:
        raise ValueError('Input changed during validation')
    with args.out.open('x', encoding='utf-8', newline='\n') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print('DRAFT INTEGRITY: PASS')
    print('SPLIT AUDIT:', split)
    print('REVIEW ITEMS:', result['review_items'])
    print('SELECTED SPANS:', result['selected_spans'])
    print('ASSESSMENTS:', result['assessment_counts'])
    print('GOLD VERIFIED: False')
    print('OUTPUT:', args.out)


if __name__ == '__main__':
    main()
