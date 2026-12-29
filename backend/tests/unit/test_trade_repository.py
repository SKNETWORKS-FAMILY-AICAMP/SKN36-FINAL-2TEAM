
import json
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.app.api.errors import ApiError

from backend.app.modules.market_comparison.schemas import (
    MarketCoordinate,
    MarketScope,
)

from backend.app.modules.market_comparison.trade_repository import (
    RentBin,
    load_active_release_id,
    load_trade_groups,
    load_rent_histogram,
    market_period,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")

    with engine.connect() as connection:
        connection.exec_driver_sql(
            "ATTACH DATABASE ':memory:' AS ops"
        )

        connection.exec_driver_sql(
            "ATTACH DATABASE ':memory:' AS core"
        )

        connection.exec_driver_sql("""
            CREATE TABLE ops.data_releases (
                release_id INTEGER PRIMARY KEY,
                active BOOLEAN NOT NULL,
                manifest TEXT NOT NULL
            )
        """)

        connection.exec_driver_sql("""
            CREATE TABLE core.rent_transactions (
                release_id INTEGER NOT NULL,
                record_id TEXT NOT NULL,
                gu TEXT NOT NULL,
                housing_type TEXT NOT NULL,
                contract_date DATE NOT NULL,
                contract_type TEXT NOT NULL,
                rent_type TEXT NOT NULL,
                deposit_won INTEGER NOT NULL,
                monthly_rent_won INTEGER NOT NULL,
                exclusive_area NUMERIC,
                cancellation_status TEXT,

                PRIMARY KEY (
                    release_id,
                    record_id
                )
            )
        """)

        connection.exec_driver_sql("""
            CREATE TABLE core.rent_assignments (
                release_id INTEGER NOT NULL,
                record_id TEXT NOT NULL,
                dong TEXT,
                quality TEXT NOT NULL,

                PRIMARY KEY (
                    release_id,
                    record_id
                )
            )
        """)

        # 테스트 전용 서비스 승인 및 데이터 기간 정보
        manifest = json.dumps({
            "service_eligible": True,
            "rent_coverage": {
                "complete": True,
                "period_start": "2025-12-01",
                "period_end": "2026-11-30",
            },
        })

        connection.exec_driver_sql(
            """
            INSERT INTO ops.data_releases
            VALUES (?, ?, ?)
            """,
            [
                (1, True, manifest),
                (2, False, manifest),
            ],
        )

        with Session(bind=connection) as session:
            yield session

    engine.dispose()


@pytest.fixture
def scope():
    return MarketScope(
        housing_types=[
            "APARTMENT",
            "OFFICETEL",
        ],
        max_deposit_won=10_000_000,
        min_area_m2=15.0,
        max_area_m2=30.0,
        destination=MarketCoordinate(
            lat=37.5,
            lon=127.03,
        ),
        max_commute_minutes=40,
    )


def insert_trade(
    db,
    record_id,
    *,
    release_id=1,
    gu="11680",
    housing_type="APARTMENT",
    contract_date="2026-11-30",
    contract_type="NEW",
    rent_type="MONTHLY_RENT",
    deposit=5_000_000,
    rent=700_000,
    area=20,
    cancellation="NOT_CANCELLED",
    dong="1168051000",
    quality="CONFIRMED",
    with_assignment=True,
):
    """테스트용 개별 거래 및 행정동 배정 데이터 생성."""

    db.connection().exec_driver_sql(
        """
        INSERT INTO core.rent_transactions
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            release_id,
            record_id,
            gu,
            housing_type,
            contract_date,
            contract_type,
            rent_type,
            deposit,
            rent,
            area,
            cancellation,
        ),
    )

    if with_assignment:
        db.connection().exec_driver_sql(
            """
            INSERT INTO core.rent_assignments
            VALUES (?, ?, ?, ?)
            """,
            (
                release_id,
                record_id,
                dong,
                quality,
            ),
        )


def update_release_manifest(db, manifest):
    """테스트용 릴리스 메타데이터 변경."""

    db.connection().exec_driver_sql(
        """
        UPDATE ops.data_releases
        SET manifest = ?
        WHERE release_id = 1
        """,
        (json.dumps(manifest),),
    )


# ==================================================
# 1. 시장 조회 기간 검증
# ==================================================


@pytest.mark.parametrize(
    "as_of_date, expected_start",
    [
        (
            date(2026, 12, 29),
            date(2025, 12, 30),
        ),
        (
            date(2026, 11, 30),
            date(2025, 12, 1),
        ),
        (
            date(2024, 2, 29),
            date(2023, 3, 1),
        ),
    ],
)
def test_market_period(
    as_of_date,
    expected_start,
):
    assert market_period(as_of_date) == (
        expected_start,
        as_of_date,
    )


# ==================================================
# 2. 데이터 릴리스 검증
# ==================================================


def test_load_active_release_id(db):
    assert load_active_release_id(db) == 1


def test_inactive_release_is_not_used(db):
    db.connection().exec_driver_sql("""
        UPDATE ops.data_releases
        SET active = 0
    """)

    with pytest.raises(ApiError) as error:
        load_active_release_id(db)

    assert error.value.status == 503
    assert error.value.code == "MARKET_DATA_UNAVAILABLE"


def test_multiple_active_releases_rejected(db):
    db.connection().exec_driver_sql("""
        UPDATE ops.data_releases
        SET active = 1
    """)

    with pytest.raises(ApiError) as error:
        load_active_release_id(db)

    assert error.value.status == 503
    assert error.value.code == "MARKET_RELEASE_CONFLICT"


@pytest.mark.parametrize(
    "manifest",
    [
        {"service_eligible": False},
        {"service_eligible": None},
        {"service_eligible": "true"},
        {},
    ],
)
def test_active_release_requires_service_approval(
    db,
    manifest,
):
    update_release_manifest(db, manifest)

    with pytest.raises(ApiError) as error:
        load_active_release_id(db)

    assert error.value.status == 503
    assert error.value.code == "MARKET_RELEASE_NOT_APPROVED"


# ==================================================
# 3. 거래 데이터 수집 기간 검증
# ==================================================


@pytest.mark.parametrize(
    "coverage, expected_code",
    [
        (
            {},
            "MARKET_PERIOD_UNVERIFIED",
        ),
        (
            {
                "complete": False,
                "period_start": "2025-12-01",
                "period_end": "2026-11-30",
            },
            "MARKET_PERIOD_UNVERIFIED",
        ),
        (
            {
                "complete": True,
                "period_start": "invalid-date",
                "period_end": "2026-11-30",
            },
            "MARKET_PERIOD_UNVERIFIED",
        ),
        (
            {
                "complete": True,
                "period_start": "2026-11-30",
                "period_end": "2025-12-01",
            },
            "MARKET_PERIOD_UNVERIFIED",
        ),
        (
            {
                "complete": True,
                "period_start": "2026-01-01",
                "period_end": "2026-11-30",
            },
            "MARKET_PERIOD_UNAVAILABLE",
        ),
        (
            {
                "complete": True,
                "period_start": "2025-12-01",
                "period_end": "2026-10-31",
            },
            "MARKET_PERIOD_UNAVAILABLE",
        ),
    ],
)
def test_trade_groups_require_verified_coverage(
    db,
    scope,
    coverage,
    expected_code,
):
    update_release_manifest(
        db,
        {
            "service_eligible": True,
            "rent_coverage": coverage,
        },
    )

    with pytest.raises(ApiError) as error:
        load_trade_groups(
            db,
            scope,
            date(2026, 11, 30),
        )

    assert error.value.status == 503
    assert error.value.code == expected_code


# ==================================================
# 4. 시장 실거래 필터링 검증
# ==================================================


def test_trade_groups_apply_market_filters(
    db,
    scope,
):
    insert_trade(
        db,
        "normal",
    )

    # 가용 월세 및 희망 월세로 표본을 제한하지 않는다.
    insert_trade(
        db,
        "expensive",
        rent=3_000_000,
    )

    # 복수 선택 주택 유형 포함
    insert_trade(
        db,
        "officetel",
        housing_type="OFFICETEL",
        quality="ESTIMATED",
    )

    # 행정동 배정 정보 미확인
    insert_trade(
        db,
        "unassigned",
        with_assignment=False,
    )

    # 면적 및 취소 여부 미확인
    insert_trade(
        db,
        "unknown",
        area=None,
        cancellation=None,
    )

    excluded = [
        ("outside_seoul", {"gu": "41135"}),
        ("renewal", {"contract_type": "RENEWAL"}),
        ("unknown_contract", {"contract_type": "UNKNOWN"}),
        ("jeonse", {"rent_type": "JEONSE", "rent": 0}),
        ("deposit_over", {"deposit": 20_000_000}),
        ("area_over", {"area": 40}),
        ("area_under", {"area": 10}),
        ("cancelled", {"cancellation": "CANCELLED"}),
        ("old_trade", {"contract_date": "2025-11-30"}),
        ("future_trade", {"contract_date": "2026-12-30"}),
        ("other_housing", {"housing_type": "DETACHED"}),
        ("inactive_release", {"release_id": 2}),
    ]

    for record_id, kwargs in excluded:
        insert_trade(
            db,
            record_id,
            **kwargs,
        )

    batch = load_trade_groups(
        db,
        scope,
        date(2026, 11, 30),
    )

    assert batch.release_id == 1
    assert batch.data_version == "release:1"
    assert batch.candidate_count == 5

    groups = {
        (
            group.dong,
            group.assignment_quality,
        ): group
        for group in batch.groups
    }

    confirmed = groups[
        ("1168051000", "CONFIRMED")
    ]

    assert confirmed.candidate_count == 3
    assert confirmed.unknown_area_count == 1
    assert confirmed.unknown_cancellation_count == 1

    estimated = groups[
        ("1168051000", "ESTIMATED")
    ]

    assert estimated.candidate_count == 1

    unassigned = groups[(None, None)]

    assert unassigned.candidate_count == 1


def test_optional_area_does_not_exclude_unknown_area(
    db,
    scope,
):
    insert_trade(
        db,
        "missing_area",
        area=None,
    )

    insert_trade(
        db,
        "large_area",
        area=80,
    )

    scope = scope.model_copy(
        update={
            "min_area_m2": None,
            "max_area_m2": None,
        }
    )

    batch = load_trade_groups(
        db,
        scope,
        date(2026, 11, 30),
    )

    assert batch.candidate_count == 2
    assert batch.groups[0].unknown_area_count == 0


def test_no_matching_transactions(db, scope):
    batch = load_trade_groups(
        db,
        scope,
        date(2026, 11, 30),
    )

    assert batch.candidate_count == 0
    assert batch.groups == ()


# ==================================================
# 5. 월세 빈도 집계 및 통근 필터링 검증
# ==================================================


def test_rent_histogram_filters_commute_regions(
    db,
    scope,
):
    insert_trade(
        db,
        "first",
        rent=600_000,
    )

    insert_trade(
        db,
        "second",
        rent=600_000,
    )

    insert_trade(
        db,
        "third",
        rent=900_000,
    )

    insert_trade(
        db,
        "outside_commute",
        rent=200_000,
        dong="1168052100",
    )

    insert_trade(
        db,
        "unknown_area",
        rent=100_000,
        area=None,
    )

    batch = load_trade_groups(
        db,
        scope,
        date(2026, 11, 30),
    )

    histogram = load_rent_histogram(
        db,
        scope,
        batch,
        ("1168051000",),
    )

    assert histogram == (
        RentBin(600_000, 2),
        RentBin(900_000, 1),
    )


def test_rent_histogram_quality_policy(
    db,
    scope,
):
    insert_trade(
        db,
        "confirmed",
        rent=600_000,
    )

    insert_trade(
        db,
        "estimated",
        rent=700_000,
        quality="ESTIMATED",
    )

    insert_trade(
        db,
        "unknown_cancellation",
        rent=800_000,
        cancellation=None,
    )

    batch = load_trade_groups(
        db,
        scope,
        date(2026, 11, 30),
    )

    strict_result = load_rent_histogram(
        db,
        scope,
        batch,
        ("1168051000",),
    )

    assert strict_result == (
        RentBin(600_000, 1),
    )

    extended_result = load_rent_histogram(
        db,
        scope,
        batch,
        ("1168051000",),
        include_estimated=True,
        include_unknown_cancellation=True,
    )

    assert extended_result == (
        RentBin(600_000, 1),
        RentBin(700_000, 1),
        RentBin(800_000, 1),
    )


def test_no_commute_region_returns_empty_histogram(
    db,
    scope,
):
    insert_trade(
        db,
        "normal",
    )

    batch = load_trade_groups(
        db,
        scope,
        date(2026, 11, 30),
    )

    assert load_rent_histogram(
        db,
        scope,
        batch,
        (),
    ) == ()
