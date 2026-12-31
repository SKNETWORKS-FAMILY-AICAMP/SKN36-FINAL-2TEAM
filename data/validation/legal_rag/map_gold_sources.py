"""Offline evidence locator mapping. Candidates are not reviewed gold evidence."""
import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import NamedTemporaryFile

LAW_PINS = {
    'H': ('주택임대차보호법', '276291', '2026-01-02', '법률 제21065호'),
    'D': ('주택임대차보호법 시행령', '287183', '2026-07-01', '대통령령 제36423호'),
    'C': ('민법', '284415', '2026-03-17', '법률 제21454호'),
}
CONTRACT_FILE = 'standard_contract_20231006.pdf'
CONTRACT_VERSION = '9b514b8497bd2cde78969a1111718b1aea2bd9911c49710d7ac676e0683468d5'
EVIDENCE_FIELDS = ('required_evidence', 'optional_evidence', 'diagnostic_evidence', 'fixture_excluded_evidence')
NODE_TYPES = ('paragraph', 'item', 'subitem')


def read_jsonl(path):
    with path.open(encoding='utf-8-sig') as file:
        return [json.loads(line) for line in file if line.strip()]


def sha256(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def parse_locator(locator):
    value = re.sub(r'\s+', '', locator)
    match = re.fullmatch(r'제(\d{1,4})조(?:의(\d{1,2}))?(?:제(\d+)항)?(?:제(\d+)호)?', value)
    if not match:
        return None
    article, branch, paragraph, item = match.groups()
    return f'{int(article):04d}{int(branch or 0):02d}', paragraph, item


def node_number(value):
    text = unicodedata.normalize('NFKC', str(value or '')).strip()
    match = re.fullmatch(r'(?:제\s*)?(\d+)\s*(?:항|호|\.|\))?', text)
    return int(match.group(1)) if match else None


def span_candidate(row):
    text = row.get('original_text')
    if not isinstance(text, str) or not text.strip():
        return None
    return {
        'corpus_record_id': row['handled_record_id'],
        'record_type': row.get('record_type'),
        'source_locator': row.get('source_locator'),
        'source_span': {'field': 'original_text', 'start': 0, 'end': len(text), 'unit': 'unicode_codepoint'},
        'original_text_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
        'corpus_content_hash': row.get('corpus_content_hash'),
        'law_mst': row.get('law_mst'),
        'law_edition_id': row.get('law_edition_id'),
        'effective_from': row.get('effective_from'),
        'effective_to': row.get('effective_to'),
        'article_effective_from': row.get('article_effective_from'),
        'document_version': row.get('document_version'),
        'source_url': row.get('source_url'),
        'service_eligible': row.get('service_eligible'),
    }


class Mapper:
    def __init__(self, rows):
        self.rows = rows
        self.ids = {}
        self.children = defaultdict(list)
        self.articles = defaultdict(list)
        for row in rows:
            rid = row['handled_record_id']
            if not rid or rid in self.ids:
                raise ValueError('Empty or duplicate handled_record_id')
            self.ids[rid] = row
            self.children[row.get('parent_id')].append(row)
            if row.get('record_type') == 'article':
                key = (row.get('law_name'), str(row.get('law_mst')), row.get('effective_from'), str(row.get('article_code')))
                self.articles[key].append(row)
        for row in rows:
            if row.get('parent_id') and row['parent_id'] not in self.ids:
                raise ValueError('Missing parent in corpus')

    def subtree(self, root):
        pending = [root]
        seen = set()
        while pending:
            row = pending.pop()
            rid = row['handled_record_id']
            if rid in seen:
                raise ValueError('Cycle in evidence subtree')
            seen.add(rid)
            yield row
            pending.extend(r for r in self.children[rid] if r.get('record_type') in NODE_TYPES)

    def candidates(self, rows):
        return sorted((s for row in rows if (s := span_candidate(row))), key=lambda s: s['corpus_record_id'])

    def map(self, evidence):
        key, locator = evidence['source_key'], evidence['locator']
        if key == 'T':
            if evidence.get('document_version') != '2023년 수정본(공식 PDF)':
                return 'VERSION_MISMATCH', []
            match = re.search(r'\((\d+)쪽\)$', locator)
            if not match:
                return 'MANUAL_LOCATOR_REVIEW', []
            page = int(match.group(1))
            selected = [r for r in self.rows if r.get('authority_type') == 'CONTRACT_TEMPLATE'
                        and r.get('source_file_name') == CONTRACT_FILE
                        and r.get('document_version') == CONTRACT_VERSION
                        and r.get('record_type') in {'blocks', 'tables', 'pages'}
                        and (str(r.get('page_number')) == str(page) or str(r.get('printed_page_number')) == str(page))]
            # Page-level hints only: clause may span multiple blocks or table cells.
            candidates = self.candidates(selected)
            return ('PAGE_REVIEW_REQUIRED' if candidates else 'NO_PAGE_CANDIDATE'), candidates
        if key not in LAW_PINS:
            return 'UNKNOWN_SOURCE', []
        name, mst, effective, version = LAW_PINS[key]
        if (evidence.get('document_name'), evidence.get('document_version'), evidence.get('document_effective_date')) != (name, version, effective):
            return 'VERSION_MISMATCH', []
        parsed = parse_locator(locator)
        if parsed is None:
            return 'MANUAL_LOCATOR_REVIEW', []
        code, paragraph, item = parsed
        roots = self.articles[(name, mst, effective, code)]
        if len(roots) != 1:
            return ('AMBIGUOUS_ARTICLE' if roots else 'NO_ARTICLE'), self.candidates(roots)
        root = roots[0]
        for kind, number in (('paragraph', paragraph), ('item', item)):
            if number is None:
                continue
            children = [r for r in self.children[root['handled_record_id']] if r.get('record_type') == kind and node_number(r.get('node_number')) == int(number)]
            if len(children) != 1:
                return ('AMBIGUOUS_NODE' if children else 'NO_NODE'), self.candidates(children)
            root = children[0]
        candidates = self.candidates(self.subtree(root))
        return ('LOCATOR_CANDIDATE' if candidates else 'NO_TEXT'), candidates


def build_report(rows, mapper, split):
    ids = set()
    counts = Counter()
    output = []
    for row in rows:
        qid = row['question_id']
        if qid in ids or row['split'] != split:
            raise ValueError('Duplicate question or wrong split')
        ids.add(qid)
        entries = []
        for field in EVIDENCE_FIELDS:
            for index, evidence in enumerate(row[field]):
                status, candidates = mapper.map(evidence)
                counts[f'{field}:{status}'] += 1
                entries.append({'field': field, 'index': index, 'source_key': evidence['source_key'], 'locator': evidence['locator'], 'mapping_status': status, 'candidates': candidates, 'verification_status': 'PENDING_HUMAN_REVIEW'})
        output.append({'question_id': qid, 'split': split, 'evidence': entries})
    return {'split': split, 'question_count': len(output), 'counts': dict(sorted(counts.items())), 'service_approved': False, 'gold_verified': False, 'questions': output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('corpus', 'gold', 'out'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    parser.add_argument('--split', choices=('DEV', 'HOLDOUT'), default='DEV')
    args = parser.parse_args()
    if args.out.resolve() in {args.corpus.resolve(), args.gold.resolve()} or args.out.exists():
        parser.error('Output must be a new file, separate from inputs')
    corpus_hash, gold_hash = sha256(args.corpus), sha256(args.gold)
    mapper = Mapper(read_jsonl(args.corpus))
    report = build_report(read_jsonl(args.gold), mapper, args.split)
    if (corpus_hash, gold_hash) != (sha256(args.corpus), sha256(args.gold)):
        raise RuntimeError('Input changed during mapping')
    report.update(corpus_sha256=corpus_hash, gold_sha256=gold_hash, corpus_count=len(mapper.rows))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=args.out.parent, delete=False) as file:
        temp = Path(file.name)
        try:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write('\n')
        except BaseException:
            file.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        # Exclusive create prevents accidental overwrites, including concurrent runs.
        with args.out.open('xb') as target:
            target.write(temp.read_bytes())
    finally:
        temp.unlink(missing_ok=True)
    print('CORPUS RECORDS:', len(mapper.rows))
    print('SPLIT:', args.split)
    print('QUESTIONS:', report['question_count'])
    for key, count in report['counts'].items():
        print(f'{key}: {count}')
    print('GOLD VERIFIED: False')
    print('SERVICE APPROVED: False')
    print('OUTPUT:', args.out)


if __name__ == '__main__':
    main()
