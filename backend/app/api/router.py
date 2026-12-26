from fastapi import APIRouter

from ..modules.account.profile_router import router as profile_router
from ..modules.account.router import router as account_router
from ..modules.designs.router import router as designs_router
from ..modules.recommendations.router import router as recommendations_router


router = APIRouter(prefix="/api/v1")
router.include_router(account_router)
router.include_router(profile_router)
router.include_router(designs_router)
router.include_router(recommendations_router)
