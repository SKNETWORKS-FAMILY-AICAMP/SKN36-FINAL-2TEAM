import csv
from collections import defaultdict
from datetime import date
from pathlib import Path
import pytest
from data.handling.transport.handle_bus_network import build_bus, ars_code, distance
from data.handling.transport.handle_rail_network import build_rail
from data.handling.transport.handle_fares import build_fares, read_rules
from data.handling.transport.contracts import SCHEMAS

def collector():
    out=defaultdict(list)
    def emit(n,k,r,refs):out[n].append({**r,"handled_record_id":k,"refs":refs})
    return out,emit

def stop(sid,ars="01001",name="정류장",lat=37.5):
    return dict(stop_id=sid,stop_name=name,mobile_stop_code=ars,operator="X",city_code_raw="11",city_name="서울특별시",
                lat=lat,lon=127.,coordinate_status="VALID",reference_date=date(2026,11,9),source_version="S",record_id=sid)
def route(node="123",seq=1,ars="01001",lat=37.5):
    return dict(route_id="1",route_name="노선",stop_id=node,stop_name="정류장",ars_id=ars,
                stop_sequence=seq,lat=lat,lon=127.,coordinate_status="VALID",reference_period="2026-11-02",source_version="R",record_id=f"r{seq}")

def test_candidate_not_confirmed_and_native_fk():
    out,emit=collector();build_bus([stop("SEB123"),stop("GGB123")],[route(),route(seq=2)],emit)
    assert len(out["bus_route_stop"])==2 and len(out["bus_route_node_master"])==1
    assert {r["mapping_status"] for r in out["bus_stop_crosswalk_candidate"]}=={"MULTIPLE_CORROBORATED_CANDIDATES"}
    assert all(r["route_node_key"]==out["bus_route_node_master"][0]["handled_record_id"] for r in out["bus_route_stop"])

def test_unmatched_and_distant_weak():
    out,emit=collector();build_bus([stop("SEB123",lat=38.)],[route(),route("999",2,"99999")],emit)
    assert {r["mapping_status"] for r in out["bus_stop_crosswalk_candidate"]}=={"WEAK_CANDIDATE","UNMATCHED"}

def test_conflicting_node_disallows_strong_candidate():
    out,emit=collector();build_bus([stop("SEB123")],[route(),route(seq=2,lat=37.6)],emit)
    assert out["bus_route_node_master"][0]["node_status"]=="CONFLICT_REVIEW"
    assert out["bus_stop_crosswalk_candidate"][0]["mapping_status"]=="WEAK_CANDIDATE"

def test_comparison_normalizes_ars_only():
    assert ars_code("1001")=="01001"
    assert ars_code("00001")=="00001"
    assert ars_code("X") is None
    assert distance(stop("s"),route())==0

def test_rail_scope_and_declared_transfer():
    out,emit=collector()
    base=dict(operator="op",line_name="1호선",station_code="001",station_name="역",source_version="S",
              region_status="IN_SCOPE",record_id="s",transfer_lines_raw="2호선, 2호선",transfer_available_raw="가능")
    candidates=build_rail([base,{**base,"operator":"different","record_id":"x","region_status":"UNVERIFIED"}],emit)
    assert len(out["subway_line_master"])==2
    assert len(candidates[("001","역")])==1
    assert all(r["connection_status"]=="DECLARED_NOT_LINKED" for r in out["subway_transfer_declaration"])

def test_rail_sample_and_missing_rules():
    out,emit=collector();r=dict(record_id="x",departure_station_code="001",departure_station_name="A",arrival_station_code="002",arrival_station_name="B")
    build_fares([], [r],{("001","A"):["a"],("002","B"):["b","c"]},emit,{},dict(SCHEMAS))
    row=out["subway_fare_observation"][0]
    assert row["coverage_status"]=="OBSERVED_OD_SAMPLE_ONLY"
    assert row["departure_station_candidate_key"]=="a" and row["arrival_station_candidate_key"] is None
    assert not out["bus_fare_rule"]

def test_rule_unit_mismatch(tmp_path):
    p=tmp_path/"rule.csv"
    fields="region bus_type bus_type_code transfer_rule_id quality_status source_record_id source_version checked_date max_usage_min max_usage_seconds early_discount_rate".split()
    with p.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerow(dict(zip(fields,["서울","마을","VILLAGE","STANDARD","PARTIAL","x","v","2026-12-18","5","999","0.2"])))
    with pytest.raises(ValueError,match="unit mismatch"):read_rules(p,"bus_fare_rule")

def test_official_exact_node_and_coordinate_review():
    from data.handling.transport.official_seoul_stops import build_official
    out,emit=collector()
    o={**stop("001"),"node_id":"123","ars_id":"01001","stop_type":"일반차로","reference_date":date(2026,11,2)}
    r={**route(),"node_id":"123","handled_record_id":"route-node","node_status":"CONSISTENT","lat":38.0}
    missing={**r,"node_id":"456","handled_record_id":"missing"}
    audit=build_official([o],[r,missing],emit)
    assert audit["direct_node_matches"]==1 and audit["route_nodes_without_official"]==1
    linked=next(x for x in out["seoul_bus_route_node_mapping"] if x["node_id"]=="123")
    assert linked["identity_status"]=="OFFICIAL_NODE_MATCH" and linked["coordinate_review_status"]=="COORDINATE_REVIEW"
    unmatched=next(x for x in out["seoul_bus_route_node_mapping"] if x["node_id"]=="456")
    assert unmatched["seoul_stop_key"] is None and unmatched["identity_status"]=="NOT_IN_OFFICIAL_SNAPSHOT"

def test_official_edition_mismatch():
    from data.handling.transport.official_seoul_stops import build_official
    out,emit=collector()
    o={**stop("001"),"node_id":"123","ars_id":"01001","stop_type":"한강선착장","reference_date":date(2026,10,2)}
    r={**route(),"node_id":"123","handled_record_id":"route-node","node_status":"CONSISTENT"}
    build_official([o],[r],emit)
    assert out["seoul_bus_route_node_mapping"][0]["identity_status"]=="OFFICIAL_NODE_MATCH_REVIEW"
    assert out["seoul_bus_stop_master"][0]["transport_mode"]=="RIVER_STOP_REVIEW"
