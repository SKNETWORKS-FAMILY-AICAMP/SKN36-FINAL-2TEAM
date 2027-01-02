"""Explicit conversion between #193 legacy DTOs and V3.1 contexts.

No IO, state transitions, implicit support splitting, or budget calculation.
"""
from app.schemas.conditions import Coordinate, FinalConditions
from app.schemas.finance import FinanceSnapshot
from app.schemas.weights import WeightSnapshot
from .contexts import FinanceContext, HousingContext, CommuteContext, AnalysisContext
from .shared import Text
from app.core.types import Won
from pydantic import StrictBool, validate_call


def to_legacy_finance(finance: FinanceContext, housing: HousingContext) -> FinanceSnapshot:
    if finance.monthly_available_income_won is None:
        raise ValueError("Legacy FinanceSnapshot requires confirmed available income")
    return FinanceSnapshot(
        monthly_available_income=finance.monthly_available_income_won,
        monthly_living_cost=finance.monthly_living_cost_won,
        monthly_target_savings=finance.monthly_target_savings_won,
        available_assets=finance.total_available_assets_won,
        desired_monthly_rent=housing.desired_rent_won,
        desired_deposit=housing.max_deposit_won,
    )


@validate_call
def from_legacy_finance(
    snapshot: FinanceSnapshot, *, monthly_income_won: Won,
    monthly_support_won: Won | None, available_assets_won: Won | None,
    one_time_support_won: Won | None,
) -> FinanceContext:
    """Old values are totals; individual components must come from Backend, not inference."""
    return FinanceContext(
        monthly_income_won=monthly_income_won,
        monthly_support_won=monthly_support_won,
        monthly_available_income_won=snapshot.monthly_available_income,
        monthly_living_cost_won=snapshot.monthly_living_cost,
        monthly_target_savings_won=snapshot.monthly_target_savings,
        available_assets_won=available_assets_won,
        one_time_support_won=one_time_support_won,
        total_available_assets_won=snapshot.available_assets,
        initial_cost_won=None,
        emergency_reserve_won=None,
    )


@validate_call
def to_legacy_conditions(
    housing: HousingContext, commute: CommuteContext, *,
    revision_id: Text, prioritize_affordability: StrictBool,
) -> FinalConditions:
    if not housing.housing_confirmed or not commute.commute_confirmed:
        raise ValueError("Legacy final conditions require confirmed contexts")
    if commute.departure_local is None:
        raise ValueError("Departure is required for legacy FinalConditions")
    return FinalConditions(
        R_max=housing.desired_rent_won,
        D_max=housing.max_deposit_won,
        housing_types=housing.housing_types,
        area_min=housing.min_area_sqm,
        area_max=housing.max_area_sqm,
        destination=Coordinate(
            latitude=commute.destination_latitude, longitude=commute.destination_longitude,
        ),
        max_commute_minutes=commute.max_commute_minutes,
        departure_local=commute.departure_local,
        prioritize_affordability=prioritize_affordability,
        revision_id=revision_id,
    )


@validate_call
def from_legacy_conditions(
    conditions: FinalConditions, *, destination_name: Text,
) -> tuple[HousingContext, CommuteContext]:
    """R_max/D_max interpreted as final selected user limits, not computed budgets."""
    return (
        HousingContext(
            housing_types=conditions.housing_types,
            desired_rent_won=conditions.R_max,
            max_deposit_won=conditions.D_max,
            min_area_sqm=conditions.area_min, max_area_sqm=conditions.area_max,
            housing_confirmed=True,
        ),
        CommuteContext(
            destination_name=destination_name,
            destination_latitude=conditions.destination.latitude,
            destination_longitude=conditions.destination.longitude,
            desired_commute_minutes=None,
            max_commute_minutes=conditions.max_commute_minutes,
            max_transport_cost_won=None, max_transfers=None,
            departure_local=conditions.departure_local,
            commute_confirmed=True,
        ),
    )


def with_legacy_weights(analysis: AnalysisContext, snapshot: WeightSnapshot) -> AnalysisContext:
    """Project ready legacy weights only. Caller retains snapshot and version provenance."""
    if not snapshot.ready:
        raise ValueError("Weight snapshot must be ready")
    return AnalysisContext.model_validate(analysis.model_dump() | {
        "upper_weights": snapshot.upper,
        "infra_group_weights": snapshot.group_weights,
        # Never retain facility weights from an older preset.
        "facility_weights": None,
        # A changed snapshot requires reranking, not reuse of previous recommendations.
        "recommendation_result": None,
    })
