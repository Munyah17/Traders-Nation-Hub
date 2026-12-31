import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..db import execute, get_setting, row, set_setting
from ..services.autonomous_supervisor import supervise_autonomous_bots
from ..services.control_plane import bot_files_root, bot_runtime, control_bool, read_control_file, write_bot_control
from .bots import public_bot

router = APIRouter(prefix="/api/autonomy", tags=["autonomy"])

ENABLED_KEY = "autonomous_trading_enabled"
BOT_ID_KEY = "autonomous_trading_bot_id"
UPDATED_AT_KEY = "autonomous_trading_updated_at"


class AutonomousStartIn(BaseModel):
    bot_id: int | None = None
    clear_kill_switch: bool = False
    reason: str = "dashboard autonomous start"


class AutonomousPauseIn(BaseModel):
    bot_id: int | None = None
    reason: str = "dashboard autonomous pause"


class AutonomousSuperviseIn(BaseModel):
    bot_id: int | None = None
    force: bool = False


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def stored_bot_id() -> int | None:
    try:
        value = int(get_setting(BOT_ID_KEY, "0") or "0")
    except ValueError:
        return None
    return value or None


def find_bot(bot_id: int | None = None, *, required: bool = True) -> dict | None:
    if bot_id:
        bot = row("SELECT * FROM bots WHERE id=?", (bot_id,))
        if not bot:
            raise HTTPException(status_code=404, detail="bot not found")
        return bot
    configured_id = stored_bot_id()
    if configured_id:
        bot = row("SELECT * FROM bots WHERE id=?", (configured_id,))
        if bot:
            return bot
    bot = row("SELECT * FROM bots ORDER BY id LIMIT 1")
    if not bot and required:
        raise HTTPException(status_code=409, detail="create a bot profile before starting autonomous trading")
    return bot


def latest_ml_validation() -> dict:
    run = row(
        """
        SELECT id,metrics,completed_at FROM training_runs
        WHERE status='completed' AND config LIKE '%scalp-train%'
        ORDER BY id DESC LIMIT 1
        """
    )
    if not run:
        return {
            "activation_eligible": False,
            "status": "missing",
            "message": "No cost-aware broker-data validation run is recorded.",
        }
    try:
        metrics = json.loads(run.get("metrics") or "{}")
    except ValueError:
        metrics = {}
    artifact = metrics.get("shadow_artifact") or {}
    eligible = bool(artifact.get("validation_edge"))
    oos = metrics.get("out_of_sample") or {}
    holdout = metrics.get("holdout") or {}
    holdout_oos = holdout.get("out_of_sample") or {}
    return {
        "activation_eligible": eligible,
        "status": "passed" if eligible else "not-passed",
        "training_run_id": run.get("id"),
        "completed_at": run.get("completed_at"),
        "trades": oos.get("trades"),
        "expectancy_r": oos.get("expectancy_r"),
        "profit_factor": oos.get("profit_factor"),
        "holdout_trades": holdout_oos.get("trades"),
        "message": (
            "Strict cost-aware ML validation passed."
            if eligible
            else "Strict cost-aware ML validation has not passed; starting is a manual risk-controlled override, not a validated-edge claim."
        ),
    }


def control_state(bot: dict | None) -> dict:
    if not bot:
        return {"exists": False, "enabled": False, "kill_switch": False, "path": ""}
    root = bot_files_root(bot)
    name = bot.get("control_file") or "MoneyMore_control.csv"
    values = read_control_file(name, root)
    raw_version = str(values.get("control_version") or "")
    return {
        "exists": bool(values),
        "enabled": control_bool(values.get("enabled"), False),
        "kill_switch": control_bool(values.get("kill_switch"), False),
        "path": str(root / name),
        "version": int(raw_version) if raw_version.isdigit() else 0,
    }


def execution_state(*, bot: dict | None, configured: bool, kill_switch: bool, runtime: dict, control: dict) -> str:
    if not bot:
        return "unconfigured"
    if kill_switch:
        return "blocked-by-kill-switch"
    if not configured or bot.get("status") != "running":
        return "paused"
    if not runtime.get("ea_connected"):
        return "waiting-for-ea"
    if runtime.get("acknowledged") is False:
        return "awaiting-control-acknowledgement"
    if runtime.get("ea_enabled") is True:
        return "running"
    if control.get("enabled"):
        return "control-written"
    return "paused"


def state_message(state: str, *, configured: bool) -> str:
    if state == "unconfigured":
        return "Create a guarded bot profile before starting autonomous trading."
    if state == "blocked-by-kill-switch":
        return "The global kill switch is blocking execution. Starting again requires an explicit clear acknowledgment."
    if state == "running":
        return "Autonomous trading is configured on and the expert advisor has acknowledged the control file."
    if state == "waiting-for-ea":
        return "Autonomous trading is configured on, but the expert advisor is not reporting. Attach MoneyMoreAutonomousEA to the terminal chart."
    if state == "awaiting-control-acknowledgement":
        return "The expert advisor is connected but has not acknowledged the latest control version yet."
    if state == "control-written":
        return "The control file is written; waiting for the expert advisor to report enabled status."
    if configured:
        return "Autonomous trading is configured on but the selected bot is not currently running."
    return "Autonomous trading is paused. New entries are blocked while protective position management remains active."


def autonomous_state() -> dict:
    configured = get_setting(ENABLED_KEY, "0") == "1"
    kill_switch = get_setting("global_kill_switch", "0") == "1"
    bot = find_bot(required=False)
    runtime = bot_runtime(bot) if bot else {}
    control = control_state(bot)
    state = execution_state(bot=bot, configured=configured, kill_switch=kill_switch, runtime=runtime, control=control)
    account = row("SELECT id,label,login,server,environment FROM accounts WHERE id=?", (bot.get("account_id") or -1,)) if bot else None
    return {
        "configured_enabled": configured,
        "active": state == "running",
        "execution_state": state,
        "message": state_message(state, configured=configured),
        "bot_id": bot.get("id") if bot else None,
        "bot": public_bot(bot, with_runtime=True) if bot else None,
        "account": account,
        "global_kill_switch": kill_switch,
        "control": control,
        "ea_connected": bool(runtime.get("ea_connected")),
        "control_acknowledged": runtime.get("acknowledged"),
        "validation": latest_ml_validation(),
        "updated_at": get_setting(UPDATED_AT_KEY, "") or None,
    }


@router.get("")
def get_autonomy() -> dict:
    return autonomous_state()


@router.post("/start")
def start_autonomy(payload: AutonomousStartIn) -> dict:
    bot = find_bot(payload.bot_id)
    if not bot.get("account_id"):
        raise HTTPException(status_code=409, detail="assign the bot to a terminal account before starting autonomous trading")
    account = row("SELECT * FROM accounts WHERE id=?", (bot["account_id"],))
    if not account:
        raise HTTPException(status_code=409, detail="the bot's assigned terminal account no longer exists")
    kill_switch = get_setting("global_kill_switch", "0") == "1"
    if kill_switch and not payload.clear_kill_switch:
        raise HTTPException(
            status_code=409,
            detail="global kill switch is enabled; confirm this manual start with clear_kill_switch=true",
        )
    if kill_switch:
        set_setting("global_kill_switch", "0")
    now = utc_now_iso()
    set_setting(ENABLED_KEY, "1")
    set_setting(BOT_ID_KEY, str(bot["id"]))
    set_setting(UPDATED_AT_KEY, now)
    path = write_bot_control(
        bot,
        enabled=True,
        kill_switch=False,
        risk_multiplier=1.0,
        news_block=False,
        ai_bias="neutral",
    )
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("running", bot["id"]))
    supervision = supervise_autonomous_bots(bot_id=bot["id"], force=True)
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (
            bot["id"], bot.get("account_id"), "autonomous-start", "warning",
            "Autonomous trading configured on through dashboard control",
            json.dumps({
                "path": str(path),
                "reason": payload.reason[:300],
                "kill_switch_cleared": kill_switch,
                "validation_activation_eligible": latest_ml_validation()["activation_eligible"],
            }),
        ),
    )
    result = autonomous_state()
    result["started"] = True
    result["supervision"] = supervision
    result["message"] = state_message(result["execution_state"], configured=True)
    return result


@router.post("/supervise")
def supervise_autonomy(payload: AutonomousSuperviseIn) -> dict:
    return supervise_autonomous_bots(bot_id=payload.bot_id, force=payload.force)


@router.post("/pause")
def pause_autonomy(payload: AutonomousPauseIn) -> dict:
    bot = find_bot(payload.bot_id)
    now = utc_now_iso()
    set_setting(ENABLED_KEY, "0")
    set_setting(BOT_ID_KEY, str(bot["id"]))
    set_setting(UPDATED_AT_KEY, now)
    kill_switch = get_setting("global_kill_switch", "0") == "1"
    path = write_bot_control(
        bot,
        enabled=False,
        kill_switch=kill_switch,
        risk_multiplier=1.0,
        news_block=False,
        ai_bias="neutral",
    )
    execute("UPDATE bots SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", ("paused", bot["id"]))
    execute(
        "INSERT INTO risk_events(bot_id,account_id,event_type,severity,message,payload) VALUES(?,?,?,?,?,?)",
        (
            bot["id"], bot.get("account_id"), "autonomous-pause", "info",
            "Autonomous trading paused through dashboard control",
            json.dumps({"path": str(path), "reason": payload.reason[:300]}),
        ),
    )
    result = autonomous_state()
    result["paused"] = True
    result["message"] = "Autonomous trading paused. New entries are blocked while protective position management remains active."
    return result
