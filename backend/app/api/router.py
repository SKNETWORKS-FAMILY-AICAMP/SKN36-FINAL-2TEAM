
from fastapi import APIRouter

from ..modules.account.profile_router import router as profile_router
from ..modules.account.router import router as account_router
from ..modules.chats.router import router as chats_router
from ..modules.comparisons.router import router as comparisons_router
from ..modules.data_runs import router as data_runs_router
from ..modules.contracts.router import router as contracts_router
from ..modules.contracts.management_router import router as contract_management_router
from ..modules.notifications.router import router as notifications_router
from ..modules.designs.expense_guides import router as expense_guides_router
from ..modules.designs.router import router as designs_router
from ..modules.guest.router import router as guest_router
from ..modules.market_comparison.router import (
    router as market_comparison_router,
)
from ..modules.policies.member import router as member_policies_router
from ..modules.policies.router import router as policies_router
from ..modules.recommendations.router import router as recommendations_router
from ..modules.recommendations.snapshot_router import router as recommendation_snapshots_router
from ..modules.regions.router import router as regions_router
from ..modules.reports.router import router as reports_router
from ..modules.reports.versions import router as report_versions_router
from ..modules.visits.member import router as member_visits_router
from ..modules.visits.router import router as visits_router
from .health import router as health_router


router = APIRouter(prefix="/api/v1")

router.include_router(account_router)
router.include_router(profile_router)
router.include_router(chats_router)
router.include_router(comparisons_router)
router.include_router(contracts_router)
router.include_router(contract_management_router)
router.include_router(notifications_router)
router.include_router(designs_router)
router.include_router(expense_guides_router)
router.include_router(market_comparison_router)
router.include_router(guest_router)
router.include_router(policies_router)
router.include_router(member_policies_router)
router.include_router(recommendations_router)
router.include_router(recommendation_snapshots_router)
router.include_router(regions_router)
router.include_router(report_versions_router)
router.include_router(reports_router)
router.include_router(visits_router)
router.include_router(member_visits_router)
router.include_router(health_router)
router.include_router(data_runs_router)
