"""DH-043: source-backed eligibility candidates, never production decisions."""
import hashlib
import json
from decimal import Decimal, InvalidOperation

OUTPUT = 'policy_eligibility_rules.jsonl'
VERSION = '1.0.0'
GROUPS = ('income', 'asset', 'housing', 'household')
LIMITS = {'min': 'GTE', 'max': 'LTE', 'min_krw': 'GTE', 'max_krw': 'LTE',
          'min_pct_exclusive': 'GT', 'max_pct': 'LTE'}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()


def obj(value):
    value = json.loads(value) if isinstance(value, str) else value
    if not isinstance(value, dict):
        raise ValueError('Expected source conditions object')
    return value


def group(op, children):
    return {'op': op, 'children': children}


def normalize(node):
    if not isinstance(node, dict):
        raise ValueError('Invalid condition')
    logical = set(node) & {'any_of', 'all_of', 'not'}
    if logical:
        if len(logical) != 1 or len(node) != 1:
            raise ValueError('Ambiguous logical condition')
        key = next(iter(logical))
        children = node[key] if key != 'not' else [node[key]]
        if not isinstance(children, list) or not children:
            raise ValueError('Empty logical condition')
        return group({'any_of': 'OR', 'all_of': 'AND', 'not': 'NOT'}[key],
                     [normalize(c) for c in children])
    if not isinstance(node.get('kind'), str):
        raise ValueError('Missing condition kind')
    bounds = []
    for key, op in LIMITS.items():
        if key in node and node[key] is not None:
            value = node[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError('Invalid bound')
            if key == 'max_krw' and node.get('max_exclusive') is True:
                op = 'LT'
            bounds.append({'source_field': key, 'operator': op, 'value': value})
    for low, high in [('min', 'max'), ('min_krw', 'max_krw'), ('min_pct_exclusive', 'max_pct')]:
        if node.get(low) is not None and node.get(high) is not None:
            if node[low] > node[high] or (node[low] == node[high] and (low.endswith('exclusive') or node.get('max_exclusive'))):
                raise ValueError('Invalid range')
    # Notes, references and formulas are retained, not interpreted as verified rules.
    reasons = []
    for k in ('note', 'ref', 'max_ref', 'pct_by_household_size', 'formula', 'except', 'required_by', 'basis_date'):
        if k in node:
            reasons.append(k.upper() + '_REVIEW')
    if node.get('kind') == 'category_any':
        reasons.append('CATEGORY_DEFINITION_REQUIRED')
    if not bounds:
        reasons.append('SEMANTICS_REVIEW_REQUIRED')
    return {'op': 'PREDICATE', 'source': node, 'bounds': bounds,
            'review_reasons': sorted(set(reasons))}


def evaluate_bound(value, bound):
    """Numeric comparison only; not a user eligibility API."""
    if value is None or isinstance(value, bool):
        return 'UNKNOWN'
    try:
        v, limit = Decimal(str(value)), Decimal(str(bound['value']))
        if not v.is_finite() or not limit.is_finite() or v < 0:
            return 'UNKNOWN'
        op = bound['operator']
        comparisons = {'GTE': v >= limit, 'GT': v > limit,
                       'LTE': v <= limit, 'LT': v < limit}
        return 'ELIGIBLE' if comparisons[op] else 'INELIGIBLE'
    except (InvalidOperation, ValueError, TypeError, KeyError):
        return 'UNKNOWN'


def combine(op, values):
    if not values or any(v not in {'ELIGIBLE', 'INELIGIBLE', 'UNKNOWN'} for v in values):
        raise ValueError('Invalid truth values')
    if op == 'AND':
        return 'INELIGIBLE' if 'INELIGIBLE' in values else 'UNKNOWN' if 'UNKNOWN' in values else 'ELIGIBLE'
    if op == 'OR':
        return 'ELIGIBLE' if 'ELIGIBLE' in values else 'UNKNOWN' if 'UNKNOWN' in values else 'INELIGIBLE'
    if op == 'NOT' and len(values) == 1:
        return {'ELIGIBLE': 'INELIGIBLE', 'INELIGIBLE': 'ELIGIBLE', 'UNKNOWN': 'UNKNOWN'}[values[0]]
    raise ValueError('Invalid logical operator')


def unique(rows, key):
    result = {}
    for row in rows:
        k = row[key]
        if not isinstance(k, str) or not k or k in result:
            raise ValueError(f'Invalid or duplicate {key}: {k}')
        result[k] = row
    return result


def ancestry(policies, pid):
    seen = {pid}
    current = policies[pid].get('inherits_from')
    result = []
    while current:
        if current in seen or current not in policies:
            raise ValueError('Missing or cyclic policy inheritance')
        seen.add(current)
        result.append(current)
        current = policies[current].get('inherits_from')
    return result


def exclusion_refs(exclusions, policies):
    result = []
    for key in ('cannot_combine', 'compatible_with', 'conditional'):
        for item in exclusions.get(key, []):
            targets = item['with'] if key == 'conditional' else [item]
            for target in targets:
                # Exact IDs only. Qualified labels and nonlocal programs remain unresolved.
                result.append({'source_target': target, 'relation': key,
                               'policy_id': target if target in policies else None,
                               'resolution': 'EXACT_ID_CANDIDATE' if target in policies else 'UNRESOLVED',
                               'review_required': True})
    return result


def candidate_conditions(source, policies):
    conditions = obj(source['source_conditions'])
    tracks = unique(conditions['tracks'], 'id')
    branches = []
    for track in tracks.values():
        extra = set(track) - {'id', 'label', 'note', *GROUPS}
        if extra:
            raise ValueError(f'Unknown track fields: {extra}')
        sections = {k: [normalize(n) for n in track[k]] for k in GROUPS}
        branches.append({'track_id': track['id'], 'label': track['label'],
                         'note': track.get('note'), 'sections': sections,
                         'tree': group('AND', [n for k in GROUPS for n in sections[k]])})
    exclusions = conditions['exclusions']
    return {'age_source': conditions['age'], 'age_scope_status': 'REVIEW_REQUIRED',
            'track_operator': 'OR', 'tracks': branches,
            'exclusions_source': exclusions,
            'applicant_exclusion_tree': group('NOT', [group('OR', [normalize(n) for n in exclusions['applicant']])]) if exclusions.get('applicant') else None,
            'exclusion_refs': exclusion_refs(exclusions, policies),
            'coverage': conditions['coverage'], 'unresolved': conditions['unresolved'],
            'source_conditions': conditions}


def build(policy_rows, region_rows, loan_rows, notice_rows):
    policies = unique(policy_rows, 'policy_id')
    regions = unique(region_rows, 'policy_id')
    loans = unique(loan_rows, 'product_id')
    notices = unique(notice_rows, 'notice_id')
    if set(regions) != set(policies):
        raise ValueError('Policy/region key mismatch')
    output = []
    def make(kind, key, row, policy=None):
        parent_id = policy['policy_id'] if policy else None
        ancestors = ancestry(policies, parent_id) if policy else []
        if policy:
            if row.get('region_scope') != policy['region_scope']:
                raise ValueError('Region mismatch')
            r = regions[parent_id]
            expected = ('NATION', None, 'NOT_APPLICABLE') if policy['region_scope'] == '전국' else ('SIDO', '11', 'MATCHED') if policy['region_scope'] == '서울특별시' else None
            if (r['region_level'], r['sido_code'], r['mapping_status']) != expected:
                raise ValueError('Invalid policy region')
            conditions = candidate_conditions(row, policies)
            if conditions['source_conditions'].get('inherits_from') != policy.get('inherits_from'):
                raise ValueError('Inheritance mismatch')
            if kind == 'LOAN' and obj(row['source_conditions']) != obj(policy['source_conditions']):
                raise ValueError('Loan/policy conditions differ')
            region = {k: r[k] for k in ('region_level', 'sido_code', 'sigungu_code', 'admin_dong_id', 'mapping_status')}
            period = {k: policy.get(k) for k in ('recruitment_type', 'application_start_date', 'application_start_time', 'application_end_date', 'application_end_time', 'application_period_note', 'application_period_checked_at')}
            reasons = ['OFFICIAL_CONDITION_REVIEW_REQUIRED', 'UPSTREAM_APPROVAL_PENDING']
            if conditions['coverage'] != 'full': reasons.append('PARTIAL_SOURCE_COVERAGE')
            if conditions['unresolved']: reasons.append('UNRESOLVED_SOURCE_CONDITIONS')
            if ancestors: reasons.append('INHERITANCE_REVIEW_REQUIRED')
            if policy.get('display_placement'): reasons.append('NON_STANDALONE_PLACEMENT')
        else:
            if row['region_code'] != '11': raise ValueError('Unexpected rental region')
            region = {'region_level': 'SIDO', 'sido_code': row['region_code'], 'mapping_status': 'NOTICE_REGION_ONLY'}
            period = {'recruitment_type': 'PER_NOTICE', 'application_start_date': str(row['start_date']) if row['start_date'] else None, 'application_end_date': str(row['end_date']) if row['end_date'] else None}
            conditions = None
            reasons = ['NOTICE_ELIGIBILITY_NOT_PROVIDED' if not row.get('eligibility_text') else 'NOTICE_TEXT_REVIEW_REQUIRED', 'UPSTREAM_APPROVAL_PENDING']
        url = row.get('source_url') or row.get('official_url')
        if not isinstance(url, str) or not url.startswith('https://'):
            reasons.append('SOURCE_URL_REVIEW_REQUIRED')
        rid = digest([VERSION, kind, key])
        output.append({'handled_record_id': rid, 'rule_id': rid, 'rule_version': VERSION,
                       'subject_type': kind, 'subject_id': key, 'policy_id': parent_id,
                       'ancestor_policy_ids': ancestors, 'title': row.get('title') or row.get('name'),
                       'source_url': url, 'source_version': row['source_version'],
                       'source_handled_record_id': row['handled_record_id'],
                       'eligibility_text': row.get('eligibility_text'), 'region': region,
                       'application_period': period, 'conditions': conditions,
                       'source_corrections': row.get('source_corrections'),
                       'follow_up_notes': row.get('follow_up_notes'),
                       'display_placement': policy.get('display_placement') if policy else None,
                       'review_reasons': sorted(set(reasons)), 'official_basis_verified': False,
                       'decision_enabled': False, 'eligibility_result': 'UNKNOWN',
                       'service_eligible': False, 'quality_status': 'WARNING'})
    for key, row in policies.items(): make('POLICY', key, row, row)
    for key, row in loans.items():
        if row['policy_id'] not in policies: raise ValueError('Missing loan policy')
        make('LOAN', key, row, policies[row['policy_id']])
    for key, row in notices.items(): make('PUBLIC_RENTAL_NOTICE', key, row)
    return sorted(output, key=lambda r: (r['subject_type'], r['subject_id']))
