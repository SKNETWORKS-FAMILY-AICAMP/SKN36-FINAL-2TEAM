
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import Date, bindparam, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import uses_v08
from .schemas import MarketScope


@dataclass(frozen=True)
class TradeGroup:
    """행정동 및 배정 품질별 거래 조회 결과."""

    dong: str | None
    assignment_quality: str | None

    candidate_count: int
    unknown_area_count: int
    unknown_cancellation_count: int


@dataclass(frozen=True)
class TradeBatch:
    """동일 데이터 릴리스의 거래 조회 결과."""

    release_id: int
    period_start: date
    period_end: date
    groups: tuple[TradeGroup, ...]

    @property
    def data_version(self) -> str:
        return f"release:{self.release_id}"

    @property
    def candidate_count(self) -> int:
        return sum(
            group.candidate_count
            for group in self.groups
        )


def market_period(as_of_date: date) -> tuple[date, date]:
    """기준일을 포함한 최근 12개월 조회 기간."""

    previous_year = as_of_date.year - 1

    last_day = monthrange(
        previous_year,
        as_of_date.month,
    )[1]

    previous_date = date(
        previous_year,
        as_of_date.month,
        min(as_of_date.day, last_day),
    )

    return (
        previous_date + timedelta(days=1),
        as_of_date,
    )



def load_active_release_id(
    db: Session,
    *,
    required_period: tuple[date, date] | None = None,
) -> int:
    """서비스 승인을 받은 활성 데이터 판본을 조회한다."""

    query = text("""
        SELECT
            release_id,

            CAST(
                manifest -> 'service_eligible'
                AS TEXT
            ) AS service_eligible,

            CAST(
                manifest -> 'rent_coverage' -> 'complete'
                AS TEXT
            ) AS coverage_complete,

            manifest -> 'rent_coverage' ->> 'period_start'
                AS coverage_start,

            manifest -> 'rent_coverage' ->> 'period_end'
                AS coverage_end

        FROM ops.data_releases

        WHERE active IS TRUE

        ORDER BY release_id DESC

        LIMIT 2
    """)

    if uses_v08(db):
        query = text(query.text.replace(
            "manifest -> 'service_eligible'", "(verified_at IS NOT NULL AND rent_approved_at IS NOT NULL)",
        ))
    try:
        releases = db.execute(
            query
        ).mappings().all()

    except SQLAlchemyError as exc:
        raise ApiError(
            503,
            "MARKET_DATA_UNAVAILABLE",
            "시장 데이터에 접근할 수 없습니다.",
        ) from exc

    if not releases:
        raise ApiError(
            503,
            "MARKET_DATA_UNAVAILABLE",
            "활성화된 시장 데이터가 없습니다.",
        )

    if len(releases) != 1:
        raise ApiError(
            503,
            "MARKET_RELEASE_CONFLICT",
            "활성 데이터 판본을 확인할 수 없습니다.",
        )

    release = releases[0]

    # JSON boolean true만 허용한다.
    if release["service_eligible"] != "true":
        raise ApiError(
            503,
            "MARKET_RELEASE_NOT_APPROVED",
            "시장 데이터의 서비스 사용 승인이 필요합니다.",
        )

    if required_period is not None:
        validate_release_coverage(
            complete=release["coverage_complete"],
            coverage_start=release["coverage_start"],
            coverage_end=release["coverage_end"],
            required_period=required_period,
        )

    return release["release_id"]


def validate_release_coverage(
    *,
    complete: str | None,
    coverage_start: str | None,
    coverage_end: str | None,
    required_period: tuple[date, date],
) -> None:
    """승인된 거래 데이터의 수집 기간을 검증한다."""

    if complete != "true":
        raise ApiError(
            503,
            "MARKET_PERIOD_UNVERIFIED",
            "시장 데이터의 수집 완전성이 확인되지 않았습니다.",
        )

    try:
        if (
            not isinstance(coverage_start, str)
            or not isinstance(coverage_end, str)
        ):
            raise ValueError("Missing coverage dates")

        start = date.fromisoformat(coverage_start)
        end = date.fromisoformat(coverage_end)

        if (
            start.isoformat() != coverage_start
            or end.isoformat() != coverage_end
            or start > end
        ):
            raise ValueError("Invalid coverage period")

    except (TypeError, ValueError) as exc:
        raise ApiError(
            503,
            "MARKET_PERIOD_UNVERIFIED",
            "시장 데이터의 수집 기간을 확인할 수 없습니다.",
        ) from exc

    required_start, required_end = required_period

    if start > required_start or end < required_end:
        raise ApiError(
            503,
            "MARKET_PERIOD_UNAVAILABLE",
            "요청 기간 전체의 시장 데이터가 준비되지 않았습니다.",
        )


TRADE_CANDIDATES_SQL = """
    WITH candidates AS (
        SELECT
            a.dong,
            a.quality AS assignment_quality,

            t.monthly_rent_won,
            t.cancellation_status,

            CASE
                WHEN :filter_area
                    AND (
                        t.exclusive_area IS NULL
                        OR t.exclusive_area <= 0
                    )
                THEN 1
                ELSE 0
            END AS area_unknown

        FROM core.rent_transactions AS t

        LEFT JOIN core.rent_assignments AS a
            ON t.release_id = a.release_id
            AND t.record_id = a.record_id

        WHERE t.release_id = :release_id

            AND t.gu LIKE '11%'

            AND t.contract_type = 'NEW'

            AND t.rent_type = 'MONTHLY_RENT'

            AND t.contract_date BETWEEN
                :period_start AND :period_end

            AND t.housing_type IN :housing_types

            AND t.deposit_won BETWEEN
                0 AND :max_deposit_won

            AND t.monthly_rent_won > 0

            AND (
                t.cancellation_status IS NULL
                OR t.cancellation_status <> 'CANCELLED'
            )

            AND (
                NOT :filter_area

                OR t.exclusive_area IS NULL

                OR t.exclusive_area <= 0

                OR (
                    (
                        CAST(:min_area AS NUMERIC) IS NULL
                        OR t.exclusive_area >=
                            CAST(:min_area AS NUMERIC)
                    )
                    AND
                    (
                        CAST(:max_area AS NUMERIC) IS NULL
                        OR t.exclusive_area <=
                            CAST(:max_area AS NUMERIC)
                    )
                )
            )
    )
"""

TRADE_GROUP_QUERY = text(
    TRADE_CANDIDATES_SQL + """
    SELECT
        dong,
        assignment_quality,

        COUNT(*) AS candidate_count,

        SUM(area_unknown) AS unknown_area_count,

        SUM(
            CASE
                WHEN cancellation_status = 'NOT_CANCELLED'
                THEN 0
                ELSE 1
            END
        ) AS unknown_cancellation_count

    FROM candidates

    GROUP BY
        dong,
        assignment_quality

    ORDER BY
        dong,
        assignment_quality
"""
).bindparams(
    bindparam("housing_types", expanding=True),
    bindparam("period_start", type_=Date()),
    bindparam("period_end", type_=Date()),
)

V08_CANDIDATES_SQL = """
    WITH candidates AS (
        SELECT dong, quality AS assignment_quality, rent_won AS monthly_rent_won, cancellation_status,
               CASE WHEN :filter_area AND (area_m2 IS NULL OR area_m2<=0) THEN 1 ELSE 0 END AS area_unknown
          FROM core.active_trades
         WHERE release_id=:release_id AND lease_kind='NEW' AND rent_type='MONTHLY_RENT'
           AND dong LIKE '11%' AND contract_date BETWEEN :period_start AND :period_end
           AND housing_code IN :housing_types AND deposit_won BETWEEN 0 AND :max_deposit_won AND rent_won>0
           AND (NOT :filter_area OR area_m2 IS NULL OR area_m2<=0 OR
                ((CAST(:min_area AS numeric) IS NULL OR area_m2>=CAST(:min_area AS numeric)) AND
                 (CAST(:max_area AS numeric) IS NULL OR area_m2<=CAST(:max_area AS numeric))))
    )
"""


def _v08_trade_query(query, *extra_expanding):
    return text(query.text.replace(TRADE_CANDIDATES_SQL, V08_CANDIDATES_SQL)).bindparams(
        bindparam("housing_types", expanding=True), bindparam("period_start", type_=Date()),
        bindparam("period_end", type_=Date()), *(bindparam(name, expanding=True) for name in extra_expanding),
    )


V08_TRADE_GROUP_QUERY = _v08_trade_query(TRADE_GROUP_QUERY)

def trade_query_params(
    scope: MarketScope,
    release_id: int,
    period_start: date,
    period_end: date,
) -> dict:
    """거래 조회 SQL에 사용할 공통 바인딩 파라미터."""

    return {
        "release_id": release_id,
        "period_start": period_start,
        "period_end": period_end,
        "housing_types": scope.housing_types,
        "max_deposit_won": scope.max_deposit_won,
        "filter_area": (
            scope.min_area_m2 is not None
            or scope.max_area_m2 is not None
        ),
        "min_area": scope.min_area_m2,
        "max_area": scope.max_area_m2,
    }

def load_trade_groups(
    db: Session,
    scope: MarketScope,
    as_of_date: date,
) -> TradeBatch:
    """시장 비교 대상 거래를 행정동 단위로 조회한다."""

    period_start, period_end = market_period(
        as_of_date
    )

    release_id = load_active_release_id(
        db,
        required_period=(
            period_start,
            period_end,
        ),
    )

    params = trade_query_params(
        scope,
        release_id,
        period_start,
        period_end,
    )

    try:
        rows = db.execute(
            V08_TRADE_GROUP_QUERY if uses_v08(db) else TRADE_GROUP_QUERY,
            params,
        ).mappings().all()

    except SQLAlchemyError as exc:
        raise ApiError(
            503,
            "MARKET_DATA_UNAVAILABLE",
            "시장 거래 데이터를 조회할 수 없습니다.",
        ) from exc

    groups = tuple(
        TradeGroup(**row)
        for row in rows
    )

    return TradeBatch(
        release_id=release_id,
        period_start=period_start,
        period_end=period_end,
        groups=groups,
    )


@dataclass(frozen=True)
class RentBin:
    """동일 월세 금액을 가진 거래의 개수."""

    monthly_rent_won: int
    sample_count: int


RENT_HISTOGRAM_QUERY = text(
    TRADE_CANDIDATES_SQL + """
    SELECT
        monthly_rent_won,
        COUNT(*) AS sample_count

    FROM candidates

    WHERE dong IN :within_dongs

        AND area_unknown = 0

        AND assignment_quality IN :allowed_qualities

        AND (
            :include_unknown_cancellation

            OR cancellation_status = 'NOT_CANCELLED'
        )

    GROUP BY monthly_rent_won

    ORDER BY monthly_rent_won
"""
).bindparams(
    bindparam("housing_types", expanding=True),
    bindparam("within_dongs", expanding=True),
    bindparam("allowed_qualities", expanding=True),
    bindparam("period_start", type_=Date()),
    bindparam("period_end", type_=Date()),
)


V08_RENT_HISTOGRAM_QUERY = _v08_trade_query(RENT_HISTOGRAM_QUERY, "within_dongs", "allowed_qualities")


def load_rent_histogram(
    db: Session,
    scope: MarketScope,
    batch: TradeBatch,
    within_dongs: tuple[str, ...],
    *,
    include_estimated: bool = False,
    include_unknown_cancellation: bool = False,
) -> tuple[RentBin, ...]:
    """통근 조건을 충족한 거래의 월세별 빈도를 조회한다."""

    if not within_dongs:
        return ()

    candidate_dongs = {
        group.dong
        for group in batch.groups
        if group.dong is not None
    }

    if set(within_dongs) - candidate_dongs:
        raise ApiError(
            422,
            "INVALID_COMMUTE_SCOPE",
            "거래 조회 범위에 없는 행정동입니다.",
        )

    allowed_qualities = ["CONFIRMED"]

    if include_estimated:
        allowed_qualities.append("ESTIMATED")

    params = trade_query_params(
        scope,
        batch.release_id,
        batch.period_start,
        batch.period_end,
    )

    params.update({
        "within_dongs": sorted(set(within_dongs)),
        "allowed_qualities": allowed_qualities,
        "include_unknown_cancellation": (
            include_unknown_cancellation
        ),
    })

    try:
        rows = db.execute(
            V08_RENT_HISTOGRAM_QUERY if uses_v08(db) else RENT_HISTOGRAM_QUERY,
            params,
        ).mappings().all()

    except SQLAlchemyError as exc:
        raise ApiError(
            503,
            "MARKET_DATA_UNAVAILABLE",
            "시장 월세 표본을 조회할 수 없습니다.",
        ) from exc

    return tuple(
        RentBin(**row)
        for row in rows
    )
