import json

from fastapi import APIRouter
from pydantic import BaseModel

from ..db import execute, get_setting, rows, set_setting
from ..services.control_plane import write_bot_control

router = APIRouter(prefix="/api/risk", tags=["risk"])


class KillSwitchIn(BaseModel):
    enabled: bool
    reason: str = "manual dashboard action"


@router.get("")
def risk_state() -> dict:
    return {
        "global_kill_switch": get_setting("global_kill_switch", "0") == "1",
        "hard_rules": [
            "AI cannot bypass maximum risk per trade",
            "volume rounds down and trades below minimum risk budget are skipped",
            "spread, daily-loss, drawdown, position-count, and kill-switch checks are deterministic",
            "winning positions lock break-even plus a cost buffer after a configurable favorable move (1.2 ATR by default)",
            "a final catastrophic guard halts the EA if equity falls to 50% of starting balance",
            "positions have a hard maximum age of 4320 hours (about six months); one-year trades are not allowed",
            "scalp mode flattens before the daily session close to reduce overnight gap risk; adaptive mode does this on M30 and lower",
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
