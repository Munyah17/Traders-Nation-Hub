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
# Canonical autonomy ladder, least-to-most trading authority:
#   analysis-only     -> compute/record the ML signal but never enter
#   analysis-signal   -> EA trades its own setups; a fresh validated signal
#                        restricts direction, stale/missing analysis is advisory
#   semi-autonomous   -> full ML artifact gate, entries capped at 50% risk
#   guided-autonomous -> full ML artifact gate at configured risk
#   full-autonomous   -> power of attorney: the supervisor keeps applying the
#                        owner's latest applied decisions and validated signals;
#                        the EA executes inside hard limits
AUTONOMY_LEVELS = {
    "analysis-only", "analysis-signal", "semi-autonomous",
    "guided-autonomous", "full-autonomous",
    # legacy values stored by older installs; accepted and normalized
    "manual-guarded", "guarded-autonomous", "ml-gated-autonomous",
}
AUTONOMY_LEVEL_ALIASES = {
    "manual-guarded": "analysis-only",
    "guarded-autonomous": "full-autonomous",
    "ml-gated-autonomous": "guided-autonomous",
}
CANONICAL_AUTONOMY_LEVELS = AUTONOMY_LEVELS - set(AUTONOMY_LEVEL_ALIASES)
DEFAULT_TREND_ATR_STOP_MULT = 2.2
DEFAULT_TREND_ATR_TARGET_MULT = 3.2
DEFAULT_MICRO_SCALP_ATR_STOP_MULT = 0.7
DEFAULT_MICRO_SCALP_ATR_TARGET_MULT = 0.8


def optional_positive_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def effective_atr_multipliers(bot: dict) -> tuple[float, float]:
    """Resolve the exact entry barrier multipliers the control plane writes to the EA.

    Zero/empty bot fields mean the mode defaults. Once resolved here the values are
    explicit control-file inputs, so training and shadow artifacts can use the same
    execution contract instead of guessing hidden EA input state.
    """
    mode = str(bot.get("strategy_mode") or "adaptive").lower()
    if mode == "micro-scalp":
        default_stop = DEFAULT_MICRO_SCALP_ATR_STOP_MULT
        default_target = DEFAULT_MICRO_SCALP_ATR_TARGET_MULT
    else:
        default_stop = DEFAULT_TREND_ATR_STOP_MULT
        default_target = DEFAULT_TREND_ATR_TARGET_MULT
    stop = optional_positive_float(bot.get("atr_stop_mult")) or default_stop
    target = optional_positive_float(bot.get("atr_target_mult")) or default_target
    return round(stop, 4), round(target, 4)


def normalize_autonomy_level(value: str | None) -> str:
    text = str(value or "full-autonomous").strip().lower()
    text = AUTONOMY_LEVEL_ALIASES.get(text, text)
    return text if text in AUTONOMY_LEVELS else "full-autonomous"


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
    atr_stop_mult: float | None = None,
    atr_target_mult: float | None = None,
    autonomy_level: str | None = None,
    analysis_fields: dict | None = None,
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
    if atr_stop_mult is not None:
        values.append(("atr_stop_mult", f"{max(0.05, min(5.0, atr_stop_mult)):.4f}"))
    if atr_target_mult is not None:
        values.append(("atr_target_mult", f"{max(0.05, min(5.0, atr_target_mult)):.4f}"))
    if autonomy_level:
        values.append(("autonomy_level", normalize_autonomy_level(autonomy_level)))
    if analysis_fields:
        for key in (
            "analysis_epoch", "analysis_bar_epoch", "analysis_valid_until_epoch",
            "analysis_signal", "analysis_confidence", "analysis_reason",
        ):
            if key in analysis_fields and analysis_fields[key] not in (None, ""):
                values.append((key, str(analysis_fields[key]).replace(",", " ").replace("\n", " ")[:120]))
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
    analysis_fields: dict | None = None,
) -> Path:
    try:
        symbols = json.loads(bot.get("symbols") or "[]")
    except ValueError:
        symbols = []
    risk_percent = bot.get("max_risk_percent")
    max_spread = bot.get("max_spread_points")
    max_hold_hours = bot.get("max_position_hold_hours")
    atr_stop_mult, atr_target_mult = effective_atr_multipliers(bot)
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
        atr_stop_mult=atr_stop_mult,
        atr_target_mult=atr_target_mult,
        autonomy_level=bot.get("autonomy_level"),
        analysis_fields=analysis_fields,
        event_fields=event_fields,
        name=bot.get("control_file") or CONTROL_FILE_NAME,
        root=bot_files_root(bot),
    )


def control_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


def analysis_fields_from_control(existing: dict) -> dict:
    return {
        key: existing[key]
        for key in (
            "analysis_epoch", "analysis_bar_epoch", "analysis_valid_until_epoch",
            "analysis_signal", "analysis_confidence", "analysis_reason",
        )
        if existing.get(key) not in (None, "")
    }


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
        analysis_fields=analysis_fields_from_control(existing),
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
