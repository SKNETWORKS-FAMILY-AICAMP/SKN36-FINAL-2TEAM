import copy
import json
from datetime import date
from pathlib import Path

import pytest

from data.handling.housing.building_composition_age import aggregate, age_class, classify, classify_layers

CONFIG = json.loads((Path(__file__).resolve().parents[1] / 'configs/building_composition_age.json').read_text(encoding='utf-8'))
REF = date(2026, 10, 31)
A, B = '1111051500', '1111051600'


def approval(value):
    if value is None:
        return dict(approval_date=None, approval_year=None, approval_month=None, approval_precision=None,
                    **{f'approval_{k}_status': 'NOT_PROVIDED' for k in ('date','year','month','precision')})
    s = str(value)
    day = len(s) == 10
    month = len(s) >= 7
    return dict(approval_date=date.fromisoformat(s) if day else None, approval_year=int(s[:4]),
                approval_month=s[:7] if month else None, approval_precision='DAY' if day else 'MONTH' if month else 'YEAR',
                approval_date_status='VALID' if day else 'NOT_APPLICABLE', approval_year_status='VALID',
                approval_month_status='VALID' if month else 'NOT_APPLICABLE', approval_precision_status='VALID')


@pytest.mark.parametrize('value,expected', [
    ('2021-10-30','MIDDLE'),('2021-10-31','NEW'),('2021-11-01','NEW'),
    ('1996-10-30','OLD'),('1996-10-31','OLD'),('1996-11-01','MIDDLE'),
    ('2021','BOUNDARY_UNCERTAIN'),('1996','BOUNDARY_UNCERTAIN'),('2022','NEW'),
    ('1995','OLD'),('2021-10','BOUNDARY_UNCERTAIN'),('1996-10','OLD'),
    ('2026-11-01','FUTURE'),('2026','BOUNDARY_UNCERTAIN'),(None,'MISSING')])
def test_age(value, expected):
    assert age_class(approval(value), REF, 5, 30) == expected


def test_invalid_date_status():
    assert age_class(dict(approval('2000'), approval_date_status='INVALID_VALUE'), REF, 5, 30) == 'INVALID'


def test_leap_day():
    assert age_class(approval('2020-02-29'), date(2025,2,28),5,30) == 'NEW'


@pytest.mark.parametrize('code,name,other,expected', [
    ('02000','공동주택','아파트',('APARTMENT','APARTMENT')),
    ('02','공동주택','연립주택',('MULTI_FAMILY','ROW_HOUSE')),
    ('02','공동주택','다세대주택',('MULTI_FAMILY','MULTI_HOUSE')),
    ('01','단독주택','',('DETACHED',None)),
    ('01','단독주택','다가구주택',('DETACHED','MULTI_HOUSEHOLD')),
    ('14','업무시설','오피스텔',('OFFICETEL','OFFICETEL')),
    ('03','제1종근린생활시설','',('OTHER',None)),
    ('02','공동주택','연립주택/다세대주택',(None,None)),
    ('01','공동주택','아파트',(None,None)),
    ('02','공동주택','아파트/점포',(None,None)),
    ('02','공동주택','',(None,None))])
def test_classify(code,name,other,expected):
    assert classify(dict(main_use_code=code,main_use_name=name,other_use=other),CONFIG)[:2] == expected


def master(code):
    return dict(admin_dong_id=code, sigungu_code=code[:5], region_code_system='MOIS_ADMIN_DONG',
                region_code_version='2026-10-26', reference_date=date(2026,10,26), region_level='EUP_MYEON_DONG',
                region_status='IN_SCOPE', created_date=date(2000,1,1), abolished_date=None)


def building(pk, *, code=A, admin_status='MATCHED', role='MAIN', kind='2', has_title=True, value='2022', use='아파트', bid=None):
    tid=f't-{pk}' if has_title else None
    r=dict(registry_pk=pk,registry_kind_code=kind,reference_period='2026-10',sigungu_code='11110',
           basic_record_id=f'b-{pk}',title_record_id=tid,handled_record_id=f'r-{pk}',
           title_link_status='MATCHED' if has_title else 'UNMATCHED',admin_dong_id=code,admin_reference_status=admin_status)
    t=dict(registry_pk=pk,registry_kind_code=kind,reference_period='2026-10',record_id=tid,
           building_role=role,building_role_code='0' if role=='MAIN' else '1',building_role_status='VALID',building_role_code_status='VALID',
           main_use_code='02',main_use_name='공동주택',other_use=use,**approval(value)) if has_title else None
    l=dict(registry_pk=pk,reference_period='2026-10',basic_record_id=f'b-{pk}',title_record_id=tid,
           handled_record_id=f'l-{pk}',mapping_status='MATCHED' if bid else 'UNMATCHED',building_mgmt_no=bid)
    return r,t,l


def run(*buildings, nav=(), config=CONFIG):
    r,t,l=zip(*buildings)
    return aggregate(r,[x for x in t if x],l,nav,[master(A),master(B)],config)


def row(metrics,code,scope):
    return next(r for r in metrics if r['admin_dong_id']==code and r['housing_type']==scope)


def test_population_and_denominators():
    metrics,audit,counts=run(building('one'),building('two',value='1990'),building('three',use='',value=None),
                             building('general',kind='1',has_title=False),building('annex',role='ANNEX'),
                             building('no-title',has_title=False),building('pending',code=None,admin_status='PENDING_MASTER'))
    a=row(metrics,A,'ALL'); apt=row(metrics,A,'APARTMENT'); zero=row(metrics,B,'ALL')
    assert a['building_count']==3 and a['classified_count']==2 and a['unclassified_count']==1
    assert a['valid_approval_count']==2 and a['new_ratio']==a['old_ratio']==.5
    assert apt['type_share']==1 and apt['building_count']==2
    assert zero['new_ratio'] is None and zero['old_ratio'] is None
    assert row(metrics,A,'OFFICETEL')['type_share']==0
    assert counts['registry_input']==7 and counts['eligible_main']==4 and counts['included']==3 and counts['region_excluded']==1
    assert len(audit)==7


def test_same_address_not_deduped_across_distinct_registry_keys():
    n=dict(building_mgmt_no='address',reference_period='2026-10',admin_dong_id=A,admin_reference_status='MATCHED')
    metrics,_,_=run(building('one',bid='address'),building('two',bid='address'),nav=[n])
    assert row(metrics,A,'ALL')['building_count']==2


def test_navigation_fallback_and_conflict():
    n=dict(building_mgmt_no='address',reference_period='2026-10',admin_dong_id=B,admin_reference_status='MATCHED')
    metrics,audit,counts=run(building('one',code=None,admin_status='UNVERIFIED',bid='address'),building('two',bid='address'),nav=[n])
    assert row(metrics,B,'ALL')['building_count']==1
    assert audit[1]['disposition']=='REGION_CONFLICT' and counts['region_excluded']==1


def test_duplicate_registry_rejected():
    with pytest.raises(ValueError,match='duplicate registry_pk'):
        run(building('one'),building('one'))


def test_title_lineage_mismatch():
    r,t,l=building('one'); t['record_id']='bad'
    with pytest.raises(ValueError,match='Title identity mismatch'):
        run((r,t,l))


def test_deterministic():
    a,b=building('one'),building('two',value='1990')
    assert run(a,b)==run(b,a)


def test_invalid_policy():
    config=copy.deepcopy(CONFIG); config['new_years']=30
    with pytest.raises(ValueError,match='Invalid age thresholds'):
        run(building('one'),config=config)


@pytest.mark.parametrize('code,name,other,expected', [
    ('02000', '공동주택', '도시형생활주택(단지형다세대)', ('MULTI_FAMILY', 'MULTI_HOUSE', 'CLASSIFIED')),
    ('02000', '공동주택', '공동주택(도시형생활주택-단지형다세대)', ('MULTI_FAMILY', 'MULTI_HOUSE', 'CLASSIFIED')),
    ('02000', '공동주택', '도시형생활주택', (None, None, 'UNCLASSIFIED')),
    ('02000', '공동주택', '공동주택', (None, None, 'UNCLASSIFIED')),
    ('02000', '공동주택', '다세대주택 및 근린생활시설', (None, None, 'MIXED_USE_REVIEW')),
    ('01000', '단독주택', '근린생활시설및주택', (None, None, 'MIXED_USE_REVIEW')),
    ('14000', '업무시설', '업무시설', (None, None, 'UNCLASSIFIED')),
    ('14000', '업무시설', '업무시설(사무소)', ('OTHER', None, 'CLASSIFIED_OTHER')),
    ('14000', '업무시설', '업무시설(오피스텔)', ('OFFICETEL', 'OFFICETEL', 'CLASSIFIED')),
    ('14000', '업무시설', '업무시설(오피스텔),근린생활시설', (None, None, 'MIXED_USE_REVIEW')),
    ('14000', '업무시설', '업무시설,주거시설', (None, None, 'USE_CONFLICT')),
    ('10000', '교육연구시설', '교육연구시설(학교)', ('OTHER', None, 'CLASSIFIED_OTHER')),
    ('10000', '교육연구시설', '교육연구및복지시설', ('OTHER', None, 'CLASSIFIED_OTHER')),
    ('10000', '교육연구시설', '교육연구시설(기숙사)', (None, None, 'USE_CONFLICT')),
    ('05000', '문화및집회시설', '문화및집회시설및근린생활시설', ('OTHER', None, 'CLASSIFIED_OTHER')),
    ('17000', '공장', '아파트형공장', ('OTHER', None, 'CLASSIFIED_OTHER')),
    ('17000', '공장', '공장,아파트', (None, None, 'USE_CONFLICT')),
    ('17000', '공장', '공장,미확인시설', (None, None, 'UNCLASSIFIED')),
    ('04000', '제2종근린생활시설', '근린생활시설,다가구주택', (None, None, 'MIXED_USE_REVIEW')),
    ('03000', '제1종근린생활시설', '근린생활시설,주택', (None, None, 'MIXED_USE_REVIEW')),
    ('10000', '공장', '공장', (None, None, 'USE_CONFLICT')),
    ('01003', '다가구주택', '다가구주택', (None, None, 'UNVERIFIED_CODE')),
    ('Z8000', '교육연구및복지시설', '교육연구시설', (None, None, 'UNVERIFIED_CODE')),
])
def test_draft2_observed_use_examples(code, name, other, expected):
    assert classify(dict(main_use_code=code, main_use_name=name, other_use=other), CONFIG) == expected


def test_draft2_preserves_derived_conflict():
    row = dict(main_use_code='02000', main_use_name='공동주택', other_use='단지형다세대주택',
               housing_type='APARTMENT', housing_type_status='VALID')
    assert classify(row, CONFIG) == (None, None, 'DERIVED_TYPE_CONFLICT')


@pytest.mark.parametrize('code,name,other,expected', [
    ('03000','제1종근린생활시설','영업용',('OTHER',None,'CLASSIFIED_OTHER')),
    ('04000','제2종근린생활시설','영업',('OTHER',None,'CLASSIFIED_OTHER')),
    ('04000','제2종근린생활시설','제1,2종근린생활시설',('OTHER',None,'CLASSIFIED_OTHER')),
    ('03000','제1종근린생활시설','제1, 2종근린생활시설',('OTHER',None,'CLASSIFIED_OTHER')),
    ('04000','제2종근린생활시설','제2종근린생활시설(일반음식점)',('OTHER',None,'CLASSIFIED_OTHER')),
    ('03000','제1종근린생활시설','제1종근린생활시설(소매점)',('OTHER',None,'CLASSIFIED_OTHER')),
    ('04000','제2종근린생활시설','일반음식점',('OTHER',None,'CLASSIFIED_OTHER')),
    ('15000','숙박시설','숙박시설',('OTHER',None,'CLASSIFIED_OTHER')),
    ('15000','숙박시설','',('OTHER',None,'CLASSIFIED_OTHER')),
    ('03000','제1종근린생활시설','근린생활시설 주택',(None,None,'MIXED_USE_REVIEW')),
    ('03000','제1종근린생활시설','주택, 점포',(None,None,'MIXED_USE_REVIEW')),
    ('04000','제2종근린생활시설','근린생활시설, 단독주택',(None,None,'MIXED_USE_REVIEW')),
    ('03000','제1종근린생활시설','근린생활시설, 다가구주택',(None,None,'MIXED_USE_REVIEW')),
    ('03000','제1종근린생활시설','다가구주택',(None,None,'USE_CONFLICT')),
    ('03000','제1종근린생활시설','근린생활시설, 다가구주택, 아파트',(None,None,'USE_CONFLICT')),
    ('03000','제1종근린생활시설','근린생활시설, 다가구주택, 공동주택',(None,None,'USE_CONFLICT')),
    ('03000','제1종근린생활시설','근린생활시설, 단독주택, 공동주택',(None,None,'USE_CONFLICT')),
    ('03000','제1종근린생활시설','근린생활시설, 오피스텔',(None,None,'USE_CONFLICT')),
    ('04000','제2종근린생활시설','제2종근린생활시설 외1',(None,None,'UNCLASSIFIED')),
    ('04000','제2종근린생활시설','일반음식점, 미확인시설',(None,None,'UNCLASSIFIED')),
    ('15000','공동주택','숙박시설',(None,None,'USE_CONFLICT')),
    ('15000','숙박시설','숙박시설, 주택',(None,None,'USE_CONFLICT')),
    ('Z8000','교육연구및복지시설','교육연구시설',(None,None,'UNVERIFIED_CODE')),
    ('01003','다가구주택','다가구주택',(None,None,'UNVERIFIED_CODE')),
])
def test_draft3_regression_cases(code, name, other, expected):
    assert classify(dict(main_use_code=code, main_use_name=name, other_use=other), CONFIG) == expected


def test_draft3_mixed_stays_outside_type_denominator():
    r,t,l = building('mixed', value='1990', use='근린생활시설, 주택')
    t.update(main_use_code='03000', main_use_name='제1종근린생활시설')
    metrics,audit,counts=run((r,t,l),building('apartment'))
    a=row(metrics,A,'ALL')
    assert a['building_count']==2 and a['classified_count']==1 and a['unclassified_count']==1
    assert a['valid_approval_count']==2 and a['old_count']==1
    assert row(metrics,A,'APARTMENT')['type_share']==1
    assert row(metrics,A,'OTHER')['building_count']==0
    assert counts['housing:MIXED_USE_REVIEW']==1
    assert next(x for x in audit if x['registry_pk']=='mixed')['housing_type'] is None


@pytest.mark.parametrize('code,name,other,primary,kind,subtype,mixed', [
    ('01000','단독주택','다가구주택, 근린생활시설','단독주택','DETACHED','MULTI_HOUSEHOLD',True),
    ('01000','단독주택','주택, 점포','단독주택','DETACHED',None,True),
    ('02000','공동주택','아파트, 상가','공동주택','APARTMENT','APARTMENT',True),
    ('02000','공동주택','다세대주택, 상가','공동주택','MULTI_FAMILY','MULTI_HOUSE',True),
    ('02000','공동주택','도시형생활주택(단지형다세대), 근린생활시설','공동주택','MULTI_FAMILY','MULTI_HOUSE',True),
    ('02000','공동주택','공동주택, 근린생활시설','공동주택',None,None,True),
    ('02000','공동주택','도시형생활주택','공동주택',None,None,False),
    ('14000','업무시설','오피스텔, 상가','업무시설','OFFICETEL','OFFICETEL',True),
    ('14000','업무시설','업무시설','업무시설',None,None,False),
    ('14000','업무시설','사무소','업무시설','OTHER',None,False),
    ('03000','제1종근린생활시설','주택, 점포','제1종근린생활시설',None,None,True),
    ('04000','제2종근린생활시설','다가구주택, 근린생활시설','제2종근린생활시설',None,None,True),
    ('17000','공장','아파트형공장','공장','OTHER',None,False),
    ('02000','공동주택','아파트, 상가, 미확인시설','공동주택',None,None,True),
    ('02000','공동주택','아파트, 다세대주택, 상가','공동주택',None,None,True),
    ('01000','공동주택','아파트, 점포',None,None,None,True),
    ('01003','다가구주택','다가구주택',None,None,None,None),
    ('Z8000','교육연구및복지시설','교육연구시설',None,None,None,None),
    ('02000','공동주택','','공동주택',None,None,None),
    ('','공동주택','아파트, 상가',None,None,None,True),
])
def test_draft4_layers(code,name,other,primary,kind,subtype,mixed):
    x=classify_layers(dict(main_use_code=code,main_use_name=name,other_use=other),CONFIG)
    assert (x['primary_use_group'],x['housing_type'],x['housing_subtype'],x['is_mixed_use']) == (primary,kind,subtype,mixed)
    assert x['type_aggregation_eligible'] is (kind is not None)
    assert x['classification_status']==x['housing_status']


def test_draft4_mixed_prior_conflict():
    x=classify_layers(dict(main_use_code='02000',main_use_name='공동주택',other_use='아파트, 상가',
                           housing_type='MULTI_FAMILY',housing_type_status='VALID'),CONFIG)
    assert x['housing_type'] is None and x['housing_status']=='DERIVED_TYPE_CONFLICT'
    assert x['primary_use_group']=='공동주택' and x['is_mixed_use'] is True


def test_draft4_coverage_and_separate_denominators():
    a=building('mixed-apartment',use='아파트, 상가')
    b=building('generic',use='공동주택')
    c=building('other',use='공장'); c[1].update(main_use_code='17000', main_use_name='공장')
    d=building('unknown',use='미확인'); d[1].update(main_use_code='99999',main_use_name='미확인')
    e=building('unassigned',code=None,admin_status='UNVERIFIED')
    f=building('annex',role='ANNEX')
    metrics,audit,counts=run(a,b,c,d,e,f)
    all_=row(metrics,A,'ALL'); apt=row(metrics,A,'APARTMENT'); other=row(metrics,A,'OTHER')
    assert all_['building_count']==4 and all_['classified_count']==2
    assert all_['primary_use_classified_count']==3 and all_['primary_use_unclassified_count']==1
    assert all_['primary_use_coverage']==.75 and all_['mixed_use_detected_count']==1
    assert apt['type_share']==other['type_share']==.5
    assert all_['target_housing_type_count']==1 and apt['target_housing_type_share']==1
    assert other['target_housing_type_share'] is None and all_['target_housing_type_share'] is None
    assert counts['eligible_main']==5 and counts['primary_group_classified']==4
    assert counts['type_classified']==3 and counts['target_housing_type_classified']==2
    assert counts['mixed_type_recovered']==1
    assert row(metrics,B,'ALL')['primary_use_coverage'] is None
    assert row(metrics,B,'APARTMENT')['target_housing_type_share'] is None
    annex=next(x for x in audit if x['registry_pk']=='annex')
    assert annex['primary_use_group'] is None and annex['type_aggregation_eligible'] is None
