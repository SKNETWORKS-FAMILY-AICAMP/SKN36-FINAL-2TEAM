import pytest
from data.integration.transit_quality.classify_virtual_nodes import classify

def row(name="한강대교(가상)",status="VIRTUAL_NODE_REVIEW",id=None):
    return dict(node_id="123",route_stop_name=name,route_occurrence_count=1,
                national_stop_id=id,resolution_status=status)
def occurrence(name="한강대교(가상)",node="123"):
    return dict(node_id=node,stop_name=name)

def test_virtual_label():
    assert classify(row(),[occurrence()])==("SOURCE_VIRTUAL_LABEL",False,"EXPLICIT_SOURCE_LABEL")
def test_no_label_remains_pending():
    assert classify(row("영종대교", "NO_SUFFIX_CANDIDATE"),[occurrence("영종대교")])[1] is True
def test_preexisting_virtual_status_not_enough():
    assert classify(row("영종대교"),[occurrence("영종대교")])[0]=="PENDING_MAPPING"
def test_confirmed_remains_confirmed():
    assert classify(row("서울역","NATIONAL_MATCH_CONFIRMED","SEB123"),[occurrence("서울역")])[0]=="NATIONAL_LINKED"
def test_source_name_mismatch():
    with pytest.raises(ValueError):
        classify(row(),[occurrence("한강대교")])
def test_source_id_mismatch():
    with pytest.raises(ValueError):
        classify(row(),[occurrence(node="456")])
def test_missing_occurrences():
    with pytest.raises(ValueError):
        classify(row(),[])
def test_unconfirmed_id_rejected():
    with pytest.raises(ValueError):
        classify(row(id="SEB123"),[occurrence()])
def test_confirmed_missing_id_rejected():
    with pytest.raises(ValueError):
        classify(row(status="NATIONAL_MATCH_CONFIRMED"),[occurrence()])
