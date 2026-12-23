import pytest
from data.integration.transit_quality.resolve_bus_duplicate_candidates import choose
from data.integration.transit_quality.resolve_bus_crosswalk import score

def fixture():
    route=dict(node_id="123",ars_id="01234",stop_name="테스트",lon=127.0,lat=37.5)
    row=dict(prior_strong_ids="SEB123",strong_candidate_ids="GGB123;SEB123")
    common={"정류장명":"테스트","모바일단축번호":"01234","경도":"127.0","위도":"37.5","정보수집일":"2026-11-09"}
    raw=[dict(common,정류장번호="SEB123",도시명="서울특별시",관리도시명="서울BIS"),
         dict(common,정류장번호="GGB123",도시명="경기도",관리도시명="경기BIS")]
    ev=[dict(score(route,r),in_prior_candidates=i==0) for i,r in enumerate(raw)]
    return row,route,raw,ev

def test_prefer_seb_keep_ggb():
    choice,reason=choose(*fixture())
    assert reason=="DUAL_BIS_ROUTE_LINK_POLICY"
    assert choice[0]["national_stop_id"]=="SEB123"
    assert choice[1]["national_stop_id"]=="GGB123"

@pytest.mark.parametrize("field,value",[("모바일단축번호","99999"),("정류장명","다른 정류장"),("정류장번호","GGB456"),("위도","37.501")])
def test_mismatched_identity(field,value):
    row,route,raw,ev=fixture();raw[1][field]=value
    assert choose(row,route,raw,ev)[0] is None

def test_pair_distance_over_ten_meters():
    row,route,raw,ev=fixture();raw[1]["위도"]="37.5002"
    ev=[dict(score(route,r),in_prior_candidates=i==0) for i,r in enumerate(raw)]
    assert choose(row,route,raw,ev)[1]=="PAIR_DISTANCE_EXCEEDS_POLICY"

def test_wrong_manager():
    row,route,raw,ev=fixture();raw[1]["관리도시명"]="서울BIS"
    assert choose(row,route,raw,ev)[1]=="BIS_MANAGER_MISMATCH"

def test_prior_other():
    row,route,raw,ev=fixture();row["prior_strong_ids"]="GGB123"
    assert choose(row,route,raw,ev)[1]=="PRIOR_EVIDENCE_MISMATCH"

def test_missing_prior_evidence():
    row,route,raw,ev=fixture();ev[0]["in_prior_candidates"]=False
    assert choose(row,route,raw,ev)[1]=="NO_PRIOR_SEB_LINK"

def test_raw_third_candidate():
    row,route,raw,ev=fixture();raw.append(dict(raw[0],정류장번호="ABC123"))
    assert choose(row,route,raw,ev)[1]=="RAW_PAIR_NOT_UNIQUE"

def test_evidence_tampering():
    row,route,raw,ev=fixture();ev[0]["national_ars_id"]="99999"
    assert choose(row,route,raw,ev)[1]=="EVIDENCE_VALUE_MISMATCH"

def test_missing_evidence():
    row,route,raw,ev=fixture()
    assert choose(row,route,raw,ev[:1])[1]=="EVIDENCE_PAIR_MISMATCH"
