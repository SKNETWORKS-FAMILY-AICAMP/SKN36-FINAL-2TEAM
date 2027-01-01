
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import Field, ValidationError

from ...api.errors import ApiError
from ..designs.schemas import DesignInput

from .schemas import (
    MarketCoordinate,
    MarketCoverage,
    MarketScope,
    Version,
)
from .trade_repository import TradeBatch


CommuteMinutes = Annotated[
    int,
    Field(strict=True, ge=0),
]


class CommuteEvaluation(DesignInput):
    """통근 조회 Provider 반환 계약."""

    minutes_by_dong: dict[str, CommuteMinutes | None]
    method_version: Version
    data_version: Version


class CommuteProvider(Protocol):
    """통근 조회 구현체가 따라야 하는 인터페이스."""

    def evaluate(
        self,
        destination: MarketCoordinate,
        dong_codes: tuple[str, ...],
        *,
        data_version: str,
    ) -> CommuteEvaluation:
        ...


@dataclass(frozen=True)
class CommuteSelection:
    within_dongs: tuple[str, ...]
    exceeds_dongs: tuple[str, ...]
    unknown_dongs: tuple[str, ...]

    coverage: MarketCoverage

    scope_status: Literal[
        "COMPLETE",
        "PARTIAL",
        "UNKNOWN",
    ]


def collect_candidate_dongs(
    batch: TradeBatch,
) -> tuple[str, ...]:
    """거래가 존재하는 행정동을 중복 없이 반환한다."""

    return tuple(
        sorted({
            group.dong
            for group in batch.groups
            if group.dong is not None
            and group.assignment_quality in {
                "CONFIRMED",
                "ESTIMATED",
            }
        })
    )


def request_commute_evaluation(
    provider: CommuteProvider,
    scope: MarketScope,
    dong_codes: tuple[str, ...],
    data_version: str,
) -> CommuteEvaluation:
    """외부 통근 조회 결과의 형식과 버전을 검증한다."""

    try:
        evaluate_scope = getattr(type(provider), "evaluate_scope", None)
        raw = (evaluate_scope(provider, scope, dong_codes, data_version=data_version) if evaluate_scope is not None
               else provider.evaluate(scope.destination, dong_codes, data_version=data_version))

        result = CommuteEvaluation.model_validate(raw)

    except ValidationError as exc:
        raise ApiError(
            502,
            "INVALID_COMMUTE_RESPONSE",
            "통근 조회 결과 형식이 올바르지 않습니다.",
        ) from exc

    except TimeoutError as exc:
        raise ApiError(
            504,
            "COMMUTE_TIMEOUT",
            "통근 조회 시간이 초과되었습니다.",
        ) from exc

    except ConnectionError as exc:
        raise ApiError(
            503,
            "COMMUTE_PROVIDER_UNAVAILABLE",
            "통근 조회 서비스에 연결할 수 없습니다.",
        ) from exc

    if result.data_version != data_version:
        raise ApiError(
            502,
            "COMMUTE_VERSION_MISMATCH",
            "거래 및 통근 데이터 판본이 일치하지 않습니다.",
        )

    if set(result.minutes_by_dong) - set(dong_codes):
        raise ApiError(
            502,
            "INVALID_COMMUTE_RESPONSE",
            "요청하지 않은 행정동 결과가 포함되었습니다.",
        )

    return result


def select_commute_regions(
    provider: CommuteProvider | None,
    scope: MarketScope,
    batch: TradeBatch,
) -> CommuteSelection:
    """최대 통근시간을 기준으로 행정동을 분류한다."""

    dong_codes = collect_candidate_dongs(batch)

    if not dong_codes:
        return CommuteSelection(
            within_dongs=(),
            exceeds_dongs=(),
            unknown_dongs=(),
            coverage=MarketCoverage(
                evaluated_regions=0,
                within_regions=0,
                unknown_regions=0,
                method_version="NOT_EVALUATED",
            ),
            scope_status="UNKNOWN",
        )

    if provider is None:
        raise ApiError(
            503,
            "COMMUTE_PROVIDER_UNAVAILABLE",
            "통근 조회 서비스가 준비되지 않았습니다.",
        )

    result = request_commute_evaluation(
        provider,
        scope,
        dong_codes,
        batch.data_version,
    )

    within = []
    exceeds = []
    unknown = []

    for dong in dong_codes:
        minutes = result.minutes_by_dong.get(dong)

        if minutes is None:
            unknown.append(dong)

        elif minutes <= scope.max_commute_minutes:
            within.append(dong)

        else:
            exceeds.append(dong)

    evaluated = len(within) + len(exceeds)

    has_unassigned = any(
        group.dong is None
        or group.assignment_quality not in {
            "CONFIRMED",
            "ESTIMATED",
        }
        for group in batch.groups
    )

    if evaluated == 0:
        scope_status = "UNKNOWN"

    elif unknown or has_unassigned:
        scope_status = "PARTIAL"

    else:
        scope_status = "COMPLETE"

    return CommuteSelection(
        within_dongs=tuple(within),
        exceeds_dongs=tuple(exceeds),
        unknown_dongs=tuple(unknown),
        coverage=MarketCoverage(
            evaluated_regions=evaluated,
            within_regions=len(within),
            unknown_regions=len(unknown),
            method_version=result.method_version,
        ),
        scope_status=scope_status,
    )
