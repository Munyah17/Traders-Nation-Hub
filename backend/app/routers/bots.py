import json

from fastapi import APIRouter, HTTPException

from ..db import execute, get_setting, row, rows
from ..schemas import BotIn, BotPatch
from ..services.control_plane import root_for_data_path, write_control_file

router = APIRouter(prefix="/api/bots", tags=["bots"])


def public_bot(bot: dict) -> dict:
    result = dict(bot)
    try:
        result["symbols"] = json.loads(result.get("symbols", "[]"))
    except ValueError:
        result["symbols"] = []
    result["ai_enabled"] = bool(result.get("ai_enabled"))
    return result


def get_bot_or_404(bot_id: int) -> dict:
    bot = row("SELECT * FROM bots WHERE id=?", (bot_id,))
    if not bot:
        raise HTTPException(status_code=404, detail="bot not found")
    return bot


def bot_root(bot: dict):
    account = row("SELECT * FROM accounts WHERE id=?", (bot.get("account_id") or -1,))
    return root_for_data_path(account["data_path"] if account else "")


def write_bot_control(bot: dict, *, enabled: bool, kill_switch: bool = False, risk_multiplier: float = 1.0):
    symbols = json.loads(bot["symbols"])
    return write_control_file(
        enabled=enabled,
        kill_switch=kill_switch,
        risk_multiplier=risk_multiplier,
        news_block=False,
        max_positions=int(bot["max_positions"]),
        ai_bias="neutral",
        symbols=symbols,
        name=bot.get("control_file") or "MoneyMore_control.csv",
        root=bot_root(bot),
    )


@router.get("")
def list_bots() -> list[dict]:
    return [public_bot(item) for item in rows("SELECT * FROM bots ORDER BY id")]


@router.post("", status_code=201)
def create_bot(payload: BotIn) -> dict:
    if payload.account_id and not row("SELECT id FROM accounts WHERE id=?", (payload.account_id,)):
        raise HTTPException(status_code=400, detail="account does not exist")
    bot_id = execute(
        """
        INSERT INTO bots(account_id,name,symbols,timeframe,strategy_mode,ai_enabled,max_risk_percent,
                         max_daily_loss_percent,max_drawdown_percent,max_positions,max_spread_points)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload.account_id, payload.name, json.dumps(payload.symbols), payload.timeframe,
            payload.strategy_mode, int(payload.ai_enabled), payload.max_risk_percent,
            payload.max_daily_loss_percent, payload.max_drawdown_percent, payload.max_positions,
            payload.max_spread_points,
        ),
    )
    return public_bot(get_bot_or_404(bot_id))


@router.get("/{bot_id}")
def get_bot(bot_id: int) -> dict:
    return public_bot(get_bot_or_404(bot_id))


@router.patch("/{bot_id}")
def patch_bot(bot_id: int, payload: BotPatch) -> dict:
    get_bot_or_404(bot_id)
    changes = payload.model_dump(exclude_unset=True)
    assignments = []
    values = []
    for field in (
        "account_id", "name", "timeframe", "strategy_mode", "status", "max_risk_percent",
        "max_daily_loss_percent", "max_drawdown_percent", "max_positions", "max_spread_points",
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
    if assignments:
        assignments.append("updated_at=CURRENT_TIMESTAMP")
        execute(f"UPDATE bots SET {', '.join(assignments)} WHERE id=?", (*values, bot_id))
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
