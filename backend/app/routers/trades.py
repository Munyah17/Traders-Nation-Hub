from fastapi import APIRouter

from ..services.trade_analytics import trades_overview

router = APIRouter(prefix="/api/trades", tags=["trades"])


@router.get("/live")
def live_trades() -> dict:
    return trades_overview()
