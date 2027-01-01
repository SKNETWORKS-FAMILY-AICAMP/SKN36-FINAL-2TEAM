from app.core.types import Won
from app.schemas.common import BaseSchema


class FinanceSnapshot(BaseSchema):
    monthly_available_income: Won
    monthly_living_cost: Won | None
    monthly_target_savings: Won | None
    available_assets: Won | None
    desired_monthly_rent: Won | None
    desired_deposit: Won | None