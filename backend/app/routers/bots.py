import json

from fastapi import APIRouter, HTTPException

from ..db import execute, get_setting, row, rows
from ..schemas import BotIn, BotPatch
from ..services.control_plane import AUTONOMY_LEVELS, bot_runtime, effective_atr_multipliers, normalize_autonomy_level, write_bot_control, write_bot_control_preserving
from ..services.synthetic_instruments import symbols_profile

router = APIRouter(prefix="/api/bots", tags=["bots"])

VALID_MT5_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H2", "H4", "H6", "H12", "D1", "W1", "MN1"}
VALID_STRATEGY_MODES = {"adaptive", "scalp", "swing", "micro-scalp"}
MICRO_SCALP_MAX_RISK_PERCENT = 30.0
NORMAL_MAX_RISK_PERCENT = 5.0
HOLDING_HORIZON_PRESETS = [
    {
        "id": "scalp-session",
        "label": "Scalp / same session",
        "timeframe": "M15",
        "strategy_mode": "scalp",
        "max_position_hold_hours": 8,
        "note": "Uses M15 execution and flattens before the daily session close; the eight-hour cap is a backstop.",
    },
    {
        "id": "1d",
        "label": "1 day",
        "timeframe": "H1",
        "strategy_mode": "swing",
        "max_position_hold_hours": 24,
        "note": "Uses H1 execution with a one-day maximum holding horizon.",
    },
    {
        "id": "3d",
        "label": "3 days",
        "timeframe": "H1",
        "strategy_mode": "swing",
        "max_position_hold_hours": 72,
        "note": "MT5 has no native 3-day chart period; H1 execution supplies enough bars while the horizon cap is three days.",
    },
    {
        "id": "7d",
        "label": "7 days",
        "timeframe": "H2",
        "strategy_mode": "swing",
        "max_position_hold_hours": 168,
        "note": "MT5 has no native 7-day chart period; H2 execution supplies enough bars while the horizon cap is seven days.",
    },
    {
        "id": "14d",
        "label": "14 days",
        "timeframe": "H6",
        "strategy_mode": "swing",
        "max_position_hold_hours": 336,
        "note": "MT5 has no native 14-day chart period; H6 execution supplies enough bars while the horizon cap is fourteen days.",
    },
    {
        "id": "30d",
        "label": "30 days",
        "timeframe": "H12",
        "strategy_mode": "swing",
        "max_position_hold_hours": 720,
        "note": "MT5 has no native 30-day chart period; H12 execution supplies enough bars while the horizon cap is thirty days.",
    },
    {
        "id": "3m",
        "label": "3 months",
        "timeframe": "D1",
        "strategy_mode": "swing",
        "max_position_hold_hours": 2160,
        "note": "Uses D1 execution with an approximate 90-day maximum holding horizon.",
    },
    {
        "id": "6m",
        "label": "6 months maximum",
        "timeframe": "D1",
        "strategy_mode": "swing",
        "max_position_hold_hours": 4320,
        "note": "Uses D1 execution with the hard approximate 180-day maximum holding horizon; one-year trades are not allowed.",
    },
]
HOLDING_HORIZONS = {item["id"]: item for item in HOLDING_HORIZON_PRESETS}


def apply_holding_horizon(timeframe: str, strategy_mode: str, max_position_hold_hours: int, holding_horizon: str | None) -> tuple[str, str, int]:
    if not holding_horizon:
        return timeframe, strategy_mode, max_position_hold_hours
    preset = HOLDING_HORIZONS.get(holding_horizon.lower())
    if not preset:
        raise HTTPException(status_code=400, detail="holding_horizon must be scalp-session, 1d, 3d, 7d, 14d, 30d, 3m, or 6m")
    return preset["timeframe"], preset["strategy_mode"], int(preset["max_position_hold_hours"])


def validate_timeframe_and_mode(timeframe: str | None = None, strategy_mode: str | None = None) -> None:
    if timeframe is not None and timeframe.upper() not in VALID_MT5_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="timeframe must be a native MT5 timeframe: M1, M5, M15, M30, H1, H2, H4, H6, H12, D1, W1, or MN1")
    if strategy_mode is not None and strategy_mode.lower() not in VALID_STRATEGY_MODES:
        raise HTTPException(status_code=400, detail="strategy_mode must be adaptive, scalp, swing, or micro-scalp")


def validate_autonomy_level(autonomy_level: str | None) -> None:
    if autonomy_level is not None and autonomy_level.lower() not in AUTONOMY_LEVELS:
        raise HTTPException(status_code=400, detail="autonomy_level must be one of analysis-only, analysis-signal, semi-autonomous, guided-autonomous, or full-autonomous")


def validate_atr_multipliers(stop_mult: float | None, target_mult: float | None) -> None:
    for label, value in (("atr_stop_mult", stop_mult), ("atr_target_mult", target_mult)):
        if value is None or value == 0:
            continue
        if value < 0.05 or value > 5.0:
            raise HTTPException(status_code=400, detail=f"{label} must be 0 for the mode default or between 0.05 and 5.0")


def validate_micro_scalp_opt_in(strategy_mode: str, micro_scalp_ack: bool, max_risk_percent: float) -> None:
    """micro-scalp is an explicit opt-in mode: the owner must acknowledge the ruin math,
    and risk per trade is hard-bounded by the mode-aware ceiling."""
    if strategy_mode.lower() == "micro-scalp":
        if not micro_scalp_ack:
            raise HTTPException(
                status_code=400,
                detail="micro-scalp requires micro_scalp_ack=true: at elevated risk per trade a few consecutive "
                       "losses can destroy most of a small account (3 losses at 30% risk = -66%).",
            )
        if max_risk_percent > MICRO_SCALP_MAX_RISK_PERCENT:
            raise HTTPException(status_code=400, detail=f"max_risk_percent cannot exceed {MICRO_SCALP_MAX_RISK_PERCENT} even in micro-scalp mode")
    elif max_risk_percent > NORMAL_MAX_RISK_PERCENT:
        raise HTTPException(
            status_code=400,
            detail=f"max_risk_percent cannot exceed {NORMAL_MAX_RISK_PERCENT} outside micro-scalp mode; "
                   "higher risk requires the explicit micro-scalp opt-in",
        )


def public_bot(bot: dict, *, with_runtime: bool = False) -> dict:
    result = dict(bot)
    try:
        result["symbols"] = json.loads(result.get("symbols", "[]"))
    except ValueError:
        result["symbols"] = []
    result["ai_enabled"] = bool(result.get("ai_enabled"))
    result["volatile_events_enabled"] = bool(result.get("volatile_events_enabled"))
    result["micro_scalp_ack"] = bool(result.get("micro_scalp_ack"))
    result["autonomy_level"] = normalize_autonomy_level(result.get("autonomy_level"))
    stop_mult, target_mult = effective_atr_multipliers(result)
    result["effective_atr_stop_mult"] = stop_mult
    result["effective_atr_target_mult"] = target_mult
    result["symbol_profile"] = symbols_profile(result["symbols"])
    if with_runtime:
        result["runtime"] = bot_runtime(bot)
    return result


def get_bot_or_404(bot_id: int) -> dict:
    bot = row("SELECT * FROM bots WHERE id=?", (bot_id,))
    if not bot:
        raise HTTPException(status_code=404, detail="bot not found")
    return bot


@router.get("/horizons")
def list_holding_horizons() -> dict:
    return {
        "presets": HOLDING_HORIZON_PRESETS,
        "execution_note": "MT5 executes native chart periods only. Multi-day and multi-month labels are implemented as a suitable native execution timeframe plus a hard maximum holding period.",
    }


@router.get("")
def list_bots() -> list[dict]:
    return [public_bot(item, with_runtime=True) for item in rows("SELECT * FROM bots ORDER BY id")]


@router.post("", status_code=201)
def create_bot(payload: BotIn) -> dict:
    timeframe, strategy_mode, max_position_hold_hours = apply_holding_horizon(
        payload.timeframe, payload.strategy_mode, payload.max_position_hold_hours, payload.holding_horizon,
    )
    validate_timeframe_and_mode(timeframe, strategy_mode)
    validate_autonomy_level(payload.autonomy_level)
    validate_atr_multipliers(payload.atr_stop_mult, payload.atr_target_mult)
    validate_micro_scalp_opt_in(strategy_mode, payload.micro_scalp_ack, payload.max_risk_percent)
    if max_position_hold_hours < 1 or max_position_hold_hours > 4320:
        raise HTTPException(status_code=400, detail="max_position_hold_hours must be between 1 and 4320 (6 months)")
    if payload.account_id and not row("SELECT id FROM accounts WHERE id=?", (payload.account_id,)):
        raise HTTPException(status_code=400, detail="account does not exist")
    bot_id = execute(
        """
        INSERT INTO bots(account_id,name,symbols,timeframe,strategy_mode,ai_enabled,autonomy_level,max_risk_percent,
                         max_daily_loss_percent,max_drawdown_percent,float_shield_percent,atr_stop_mult,atr_target_mult,micro_scalp_ack,max_positions,max_spread_points,
                         max_position_hold_hours,volatile_events_enabled,volatile_event_risk_percent,volatile_event_max_spread_points,volatile_event_max_positions)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.account_id, payload.name, json.dumps(payload.symbols), timeframe.upper(),
            strategy_mode.lower(), int(payload.ai_enabled), normalize_autonomy_level(payload.autonomy_level), payload.max_risk_percent,
            payload.max_daily_loss_percent, payload.max_drawdown_percent, payload.float_shield_percent,
            payload.atr_stop_mult, payload.atr_target_mult,
            int(bool(payload.micro_scalp_ack)), payload.max_positions,
            payload.max_spread_points, max_position_hold_hours, int(payload.volatile_events_enabled), payload.volatile_event_risk_percent,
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
    holding_horizon = changes.pop("holding_horizon", None)
    if holding_horizon:
        existing = get_bot_or_404(bot_id)
        timeframe, strategy_mode, max_hours = apply_holding_horizon(
            changes.get("timeframe") or existing.get("timeframe") or "M15",
            changes.get("strategy_mode") or existing.get("strategy_mode") or "adaptive",
            int(changes.get("max_position_hold_hours") or existing.get("max_position_hold_hours") or 4320),
            holding_horizon,
        )
        changes["timeframe"] = timeframe
        changes["strategy_mode"] = strategy_mode
        changes["max_position_hold_hours"] = max_hours
    validate_timeframe_and_mode(changes.get("timeframe"), changes.get("strategy_mode"))
    existing = get_bot_or_404(bot_id)
    merged_mode = (changes.get("strategy_mode") or existing.get("strategy_mode") or "adaptive").lower()
    merged_ack = bool(changes["micro_scalp_ack"]) if "micro_scalp_ack" in changes else bool(existing.get("micro_scalp_ack"))
    merged_risk = float(changes["max_risk_percent"]) if "max_risk_percent" in changes else float(existing.get("max_risk_percent") or 0.5)
    validate_micro_scalp_opt_in(merged_mode, merged_ack, merged_risk)
    validate_autonomy_level(changes.get("autonomy_level"))
    merged_stop = float(changes["atr_stop_mult"]) if "atr_stop_mult" in changes else float(existing.get("atr_stop_mult") or 0)
    merged_target = float(changes["atr_target_mult"]) if "atr_target_mult" in changes else float(existing.get("atr_target_mult") or 0)
    validate_atr_multipliers(merged_stop, merged_target)
    if "timeframe" in changes:
        changes["timeframe"] = changes["timeframe"].upper()
    if "strategy_mode" in changes:
        changes["strategy_mode"] = changes["strategy_mode"].lower()
    if "autonomy_level" in changes:
        changes["autonomy_level"] = normalize_autonomy_level(changes["autonomy_level"])
    hold_hours = changes.get("max_position_hold_hours")
    if hold_hours is not None and (hold_hours < 1 or hold_hours > 4320):
        raise HTTPException(status_code=400, detail="max_position_hold_hours must be between 1 and 4320 (6 months)")
    assignments = []
    values = []
    for field in (
        "account_id", "name", "timeframe", "strategy_mode", "status", "autonomy_level", "max_risk_percent",
        "max_daily_loss_percent", "max_drawdown_percent", "float_shield_percent", "atr_stop_mult", "atr_target_mult",
        "max_positions", "max_spread_points",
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
    if "micro_scalp_ack" in changes:
        assignments.append("micro_scalp_ack=?")
        values.append(int(bool(changes["micro_scalp_ack"])))
    if assignments:
        assignments.append("updated_at=CURRENT_TIMESTAMP")
        execute(f"UPDATE bots SET {', '.join(assignments)} WHERE id=?", (*values, bot_id))
    control_fields = {
        "symbols", "timeframe", "strategy_mode", "autonomy_level", "max_risk_percent", "atr_stop_mult", "atr_target_mult", "max_positions", "max_spread_points",
        "max_position_hold_hours", "max_daily_loss_percent", "max_drawdown_percent", "float_shield_percent",
        "volatile_events_enabled", "volatile_event_risk_percent",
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
    decision_count = row("SELECT COUNT(*) AS count FROM ai_decisions WHERE bot_id=?", (bot_id,))
    if int((decision_count or {}).get("count") or 0):
        raise HTTPException(
            status_code=409,
            detail="cannot delete a bot with immutable AI decision history; stop or retire the bot instead",
        )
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
