from data.handling.amenities.classification import classify,store_category
from data.handling.amenities.handle_facilities import facility,find_candidates,key
from data.handling.amenities.run_amenity_handling import validate_outputs
from data.common.promotion import require
import pytest

def row(source, fid="1",name="테스트약국",lat=37.5,lon=127.,address="서울시 테스트로 1"):
    out=dict(facility_id=fid,record_id=key(source,fid),source_version="v1",facility_name=name,address=address,
        lat=lat,lon=lon,coordinate_status="VALID",source_crs="EPSG:4326",region_status="IN_SCOPE",
        reference_period="2026-09",quality_status="WARNING",facility_type="약국",facility_type_code="01")
    if source=="stores":out.update(industry_minor_code="G21501",industry_minor_name="약국",industry_major_name="소매",
        industry_middle_name="의약·화장품 소매")
    return out
MAP={"G21501":dict(source_major_name="소매",source_middle_name="의약·화장품 소매",source_minor_name="약국",
                   category_group="HEALTH",category_code="PHARMACY",category_label="약국")}

def pair(a,b):
    rows=sorted([a,b],key=lambda r:r["handled_record_id"]);return rows,find_candidates(rows)

def test_classification_pharmacy_and_vet():
    assert store_category("소매","G21501","약국")[:2]==("HEALTH","PHARMACY")
    assert store_category("과학·기술","M11101","동물병원")[0]=="PET"

def test_source_priority():
    a=facility("stores",row("stores"),MAP);b=facility("pharmacies",row("pharmacies"),MAP)
    assert a["count_policy"]=="SECONDARY_HEALTH_REVIEW"
    assert b["count_policy"]=="SOURCE_PREFERRED_REVIEW"
    assert a["handled_record_id"]!=b["handled_record_id"]

def test_cross_source_candidate_no_merge():
    a=facility("stores",row("stores"),MAP);b=facility("pharmacies",row("pharmacies",lon=127.0001),MAP)
    rows,pairs=pair(a,b)
    assert len(rows)==2 and len(pairs)==1 and pairs[0]["preferred_source"]=="pharmacies"
    assert pairs[0]["match_status"]=="NAME_ADDRESS_COORDINATE_REVIEW"
    assert validate_outputs(rows,pairs,{"stores":1,"pharmacies":1})

def test_far_different_address_not_candidate():
    rows,pairs=pair(facility("stores",row("stores"),MAP),
        facility("pharmacies",row("pharmacies",lon=127.01,address="서울시 테스트로 2"),MAP))
    assert not pairs and all(r["candidate_count"]==0 for r in rows)

def test_coordinate_conflict_candidate():
    _,pairs=pair(facility("stores",row("stores"),MAP),facility("pharmacies",row("pharmacies",lon=127.01),MAP))
    assert pairs[0]["match_status"]=="COORDINATE_CONFLICT_REVIEW"

def test_branch_and_floor_conflict():
    a=row("stores");a["floor_raw"]="1";b=row("stores",fid="2");b["floor_raw"]="2"
    _,pairs=pair(facility("stores",a,MAP),facility("stores",b,MAP))
    assert pairs[0]["floor_conflict"] and pairs[0]["match_status"]=="BRANCH_OR_FLOOR_CONFLICT_REVIEW"

def test_culture_scope_not_assumed():
    x=facility("culture_library",row("culture_library"),MAP)
    assert x["scope_status"]==x["count_policy"]=="SCOPE_REVIEW" and x["admin_dong_id"] is None

def test_invalid_coordinates():
    x=facility("pharmacies",row("pharmacies",lat=127),MAP)
    assert x["coordinate_status"]=="COORDINATE_REVIEW" and x["lat"] is None

def test_unmapped_industry():
    x=facility("stores",row("stores"),{})
    assert x["classification_status"]=="REVIEW" and x["count_policy"]=="CLASSIFICATION_REVIEW"

def test_duplicate_primary_key_rejected():
    x=facility("stores",row("stores"),MAP)
    with pytest.raises(ValueError):validate_outputs([x,x],[],{"stores":2})

def test_address_digit_boundary_preserved():
    from data.handling.amenities.handle_facilities import norm_address
    assert norm_address("서울시 테스트로 12-3")!=norm_address("서울시 테스트로 123")
    assert norm_address("서울시  테스트로 1") == norm_address("서울시 테스트로 1")
