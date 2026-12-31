"""Offline draft query expansion; never decides legal applicability."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
from .audit_dictionary import load_config, normalize, require

CONFIG = Path(__file__).resolve().parents[3] / 'configs' / 'legal_dictionary'


def read_checked(config, manifest, filename):
    path = config / filename
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == manifest['files'][filename], f'Hash mismatch: {filename}')
    return json.loads(raw.decode('utf-8-sig'))


class LegalDictionary:
    def __init__(self, config=CONFIG):
        self.manifest, data = load_config(Path(config))
        self.terms = {r['term_id']: r['canonical'] for r in data['terms']}
        self.issues = {r['issue_id']: r for r in data['issues']}
        routes = read_checked(Path(config), self.manifest, 'routing_hints.json')
        self.primary = routes['primary_terms']
        require(set(self.primary) == set(self.issues), 'Routing issue mismatch')
        require(all(set(ids) <= set(self.issues[i]['term_ids']) for i, ids in self.primary.items()), 'Primary term mismatch')
        require(set(routes['patterns']) <= set(self.issues), 'Unknown pattern issue')
        self.patterns = {i: [re.compile(p) for p in ps] for i, ps in routes['patterns'].items()}
        self.entries = [(normalize(v), k, 'CANONICAL') for k, v in self.terms.items()]
        self.entries += [(normalize(r['text']), r['term_id'], 'ALIAS') for r in data['aliases']]

    def expand(self, question: str) -> dict:
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise ValueError('Question must contain 1–2000 characters')
        q = normalize(question)
        if not q:
            raise ValueError('Empty normalized question')
        candidates = set()
        for phrase, tid, kind in self.entries:
            start = q.find(phrase)
            while start >= 0:
                candidates.add((start, start + len(phrase), tid, kind))
                start = q.find(phrase, start + 1)
        # Suppress only strictly contained spans; preserve equal-span ambiguity.
        hits = [h for h in candidates if not any(
            g[0] <= h[0] and h[1] <= g[1] and (g[0], g[1]) != (h[0], h[1])
            for g in candidates
        )]
        hits.sort(key=lambda h: (h[0], -(h[1]-h[0]), h[2], h[3]))
        matched = list(dict.fromkeys(h[2] for h in hits))
        term_set = set(matched)
        issues = []
        for iid, row in self.issues.items():
            reasons = []
            if term_set.intersection(self.primary[iid]):
                reasons.append('PRIMARY_TERM')
            if any(normalize(x) in q for x in [row['name'], *row['expression_hints']]):
                reasons.append('EXPRESSION_HINT')
            if any(p.search(q) for p in self.patterns.get(iid, [])):
                reasons.append('PATTERN_HINT')
            if reasons:
                issues.append({'issue_id': iid, 'name': row['name'], 'reasons': reasons})
        issues.sort(key=lambda r: (-len(r['reasons']), r['issue_id']))
        keywords = list(dict.fromkeys(self.terms[t] for t in matched))
        # Keep the original question. Hints supplement it, never replace user facts.
        return {'original_query': question, 'dictionary_version': self.manifest['dictionary_version'],
                'matched_terms': [{'term_id': t, 'canonical': self.terms[t]} for t in matched],
                'issue_candidates': issues, 'search_keywords': keywords,
                'search_queries': list(dict.fromkeys([question, *[r['name'] for r in issues], *keywords])),
                'production_enabled': False, 'coverage_gate_enabled': False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path, default=CONFIG)
    p.add_argument('--query', required=True)
    args = p.parse_args()
    try:
        print(json.dumps(LegalDictionary(args.config).expand(args.query), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        p.exit(1, f'QUERY FAILED: {exc}\n')


if __name__ == '__main__':
    main()
