from fastapi import APIRouter

from app.api.quality.golden_samples import router as golden_samples_router
from app.api.quality.regression_runs import router as regression_runs_router
from app.api.quality.traces import router as traces_router

router = APIRouter()
router.include_router(golden_samples_router)
router.include_router(traces_router)
router.include_router(regression_runs_router)

__all__ = ["router"]
