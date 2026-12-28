"""DST-aware MetaTrader server-time conversion helpers.

Mirrors mql5/Include/SkillKit/SkillKit_Time.mqh. MT5 bar epochs are broker
server time, not UTC. Most GMT+2/+3 brokers move the server clock with either
US or EU daylight-saving rules; the correct model is broker/symbol specific.
"""
from datetime import datetime, timedelta, timezone


def nth_sunday_utc(year: int, month: int, n: int) -> datetime:
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    days_to_sunday = (6 - first.weekday()) % 7
    if n > 0:
        return first + timedelta(days=days_to_sunday + 7 * (n - 1))
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return nth_sunday_utc(next_year, next_month, 1) - timedelta(days=7)


def is_us_dst(utc_epoch: int) -> bool:
    dt = datetime.fromtimestamp(int(utc_epoch), timezone.utc)
    start = nth_sunday_utc(dt.year, 3, 2) + timedelta(hours=7)
    end = nth_sunday_utc(dt.year, 11, 1) + timedelta(hours=6)
    return start <= dt < end


def is_eu_dst(utc_epoch: int) -> bool:
    dt = datetime.fromtimestamp(int(utc_epoch), timezone.utc)
    start = nth_sunday_utc(dt.year, 3, -1) + timedelta(hours=1)
    end = nth_sunday_utc(dt.year, 10, -1) + timedelta(hours=1)
    return start <= dt < end


def server_offset_seconds(server_epoch: int, model: str = "eu-dst", fixed_hours: int = 2) -> int:
    """Return the broker server's offset from UTC at a server-time epoch.

    Follows SkillKit_Time.mqh: DST is evaluated using a GMT+2 probe because the
    input is server time rather than UTC.
    """
    probe = int(server_epoch) - 2 * 3600
    if model == "us-dst":
        return (3 if is_us_dst(probe) else 2) * 3600
    if model == "eu-dst":
        return (3 if is_eu_dst(probe) else 2) * 3600
    if model == "fixed":
        return int(fixed_hours) * 3600
    raise ValueError(f"unsupported server timezone model: {model}")


def server_epoch_to_utc_iso(server_epoch: int, model: str = "eu-dst", fixed_hours: int = 2) -> str:
    offset = server_offset_seconds(server_epoch, model=model, fixed_hours=fixed_hours)
    utc_epoch = int(server_epoch) - offset
    return datetime.fromtimestamp(utc_epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
