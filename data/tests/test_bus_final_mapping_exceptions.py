import pytest
from data.integration.transit_quality.finalize_bus_mapping_exceptions import (
    decide, PASS_THROUGH, PASS_STATUS, NAME_STATUS, CONFLICT_STATUS,
)
from data.integration.transit_quality.resolve_bus_crosswalk import score

def pass_case():
    node="168000692";name,ars=PASS_THROUGH[node]
    return dict(resolution_status="NO_SUFFIX_CANDIDATE"),dict(node_id=node,stop_name=name,ars_id=ars,lon=126.6,lat=37.5)

def case(conflict=False):
    node="213000349" if conflict else "206000794"
    name="범안사거리" if conflict else "판교반디유치원.복합문화단지"
    rawname="범안사거리" if conflict else "판교반디유치원.판교대장도서관"
    ars="14309" if conflict else "07831"
    source=dict(node_id=node,stop_name=name,ars_id=ars,lon=127.0,lat=37.5)
    row=dict(resolution_status="PRIOR_CANDIDATE_CONFLICT" if conflict else "INSUFFICIENT_EVIDENCE",
             strong_candidate_ids="GGB"+node if conflict else "",prior_strong_ids="")
    common={"정류장명":rawname,"경도":"127.0","위도":"37.5","정보수집일":"2026-11-09"}
    raw=[dict(common,정류장번호="SEB"+node,모바일단축번호="38627" if conflict else ars,도시명="서울특별시",관리도시명="서울BIS"),
         dict(common,정류장번호="GGB"+node,모바일단축번호=ars if conflict else "7831",도시명="경기도",관리도시명="경기BIS")]
    evidence=[dict(score(source,r),in_prior_candidates=i==0) for i,r in enumerate(raw)]
    return row,source,raw,evidence,[]

def test_pass_candidate_not_linked():
    row,route=pass_case()
    assert decide(row,route,[],[],[])[:3]==(PASS_STATUS,None,None)

@pytest.mark.parametrize("candidates,nearby", [([{}],[]),([],["ICB123"])])
def test_pass_candidate_blocked_by_new_evidence(candidates,nearby):
    row,route=pass_case()
    with pytest.raises(ValueError):decide(row,route,candidates,[],nearby)

def test_pass_label_changed():
    row,route=pass_case();route["stop_name"]="다른 이름"
    with pytest.raises(ValueError):decide(row,route,[],[],[])

def test_name_exception():
    result=decide(*case())
    assert result[0]==NAME_STATUS and result[1]["national_stop_id"]=="SEB206000794"

def test_conflict_exception():
    result=decide(*case(True))
    assert result[0]==CONFLICT_STATUS and result[1]["national_stop_id"]=="GGB213000349"

def test_name_ars_changed():
    row,source,raw,ev,near=case();raw[0]["모바일단축번호"]="12345"
    with pytest.raises(ValueError):decide(row,source,raw,ev,near)

def test_name_distance_over_one_meter():
    row,source,raw,ev,near=case();raw[0]["위도"]="37.50002";ev[0]=dict(score(source,raw[0]),in_prior_candidates=True)
    with pytest.raises(ValueError):decide(row,source,raw,ev,near)

def test_conflict_both_strong_blocked():
    row,source,raw,ev,near=case(True);raw[0]["모바일단축번호"]="14309";ev[0]=dict(score(source,raw[0]),in_prior_candidates=True)
    with pytest.raises(ValueError):decide(row,source,raw,ev,near)

def test_unknown_exception():
    row,source=pass_case();source["node_id"]="999"
    with pytest.raises(ValueError):decide(row,source,[],[],[])

def test_evidence_changed():
    row,source,raw,ev,near=case();ev[0]["national_name"]="다른 이름"
    with pytest.raises(ValueError):decide(row,source,raw,ev,near)
