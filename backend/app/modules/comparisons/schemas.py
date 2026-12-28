from uuid import UUID

from pydantic import BaseModel

from ..designs.schemas import DesignInput
from ..recommendations.schemas import DataStatus, Warning


class ComparisonRequest(DesignInput):
    revision_id: UUID
    item_ids: list[UUID]


class CostComparison(BaseModel):
    item_id: UUID
    admin_dong_id: str
    monthly_cost: int | None = None
    annual_cost: int | None = None
    brokerage_fee: int | None = None
    initial_cost: int | None = None
    data_status: DataStatus
    warnings: list[Warning]


class ComparisonResponse(BaseModel):
    items: list[CostComparison]
    formula_version: str
    data_version: str
