"""DEV evidence review export. No gold or production approval is granted."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from data.validation.legal_rag.map_gold_sources import (
    Mapper, build_report, read_jsonl, sha256,
)


def build_packet(gold, corpus, report):
    if report.get('split') != 'DEV':
        raise ValueError('Only DEV review export is allowed')
    if report.get('gold_verified') is not False or report.get('service_approved') is not False:
        raise ValueError('Unexpected approval state')
    mapper = Mapper(corpus)
    expected = build_report(gold, mapper, 'DEV')
    for key, value in expected.items():
        if report.get(key) != value:
            raise ValueError(f'Mapping report mismatch: {key}')
    result = []
    for question, mapped in zip(gold, report['questions'], strict=True):
        for entry in mapped['evidence']:
            field, index = entry['field'], entry['index']
            evidence = question[field][index]
            candidates = []
            for candidate in entry['candidates']:
                row = mapper.ids[candidate['corpus_record_id']]
                span = candidate['source_span']
                text = row['original_text']
                if span['field'] != 'original_text' or span['unit'] != 'unicode_codepoint':
                    raise ValueError('Unsupported source span')
                start, end = span['start'], span['end']
                if not 0 <= start < end <= len(text):
                    raise ValueError('Invalid source span')
                if hashlib.sha256(text.encode('utf-8')).hexdigest() != candidate['original_text_sha256']:
                    raise ValueError('Source text hash mismatch')
                candidates.append({**candidate, 'excerpt': text[start:end],
                    'article_code': row.get('article_code'), 'article_title': row.get('article_title'),
                    'node_number': row.get('node_number'), 'parent_id': row.get('parent_id'),
                    'page_number': row.get('page_number'), 'printed_page_number': row.get('printed_page_number'),
                    'block_order': row.get('block_order'), 'bbox': row.get('bbox'),
                    'source_file_name': row.get('source_file_name'),
                    'legal_authority_verified': row.get('legal_authority_verified')})
            result.append({'review_id': f"{question['question_id']}:{field}:{index}",
                'question_id': question['question_id'], 'split': 'DEV', 'question': question['question'],
                'expected_status': question['expected_status'],
                'expected_answer_points': question.get('expected_answer_points', []),
                'check_conditions': question.get('check_conditions', []),
                'contract_clause': question.get('contract_clause'),
                'as_of_date': question.get('as_of_date'), 'fixture': question.get('fixture'),
                'evidence_field': field, 'evidence': evidence,
                'mapping_status': entry['mapping_status'], 'candidates': candidates,
                'review_status': 'PENDING', 'gold_verified': False, 'service_approved': False})
    return result


def safe_cell(value):
    if value is None:
        return ''
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    value = str(value)
    # Excel formula injection protection; JSONL keeps the exact text and offsets.
    return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) or value.startswith(('\t', '\r', '\n')) else value


def write_packet(out, packet):
    out.mkdir(parents=True, exist_ok=False)
    with (out / 'review_evidence.jsonl').open('x', encoding='utf-8', newline='\n') as file:
        for row in packet:
            file.write(json.dumps(row, ensure_ascii=False) + '\n')
    fields = ['review_id', 'question_id', 'question', 'expected_status', 'expected_answer_points',
        'check_conditions', 'contract_clause', 'as_of_date', 'fixture', 'evidence_field',
        'source_key', 'locator', 'mapping_status', 'candidate_count', 'review_status',
        'selected_spans_json', 'reviewer', 'review_note']
    with (out / 'review_decisions.csv').open('x', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for row in packet:
            record = {key: row.get(key) for key in fields}
            record.update(source_key=row['evidence']['source_key'], locator=row['evidence']['locator'],
                candidate_count=len(row['candidates']))
            writer.writerow({key: safe_cell(value) for key, value in record.items()})
    fields = ['review_id', 'corpus_record_id', 'record_type', 'source_locator', 'page_number',
        'printed_page_number', 'block_order', 'article_code', 'article_title', 'node_number',
        'source_file_name', 'effective_from', 'effective_to', 'article_effective_from',
        'source_span', 'excerpt', 'original_text_sha256']
    with (out / 'review_candidates.csv').open('x', encoding='utf-8-sig', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for row in packet:
            for candidate in row['candidates']:
                writer.writerow({key: safe_cell(row['review_id'] if key == 'review_id' else candidate.get(key)) for key in fields})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('corpus', 'gold', 'mapping', 'out'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    args = parser.parse_args()
    # Local-only output. Do not write corpus excerpts into the repository.
    repo = Path(__file__).resolve().parents[3]
    if args.out.resolve().is_relative_to(repo):
        parser.error('Review output must be outside the repository')
    report = json.loads(args.mapping.read_text(encoding='utf-8-sig'))
    hashes = (sha256(args.corpus), sha256(args.gold))
    if hashes != (report.get('corpus_sha256'), report.get('gold_sha256')):
        raise ValueError('Mapping input hash mismatch')
    packet = build_packet(read_jsonl(args.gold), read_jsonl(args.corpus), report)
    if hashes != (sha256(args.corpus), sha256(args.gold)):
        raise ValueError('Input changed during export')
    write_packet(args.out, packet)
    print('EVIDENCE REVIEW ITEMS:', len(packet))
    print('REQUIRED ITEMS:', sum(row['evidence_field'] == 'required_evidence' for row in packet))
    print('PAGE REVIEW ITEMS:', sum(row['mapping_status'] == 'PAGE_REVIEW_REQUIRED' for row in packet))
    print('CANDIDATE SPANS:', sum(len(row['candidates']) for row in packet))
    print('GOLD VERIFIED: False')
    print('OUTPUT:', args.out)


if __name__ == '__main__':
    main()
