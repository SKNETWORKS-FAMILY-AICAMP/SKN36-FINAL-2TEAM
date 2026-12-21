from copy import deepcopy

import pytest

from data.handling.legal.handle_law_references import build_references
from data.validation.legal_rag import verify_law_details as v


@pytest.fixture
def sample():
    master = {
        'law_edition_id': 'edition-a', 'law_id': '000001',
        'law_mst': '123456', 'law_name': '테스트법',
        'effective_from': '2026-01-01', 'promulgated_at': '2025-12-01',
        'promulgation_number': '12345',
    }
    structure = {
        '조문번호': '1', '조문가지번호': '0', '조문여부': '조문',
        '조문제목': '목적', '조문내용': '「테스트법」 제1조제1항',
        '조문시행일자': '20260101',
        '항': {'항번호': '①', '항내용': '테스트 본문'},
    }
    article = {
        **master, 'record_type': 'article', 'handled_record_id': 'a1',
        'article_code': '000100', 'article_structure': deepcopy(structure),
        'article_text': structure['조문내용'], 'article_title': '목적',
        'article_effective_from': '2026-01-01', 'source_locator': '$.article',
    }
    node = {
        **master, 'handled_record_id': 'n1', 'article_id': 'a1',
        'parent_id': 'a1', 'article_code': '000100', 'node_type': 'paragraph',
        'node_number': '①', 'original_text': '테스트 본문',
        'source_locator': '$.article.항',
    }
    addendum = {'부칙키': 'b1', '부칙내용': ['부칙 내용']}
    appendix = {'별표키': 's1', '별표내용': ['별표 내용'], '별표제목': '별표 1',
                '별표구분': '별표', '별표번호': '1'}
    rows = [article, {
        **master, 'record_type': 'addendum', 'handled_record_id': 'b1',
        'addendum_key': 'b1', 'addendum_structure': deepcopy(addendum),
        'addendum_text': deepcopy(addendum['부칙내용']),
    }, {
        **master, 'record_type': 'appendix', 'handled_record_id': 's1',
        'appendix_key': 's1', 'appendix_structure': deepcopy(appendix),
        'appendix_text': deepcopy(appendix['별표내용']), 'appendix_title': '별표 1',
        'appendix_type': '별표', 'appendix_number': '1',
    }]
    official = {
        'source_request': {'MST': '123456', 'efYd': '20260101', 'target': 'eflaw'},
        '법령': {'기본정보': {'법령ID': '000001', '법령명_한글': '테스트법',
                           '시행일자': '20260101', '공포일자': '20251201', '공포번호': '12345'},
               '조문': {'조문단위': [structure]}, '부칙': {'부칙단위': [addendum]},
               '별표': {'별표단위': [appendix]}},
    }
    return master, rows, [node], official


def compare(sample):
    return v.compare_edition(*sample)


def test_all_details_match(sample):
    results = compare(sample)
    assert {r['kind'] for r in results} == {'article_structure', 'node', 'addendum', 'appendix'}
    assert all(r['status'] == 'MATCH' and r['service_eligible'] is False for r in results)
    assert next(r for r in results if r['kind'] == 'article_structure')['article_date_status'] == 'MATCH'


@pytest.mark.parametrize('kind,index,field', [
    ('article_structure', 0, 'article_text'),
    ('addendum', 1, 'addendum_text'),
    ('appendix', 2, 'appendix_title'),
])
def test_changed_content(sample, kind, index, field):
    sample[1][index][field] = '변경된 내용'
    assert next(r for r in compare(sample) if r['kind'] == kind)['status'] == 'MISMATCH'


def test_article_date_mismatch(sample):
    sample[1][0]['article_effective_from'] = '2026-02-01'
    row = next(r for r in compare(sample) if r['kind'] == 'article_structure')
    assert row['article_date_status'] == 'REVIEW_REQUIRED'


def test_wrong_parent(sample):
    sample[2][0]['parent_id'] = 'wrong-parent'
    assert next(r for r in compare(sample) if r['kind'] == 'node')['status'] == 'MISMATCH'


def test_missing_local_node(sample):
    sample[2].clear()
    assert next(r for r in compare(sample) if r['kind'] == 'node')['status'] == 'OFFICIAL_ONLY'


def test_missing_official_node(sample):
    del sample[3]['법령']['조문']['조문단위'][0]['항']
    assert next(r for r in compare(sample) if r['kind'] == 'node')['status'] == 'LOCAL_ONLY'


def test_wrong_edition(sample):
    sample[3]['법령']['기본정보']['시행일자'] = '20260201'
    with pytest.raises(ValueError, match='metadata mismatch'):
        compare(sample)


def test_duplicate_article(sample):
    sample[1].append(deepcopy(sample[1][0]))
    with pytest.raises(ValueError, match='Duplicate comparison key'):
        compare(sample)


def audit(sample, *, matched=None, mutate=None):
    _, rows, nodes, _ = sample
    refs = build_references(rows, nodes)
    assert len(refs) == 1
    if mutate:
        mutate(refs[0])
    results = list(v.reference_audit(refs, rows, nodes, {'a1', 'n1'} if matched is None else matched))
    assert len(results) == 1
    assert results[0]['reference_verified'] is False
    assert results[0]['service_eligible'] is False
    return results[0]


def test_explicit_reference_candidate(sample):
    result = audit(sample)
    assert result['status'] == 'EXPLICIT_TARGET_CANDIDATE'
    assert result['candidate_detail_ids'] == ['n1']


def test_reference_scope_unverified(sample):
    sample[1][0]['article_text'] = '제1조제1항'
    assert audit(sample)['status'] == 'SCOPE_UNVERIFIED'


def test_reference_missing_subunit(sample):
    sample[1][0]['article_text'] = '「테스트법」 제1조제2항'
    assert audit(sample)['status'] == 'SUBUNIT_UNRESOLVED'


def test_reference_target_not_found(sample):
    sample[1][0]['article_text'] = '「테스트법」 제2조'
    assert audit(sample)['status'] == 'TARGET_NOT_FOUND'


def test_reference_official_detail_unverified(sample):
    assert audit(sample, matched={'a1'})['status'] == 'OFFICIAL_DETAIL_UNVERIFIED'


@pytest.mark.parametrize('field,value', [('start_offset', -1), ('candidate_record_ids', [])])
def test_reference_integrity_error(sample, field, value):
    assert audit(sample, mutate=lambda r: r.update({field: value}))['status'] == 'INTEGRITY_ERROR'


def test_ambiguous_subunit(sample):
    sample[2].append({**sample[2][0], 'handled_record_id': 'n2', 'source_locator': '$.article.항[1]'})
    assert audit(sample, matched={'a1', 'n1', 'n2'})['status'] == 'AMBIGUOUS_TARGET'
