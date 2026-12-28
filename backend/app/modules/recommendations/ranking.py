from collections import Counter
from dataclasses import dataclass
from uuid import UUID, uuid5

from ..designs.schemas import Coordinate, Housing
from ..designs.lifestyle_schemas import Weights
from ..designs.weights import FACILITY_CODES
from .fixtures import CANDIDATES, DATA_VERSION, FORMULA_VERSION, Candidate, Trade
from .schemas import (
    ListType, RecommendationDetail, RecommendationItem, RecommendationList, RecommendationListResponse,
    RepresentativePoint, Scope, ScoreBreakdown, Warning,
)


FIXTURE_WARNING = Warning(code="FIXTURE_DATA", message="api_design_v3 테스트용 추천 데이터입니다.", data_status="ESTIMATED")


@dataclass(frozen=True)
class RankedCandidate:
    candidate: Candidate
    housing_score: float | None
    commute_score: float | None
    infrastructure_score: float | None
    score: float
    counts: dict[str, int]
    excluded_area: int
    within_limits: bool
    warnings: list[Warning]


@dataclass(frozen=True)
class CandidateEvaluation:
    ranked: list[RankedCandidate]
    commute_unknown_count: int
    commute_excluded_count: int
    score_unknown_count: int


def selected_candidates(location: dict) -> set[str]:
    admin_ids = set(location.get("selected_dong_ids") or ())
    district_ids = set()
    legal_ids = set()
    for selection in location.get("region_selections") or ():
        destinations = {"SIGUNGU": district_ids, "ADMIN_DONG": admin_ids, "LEGAL_DONG": legal_ids}
        destinations[selection["region_level"]].add(selection["region_code"])
    return {
        item.code for item in CANDIDATES
        if item.code in admin_ids or item.code[:5] in district_ids or legal_ids.intersection(item.legal_codes)
    }


def build_result(job_id: UUID, snapshot: dict) -> dict:
    housing = Housing.model_validate(snapshot["housing"])
    weights = Weights.model_validate(snapshot["weights"])
    location = snapshot["location"]
    requested = bool(location.get("selected_dong_ids") or location.get("region_selections"))
    chosen = selected_candidates(location)
    commute_limit = location.get("max_commute_minutes") if location.get("destination") else None
    evaluation = evaluate_candidates(housing, weights, commute_limit)
    scopes: tuple[Scope, ...] = ("SELECTED", "SEOUL") if requested else ("SEOUL",)
    return _build_response(job_id, evaluation, chosen, scopes)


def evaluate_candidates(housing: Housing, weights: Weights, commute_limit: int | None) -> CandidateEvaluation:
    ranked = []
    unknown = excluded = score_unknown = 0
    for item in CANDIDATES:
        commute = item.commute_minutes
        if not commute_limit or commute is None:
            unknown += 1
            continue
        if commute > commute_limit:
            excluded += 1
            continue
        scored = _score_candidate(item, housing, weights, commute_limit)
        if scored is None:
            score_unknown += 1
        else:
            ranked.append(scored)

    ranked.sort(key=lambda item: (-item.score, item.candidate.code))
    return CandidateEvaluation(ranked, unknown, excluded, score_unknown)


def _evaluation_warnings(evaluation: CandidateEvaluation) -> list[Warning]:
    warnings = [FIXTURE_WARNING]
    excluded = evaluation.commute_excluded_count
    unknown = evaluation.commute_unknown_count
    score_unknown = evaluation.score_unknown_count
    if excluded:
        warnings.append(Warning(code="COMMUTE_EXCLUDED", message=f"평균 통근시간 상한 초과로 {excluded}개 후보를 제외했습니다."))
    if unknown:
        warnings.append(Warning(code="COMMUTE_UNKNOWN", message=f"통근시간을 확인할 수 없는 후보 {unknown}개가 있습니다.",
                                data_status="ROUTE_UNAVAILABLE"))
    if score_unknown:
        warnings.append(Warning(code="SCORE_UNKNOWN", message=f"자료 부족으로 점수를 산출할 수 없는 후보 {score_unknown}개가 있습니다.",
                                data_status="INSUFFICIENT_SAMPLE"))
    return warnings


def _build_response(job_id: UUID, evaluation: CandidateEvaluation, chosen: set[str], scopes: tuple[Scope, ...]) -> dict:
    lists: list[RecommendationList] = []
    details: dict[str, dict] = {}
    kinds: tuple[ListType, ...] = ("DEFAULT", "WITHIN_LIMITS")
    for scope in scopes:
        for kind in kinds:
            items = []
            for rank, row in enumerate(evaluation.ranked, start=1):
                if scope == "SELECTED" and row.candidate.code not in chosen:
                    continue
                if kind == "WITHIN_LIMITS" and not row.within_limits:
                    continue
                detail = _detail(job_id, row, rank, scope, kind)
                items.append(detail.item)
                details[str(detail.item.item_id)] = detail.model_dump(mode="json")
                if len(items) == 3:
                    break
            lists.append(RecommendationList(region_scope=scope, list_type=kind, items=items))
    listing = RecommendationListResponse(
        lists=lists, within_limits_count=sum(row.within_limits for row in evaluation.ranked),
        commute_unknown_count=evaluation.commute_unknown_count, warnings=_evaluation_warnings(evaluation),
    )
    return {"listing": listing.model_dump(mode="json"), "details": details}


def _score_candidate(candidate: Candidate, housing: Housing, weights: Weights,
                     commute_limit: int) -> RankedCandidate | None:
    local, samples, excluded_area = _select_housing_samples(candidate, housing)
    counts, housing_score = _housing_cost_score(samples, housing)
    if housing_score is None and weights.housing_cost_weight > 0:
        return None
    commute_score = max(0.0, 100 - 50 * candidate.commute_minutes / commute_limit)
    infrastructure_score = sum(
        weight * max(0.0, min(100.0, 100 * (15 - candidate.facility_minutes - FACILITY_CODES.index(key) % 3) / 12))
        for key, weight in (weights.facility_weights or {}).items()
    ) if weights.facility_weight > 0 else None
    score = ((housing_score or 0) * weights.housing_cost_weight + commute_score * weights.commute_weight
             + (infrastructure_score or 0) * weights.facility_weight)
    warnings = []
    if housing_score == 0:
        warnings.append(Warning(code="NO_JOINT_MATCH", message="예산을 동시에 충족한 테스트 거래가 없습니다."))
    return RankedCandidate(candidate, housing_score, commute_score, infrastructure_score, min(100.0, score),
                           counts, excluded_area, _joint_matches(local, housing) >= 10, warnings)


def _select_housing_samples(candidate: Candidate, housing: Housing) -> tuple[list[Trade], list[Trade], int]:
    local, excluded_area = _filter_trades(candidate.trades, housing)
    samples = list(local)
    for pool in candidate.expanded_samples:
        if sum(trade.count for trade in samples) >= 30:
            break
        usable, _ = _filter_trades(pool, housing)
        samples.extend(usable)
    return local, samples, excluded_area


def _housing_cost_score(samples: list[Trade], housing: Housing) -> tuple[dict[str, int], float | None]:
    counts: Counter[str] = Counter()
    for trade in samples:
        counts[trade.housing_type] += trade.count
    count = sum(counts.values())
    joint = _joint_matches(samples, housing)
    return dict(counts), 100 * joint / count if count >= 30 else None


def _filter_trades(trades: tuple[Trade, ...], housing: Housing) -> tuple[list[Trade], int]:
    kept = []
    excluded = 0
    for trade in trades:
        if trade.housing_type not in housing.housing_types:
            continue
        if ((housing.min_area_m2 is not None and trade.area_m2 < housing.min_area_m2)
                or (housing.max_area_m2 is not None and trade.area_m2 > housing.max_area_m2)):
            excluded += trade.count
        else:
            kept.append(trade)
    return kept, excluded


def _joint_matches(trades: list[Trade], housing: Housing) -> int:
    return sum(trade.count for trade in trades
               if trade.deposit <= housing.max_deposit and trade.rent <= housing.rent_limit_won)


def _detail(job_id: UUID, row: RankedCandidate, rank: int, scope: Scope, kind: ListType) -> RecommendationDetail:
    candidate = row.candidate
    warnings = [*row.warnings, Warning(code="FEW_POINTS", message="테스트 대표점 1개를 사용했습니다.")]
    item = RecommendationItem(
        item_id=uuid5(job_id, f"{candidate.code}:{scope}:{kind}"), admin_dong_id=candidate.code,
        dong_name=candidate.name, region_scope=scope, list_type=kind, total_rank=rank, score=round(row.score, 2),
        housing_type_counts=row.counts, area_excluded_count=row.excluded_area,
        average_commute_minutes=candidate.commute_minutes, commute_status="ESTIMATED", warnings=warnings,
    )
    return RecommendationDetail(
        item=item, representative_points=[RepresentativePoint(
            point_no=1, coordinate=Coordinate(longitude=candidate.longitude, latitude=candidate.latitude),
            access_mode="UNKNOWN", trade_count=sum(row.counts.values()), data_status="ESTIMATED",
            station_name=None, commute_minutes=candidate.commute_minutes,
        )],
        score_breakdown=ScoreBreakdown(
            total_score=item.score, housing_score=row.housing_score, commute_score=row.commute_score,
            infrastructure_score=row.infrastructure_score, formula_version=FORMULA_VERSION,
        ),
        warnings=[FIXTURE_WARNING, *warnings], data_version=DATA_VERSION,
    )
