from copy import deepcopy
from datetime import date
from unittest.mock import patch
import pytest
from data.pipelines import run_law_corpus_update as m


def tables():
    def row(k, **kwargs):
        return dict(handled_record_id=k, service_eligible=False, **kwargs)
    records = [row('law'), row('node'), row('supplement'), row('doc')]
    corpus = [dict(r, legal_authority_verified=False, search_status='REVIEW_REQUIRED',
                   parent_id=None, ancestor_ids=[], reference_candidate_ids=[]) for r in records]
    corpus[-1].update(search_status='SEARCH_CANDIDATE', original_text='text', search_text='text')
    corpus[1].update(parent_id='law', reference_candidate_ids=['ref'])
    return {'law_records.jsonl':records[:1], 'law_article_nodes.jsonl':records[1:2],
            'law_supplemental_review.jsonl':records[2:3], 'document_records.jsonl':records[3:],
            'law_hierarchy_links.jsonl':[dict(handled_record_id='law',relation_id='hier',parent_id=None,ancestor_ids=[])],
            'law_reference_links.jsonl':[dict(reference_id='ref',source_handled_record_id='node',candidate_record_ids=['law'],reference_verified=False,service_eligible=False)],
            'document_quality_review.jsonl':[row('doc',review_id='review',search_status='SEARCH_CANDIDATE',legal_authority_verified=False)],
            'legal_rag_corpus.jsonl':corpus}


def test_valid():
    assert m.verify_corpus(tables(),date(2026,12,25)) == {'REVIEW_REQUIRED':3,'SEARCH_CANDIDATE':1,'search_candidates_pending_approval':1}


@pytest.mark.parametrize('field,value',[('service_eligible',True),('legal_authority_verified',True),('parent_id','unknown'),('ancestor_ids',['unknown']),('reference_candidate_ids',['unknown']),('search_status','APPROVED')])
def test_invalid_corpus(field,value):
    t=tables();t['legal_rag_corpus.jsonl'][0][field]=value
    with pytest.raises(ValueError):m.verify_corpus(t,date(2026,12,25))


@pytest.mark.parametrize('field,value',[('effective_from','2027-01-01'),('effective_status','FUTURE'),('duplicate_status','EXACT_DUPLICATE'),('search_text','')])
def test_candidate_exclusions(field,value):
    t=tables();t['legal_rag_corpus.jsonl'][-1][field]=value
    assert m.verify_corpus(t,date(2026,12,25)).get('search_candidates_pending_approval',0)==0


@pytest.mark.parametrize('table', ['law_records.jsonl','law_reference_links.jsonl','law_hierarchy_links.jsonl','document_quality_review.jsonl','legal_rag_corpus.jsonl'])
def test_duplicate_ids(table):
    t=tables();t[table].append(deepcopy(t[table][0]))
    with pytest.raises(ValueError):m.verify_corpus(t,date(2026,12,25))


def test_dangling_target():
    t=tables();t['law_reference_links.jsonl'][0]['candidate_record_ids']=['doc']
    with pytest.raises(ValueError,match='RAG_REFERENCE_MISMATCH'):m.verify_corpus(t,date(2026,12,25))


@pytest.mark.parametrize('law_status,changed,expected',[
    ('NO_OBSERVED_CHANGE',{},'UNCHANGED_IN_OBSERVED_SCOPE'),
    ('READY_FOR_REMOTE_SOURCE_VERIFICATION',{},'REVIEWED_REFERENCE_REQUIRED'),
    ('BLOCKED',{},'LAW_SOURCE_BLOCKED'),
    ('READY_FOR_REMOTE_SOURCE_VERIFICATION',{'rental_documents':{}},'REFERENCE_REBUILD_REQUIRED'),
    ('NO_OBSERVED_CHANGE',{'brokerage_laws':{}},'REFERENCE_REBUILD_REQUIRED'),
])
def test_plan(law_status,changed,expected):
    config={'tasks':{m.TASK:['rental_law_snapshot',*(f'raw:{n}' for n in m.DOC_SOURCES)]}}
    observation={'sources':dict.fromkeys(m.REFERENCES,{})}
    with patch.object(m.planner,'plan',return_value={'changed_sources':changed,'blocked_sources':{'rental_guidelines':'STORAGE_REVIEW_REQUIRED'}}),patch.object(m.replay,'select',return_value={'status':law_status}):
        result=m.plan(config,observation,observation)
    assert result['status']==expected and not result['service_eligible']
    assert result['unmonitored_references']=={'rental_guidelines':'STORAGE_REVIEW_REQUIRED'}


def test_reference_must_belong_to_source():
    t=tables();t['legal_rag_corpus.jsonl'][1]['reference_candidate_ids']=[]
    with pytest.raises(ValueError,match='RAG_DANGLING_REFERENCE'):m.verify_corpus(t,date(2026,12,25))


def test_parent_cycle():
    t=tables();t['legal_rag_corpus.jsonl'][2]['parent_id']='doc';t['legal_rag_corpus.jsonl'][3]['parent_id']='supplement'
    with pytest.raises(ValueError,match='RAG_PARENT_CYCLE_OR_MISSING'):m.verify_corpus(t,date(2026,12,25))
