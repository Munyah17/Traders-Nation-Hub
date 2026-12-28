from fastapi import APIRouter

from ..services.execution_analytics import execution_telemetry
from ..services.trade_analytics import trades_overview
from ..services.trade_learning import refresh_trade_learning, trade_learning_report

router = APIRouter(prefix="/api/trades", tags=["trades"])


@router.get("/live")
def live_trades() -> dict:
    return trades_overview()


@router.get("/execution")
def execution_quality() -> dict:
    return execution_telemetry()


@router.get("/learning")
def trade_learning() -> dict:
    return trade_learning_report(refresh=True)


@router.post("/learning/refresh")
def refresh_learning_memory() -> dict:
    return refresh_trade_learning()
