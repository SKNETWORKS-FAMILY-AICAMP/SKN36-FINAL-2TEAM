"""Strict fallback matching regression tests."""
import pytest
from data.integration.transit_quality.resolve_bus_crosswalk import (
    CONFIRMED, decide, score, suffix, coord,
)

def route(**kwargs):
    return dict(node_id="123456789", ars_id="01234", stop_name="서울.역",
                lon=126.97, lat=37.55, **{}) | kwargs

def national(rid="GGB123456789", **kwargs):
    return {"정류장번호":rid, "정류장명":"서울역", "모바일단축번호":"01234",
            "경도":"126.97","위도":"37.55","도시명":"서울",
            "관리도시명":"서울","정보수집일":"2026-11-09"} | kwargs

def prior(*rows):
    return [score(route(), x) for x in rows]

def test_unique_strong_agreement():
    n=national()
    status,strong,_,_=decide(route(),[n],prior(n))
    assert status==CONFIRMED
    assert strong[0]["national_stop_id"]=="GGB123456789"

def test_multiple_raw_candidates_even_if_prior_unique():
    a,b=national(),national("SEB123456789")
    assert decide(route(),[a,b],prior(a))[0]=="MULTIPLE_STRONG_CANDIDATES"

def test_prior_conflict():
    assert decide(route(),[national()],[])[0]=="PRIOR_CANDIDATE_CONFLICT"

def test_prior_multiple_not_autoselected():
    a,b=national(),national("SEB123456789")
    assert decide(route(),[a],prior(a,b))[0]=="PRIOR_CANDIDATE_CONFLICT"

@pytest.mark.parametrize("label",["서울역(가상)","서울역 미정차"])
def test_virtual_review(label):
    n=national(**{"정류장명":label})
    r=route(stop_name=label)
    assert decide(r,[n],[score(r,n)])[0]=="VIRTUAL_NODE_REVIEW"

def test_no_suffix_candidate():
    assert decide(route(),[],[])[0]=="NO_SUFFIX_CANDIDATE"

@pytest.mark.parametrize("changes",[
    {"모바일단축번호":""},
    {"모바일단축번호":"1234"},
    {"정류장명":"다른정류장"},
    {"정류장번호":"GGB999999999"},
    {"경도":"126.98"},
    {"위도":""},
])
def test_no_strong_without_all_evidence(changes):
    n=national(**changes)
    assert not score(route(),n)["strong"]
    assert decide(route(),[n],[])[0]=="INSUFFICIENT_EVIDENCE"

def test_missing_ars_not_equal():
    assert not score(route(ars_id=""),national(**{"모바일단축번호":""}))["strong"]

def test_invalid_coordinate():
    assert decide(route(lon=None),[national()],[])[0]=="INVALID_ROUTE_COORDINATE"

def test_id_not_truncated():
    assert suffix("GGB00123")=="00123"
    assert suffix("123-4")==""
    assert coord("nan","37") is None
