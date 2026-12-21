import pytest
from data.handling.policy import handle_policy_eligibility as h


@pytest.mark.parametrize('operator,value,expected', [('GTE', 10, 'ELIGIBLE'), ('GTE', 9, 'INELIGIBLE'), ('GT', 10, 'INELIGIBLE'), ('GT', 11, 'ELIGIBLE'), ('LTE', 10, 'ELIGIBLE'), ('LTE', 11, 'INELIGIBLE'), ('LT', 10, 'INELIGIBLE'), ('LT', 9, 'ELIGIBLE'), ('LTE', None, 'UNKNOWN'), ('LTE', True, 'UNKNOWN'), ('LTE', 'NaN', 'UNKNOWN')])
def test_boundary(operator, value, expected):
    assert h.evaluate_bound(value, {'operator': operator, 'value': 10}) == expected


@pytest.mark.parametrize('op,values,result', [('AND', ['ELIGIBLE','UNKNOWN'], 'UNKNOWN'), ('AND', ['INELIGIBLE','UNKNOWN'], 'INELIGIBLE'), ('OR', ['ELIGIBLE','UNKNOWN'], 'ELIGIBLE'), ('OR', ['INELIGIBLE','UNKNOWN'], 'UNKNOWN'), ('NOT', ['UNKNOWN'], 'UNKNOWN'), ('NOT', ['ELIGIBLE'], 'INELIGIBLE')])
def test_logic(op, values, result):
    assert h.combine(op, values) == result


def test_nested():
    n = h.normalize({'any_of': [{'all_of': [{'kind':'annual_income','max_krw':100,'max_exclusive':True},{'kind':'net_asset','max_ref':'annual_table'}]}, {'kind':'category_any','values':['exception']}]})
    assert n['op'] == 'OR' and n['children'][0]['op'] == 'AND'
    assert n['children'][0]['children'][0]['bounds'][0]['operator'] == 'LT'
    assert 'MAX_REF_REVIEW' in n['children'][0]['children'][1]['review_reasons']
    assert 'CATEGORY_DEFINITION_REQUIRED' in n['children'][1]['review_reasons']


def test_unbounded_and_note():
    n = h.normalize({'kind':'deposit','max_krw':None,'note':'no limit in source'})
    assert not n['bounds'] and 'NOTE_REVIEW' in n['review_reasons']


def test_invalid_range():
    with pytest.raises(ValueError): h.normalize({'kind':'age_between','min':40,'max':30})


def test_empty_branch():
    with pytest.raises(ValueError): h.normalize({'any_of':[]})


def test_inheritance():
    assert h.ancestry({'a':{'inherits_from':'b'},'b':{}}, 'a') == ['b']
    with pytest.raises(ValueError): h.ancestry({'a':{'inherits_from':'b'},'b':{'inherits_from':'a'}}, 'a')
    with pytest.raises(ValueError): h.ancestry({'a':{'inherits_from':'missing'}}, 'a')


def test_unresolved_reference():
    e=h.exclusion_refs({'cannot_combine':['a','a(special)','external']}, {'a':{}})
    assert [x['policy_id'] for x in e] == ['a',None,None]


def fixture():
    c={'coverage':'full','age':{'min':19,'max':39,'basis':'application_date'},'tracks':[{'id':'default','label':'default','income':[{'kind':'annual_income','max_krw':100}],'asset':[],'housing':[],'household':[]}],'exclusions':{},'unresolved':[]}
    p={'policy_id':'p','title':'p','region_scope':'전국','source_conditions':c,'source_version':'v','handled_record_id':'pid','source_url':'https://example.org'}
    r={'policy_id':'p','region_level':'NATION','sido_code':None,'sigungu_code':None,'admin_dong_id':None,'mapping_status':'NOT_APPLICABLE'}
    l={**p,'product_id':'l','handled_record_id':'lid'}
    n={'notice_id':'n','region_code':'11','start_date':None,'end_date':None,'eligibility_text':None,'handled_record_id':'nid','source_version':'v','official_url':'https://example.org'}
    return [p],[r],[l],[n]


def test_build_coverage_and_safety():
    args=fixture(); result=h.build(*args)
    assert len(result)==3 and len({r['rule_id'] for r in result})==3
    assert all(r['eligibility_result']=='UNKNOWN' and not r['decision_enabled'] and not r['service_eligible'] for r in result)
    assert next(r for r in result if r['subject_type']=='PUBLIC_RENTAL_NOTICE')['conditions'] is None
    assert result==h.build(*args)


def test_missing_region():
    p,r,l,n=fixture()
    with pytest.raises(ValueError): h.build(p,[],l,n)


def test_missing_loan_parent():
    p,r,l,n=fixture(); l[0]['policy_id']='missing'
    with pytest.raises(ValueError): h.build(p,r,l,n)


def test_conflicting_loan_conditions():
    p,r,l,n=fixture(); l[0]['source_conditions']={**l[0]['source_conditions'],'coverage':'partial'}
    with pytest.raises(ValueError): h.build(p,r,l,n)
