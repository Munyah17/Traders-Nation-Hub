import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from ..config import CONTROL_FILE_NAME, DEFAULT_MT5_FILES, STATUS_FILE_NAME
from ..db import get_setting, row, set_setting

CONTROL_VERSION_KEY = "control_version_seq"
EA_STALE_AFTER_SECONDS = 90


def files_root() -> Path:
    return Path(os.environ.get("MT5_FILES_ROOT", str(DEFAULT_MT5_FILES)))


def common_files_root() -> Path:
    default = Path.home() / "AppData" / "Roaming" / "MetaQuotes" / "Terminal" / "Common" / "Files"
    return Path(os.environ.get("MT5_COMMON_FILES_ROOT", str(default)))


def control_path(name: str = CONTROL_FILE_NAME, root: Path | None = None) -> Path:
    return (root or files_root()) / name


def status_path(name: str = STATUS_FILE_NAME, root: Path | None = None) -> Path:
    return (root or files_root()) / name


def root_for_data_path(data_path: str) -> Path:
    if not data_path:
        return files_root()
    path = Path(data_path)
    if path.name.lower() == "files":
        return path
    if (path / "MQL5" / "Files").is_dir() or path.name.lower() != "mql5":
        return path / "MQL5" / "Files"
    return path / "Files"


def next_control_version() -> int:
    current = int(get_setting(CONTROL_VERSION_KEY, "0") or "0")
    version = current + 1
    set_setting(CONTROL_VERSION_KEY, str(version))
    return version


def written_control_version(name: str = CONTROL_FILE_NAME) -> int:
    return int(get_setting(f"control_version_written:{name}", "0") or "0")


def catastrophic_override_state() -> dict:
    enabled = get_setting("catastrophic_override_enabled", "0") == "1"
    try:
        expiry = int(float(get_setting("catastrophic_override_expiry", "0") or "0"))
    except ValueError:
        expiry = 0
    reason = get_setting("catastrophic_override_reason", "") or ""
    active = bool(enabled and expiry > int(time.time()))
    return {"enabled": enabled, "active": active, "expiry": expiry if enabled else 0, "reason": reason}


def write_control_file(
    *,
    enabled: bool,
    kill_switch: bool,
    risk_multiplier: float,
    news_block: bool,
    max_positions: int,
    ai_bias: str,
    symbols: list[str],
    risk_percent: float | None = None,
    max_spread_points: int | None = None,
    max_position_hold_hours: int | None = None,
    timeframe: str | None = None,
    strategy_mode: str | None = None,
    daily_loss_percent: float | None = None,
    drawdown_percent: float | None = None,
    float_shield_percent: float | None = None,
    event_fields: dict | None = None,
    name: str = CONTROL_FILE_NAME,
    root: Path | None = None,
    version: int | None = None,
) -> Path:
    root = root or files_root()
    root.mkdir(parents=True, exist_ok=True)
    if version is None:
        version = next_control_version()
    values = [
        ("control_version", str(version)),
        ("enabled", "1" if enabled else "0"),
        ("kill_switch", "1" if kill_switch else "0"),
        ("risk_multiplier", f"{max(0.0, min(1.0, risk_multiplier)):.2f}"),
        ("news_block", "1" if news_block else "0"),
        ("max_positions", str(max(0, max_positions))),
        ("ai_bias", ai_bias.replace(",", " ").replace("\n", " ")[:40]),
        ("symbols", "|".join(s.replace("|", " ").strip() for s in symbols if s.strip())),
    ]
    if risk_percent is not None:
        #--- mirrors the EA's own ceiling: risk above 5% is only ever written for
        #--- explicit micro-scalp bots; the EA re-enforces the same per-mode cap
        risk_ceiling = 30.0 if (strategy_mode or "").lower() == "micro-scalp" else 5.0
        values.append(("risk_percent", f"{max(0.0, min(risk_ceiling, risk_percent)):.2f}"))
    if max_spread_points is not None:
        values.append(("max_spread_points", str(max(0, max_spread_points))))
    if max_position_hold_hours is not None:
        values.append(("max_position_hold_hours", str(max(1, min(4320, max_position_hold_hours)))))
    if timeframe:
        values.append(("timeframe", timeframe.upper()))
    if strategy_mode:
        values.append(("strategy_mode", strategy_mode.lower()))
    if daily_loss_percent is not None:
        values.append(("daily_loss_percent", f"{max(0.0, min(100.0, daily_loss_percent)):.2f}"))
    if drawdown_percent is not None:
        values.append(("drawdown_percent", f"{max(0.0, min(100.0, drawdown_percent)):.2f}"))
    if float_shield_percent is not None:
        values.append(("float_shield_percent", f"{max(0.0, min(100.0, float_shield_percent)):.2f}"))
    override = catastrophic_override_state()
    values.append(("catastrophic_override", "1" if override["active"] else "0"))
    values.append(("catastrophic_override_expiry_utc", str(override["expiry"] if override["active"] else 0)))
    if override["active"] and override["reason"]:
        values.append(("catastrophic_override_reason", override["reason"].replace(",", " ").replace("\n", " ")[:100]))
    if event_fields:
        for key in (
            "event_mode", "event_key", "event_title", "event_type", "event_pre_start_utc",
            "event_release_utc", "event_active_start_utc", "event_end_utc", "event_usd_bias",
            "event_risk_percent", "event_max_spread_points", "event_max_positions", "event_symbols", "event_source",
        ):
            if key in event_fields:
                values.append((key, str(event_fields[key]).replace(",", " ").replace("\n", " ")[:100]))
    content = "".join(f"{key},{value}\n" for key, value in values)
    target = control_path(name, root)
    fd, temp_name = tempfile.mkstemp(prefix=target.name, dir=root)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="") as handle:
            handle.write(content)
        os.replace(temp_name, target)
        try:
            common_root = common_files_root()
            common_root.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, common_root / target.name)
        except OSError:
            pass
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    set_setting(f"control_version_written:{name}", str(version))
    return target


def read_control_file(name: str = CONTROL_FILE_NAME, root: Path | None = None) -> dict:
    target = control_path(name, root)
    if not target.is_file():
        return {}
    try:
        result = {}
        for line in target.read_text(encoding="ascii", errors="ignore").splitlines():
            key, separator, value = line.partition(",")
            if separator and key:
                result[key.strip()] = value.strip()
        return result
    except OSError:
        return {}


def bot_files_root(bot: dict) -> Path:
    account = row("SELECT * FROM accounts WHERE id=?", (bot.get("account_id") or -1,))
    return root_for_data_path(account["data_path"] if account else "")


def write_bot_control(
    bot: dict,
    *,
    enabled: bool,
    kill_switch: bool = False,
    risk_multiplier: float = 1.0,
    news_block: bool = False,
    ai_bias: str = "neutral",
) -> Path:
    try:
        symbols = json.loads(bot.get("symbols") or "[]")
    except ValueError:
        symbols = []
    risk_percent = bot.get("max_risk_percent")
    max_spread = bot.get("max_spread_points")
    max_hold_hours = bot.get("max_position_hold_hours")
    from .event_trading import build_event_control

    event_fields = build_event_control(bot)
    return write_control_file(
        enabled=enabled,
        kill_switch=kill_switch,
        risk_multiplier=risk_multiplier,
        news_block=news_block,
        max_positions=int(bot.get("max_positions") or 0),
        ai_bias=ai_bias,
        symbols=symbols,
        risk_percent=float(risk_percent) if risk_percent is not None else None,
        max_spread_points=int(max_spread) if max_spread is not None else None,
        max_position_hold_hours=int(max_hold_hours) if max_hold_hours is not None else None,
        timeframe=bot.get("timeframe"),
        strategy_mode=bot.get("strategy_mode"),
        daily_loss_percent=float(bot["max_daily_loss_percent"]) if bot.get("max_daily_loss_percent") is not None else None,
        drawdown_percent=float(bot["max_drawdown_percent"]) if bot.get("max_drawdown_percent") is not None else None,
        float_shield_percent=float(bot["float_shield_percent"]) if bot.get("float_shield_percent") is not None else None,
        event_fields=event_fields,
        name=bot.get("control_file") or CONTROL_FILE_NAME,
        root=bot_files_root(bot),
    )


def control_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def write_bot_control_preserving(bot: dict) -> Path:
    root = bot_files_root(bot)
    existing = read_control_file(bot.get("control_file") or CONTROL_FILE_NAME, root)
    try:
        risk_multiplier = float(existing.get("risk_multiplier", "1.0"))
    except ValueError:
        risk_multiplier = 1.0
    halted_by_default = bot.get("status") == "halted" or get_setting("global_kill_switch", "0") == "1"
    return write_bot_control(
        bot,
        enabled=control_bool(existing.get("enabled"), bot.get("status") == "running"),
        kill_switch=control_bool(existing.get("kill_switch"), halted_by_default),
        risk_multiplier=max(0.0, min(1.0, risk_multiplier if existing else (0.0 if halted_by_default else 1.0))),
        news_block=control_bool(existing.get("news_block"), False),
        ai_bias=existing.get("ai_bias") or ("blocked" if halted_by_default else "neutral"),
    )


def bot_runtime(bot: dict, *, stale_after_seconds: int = EA_STALE_AFTER_SECONDS) -> dict:
    root = bot_files_root(bot)
    control_name = bot.get("control_file") or CONTROL_FILE_NAME
    status_name = bot.get("status_file") or STATUS_FILE_NAME
    written = written_control_version(control_name)
    result = {
        "control_file": str(root / control_name),
        "control_version_written": written,
        "control_version_applied": None,
        "ea_connected": False,
        "acknowledged": None,
        "status_age_seconds": None,
    }
    target = status_path(status_name, root)
    if not target.is_file():
        return result
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        age = time.time() - target.stat().st_mtime
    except (OSError, ValueError):
        return result
    result["status_age_seconds"] = round(age, 1)
    result["ea_connected"] = age <= stale_after_seconds
    applied = payload.get("control_version")
    if applied is not None and written > 0:
        result["control_version_applied"] = int(applied)
        result["acknowledged"] = bool(result["ea_connected"] and int(applied) >= written)
    for key in (
        "enabled", "positions", "equity", "balance", "floating_profit", "halted", "risk_percent",
        "timeframe", "strategy_mode", "max_spread_points", "catastrophic_halted", "catastrophic_override_active", "catastrophic_override_expiry_utc", "max_position_hold_hours", "event_mode", "event_key", "event_usd_bias", "event_phase",
    ):
        if key in payload:
            result[f"ea_{key}"] = payload[key]
    return result


def read_status_file(name: str = STATUS_FILE_NAME, root: Path | None = None) -> dict:
    target = status_path(name, root)
    if not target.is_file():
        return {"available": False, "path": str(target), "message": "EA status file not found"}
    try:
        return {"available": True, "path": str(target), **json.loads(target.read_text(encoding="utf-8"))}
    except (OSError, ValueError) as exc:
        return {"available": False, "path": str(target), "message": str(exc)}


def file_state() -> dict:
    control = control_path()
    status = status_path()
    return {
        "files_root": str(files_root()),
        "control_file": str(control),
        "control_exists": control.is_file(),
        "status_file": str(status),
        "status_exists": status.is_file(),
        "status": read_status_file(),
    }
