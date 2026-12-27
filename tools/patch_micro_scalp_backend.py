import io

def patch(path, replacements):
    src = io.open(path, encoding="utf-8").read()
    for old, new in replacements:
        assert src.count(old) == 1, f"{path}: pattern not unique/found ({src.count(old)}): {old[:80]!r}"
        src = src.replace(old, new, 1)
    io.open(path, "w", encoding="utf-8").write(src)
    print(f"patched {path} ({len(replacements)} edits)")

# ---------- 1. db.py: schema + migrations ----------
patch("backend/app/db.py", [
    ("""    max_drawdown_percent REAL NOT NULL DEFAULT 6.0,
    max_positions INTEGER NOT NULL DEFAULT 2,""",
     """    max_drawdown_percent REAL NOT NULL DEFAULT 6.0,
    float_shield_percent REAL NOT NULL DEFAULT 1.5,
    micro_scalp_ack INTEGER NOT NULL DEFAULT 0,
    max_positions INTEGER NOT NULL DEFAULT 2,"""),
    ("""        if "volatile_event_max_positions" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN volatile_event_max_positions INTEGER NOT NULL DEFAULT 1")""",
     """        if "volatile_event_max_positions" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN volatile_event_max_positions INTEGER NOT NULL DEFAULT 1")
        if "float_shield_percent" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN float_shield_percent REAL NOT NULL DEFAULT 1.5")
        if "micro_scalp_ack" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN micro_scalp_ack INTEGER NOT NULL DEFAULT 0")"""),
])

# ---------- 2. schemas.py ----------
patch("backend/app/schemas.py", [
    ("""    max_daily_loss_percent: float = 2.0
    max_drawdown_percent: float = 6.0
    max_positions: int = 2""",
     """    max_daily_loss_percent: float = 2.0
    max_drawdown_percent: float = 6.0
    float_shield_percent: float = 1.5
    micro_scalp_ack: bool = False
    max_positions: int = 2"""),
    ("""    max_daily_loss_percent: float | None = None
    max_drawdown_percent: float | None = None
    max_positions: int | None = None""",
     """    max_daily_loss_percent: float | None = None
    max_drawdown_percent: float | None = None
    float_shield_percent: float | None = None
    micro_scalp_ack: bool | None = None
    max_positions: int | None = None"""),
])

# ---------- 3. control_plane.py: guard keys + mode-aware risk ceiling ----------
patch("backend/app/services/control_plane.py", [
    ("""    risk_percent: float | None = None,
    max_spread_points: int | None = None,
    max_position_hold_hours: int | None = None,
    timeframe: str | None = None,
    strategy_mode: str | None = None,
    event_fields: dict | None = None,""",
     """    risk_percent: float | None = None,
    max_spread_points: int | None = None,
    max_position_hold_hours: int | None = None,
    timeframe: str | None = None,
    strategy_mode: str | None = None,
    daily_loss_percent: float | None = None,
    drawdown_percent: float | None = None,
    float_shield_percent: float | None = None,
    event_fields: dict | None = None,"""),
    ("""    if risk_percent is not None:
        values.append(("risk_percent", f"{max(0.0, min(5.0, risk_percent)):.2f}"))""",
     """    if risk_percent is not None:
        #--- mirrors the EA's own ceiling: risk above 5% is only ever written for
        #--- explicit micro-scalp bots; the EA re-enforces the same per-mode cap
        risk_ceiling = 30.0 if (strategy_mode or "").lower() == "micro-scalp" else 5.0
        values.append(("risk_percent", f"{max(0.0, min(risk_ceiling, risk_percent)):.2f}"))"""),
    ("""    if strategy_mode:
        values.append(("strategy_mode", strategy_mode.lower()))""",
     """    if strategy_mode:
        values.append(("strategy_mode", strategy_mode.lower()))
    if daily_loss_percent is not None:
        values.append(("daily_loss_percent", f"{max(0.0, min(100.0, daily_loss_percent)):.2f}"))
    if drawdown_percent is not None:
        values.append(("drawdown_percent", f"{max(0.0, min(100.0, drawdown_percent)):.2f}"))
    if float_shield_percent is not None:
        values.append(("float_shield_percent", f"{max(0.0, min(100.0, float_shield_percent)):.2f}"))"""),
    ("""        timeframe=bot.get("timeframe"),
        strategy_mode=bot.get("strategy_mode"),
        event_fields=event_fields,""",
     """        timeframe=bot.get("timeframe"),
        strategy_mode=bot.get("strategy_mode"),
        daily_loss_percent=float(bot["max_daily_loss_percent"]) if bot.get("max_daily_loss_percent") is not None else None,
        drawdown_percent=float(bot["max_drawdown_percent"]) if bot.get("max_drawdown_percent") is not None else None,
        float_shield_percent=float(bot["float_shield_percent"]) if bot.get("float_shield_percent") is not None else None,
        event_fields=event_fields,"""),
])
print("db, schemas, control_plane patched")
