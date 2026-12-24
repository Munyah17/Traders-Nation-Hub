import json

from fastapi import APIRouter
from pydantic import BaseModel

from ..db import execute, get_setting, row, rows, set_setting
from ..services.control_plane import root_for_data_path, write_control_file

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
        ],
    }


def apply_global_kill_to_bots(enabled: bool) -> int:
    affected = 0
    for bot in rows("SELECT * FROM bots"):
        try:
            symbols = json.loads(bot.get("symbols", "[]"))
        except ValueError:
            symbols = []
        account = row("SELECT * FROM accounts WHERE id=?", (bot.get("account_id") or -1,))
        root = root_for_data_path(account["data_path"] if account else "")
        write_control_file(
            enabled=False,
            kill_switch=enabled,
            risk_multiplier=0.0 if enabled else 1.0,
            news_block=False,
            max_positions=int(bot.get("max_positions", 0)),
            ai_bias="blocked" if enabled else "neutral",
            symbols=symbols,
            name=bot.get("control_file") or "MoneyMore_control.csv",
            root=root,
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
