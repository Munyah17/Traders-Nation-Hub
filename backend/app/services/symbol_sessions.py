"""Broker symbol-session metadata storage and lookup.

The MT5 exporter writes SymbolInfoSessionTrade/Quote rows in broker server time.
Rows are imported as content-fingerprinted batches so later broker schedule changes do
not overwrite earlier evidence. The v3 simulator uses the latest matching batch when
available and falls back to explicit bar-gap inference otherwise.
"""

import csv
import hashlib
import json
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pandas as pd

from ..db import connect, rows as db_rows
from .market_data import normalize_symbol_for_storage
from .trade_learning import server_offset_seconds, server_time_to_utc

SESSION_FILE_NAME = "MoneyMore_symbol_sessions.csv"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def integer(value, default=0) -> int:
    try:
        if value in (None, ""):
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def text(value) -> str:
    return str(value or "").strip()


def import_symbol_sessions_file(path: str | Path, *, source: str = "mt5") -> dict:
    """Import one exporter session CSV as an immutable content-fingerprinted batch."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"symbol session export does not exist: {target}")
    batch = sha256_file(target)
    imported_rows = 0
    seen_rows = 0
    errors = []
    with target.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"symbol", "day_of_week", "session_index", "session_type", "start_seconds", "end_seconds"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"{target.name}: missing required symbol session columns")
        records = []
        for line_number, item in enumerate(reader, start=2):
            seen_rows += 1
            try:
                session_type = text(item.get("session_type")).lower()
                if session_type not in {"trade", "quote"}:
                    raise ValueError(f"unsupported session_type {session_type!r}")
                day_of_week = integer(item.get("day_of_week"), -1)
                session_index = integer(item.get("session_index"), -1)
                start_seconds = integer(item.get("start_seconds"), -1)
                end_seconds = integer(item.get("end_seconds"), -1)
                if not 0 <= day_of_week <= 6 or session_index < 0 or start_seconds < 0 or end_seconds < 0:
                    raise ValueError("day/session/time value out of range")
                records.append((
                    batch,
                    source,
                    normalize_symbol_for_storage(item.get("symbol") or ""),
                    text(item.get("symbol")),
                    day_of_week,
                    session_index,
                    session_type,
                    start_seconds,
                    end_seconds,
                    text(item.get("broker_server")),
                    text(item.get("broker_company")),
                    integer(item.get("account_login")),
                    text(item.get("server_timezone_model")),
                    text(item.get("server_time") or item.get("exported_at_server")),
                    json.dumps(dict(item), separators=(",", ":")),
                ))
            except Exception as exc:
                if len(errors) < 10:
                    errors.append({"line": line_number, "error": str(exc)})
    with closing(connect()) as conn:
        before = conn.total_changes
        with conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO symbol_sessions(
                    export_batch,source,symbol,source_symbol,day_of_week,session_index,session_type,
                    start_seconds,end_seconds,broker_server,broker_company,account_login,
                    server_timezone_model,exported_at_server,raw
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                records,
            )
        imported_rows = conn.total_changes - before
    return {
        "file": str(target),
        "file_name": target.name,
        "export_batch": batch,
        "rows_seen": seen_rows,
        "rows_inserted": imported_rows,
        "duplicate_rows": max(0, len(records) - imported_rows),
        "errors": errors,
    }


def session_file_candidates(directory: str | Path | None = None) -> list[Path]:
    root = Path(directory) if directory else None
    if root is None:
        from .mt5_bars import export_candidates

        candidates = []
        for bar_file in export_candidates():
            candidate = bar_file.parent / SESSION_FILE_NAME
            if candidate.is_file():
                candidates.append(candidate)
        unique = []
        seen = set()
        for candidate in candidates:
            key = str(candidate).lower()
            if key not in seen:
                unique.append(candidate)
                seen.add(key)
        return unique
    candidate = root / SESSION_FILE_NAME if root.is_dir() else root
    return [candidate] if candidate.is_file() else []


def import_symbol_sessions(path: str | Path | None = None) -> dict:
    files = session_file_candidates(path)
    if not files:
        raise FileNotFoundError(f"No {SESSION_FILE_NAME} export found")
    results = []
    errors = []
    for file in files:
        try:
            results.append(import_symbol_sessions_file(file))
        except Exception as exc:
            errors.append({"file": str(file), "error": str(exc)[:500]})
    if not results and errors:
        raise RuntimeError("symbol session import failed: " + "; ".join(item["error"] for item in errors))
    return {
        "files": len(files),
        "imported_files": len(results),
        "rows_seen": sum(item["rows_seen"] for item in results),
        "rows_inserted": sum(item["rows_inserted"] for item in results),
        "results": results,
        "errors": errors,
    }


def latest_symbol_session_batch(symbol: str, *, source: str = "mt5") -> dict | None:
    normalized = normalize_symbol_for_storage(symbol)
    return db_rows(
        """
        SELECT export_batch,source,symbol,broker_server,broker_company,account_login,server_timezone_model,
               MAX(id) AS latest_id, COUNT(*) AS rows_in_batch, MAX(created_at) AS imported_at
        FROM symbol_sessions
        WHERE source=? AND (symbol=? OR source_symbol=?)
        GROUP BY export_batch,source,symbol,broker_server,broker_company,account_login,server_timezone_model
        ORDER BY latest_id DESC
        LIMIT 1
        """,
        (source, normalized, normalized),
    )[0] if db_rows(
        "SELECT 1 FROM symbol_sessions WHERE source=? AND (symbol=? OR source_symbol=?) LIMIT 1",
        (source, normalized, normalized),
    ) else None


def latest_symbol_session_rows(symbol: str, *, source: str = "mt5") -> list[dict]:
    batch = latest_symbol_session_batch(symbol, source=source)
    if not batch:
        return []
    return db_rows(
        """
        SELECT * FROM symbol_sessions
        WHERE export_batch=? AND source=? AND symbol=? AND broker_server=? AND account_login=?
        ORDER BY day_of_week,session_type,session_index
        """,
        (
            batch["export_batch"],
            batch["source"],
            batch["symbol"],
            batch.get("broker_server") or "",
            int(batch.get("account_login") or 0),
        ),
    )


def parse_utc_datetime(value) -> datetime | None:
    if value is None or pd.isna(value):
        return None
    if hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def utc_to_server_naive(value: datetime, model: str = "eu-dst", fixed_hours: int = 2) -> datetime:
    """Convert UTC to broker server wall time using the same iterative model as the EA."""
    utc_value = parse_utc_datetime(value)
    guess = utc_value + timedelta(hours=2)
    offset = server_offset_seconds(int(guess.timestamp()), model or "eu-dst", fixed_hours)
    return (utc_value + timedelta(seconds=offset)).replace(tzinfo=None)


def mql_day_of_week(day: date) -> int:
    """Map Python weekday (Mon=0) to MQL5 day_of_week (Sun=0)."""
    return (day.weekday() + 1) % 7


def trade_session_intervals_server(session_rows: list[dict], start_day: date, end_day: date) -> list[tuple[datetime, datetime]]:
    """Build merged trade-session intervals in broker server wall time."""
    by_day: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    for item in session_rows:
        if str(item.get("session_type") or "").lower() != "trade":
            continue
        start_seconds = integer(item.get("start_seconds"), -1)
        end_seconds = integer(item.get("end_seconds"), -1)
        day_of_week = integer(item.get("day_of_week"), -1)
        if 0 <= day_of_week <= 6 and start_seconds >= 0 and end_seconds >= 0 and end_seconds != start_seconds:
            by_day[day_of_week].append((integer(item.get("session_index")), start_seconds, end_seconds))

    intervals = []
    current = start_day - timedelta(days=8)
    final = end_day + timedelta(days=8)
    while current <= final:
        sessions = sorted(by_day.get(mql_day_of_week(current), []))
        midnight = datetime.combine(current, time.min)
        for _index, start_seconds, end_seconds in sessions:
            start = midnight + timedelta(seconds=start_seconds)
            if end_seconds < start_seconds:
                end = midnight + timedelta(days=1, seconds=end_seconds)
            else:
                end = midnight + timedelta(seconds=end_seconds)
            if end > start:
                intervals.append((start, end))
        current += timedelta(days=1)
    intervals.sort()
    merged: list[list[datetime]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1][1] = end
        else:
            merged.append([start, end])
    return [(item[0], item[1]) for item in merged]


def session_end_timestamps(
    timestamps,
    session_rows: list[dict],
    *,
    server_timezone_model: str = "",
    fixed_gmt_offset_hours: int = 2,
) -> tuple[list[pd.Timestamp | None], dict]:
    """Return the end of the containing broker trade session for each UTC timestamp.

    Timestamps outside a trade session receive None. The conversion deliberately uses
    the project's documented server-time model rather than the host machine timezone.
    """
    parsed = [parse_utc_datetime(item) for item in list(timestamps)]
    valid = [item for item in parsed if item is not None]
    model = server_timezone_model or next((str(item.get("server_timezone_model") or "") for item in session_rows if item.get("server_timezone_model")), "") or "eu-dst"
    if not session_rows or not valid:
        return [None] * len(parsed), {"provenance": "unavailable", "trade_rows": 0, "server_timezone_model": model, "intervals": 0}
    trade_rows = [item for item in session_rows if str(item.get("session_type") or "").lower() == "trade"]
    start_day = min(valid).date()
    end_day = max(valid).date()
    intervals = trade_session_intervals_server(trade_rows, start_day, end_day)
    if not intervals:
        return [None] * len(parsed), {"provenance": "unavailable", "trade_rows": len(trade_rows), "server_timezone_model": model, "intervals": 0}
    starts = [item[0] for item in intervals]
    ends = [item[1] for item in intervals]
    result: list[pd.Timestamp | None] = []
    inside = 0
    for value in parsed:
        if value is None:
            result.append(None)
            continue
        server_value = utc_to_server_naive(value, model, fixed_gmt_offset_hours)
        index = bisect_right(starts, server_value) - 1
        if index >= 0 and starts[index] <= server_value < ends[index]:
            end_utc = server_time_to_utc(ends[index], model)
            result.append(pd.Timestamp(end_utc))
            inside += 1
        else:
            result.append(None)
    return result, {
        "provenance": "broker-session-table",
        "trade_rows": len(trade_rows),
        "server_timezone_model": model,
        "intervals": len(intervals),
        "timestamps_inside_trade_sessions": inside,
    }
