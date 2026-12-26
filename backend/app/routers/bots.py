import json

from fastapi import APIRouter, HTTPException

from ..db import execute, get_setting, row, rows
from ..schemas import BotIn, BotPatch
from ..services.control_plane import bot_runtime, write_bot_control, write_bot_control_preserving

router = APIRouter(prefix="/api/bots", tags=["bots"])

VALID_MT5_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H2", "H4", "H6", "H12", "D1", "W1", "MN1"}
VALID_STRATEGY_MODES = {"adaptive", "scalp", "swing"}


def validate_timeframe_and_mode(timeframe: str | None = None, strategy_mode: str | None = None) -> None:
    if timeframe is not None and timeframe.upper() not in VALID_MT5_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="timeframe must be a native MT5 timeframe: M1, M5, M15, M30, H1, H2, H4, H6, H12, D1, W1, or MN1")
    if strategy_mode is not None and strategy_mode.lower() not in VALID_STRATEGY_MODES:
        raise HTTPException(status_code=400, detail="strategy_mode must be adaptive, scalp, or swing")


def public_bot(bot: dict, *, with_runtime: bool = False) -> dict:
    result = dict(bot)
    try:
        result["symbols"] = json.loads(result.get("symbols", "[]"))
    except ValueError:
        result["symbols"] = []
    result["ai_enabled"] = bool(result.get("ai_enabled"))
    result["volatile_events_enabled"] = bool(result.get("volatile_events_enabled"))
    if with_runtime:
        result["runtime"] = bot_runtime(bot)
    return result


def get_bot_or_404(bot_id: int) -> dict:
    bot = row("SELECT * FROM bots WHERE id=?", (bot_id,))
    if not bot:
        raise HTTPException(status_code=404, detail="bot not found")
    return bot


@router.get("")
def list_bots() -> list[dict]:
    return [public_bot(item, with_runtime=True) for item in rows("SELECT * FROM bots ORDER BY id")]


@router.post("", status_code=201)
def create_bot(payload: BotIn) -> dict:
    validate_timeframe_and_mode(payload.timeframe, payload.strategy_mode)
    if payload.max_position_hold_hours < 0 or payload.max_position_hold_hours > 4320:
        raise HTTPException(status_code=400, detail="max_position_hold_hours must be between 0 and 4320 (6 months)")
    if payload.account_id and not row("SELECT id FROM accounts WHERE id=?", (payload.account_id,)):
        raise HTTPException(status_code=400, detail="account does not exist")
    bot_id = execute(
        """
        INSERT INTO bots(account_id,name,symbols,timeframe,strategy_mode,ai_enabled,max_risk_percent,
                         max_daily_loss_percent,max_drawdown_percent,max_positions,max_spread_points,
                         max_position_hold_hours,volatile_events_enabled,volatile_event_risk_percent,volatile_event_max_spread_points,volatile_event_max_positions)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.account_id, payload.name, json.dumps(payload.symbols), payload.timeframe.upper(),
            payload.strategy_mode.lower(), int(payload.ai_enabled), payload.max_risk_percent,
            payload.max_daily_loss_percent, payload.max_drawdown_percent, payload.max_positions,
            payload.max_spread_points, payload.max_position_hold_hours, int(payload.volatile_events_enabled), payload.volatile_event_risk_percent,
            payload.volatile_event_max_spread_points, payload.volatile_event_max_positions,
        ),
    )
    return public_bot(get_bot_or_404(bot_id))


@router.get("/{bot_id}")
def get_bot(bot_id: int) -> dict:
    return public_bot(get_bot_or_404(bot_id), with_runtime=True)


@router.patch("/{bot_id}")
def patch_bot(bot_id: int, payload: BotPatch) -> dict:
    get_bot_or_404(bot_id)
    changes = payload.model_dump(exclude_unset=True)
    validate_timeframe_and_mode(changes.get("timeframe"), changes.get("strategy_mode"))
    if "timeframe" in changes:
        changes["timeframe"] = changes["timeframe"].upper()
    if "strategy_mode" in changes:
        changes["strategy_mode"] = changes["strategy_mode"].lower()
    hold_hours = changes.get("max_position_hold_hours")
    if hold_hours is not None and (hold_hours < 0 or hold_hours > 4320):
        raise HTTPException(status_code=400, detail="max_position_hold_hours must be between 0 and 4320 (6 months)")
    assignments = []
    values = []
    for field in (
        "account_id", "name", "timeframe", "strategy_mode", "status", "max_risk_percent",
        "max_daily_loss_percent", "max_drawdown_percent", "max_positions", "max_spread_points",
        "max_position_hold_hours", "volatile_event_risk_percent", "volatile_event_max_spread_points", "volatile_event_max_positions",
    ):
        if field in changes:
            assignments.append(f"{field}=?")
            values.append(changes[field])
    if "symbols" in changes:
        assignments.append("symbols=?")
        values.append(json.dumps(changes["symbols"]))
    if "ai_enabled" in changes:
        assignments.append("ai_enabled=?")
        values.append(int(bool(changes["ai_enabled"])))
    if "volatile_events_enabled" in changes:
        assignments.append("volatile_events_enabled=?")
        values.append(int(bool(changes["volatile_events_enabled"])))
    if assignments:
        assignments.append("updated_at=CURRENT_TIMESTAMP")
        execute(f"UPDATE bots SET {', '.join(assignments)} WHERE id=?", (*values, bot_id))
    control_fields = {
        "symbols", "timeframe", "max_risk_percent", "max_positions", "max_spread_points",
        "max_position_hold_hours", "volatile_events_enabled", "volatile_event_risk_percent",
        "volatile_event_max_spread_points", "volatile_event_max_positions",
    }
    if any(field in control_fields or field.startswith("volatile_event") for field in changes):
        updated = get_bot_or_404(bot_id)
        write_bot_control_preserving(updated)
        if "volatile_events_enabled" in changes:
            execute(
                "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
                (
                    bot_id, updated.get("account_id"), "volatile-event-config", "warning",
                    "Volatile-event configuration enabled" if changes["volatile_events_enabled"] else "Volatile-event configuration disabled",
                    json.dumps({"enabled": bool(changes["volatile_events_enabled"])}),
                ),
            )
    return public_bot(get_bot_or_404(bot_id))


@router.delete("/{bot_id}", status_code=204)
def delete_bot(bot_id: int) -> None:
    get_bot_or_404(bot_id)
    execute("DELETE FROM bots WHERE id=?", (bot_id,))


@router.post("/{bot_id}/start")
def start_bot(bot_id: int) -> dict:
    if get_setting("global_kill_switch", "0") == "1":
        raise HTTPException(status_code=409, detail="global kill switch is enabled")
    bot = get_bot_or_404(bot_id)
    path = write_bot_control(bot, enabled=True)
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("running", bot_id))
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (bot_id, bot.get("account_id"), "bot-start", "info", "Bot enabled through control file", json.dumps({"path": str(path)})),
    )
    return {"started": True, "control_file": str(path)}


@router.post("/{bot_id}/stop")
def stop_bot(bot_id: int) -> dict:
    bot = get_bot_or_404(bot_id)
    path = write_bot_control(bot, enabled=False)
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("stopped", bot_id))
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (bot_id, bot.get("account_id"), "bot-stop", "info", "Bot disabled through control file", json.dumps({"path": str(path)})),
    )
    return {"stopped": True, "control_file": str(path)}


@router.post("/{bot_id}/halt")
def halt_bot(bot_id: int) -> dict:
    bot = get_bot_or_404(bot_id)
    path = write_bot_control(bot, enabled=False, kill_switch=True)
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("halted", bot_id))
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (bot_id, bot.get("account_id"), "bot-halt", "critical", "Bot kill switch enabled", json.dumps({"path": str(path)})),
    )
    return {"halted": True, "control_file": str(path)}
