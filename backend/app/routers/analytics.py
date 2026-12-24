import asyncio
import logging
import re

from fastapi import APIRouter

from ..db import execute, rows
from ..services.control_plane import read_status_file

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/analytics", tags=["analytics"])
STATUS_TIMESTAMP_PATTERN = re.compile(r"^\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}:\d{2}$")


def numeric(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def persist_snapshot(status: dict) -> None:
    if not status.get("available"):
        return
    timestamp = str(status.get("timestamp") or "").strip()
    equity = numeric(status.get("equity"))
    balance = numeric(status.get("balance"))
    floating_profit = numeric(status.get("floating_profit")) or 0.0
    positions = int(numeric(status.get("positions")) or 0)
    if not STATUS_TIMESTAMP_PATTERN.match(timestamp) or equity is None or balance is None:
        return
    execute(
        """
        INSERT OR IGNORE INTO equity_snapshots(account,magic,timestamp,equity,balance,floating_profit,positions)
        VALUES(?,?,?,?,?,?,?)
        """,
        (
            int(numeric(status.get("account")) or 0),
            int(numeric(status.get("magic")) or 0),
            timestamp,
            equity,
            balance,
            floating_profit,
            positions,
        ),
    )


def drawdown_stats(series: list[dict]) -> tuple[float | None, float | None]:
    peak = None
    max_drawdown = 0.0
    max_drawdown_percent = 0.0
    seen_equity = False
    for point in series:
        equity = numeric(point.get("equity"))
        if equity is None:
            continue
        seen_equity = True
        peak = equity if peak is None else max(peak, equity)
        if peak > 0:
            drawdown = peak - equity
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                max_drawdown_percent = drawdown / peak * 100.0
    if not seen_equity:
        return None, None
    return max_drawdown, max_drawdown_percent


async def collect_equity_snapshots(interval_seconds: float = 15.0) -> None:
    while True:
        try:
            persist_snapshot(read_status_file())
        except Exception:
            logger.exception("failed to collect equity snapshot")
        await asyncio.sleep(interval_seconds)


@router.get("/revenue")
def revenue_analytics(limit: int = 500) -> dict:
    status = read_status_file()
    limit = max(10, min(2000, limit))
    latest_first = rows(
        """
        SELECT id,account,magic,timestamp,equity,balance,floating_profit,positions,created_at
        FROM equity_snapshots
        ORDER BY timestamp DESC, id DESC
        LIMIT ?
        """,
        (limit,),
    )
    series = list(reversed(latest_first))
    current = series[-1] if series else None
    baseline = series[0] if series else None
    current_equity = numeric(current.get("equity")) if current else None
    baseline_equity = numeric(baseline.get("equity")) if baseline else None
    observed_change = None
    observed_change_percent = None
    if current_equity is not None and baseline_equity is not None:
        observed_change = current_equity - baseline_equity
        if baseline_equity:
            observed_change_percent = observed_change / baseline_equity * 100.0
    max_drawdown, max_drawdown_percent = drawdown_stats(series)
    peak_values = [numeric(point.get("equity")) for point in series]
    peak_values = [value for value in peak_values if value is not None]
    return {
        "available": bool(status.get("available")) and current is not None,
        "message": status.get("message", ""),
        "path": status.get("path", ""),
        "summary": {
            "snapshots": len(series),
            "first_timestamp": baseline.get("timestamp") if baseline else "",
            "latest_timestamp": current.get("timestamp") if current else "",
            "account": current.get("account") if current else status.get("account"),
            "magic": current.get("magic") if current else status.get("magic"),
            "current_equity": current_equity,
            "current_balance": numeric(current.get("balance")) if current else numeric(status.get("balance")),
            "floating_profit": numeric(current.get("floating_profit")) if current else numeric(status.get("floating_profit")),
            "positions": current.get("positions") if current else status.get("positions"),
            "observed_change": observed_change,
            "observed_change_percent": observed_change_percent,
            "peak_equity": max(peak_values) if peak_values else None,
            "max_drawdown": max_drawdown,
            "max_drawdown_percent": max_drawdown_percent,
        },
        "series": series,
    }
