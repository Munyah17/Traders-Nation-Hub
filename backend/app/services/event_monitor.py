import asyncio
import time
from datetime import datetime, timedelta, timezone

from ..db import get_setting, rows, set_setting
from .control_plane import CONTROL_FILE_NAME, bot_files_root, read_control_file, write_bot_control_preserving
from .event_trading import build_event_control, iso_z
from .market_data import fetch_biquote_calendar, upsert_economic_events

EVENT_CONTROL_KEYS = (
    "event_mode", "event_key", "event_title", "event_type", "event_pre_start_utc",
    "event_release_utc", "event_active_start_utc", "event_end_utc", "event_usd_bias",
    "event_risk_percent", "event_max_spread_points", "event_max_positions", "event_symbols", "event_source",
)
DEFAULT_EVENT_VALUES = {
    "event_mode": "off",
    "event_key": "",
    "event_title": "",
    "event_type": "",
    "event_pre_start_utc": "0",
    "event_release_utc": "0",
    "event_active_start_utc": "0",
    "event_end_utc": "0",
    "event_usd_bias": "neutral",
    "event_risk_percent": "0.0",
    "event_max_spread_points": "0",
    "event_max_positions": "0",
    "event_symbols": "",
    "event_source": "",
}


def normalized_event_signature(values: dict) -> tuple:
    result = []
    for key in EVENT_CONTROL_KEYS:
        value = str(values.get(key, DEFAULT_EVENT_VALUES[key]) or DEFAULT_EVENT_VALUES[key])
        if key in {"event_risk_percent"}:
            try:
                value = f"{float(value):.2f}".rstrip("0").rstrip(".")
            except ValueError:
                pass
        result.append(value)
    return tuple(result)


def desired_event_signature(bot: dict) -> tuple:
    return normalized_event_signature({key: str(value) for key, value in build_event_control(bot).items()})


def refresh_calendar_if_due(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    near_start = iso_z(now - timedelta(minutes=45))
    near_end = iso_z(now + timedelta(minutes=90))
    near = rows(
        """
        SELECT id FROM economic_events
        WHERE timestamp>=? AND timestamp<=? AND currency='USD' AND lower(importance)='high'
        LIMIT 1
        """,
        (near_start, near_end),
    )
    interval_seconds = 60 if near else 1800
    last_refresh = float(get_setting("volatile_calendar_last_refresh_epoch", "0") or 0)
    if time.time() - last_refresh < interval_seconds:
        return {"refreshed": False, "near_event": bool(near)}
    try:
        records = fetch_biquote_calendar(days_back=3, days_forward=35, importance="high")
        changed = upsert_economic_events(records)
        set_setting("volatile_calendar_last_refresh_epoch", str(time.time()))
        set_setting("volatile_calendar_last_error", "")
        return {"refreshed": True, "near_event": bool(near), "events_seen": len(records), "events_changed": changed}
    except Exception as exc:
        set_setting("volatile_calendar_last_refresh_epoch", str(time.time()))
        set_setting("volatile_calendar_last_error", str(exc)[:500])
        return {"refreshed": False, "near_event": bool(near), "error": str(exc)[:500]}


def sync_volatile_event_controls() -> dict:
    refresh = refresh_calendar_if_due()
    bots = rows(
        """
        SELECT DISTINCT b.* FROM bots b
        LEFT JOIN volatile_event_approvals a ON a.bot_id=b.id
        WHERE b.volatile_events_enabled=1 OR a.id IS NOT NULL
        ORDER BY b.id
        """
    )
    rewritten = []
    for bot in bots:
        root = bot_files_root(bot)
        existing = read_control_file(bot.get("control_file") or CONTROL_FILE_NAME, root)
        desired = desired_event_signature(bot)
        current = normalized_event_signature(existing)
        if desired == current:
            continue
        if not existing and build_event_control(bot)["event_mode"] == "off":
            continue
        path = write_bot_control_preserving(bot)
        rewritten.append({"bot_id": bot["id"], "control_file": str(path)})
    return {"refresh": refresh, "bots_checked": len(bots), "rewritten": rewritten}


async def monitor_volatile_events(interval_seconds: int = 20) -> None:
    while True:
        try:
            await asyncio.to_thread(sync_volatile_event_controls)
        except Exception as exc:
            set_setting("volatile_event_monitor_last_error", str(exc)[:500])
        await asyncio.sleep(max(5, interval_seconds))
