from datetime import date
import pytest
from data.validation.rag_quality.verify_rag_quality import (
    classify, assert_blocked, index_rows, approval_check, legal_refs, contract_refs,
)

DAY = date(2026,12,21)


def law(**overrides):
    return {'search_status':'SEARCH_CANDIDATE','original_text':'test','search_text':'test',
            'effective_from':'2026-12-21','service_eligible':False,**overrides}


@pytest.mark.parametrize('status,category', [('SEARCH_CANDIDATE','SEARCH_CANDIDATE'),('REVIEW_REQUIRED','REVIEW_REQUIRED'),('CONTEXT_ONLY','CONTEXT_ONLY'),('DUPLICATE_REFERENCE_ONLY','EXCLUDED'),('FUTURE_EXCLUDED','EXCLUDED')])
def test_classification(status,category):
    assert classify('legal_rag','legal_rag_corpus.jsonl',law(search_status=status),DAY)[0]==category


@pytest.mark.parametrize('change,category', [({'effective_from':'2026-12-22'},'EXCLUDED'),({'search_text':'  '},'REVIEW_REQUIRED'),({'original_text':None},'REVIEW_REQUIRED'),({'effective_status':'FUTURE'},'EXCLUDED')])
def test_candidate_guard(change,category):
    assert classify('legal_rag','legal_rag_corpus.jsonl',law(**change),DAY)[0]==category


@pytest.mark.parametrize('dataset,category',[('finance_legal','STRUCTURED_LOOKUP_ONLY'),('policy_eligibility','STRUCTURED_LOOKUP_ONLY'),('contract_risk','REVIEW_REQUIRED'),('fraud_cases','EXCLUDED')])
def test_nonlegal_classification(dataset,category):
    assert classify(dataset,'unused',{},DAY)[0]==category


def test_no_corpus_duplication():
    assert classify('legal_rag','law_records.jsonl',{},DAY)[0]=='CONTEXT_ONLY'


def test_unknown_status_rejected():
    with pytest.raises(ValueError): classify('legal_rag','legal_rag_corpus.jsonl',law(search_status='NEW'),DAY)


def test_missing_or_duplicate_id():
    with pytest.raises(ValueError): index_rows([{'id':'x'},{'id':'x'}],'id')
    with pytest.raises(ValueError): index_rows([{}],'id')


def test_service_block():
    with pytest.raises(ValueError): assert_blocked('legal_rag','legal_rag_corpus.jsonl',law(service_eligible=True))


def test_policy_block():
    row=dict(service_eligible=False,decision_enabled=False,official_basis_verified=False,eligibility_result='UNKNOWN')
    assert_blocked('policy_eligibility','policy_eligibility_rules.jsonl',row)
    with pytest.raises(ValueError): assert_blocked('policy_eligibility','policy_eligibility_rules.jsonl',row|{'decision_enabled':True})


def test_fraud_block():
    row=dict(service_eligible=False,pii_review_status='HUMAN_REVIEW_PENDING',rag_target=False,embedding_target=False,text=None,retrieval_scope='INTERNAL_REVIEW_ONLY')
    assert_blocked('fraud_cases','fraud_case_documents.jsonl',row)
    with pytest.raises(ValueError): assert_blocked('fraud_cases','fraud_case_documents.jsonl',row|{'text':'restricted'})
    with pytest.raises(ValueError): assert_blocked('fraud_cases','fraud_case_documents.jsonl',row|{'rag_target':True})


def test_approval_hashes_and_coverage():
    hashes={'staging/a.jsonl':'hash','staging/lineage.parquet':'hash2'}
    a=dict(dataset_id='d',run_id='r',eligibility_status='PENDING',service_eligible=False,output_sha256={'staging/a.jsonl':'hash'})
    assert approval_check([a],'d','r',hashes)==1
    with pytest.raises(ValueError): approval_check([a|{'eligibility_status':'APPROVED'}],'d','r',hashes)
    with pytest.raises(ValueError): approval_check([a|{'output_sha256':{'staging/a.jsonl':'wrong'}}],'d','r',hashes)
    with pytest.raises(ValueError): approval_check([a],'d','r',hashes|{'staging/b.jsonl':'hash3'})


def test_law_references():
    f={n+'.jsonl':[] for n in ('law_records','law_article_nodes','law_supplemental_review','document_records','law_reference_links','legal_rag_corpus')}
    f['law_records.jsonl']=[{'handled_record_id':'a'}]
    f['legal_rag_corpus.jsonl']=[{'handled_record_id':'a','reference_candidate_ids':['r']}]
    f['law_reference_links.jsonl']=[{'reference_id':'r','source_handled_record_id':'a','candidate_record_ids':['a']}]
    assert set(legal_refs(f))=={'a'}
    f['law_reference_links.jsonl'][0]['candidate_record_ids']=['missing']
    with pytest.raises(ValueError): legal_refs(f)


def test_contract_references():
    f={'test.jsonl':[{'handled_record_id':'a','candidate_record_ids':['l']}], 'link.jsonl':[{'link_id':'b','source_record_id':'a'}]}
    assert set(contract_refs(f,{'l':{}}))=={'a','b'}
    with pytest.raises(ValueError): contract_refs(f,{})
