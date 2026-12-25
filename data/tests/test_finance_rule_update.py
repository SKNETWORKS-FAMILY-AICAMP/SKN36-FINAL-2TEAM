from copy import deepcopy
from types import SimpleNamespace

import pytest

from data.pipelines import run_finance_rule_update as u, plan_update_batch as p


def case():
    config={'version':1,'tasks':{'base_rate_history':['raw:bok_base_rate'],u.CONVERSION:['base_rate_history','raw:legal_conversion_articles'],u.BROKERAGE:['raw:brokerage_laws','raw:brokerage_tables']}}
    domains={'bok_base_rate':'finance','brokerage_tables':'finance','brokerage_laws':'legal','legal_conversion_articles':'legal'}
    def snap(source,day,sha):
        prefix=f'raw/{domains[source]}/{source}'
        key=f'{prefix}/runs/202612{day}T000000Z_'+ 'a'*32+'/manifest.json'
        ref={'key':f'{prefix}/objects/{sha}/{source}.json','sha256':sha,'bytes':20}
        return key,ref,p.fingerprint([ref])
    baseline={'version':1,'scope':'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT','graph_sha256':p.digest(config),'sources':{}}
    for n in domains:
        key,_,fp=snap(n,'23','a'*64);baseline['sources'][n]={'status':'OBSERVED','snapshots':{fp:[key]}}
    baseline['sources']['brokerage_tables']={'status':'SOURCE_STORAGE_REVIEW_REQUIRED','snapshots':{}}
    cur=deepcopy(baseline)
    return config,baseline,cur,snap


def changed(case_tuple,name):
    cfg,base,cur,snap=case_tuple;key,ref,fp=snap(name,'24','b'*64)
    cur['sources'][name]['snapshots'][fp]=[key]
    return key,ref,fp


def test_unchanged():
    cfg,base,cur,_=case();r=u.plan(cfg,base,cur)
    assert all(x['status']=='UNCHANGED' for x in r['tasks'].values())
    assert not r['service_eligible'] and not r['checkpoint_advanced']


@pytest.mark.parametrize('source,task', [('brokerage_laws',u.BROKERAGE),('legal_conversion_articles',u.CONVERSION),('bok_base_rate',u.CONVERSION)])
def test_independent_updates(source,task):
    c=case();changed(c,source);cfg,base,cur,_=c
    r=u.plan(cfg,base,cur)['tasks']
    assert r[task]['status']=='REVIEW_REQUIRED'
    assert r[task]['source_changed']==(source!='bok_base_rate')
    assert all(x['status']=='UNCHANGED' for k,x in r.items() if k!=task)


def test_blocked_rate():
    c=case();changed(c,'legal_conversion_articles');cfg,base,cur,_=c
    cur['sources']['bok_base_rate']={'status':'RAW_MISSING','snapshots':{}}
    assert u.plan(cfg,base,cur)['tasks'][u.CONVERSION]['status']=='BLOCKED'


def test_removed_history_blocks():
    c=case();changed(c,'brokerage_laws');cfg,base,cur,_=c
    old=next(iter(base['sources']['brokerage_laws']['snapshots']));del cur['sources']['brokerage_laws']['snapshots'][old]
    assert u.plan(cfg,base,cur)['tasks'][u.BROKERAGE]['status']=='BLOCKED'


def item(name,law_id,code,edition):
    return {'source':'국가법령정보센터','기본정보':{'법령명_한글':name,'법령ID':law_id,'시행일자':edition},
            '조문단위':{'조문번호':str(int(code[:4])),'조문가지번호':str(int(code[4:])), '조문내용':'법령 원문', '조문키':code}}


def conversion():
    return [item(u.CONVERSION_NAMES[law_id],law_id,code,'20260102') for law_id,code in u.CONVERSION_ARTICLES.items()]


def test_direct_collector_shape_without_mst():
    rows=u.checked_payload(u.CONVERSION,conversion(),'a'*64)
    assert {r['law_id'] for r in rows}==set(u.CONVERSION_ARTICLES)
    assert all(r['law_mst'] is None and r['source_url'] is None and r['source_version']=='a'*64 for r in rows)
    assert all(r['quality_status']=='WARNING' for r in rows)
    assert len({r['record_id'] for r in rows})==2


@pytest.mark.parametrize('change', ['missing','duplicate','wrong_article','wrong_name','wrong_provider','wrong_date'])
def test_invalid_conversion_payload(change):
    data=conversion()
    if change=='missing': data.pop()
    elif change=='duplicate': data[1]=data[0]
    elif change=='wrong_article': data[0]['조문단위']['조문번호']='8'
    elif change=='wrong_name': data[0]['기본정보']['법령명_한글']='다른 법령'
    elif change=='wrong_provider': data[0]['source']='unknown'
    else: data[0]['기본정보']['시행일자']='20261301'
    with pytest.raises(ValueError):u.checked_payload(u.CONVERSION,data,'a'*64)


def test_brokerage_coverage():
    rows=[item(name,'123456',code,'20260102') for name,code in u.BROKERAGE_ARTICLES.items()]
    rows.append({'source':'국가법령정보센터','자치법규':{'자치법규기본정보':{'자치법규명':u.ORDINANCE,'시행일자':'20260102'},'조문':{'조':[{'조문번호':'1'}]}}})
    assert u.checked_payload(u.BROKERAGE,rows,'a'*64)==[]
    rows[0]['조문단위']['조문번호']='3'
    with pytest.raises(ValueError,match='BROKERAGE_ARTICLE_MISMATCH'):u.checked_payload(u.BROKERAGE,rows,'a'*64)


def test_source_manifest_and_live_change(monkeypatch):
    c=case();key,ref,fp=changed(c,'brokerage_laws');cfg,base,cur,_=c
    registry={'brokerage_laws':{'domain':'legal','storage_policy':'allowed','approval_ref':'reviewed'}}
    doc={'dataset_id':'brokerage_laws','run_id':key.split('/')[-2],'status':'RAW_STORED','service_eligible':False,
         'mode':'collect','source_validation':'COLLECTOR_EXIT_SUCCESS','storage_approval_ref':'reviewed','collector_sha256':'c'*64,'files':[ref]}
    audit=SimpleNamespace(audit_run=lambda *a:{'status':'VERIFIED'},read_manifest=lambda *a:doc,check_ref=lambda *a:None)
    monkeypatch.setattr(p,'capture_source',lambda *a:cur['sources']['brokerage_laws'])
    selection=u.plan(cfg,base,cur)['tasks'][u.BROKERAGE]
    assert u.verify_source(u.BROKERAGE,selection,cur,registry,None,audit)['fingerprint']==fp
    doc['mode']='backfill'
    with pytest.raises(ValueError,match='FINANCE_RULE_NATIVE_COLLECTION_REQUIRED'):u.verify_source(u.BROKERAGE,selection,cur,registry,None,audit)


def test_review_pins():
    evidence={'raw_manifest_key':'key','raw_file':{'sha256':'a'*64}}
    review={'raw_manifest_key':'key','raw_sha256':'a'*64,'reviewed_by':'reviewer','review_ref':'table edition reviewed','table_sha256':'b'*64}
    assert u.check_review(u.BROKERAGE,review,evidence)==review
    with pytest.raises(ValueError,match='FINANCE_RULE_REVIEW_SOURCE_MISMATCH'):u.check_review(u.BROKERAGE,dict(review,raw_sha256='c'*64),evidence)
    with pytest.raises(ValueError,match='FINANCE_RULE_DEPENDENCY_PIN_REQUIRED'):u.check_review(u.BROKERAGE,dict(review,table_sha256='bad'),evidence)


def test_rate_requires_latest_bound_candidate(monkeypatch):
    c=case();_,_,fp=changed(c,'bok_base_rate');_,_,cur,_=c
    review={'rate_candidate_key':'key','rate_candidate_sha256':'c'*64}
    monkeypatch.setattr(p,'capture_source',lambda *a:cur['sources']['bok_base_rate'])
    cp={'candidate_document_digest':'c'*64,'source_fingerprint':fp}
    monkeypatch.setattr(u.bind,'bind_one',lambda *a:cp)
    assert u.verify_rate(cur,None,None,None,None,review)==cp
    cp['source_fingerprint']='d'*64
    with pytest.raises(ValueError,match='FINANCE_RULE_RATE_CANDIDATE_STALE'):u.verify_rate(cur,None,None,None,None,review)
