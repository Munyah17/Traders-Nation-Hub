import json
import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..db import execute, get_setting, rows, set_setting
from ..services.control_plane import catastrophic_override_state, write_bot_control, write_bot_control_preserving
from ..services.portfolio_risk import MARGIN_CAP_SETTING, RISK_CAP_SETTING, USD_CAP_SETTING, portfolio_overview

router = APIRouter(prefix="/api/risk", tags=["risk"])


class KillSwitchIn(BaseModel):
    enabled: bool
    reason: str = "manual dashboard action"


class CatastrophicOverrideIn(BaseModel):
    enabled: bool
    reason: str = ""
    hours: float = Field(default=4.0, gt=0, le=24)


class PortfolioCapsIn(BaseModel):
    stop_risk_cap_percent: float = Field(default=3.0, gt=0.1, le=25.0)
    max_same_direction_usd_positions: int = Field(default=2, ge=1, le=10)
    margin_utilization_warn_percent: float = Field(default=30.0, gt=1.0, le=90.0)


def public_catastrophic_override() -> dict:
    state = catastrophic_override_state()
    expiry = state["expiry"]
    return {
        **state,
        "expires_at": datetime.fromtimestamp(expiry, tz=timezone.utc).isoformat() if expiry else None,
        "seconds_remaining": max(0, expiry - int(time.time())) if expiry else 0,
    }


@router.get("")
def risk_state() -> dict:
    return {
        "global_kill_switch": get_setting("global_kill_switch", "0") == "1",
        "catastrophic_override": public_catastrophic_override(),
        "hard_rules": [
            "AI cannot bypass maximum risk per trade",
            "volume rounds down and trades below minimum risk budget are skipped",
            "spread, daily-loss, drawdown, position-count, and kill-switch checks are deterministic",
            "winning positions lock break-even plus a cost buffer after a configurable favorable move (1.2 ATR by default)",
            "a final catastrophic guard halts the EA if equity falls to 50% of starting balance; a liquidity-sweep exception is manual, reasoned, time-boxed, and only then suspends the normal drawdown/floating-loss exits",
            "positions have a hard maximum age of 4320 hours (about six months); one-year trades are not allowed",
            "scalp mode flattens before the daily session close to reduce overnight gap risk; adaptive mode does this on M30 and lower",
            "portfolio exposure is measured across all account positions; stop-risk, same-direction USD concentration, margin use, and return-correlation warnings are visible before adding enforcement",
            "volatile-event trading is manual-only and requires configuration opt-in or explicit event approval",
        ],
    }


def apply_global_kill_to_bots(enabled: bool) -> int:
    affected = 0
    for bot in rows("SELECT * FROM bots"):
        write_bot_control(
            bot,
            enabled=False,
            kill_switch=enabled,
            risk_multiplier=0.0 if enabled else 1.0,
            ai_bias="blocked" if enabled else "neutral",
        )
        new_status = "halted" if enabled else "stopped"
        execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (new_status, bot["id"]))
        affected += 1
    return affected


@router.get("/portfolio")
def portfolio_risk_state() -> dict:
    return portfolio_overview()


@router.post("/portfolio-caps")
def set_portfolio_caps(payload: PortfolioCapsIn) -> dict:
    set_setting(RISK_CAP_SETTING, str(payload.stop_risk_cap_percent))
    set_setting(USD_CAP_SETTING, str(payload.max_same_direction_usd_positions))
    set_setting(MARGIN_CAP_SETTING, str(payload.margin_utilization_warn_percent))
    execute(
        "INSERT INTO risk_events(event_type,severity,message,payload) VALUES(?,?,?,?)",
        (
            "portfolio-caps",
            "info",
            "Portfolio visibility thresholds updated",
            json.dumps(payload.model_dump()),
        ),
    )
    return portfolio_overview()


@router.post("/catastrophic-override")
def set_catastrophic_override(payload: CatastrophicOverrideIn) -> dict:
    reason = payload.reason.strip()
    if payload.enabled and len(reason) < 12:
        raise HTTPException(status_code=400, detail="a specific manual reason of at least 12 characters is required")
    expiry = int(time.time() + payload.hours * 3600) if payload.enabled else 0
    set_setting("catastrophic_override_enabled", "1" if payload.enabled else "0")
    set_setting("catastrophic_override_expiry", str(expiry))
    set_setting("catastrophic_override_reason", reason if payload.enabled else "")
    affected = 0
    for bot in rows("SELECT * FROM bots"):
        write_bot_control_preserving(bot)
        affected += 1
    execute(
        "INSERT INTO risk_events(event_type,severity,message,payload) VALUES(?,?,?,?)",
        (
            "catastrophic-override",
            "critical" if payload.enabled else "warning",
            "Manual catastrophic-floor exception enabled" if payload.enabled else "Manual catastrophic-floor exception cleared",
            json.dumps({"reason": reason, "hours": payload.hours, "bots_affected": affected, "expires_at": expiry}),
        ),
    )
    return {"catastrophic_override": public_catastrophic_override(), "bots_affected": affected}


@router.post("/kill-switch")
def set_kill_switch(payload: KillSwitchIn) -> dict:
    set_setting("global_kill_switch", "1" if payload.enabled else "0")
    affected = apply_global_kill_to_bots(payload.enabled)
    execute(
        "INSERT INTO risk_events(event_type,severity,message,payload) VALUES(?,?,?,?)",
        (
            "global-kill-switch",
            "critical" if payload.enabled else "warning",
            "Global kill switch enabled" if payload.enabled else "Global kill switch disabled; bots remain stopped",
            json.dumps({"reason": payload.reason, "bots_affected": affected}),
        ),
    )
    return {"global_kill_switch": payload.enabled, "bots_affected": affected}


@router.get("/events")
def risk_events(limit: int = 100) -> list[dict]:
    limit = max(1, min(300, limit))
    return rows("SELECT * FROM risk_events ORDER BY id DESC LIMIT ?", (limit,))
