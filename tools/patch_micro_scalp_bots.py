import io

path = "backend/app/routers/bots.py"
src = io.open(path, encoding="utf-8").read()

def sub(old, new):
    global src
    assert src.count(old) == 1, f"pattern not unique/found ({src.count(old)}): {old[:80]!r}"
    src = src.replace(old, new, 1)

# 1. micro-scalp is a valid mode
sub(
'''VALID_STRATEGY_MODES = {"adaptive", "scalp", "swing"}''',
'''VALID_STRATEGY_MODES = {"adaptive", "scalp", "swing", "micro-scalp"}
MICRO_SCALP_MAX_RISK_PERCENT = 30.0
NORMAL_MAX_RISK_PERCENT = 5.0''')

# 2. error message + validation helpers
sub(
'''def validate_timeframe_and_mode(timeframe: str | None = None, strategy_mode: str | None = None) -> None:
    if timeframe is not None and timeframe.upper() not in VALID_MT5_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="timeframe must be a native MT5 timeframe: M1, M5, M15, M30, H1, H2, H4, H6, H12, D1, W1, or MN1")
    if strategy_mode is not None and strategy_mode.lower() not in VALID_STRATEGY_MODES:
        raise HTTPException(status_code=400, detail="strategy_mode must be adaptive, scalp, or swing")''',
'''def validate_timeframe_and_mode(timeframe: str | None = None, strategy_mode: str | None = None) -> None:
    if timeframe is not None and timeframe.upper() not in VALID_MT5_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="timeframe must be a native MT5 timeframe: M1, M5, M15, M30, H1, H2, H4, H6, H12, D1, W1, or MN1")
    if strategy_mode is not None and strategy_mode.lower() not in VALID_STRATEGY_MODES:
        raise HTTPException(status_code=400, detail="strategy_mode must be adaptive, scalp, swing, or micro-scalp")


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
        )''')

# 3. create_bot: validate + insert new columns
sub(
'''    validate_timeframe_and_mode(timeframe, strategy_mode)
    if max_position_hold_hours < 1 or max_position_hold_hours > 4320:
        raise HTTPException(status_code=400, detail="max_position_hold_hours must be between 1 and 4320 (6 months)")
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
            payload.account_id, payload.name, json.dumps(payload.symbols), timeframe.upper(),
            strategy_mode.lower(), int(payload.ai_enabled), payload.max_risk_percent,
            payload.max_daily_loss_percent, payload.max_drawdown_percent, payload.max_positions,
            payload.max_spread_points, max_position_hold_hours, int(payload.volatile_events_enabled), payload.volatile_event_risk_percent,
            payload.volatile_event_max_spread_points, payload.volatile_event_max_positions,
        ),
    )''',
'''    validate_timeframe_and_mode(timeframe, strategy_mode)
    validate_micro_scalp_opt_in(strategy_mode, payload.micro_scalp_ack, payload.max_risk_percent)
    if max_position_hold_hours < 1 or max_position_hold_hours > 4320:
        raise HTTPException(status_code=400, detail="max_position_hold_hours must be between 1 and 4320 (6 months)")
    if payload.account_id and not row("SELECT id FROM accounts WHERE id=?", (payload.account_id,)):
        raise HTTPException(status_code=400, detail="account does not exist")
    bot_id = execute(
        """
        INSERT INTO bots(account_id,name,symbols,timeframe,strategy_mode,ai_enabled,max_risk_percent,
                         max_daily_loss_percent,max_drawdown_percent,float_shield_percent,micro_scalp_ack,max_positions,max_spread_points,
                         max_position_hold_hours,volatile_events_enabled,volatile_event_risk_percent,volatile_event_max_spread_points,volatile_event_max_positions)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.account_id, payload.name, json.dumps(payload.symbols), timeframe.upper(),
            strategy_mode.lower(), int(payload.ai_enabled), payload.max_risk_percent,
            payload.max_daily_loss_percent, payload.max_drawdown_percent, payload.float_shield_percent,
            int(bool(payload.micro_scalp_ack)), payload.max_positions,
            payload.max_spread_points, max_position_hold_hours, int(payload.volatile_events_enabled), payload.volatile_event_risk_percent,
            payload.volatile_event_max_spread_points, payload.volatile_event_max_positions,
        ),
    )''')

# 4. patch_bot: post-merge validation
sub(
'''    validate_timeframe_and_mode(changes.get("timeframe"), changes.get("strategy_mode"))
    if "timeframe" in changes:
        changes["timeframe"] = changes["timeframe"].upper()''',
'''    validate_timeframe_and_mode(changes.get("timeframe"), changes.get("strategy_mode"))
    existing = get_bot_or_404(bot_id)
    merged_mode = (changes.get("strategy_mode") or existing.get("strategy_mode") or "adaptive").lower()
    merged_ack = bool(changes["micro_scalp_ack"]) if "micro_scalp_ack" in changes else bool(existing.get("micro_scalp_ack"))
    merged_risk = float(changes["max_risk_percent"]) if "max_risk_percent" in changes else float(existing.get("max_risk_percent") or 0.5)
    validate_micro_scalp_opt_in(merged_mode, merged_ack, merged_risk)
    if "timeframe" in changes:
        changes["timeframe"] = changes["timeframe"].upper()''')

# 5. new mutable fields in patch
sub(
'''    for field in (
        "account_id", "name", "timeframe", "strategy_mode", "status", "max_risk_percent",
        "max_daily_loss_percent", "max_drawdown_percent", "max_positions", "max_spread_points",
        "max_position_hold_hours", "volatile_event_risk_percent", "volatile_event_max_spread_points", "volatile_event_max_positions",
    ):''',
'''    for field in (
        "account_id", "name", "timeframe", "strategy_mode", "status", "max_risk_percent",
        "max_daily_loss_percent", "max_drawdown_percent", "float_shield_percent", "max_positions", "max_spread_points",
        "max_position_hold_hours", "volatile_event_risk_percent", "volatile_event_max_spread_points", "volatile_event_max_positions",
    ):''')

sub(
'''    if "volatile_events_enabled" in changes:
        assignments.append("volatile_events_enabled=?")
        values.append(int(bool(changes["volatile_events_enabled"])))''',
'''    if "volatile_events_enabled" in changes:
        assignments.append("volatile_events_enabled=?")
        values.append(int(bool(changes["volatile_events_enabled"])))
    if "micro_scalp_ack" in changes:
        assignments.append("micro_scalp_ack=?")
        values.append(int(bool(changes["micro_scalp_ack"])))''')

# 6. control rewrite triggers must include guard calibration fields
sub(
'''    control_fields = {
        "symbols", "timeframe", "strategy_mode", "max_risk_percent", "max_positions", "max_spread_points",
        "max_position_hold_hours", "volatile_events_enabled", "volatile_event_risk_percent",
        "volatile_event_max_spread_points", "volatile_event_max_positions",
    }''',
'''    control_fields = {
        "symbols", "timeframe", "strategy_mode", "max_risk_percent", "max_positions", "max_spread_points",
        "max_position_hold_hours", "max_daily_loss_percent", "max_drawdown_percent", "float_shield_percent",
        "volatile_events_enabled", "volatile_event_risk_percent",
        "volatile_event_max_spread_points", "volatile_event_max_positions",
    }''')

# 7. expose ack in public representation
sub(
'''    result["volatile_events_enabled"] = bool(result.get("volatile_events_enabled"))''',
'''    result["volatile_events_enabled"] = bool(result.get("volatile_events_enabled"))
    result["micro_scalp_ack"] = bool(result.get("micro_scalp_ack"))''')

io.open(path, "w", encoding="utf-8").write(src)
print("bots router patched: micro-scalp opt-in enforced")
