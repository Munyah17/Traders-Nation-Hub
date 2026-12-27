from fastapi import APIRouter

from ..services.execution_analytics import execution_telemetry
from ..services.trade_analytics import trades_overview

router = APIRouter(prefix="/api/trades", tags=["trades"])


@router.get("/live")
def live_trades() -> dict:
    return trades_overview()


@router.get("/execution")
def execution_quality() -> dict:
    return execution_telemetry()
