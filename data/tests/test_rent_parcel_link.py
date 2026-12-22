from datetime import date

import pyarrow as pa
import pyarrow.parquet as pq

from data.handling.price import run_rent_parcel_link as run
from data.integration import link_rent_parcels as link


DAY = date(2026, 10, 26)
LEGAL = "1111010100"
FIRST = "1111051500"
SECOND = "1111053000"
PARCEL = LEGAL + "0" + "0002" + "0000"
RELATED = LEGAL + "1" + "0003" + "0001"


def decision(*, admins=(FIRST,), when=DAY, housing="APARTMENT", jibun="2", cohort=(), spatial=None,
             reference_date=DAY, primary=None, related=None):
    trade = dict(sigungu_code="11110", legal_dong_name="청운동", housing_type=housing, jibun=jibun,
                 contract_date=when, build_year=2005, build_year_status="VALID")
    jurisdictions = [
        dict(admin_dong_id=code, reference_date=reference_date, effective_from=None, effective_to=None)
        for code in admins
    ]
    return link.resolve_trade(
        trade, {("11110", "청운동"): [(LEGAL, date(1988, 1, 1), None, 2)]}, DAY,
        primary or {}, related or {}, set(), {LEGAL: jurisdictions},
        {(LEGAL, 2005): cohort}, spatial or {},
    )[0]


def test_primary_wins_and_trade_does_not_claim_a_building():
    result = decision(primary={PARCEL: {"pk1", "pk2"}}, related={PARCEL: {"pk3"}})
    assert result["parcel_key"] == PARCEL
    assert result["parcel_relation_type"] == "PRIMARY"
    assert result["registry_candidate_count"] == 2
    assert result["building_mgmt_no"] is None
    assert result["admin_dong_id"] == FIRST


def test_annex_requires_verified_parent_and_keeps_duplicate_evidence():
    registry = [dict(registry_pk="pk1", parcel_key=PARCEL, registry_kind_code="2", handled_record_id="registry")]
    edge = dict(registry_pk="pk1", primary_parcel_key=PARCEL, related_parcel_key=RELATED)
    annex = [dict(edge, record_id="a1"), dict(edge, record_id="a2"), dict(edge, registry_pk="missing", record_id="a3")]
    relations, primary, related, rejected = link.parcel_relations(registry, annex, [])
    assert relations[RELATED, "RELATED", "pk1", None]["annex"] == {"a1", "a2"}
    assert primary[PARCEL] == related[RELATED] == {"pk1"}
    assert rejected == 1
    result = decision(jibun="산3-1", related=related)
    assert result["parcel_key"] == RELATED and result["parcel_relation_type"] == "RELATED"


def test_code_and_jurisdiction_dates_are_separate():
    result = decision(when=date(2026, 9, 10))
    assert result["legal_dong_code"] == LEGAL
    assert result["admin_dong_id"] is None and result["admin_match_status"] == "TIME_MISMATCH"
    assert result["price_region_scope"] == "LEGAL_DONG"
    after_source = decision(when=date(2026, 10, 27))
    assert after_source["legal_match_status"] == "TIME_MISMATCH" and after_source["legal_dong_code"] is None
    snapshot = date(2026, 10, 30)
    confirmed_snapshot = decision(when=snapshot, reference_date=snapshot)
    assert confirmed_snapshot["legal_dong_code"] == LEGAL and confirmed_snapshot["admin_dong_id"] == FIRST


def test_detached_cohort_requires_verified_single_dong_with_matching_period():
    record = dict(admin_dong_id=FIRST, admin_reference_status="MATCHED", approval_date=date(2005, 5, 1),
                  reference_period="2026-10")
    args = dict(admins=(FIRST, SECOND), housing="DETACHED", jibun=None)
    success = decision(**args, cohort=[record])
    assert success["admin_dong_id"] == FIRST and success["match_reason"] == "UNIQUE_DETACHED_YEAR_COHORT"
    for cohort in ([record, dict(record, admin_reference_status="UNVERIFIED")],
                   [dict(record, reference_period="2026-09")],
                   [record, dict(record, admin_dong_id=SECOND)]):
        result = decision(**args, cohort=cohort)
        assert result["match_status"] == "AMBIGUOUS" and result["admin_dong_id"] is None
        assert result["price_region_scope"] == "LEGAL_DONG"


def test_spatial_conflict_does_not_override_verified_jurisdiction():
    point = dict(admin_dong_id=SECOND, reference_date=DAY, effective_from=None, effective_to=None)
    result = decision(spatial={PARCEL: [point]})
    assert result["admin_dong_id"] is None
    assert result["match_reason"] == "SPATIAL_OR_JURISDICTION_CONFLICT"
    assert decision(admins=(), spatial={PARCEL: [point]})["admin_dong_id"] == SECOND


def test_dh039_keeps_verified_dates_without_backdating_snapshot_only_rows():
    snapshot = date(2026, 11, 1)
    start, end = date(2026, 10, 1), date(2026, 10, 26)
    base = dict(parcel_key=PARCEL, admin_dong_id=FIRST, mapping_status="MATCHED",
                mapping_method="VERIFIED_EXACT_PARCEL", reference_date=snapshot,
                effective_from=None, effective_to=None)
    current_only, dispositions = link.verified_spatial_rows([base], {(FIRST, snapshot)})
    assert dispositions == {"REFERENCE_DATE_ONLY": 1}
    result = decision(admins=(), spatial=current_only)
    assert result["admin_match_status"] == "TIME_MISMATCH"
    assert result["admin_dong_id"] is None

    history = dict(base, effective_from=start, effective_to=end)
    index, dispositions = link.verified_spatial_rows([
        history, dict(history, effective_to=date(2026, 9, 30)), dict(history, admin_dong_id=SECOND),
        dict(history, reference_date=end), dict(history, mapping_status="UNMATCHED"),
    ], {(FIRST, snapshot)})
    assert dispositions == {
        "VERIFIED_PERIOD": 1, "INVALID_EFFECTIVE_PERIOD": 1,
        "BOUNDARY_EDITION_MISMATCH": 2, "UNVERIFIED_ASSIGNMENT": 1,
    }
    assert index[PARCEL] == [history]
    for when in (start, end):
        result = decision(admins=(), when=when, spatial=index)
        assert result["admin_dong_id"] == FIRST
        assert result["match_reason"] == "VERIFIED_DH039_PARCEL_ASSIGNMENT"
    assert decision(admins=(), when=date(2026, 9, 30), spatial=index)["admin_dong_id"] is None
    assert not link.dated(history, date(2026, 10, 27))
    assert not link.dated(dict(base, effective_to=end), snapshot)


def test_small_ledger_preserves_repeat_occurrences_and_lineage(tmp_path, monkeypatch):
    source = dict.fromkeys(run.RENT_FIELDS)
    source.update(sido_code="11", sigungu_code="11110", contract_month="2026-10", contract_date=DAY,
                  housing_type="APARTMENT", legal_dong_name="청운동", jibun="2", deposit_won=100000000,
                  monthly_rent_won=500000, rent_type="MONTHLY_RENT", contract_type="NEW")
    rows = {
        "rent": [dict(source, record_id="one", occurrence_no=1),
                 dict(source, record_id="two", occurrence_no=2)],
        "registry": [dict(handled_record_id="reg", registry_pk="pk", registry_kind_code="2", parcel_key=PARCEL,
                          legal_dong_code=LEGAL, housing_type="APARTMENT", building_role_code="0",
                          approval_date=DAY, title_link_status="MATCHED", reference_period="2026-10",
                          admin_reference_status="MATCHED", admin_dong_id=FIRST)],
        "navigation": [dict(handled_record_id="nav", mapping_status="MATCHED", building_mgmt_no="1" * 25,
                            parcel_key=PARCEL, reference_period="2026-10")],
        "annex": [dict(record_id="ann", registry_pk="pk", primary_parcel_key=PARCEL, related_parcel_key=RELATED,
                       reference_period="2026-10")],
        "legal": [dict(handled_record_id="legal", legal_dong_code=LEGAL)],
        "jurisdiction": [dict(handled_record_id="jr", legal_dong_code=LEGAL, admin_dong_id=FIRST,
                              mapping_status="MATCHED", reference_date=DAY, effective_from=None, effective_to=None)],
    }
    paths = {name: tmp_path / f"{name}.parquet" for name in rows}
    for name, table in rows.items():
        pq.write_table(pa.Table.from_pylist(table), paths[name])
    districts = {("11110", "청운동"): [(LEGAL, date(1988, 1, 1), None, 2)]}
    districts.update({(f"11{i:03d}", "테스트"): [] for i in range(200, 224)})
    monkeypatch.setattr(link, "legal_history", lambda _: districts)
    paths.update(history=tmp_path / "history.txt", spatial=None)
    stage = tmp_path / "stage"
    stage.mkdir()
    results, audit, state = run.write_results(paths, stage)
    assert results[run.LEDGER]["records"] == 2 and audit["transaction_dispositions"] == {"MATCHED": 2}
    ledger = pq.read_table(stage / run.LEDGER).to_pylist()
    assert [r["occurrence_no"] for r in ledger] == [1, 2]
    assert [r["building_mgmt_no"] for r in ledger] == [None, None]
    edges = list(run.lineage(paths, stage, tmp_path, state))
    assert {e["input_record_id"] for e in edges if e["relation_type"] == "ORIGINAL_TRANSACTION"} == {"one", "two"}
