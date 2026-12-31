"""Offline DEV diagnostic metrics over source spans, independent of chunk IDs.

A required evidence item is covered only when all its selected spans are covered
by the union of retrieved intervals. Draft spans are not verified gold.
Precision, MRR and binary NDCG are known-positive proxies, not judged relevance.
"""
import math
from collections import defaultdict


def interval(span):
    rid = span['corpus_record_id']
    s = span['source_span']
    start, end = s['start'], s['end']
    if (not isinstance(rid, str) or not rid or s['field'] != 'original_text'
            or s['unit'] != 'unicode_codepoint' or type(start) is not int
            or type(end) is not int or not 0 <= start < end):
        raise ValueError('Invalid original source interval')
    return rid, start, end


def source_key(span):
    rid, _, _ = interval(span)
    digest = span['original_text_sha256']
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
        raise ValueError('Invalid source hash')
    return rid, digest


def covered(span, observed):
    _, start, end = interval(span)
    cursor = start
    for left, right in sorted(observed.get(source_key(span), [])):
        if left > cursor:
            break
        cursor = max(cursor, right)
        if cursor >= end:
            return True
    return False


def score(required, optional, ranked, k):
    if type(k) is not int or k < 1 or not required or any(not group for group in required + optional):
        raise ValueError('Invalid metric input')
    ids = [chunk['chunk_id'] for chunk in ranked]
    if any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids)):
        raise ValueError('Duplicate or invalid ranked chunk ID')
    targets = [s for group in required + optional for s in group]
    for target in targets:
        source_key(target)
    observed = defaultdict(list)
    hits = []
    for chunk in ranked[:k]:
        spans = chunk['source_spans']
        hit = False
        for span in spans:
            _, start, end = interval(span)
            key = source_key(span)
            for target in targets:
                _, left, right = interval(target)
                if key == source_key(target) and max(start, left) < min(end, right):
                    hit = True
            observed[key].append((start, end))
        hits.append(int(hit))
    n = sum(all(covered(s, observed) for s in group) for group in required)
    dcg = sum(hit / math.log2(i + 2) for i, hit in enumerate(hits))
    # Conditional reordering quality among observed known-positive hits, not corpus-wide NDCG.
    ideal = sum(1 / math.log2(i + 2) for i in range(sum(hits)))
    return {'required_recall': n / len(required), 'all_hit': int(n == len(required)),
            'known_positive_precision': sum(hits) / k,
            'known_positive_mrr': next((1 / (i + 1) for i, h in enumerate(hits) if h), 0.0),
            'observed_binary_ndcg': dcg / ideal if ideal else 0.0}


def evaluate_dev(gold, draft, ranked_by_question, ks=(5, 20)):
    if draft.get('split') != 'DEV' or draft.get('evaluation_mode') != 'DRAFT_DIAGNOSTIC' or draft.get('gold_verified') is not False or draft.get('service_approved') is not False:
        raise ValueError('Expected unapproved validated DEV draft')
    if any(row['split'] != 'DEV' for row in gold):
        raise ValueError('DEV only')
    items = defaultdict(list)
    for item in draft['items']:
        items[item['question_id']].append(item)
    eligible = [q for q in gold if q['evaluate_retrieval'] and q['expected_status'] == 'ANSWERED']
    if not eligible or len({q['question_id'] for q in gold}) != len(gold):
        raise ValueError('Missing or duplicate evaluation questions')
    if set(ranked_by_question) != {q['question_id'] for q in eligible}:
        raise ValueError('Retrieval results must cover each eligible DEV question exactly')
    result = {}
    for k in ks:
        scores = []
        for q in eligible:
            qid = q['question_id']
            groups = items[qid]
            required = [x['selected_spans'] for x in groups if x['evidence_field'] == 'required_evidence']
            optional = [x['selected_spans'] for x in groups if x['evidence_field'] == 'optional_evidence']
            if len(required) != len(q['required_evidence']) or len(optional) != len(q['optional_evidence']):
                raise ValueError('Missing or extra evidence group')
            scores.append(score(required, optional, ranked_by_question[qid], k))
        result[str(k)] = {metric: sum(s[metric] for s in scores) / len(scores) for metric in scores[0]}
    return {'evaluation_mode': 'DRAFT_DIAGNOSTIC', 'gold_verified': False, 'service_approved': False,
            'evaluated_questions': len(eligible), 'excluded_questions': len(gold) - len(eligible), 'macro_metrics': result}
