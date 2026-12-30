"""Import broker-specific bar exports produced by MoneyMoreExportBars.mq5.

MT5 exports bar timestamps in broker server time. The exporter records the terminal's
server/GMT offset on every row; import converts server time to an approximate UTC
timestamp before storing the rows under source='mt5'. Historical daylight-saving
transitions can make old rows approximate by the difference between the current and
historical server offset, so calendar/event analysis must still be validated carefully.
The price series itself is broker-specific, which is the critical improvement over
Yahoo/proxy data.
"""

import os
from pathlib import Path

import pandas as pd

from ..config import PROJECT_ROOT
from .market_data import normalize_symbol_for_storage, upsert_market_bars_detailed
from .trade_analytics import trades_file_path

EXPORT_PREFIX = "MoneyMore_bars"
EXPORT_SOURCE = "mt5"
CHUNK_ROWS = 50_000


def integer_or_zero(value) -> int:
    try:
        if value is None or pd.isna(value):
            return 0
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def text_or_empty(value) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value)


def files_root() -> Path:
    override = os.environ.get("MT5_FILES_ROOT")
    if override:
        return Path(override)
    return trades_file_path().parent


def export_candidates() -> list[Path]:
    by_name = {}
    for directory in (files_root(), PROJECT_ROOT / "tester_runs" / "bar_export"):
        if not directory.is_dir():
            continue
        for path in directory.glob(f"{EXPORT_PREFIX}_*.csv"):
            existing = by_name.get(path.name)
            if existing is None or path.stat().st_mtime > existing.stat().st_mtime:
                by_name[path.name] = path
    return sorted(by_name.values())


def parse_export_file(path: Path, chunk_rows: int = CHUNK_ROWS) -> dict:
    rows_seen = 0
    rows_written = 0
    inserted = 0
    context_conflicts = 0
    conflict_examples = []
    first_timestamp = ""
    last_timestamp = ""
    required = {"symbol", "timeframe", "time_server", "open", "high", "low", "close", "volume", "tick_volume", "spread", "server_gmt_offset_seconds"}
    try:
        chunks = pd.read_csv(path, chunksize=chunk_rows)
        for chunk in chunks:
            if not required.issubset(chunk.columns):
                raise RuntimeError(f"{path.name}: missing required export columns")
            rows_seen += len(chunk)
            frame = chunk.copy()
            frame["server_time"] = pd.to_datetime(frame["time_server"], format="%Y.%m.%d %H:%M", errors="coerce")
            numeric_columns = ["open", "high", "low", "close", "volume", "tick_volume", "spread", "server_gmt_offset_seconds"]
            for optional_column in ("point", "point_size", "digits"):
                if optional_column in frame.columns:
                    numeric_columns.append(optional_column)
            for column in numeric_columns:
                frame[column] = pd.to_numeric(frame[column], errors="coerce")
            if "point_size" not in frame.columns and "point" in frame.columns:
                frame["point_size"] = frame["point"]
            frame = frame.dropna(subset=["server_time", "open", "high", "low", "close"])
            if frame.empty:
                continue
            offsets = pd.to_timedelta(frame["server_gmt_offset_seconds"].fillna(0), unit="s")
            converted = frame["server_time"] - offsets
            if "time_utc_estimate" in frame.columns:
                explicit_utc = pd.to_datetime(frame["time_utc_estimate"], format="%Y.%m.%d %H:%M", errors="coerce")
                converted = explicit_utc.combine_first(converted)
            frame["timestamp"] = converted.dt.tz_localize("UTC").dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            if "point_size" in frame.columns:
                frame["spread_price"] = frame["spread"] * frame["point_size"]
            else:
                frame["point_size"] = pd.NA
                frame["spread_price"] = pd.NA
            frame = frame.drop_duplicates(subset=["symbol", "timeframe", "timestamp"], keep="last")
            records = [
                {
                    "source": EXPORT_SOURCE,
                    "symbol": normalize_symbol_for_storage(item.symbol),
                    "source_symbol": str(item.symbol),
                    "timeframe": str(item.timeframe).upper(),
                    "timestamp": item.timestamp,
                    "open": float(item.open),
                    "high": float(item.high),
                    "low": float(item.low),
                    "close": float(item.close),
                    "volume": float(item.volume) if pd.notna(item.volume) else 0.0,
                    "tick_volume": float(item.tick_volume) if pd.notna(item.tick_volume) else 0.0,
                    "spread_points": float(item.spread) if pd.notna(item.spread) else None,
                    "spread_price": float(item.spread_price) if pd.notna(item.spread_price) else None,
                    "point_size": float(item.point_size) if pd.notna(item.point_size) else None,
                    "spread_provenance": (
                        "observed" if pd.notna(item.spread_price)
                        else "observed-points-unpriced" if pd.notna(item.spread)
                        else "unavailable"
                    ),
                    "broker_server": text_or_empty(getattr(item, "broker_server", "")),
                    "broker_company": text_or_empty(getattr(item, "broker_company", "")),
                    "account_login": integer_or_zero(getattr(item, "account_login", 0)),
                    "server_timezone_model": text_or_empty(getattr(item, "server_timezone_model", "")),
                    "import_batch": path.name,
                }
                for item in frame.itertuples(index=False)
            ]
            rows_written += len(records)
            upsert_detail = upsert_market_bars_detailed(records)
            inserted += int(upsert_detail["written"])
            if upsert_detail.get("rows_rejected"):
                context_conflicts += int(upsert_detail["rows_rejected"])
                if len(conflict_examples) < 5:
                    conflict_examples.extend(upsert_detail.get("conflict_examples") or [])
            if records:
                timestamps = [item["timestamp"] for item in records]
                first_timestamp = min([first_timestamp, *timestamps]) if first_timestamp else min(timestamps)
                last_timestamp = max([last_timestamp, *timestamps]) if last_timestamp else max(timestamps)
    except pd.errors.EmptyDataError as exc:
        raise RuntimeError(f"{path.name}: export file is empty") from exc
    return {
        "file": str(path),
        "file_name": path.name,
        "rows_seen": int(rows_seen),
        "rows_parsed": int(rows_written),
        "inserted": int(inserted),
        "rows_rejected_context": int(context_conflicts),
        "context_conflicts": conflict_examples[:5],
        "first_timestamp": first_timestamp,
        "last_timestamp": last_timestamp,
    }


def import_mt5_bars(path: str | Path | None = None) -> dict:
    if path:
        candidate = Path(path)
        if candidate.is_dir():
            files = sorted(candidate.glob(f"{EXPORT_PREFIX}_*.csv"))
        else:
            files = [candidate]
    else:
        files = export_candidates()
    files = [item for item in files if item.is_file()]
    if not files:
        raise FileNotFoundError(
            f"No {EXPORT_PREFIX}_*.csv files found. Compile MoneyMoreExportBars.mq5, close MT5, then run "
            "python tools/run_mt5_bar_export.py."
        )
    results = []
    errors = []
    for item in files:
        try:
            results.append(parse_export_file(item))
        except Exception as exc:
            errors.append({"file": str(item), "error": str(exc)[:500]})
    if not results and errors:
        raise RuntimeError("MT5 bar import failed: " + "; ".join(error["error"] for error in errors))
    return {
        "source": EXPORT_SOURCE,
        "files": len(files),
        "imported_files": len(results),
        "rows_seen": sum(item["rows_seen"] for item in results),
        "rows_parsed": sum(item["rows_parsed"] for item in results),
        "inserted": sum(item["inserted"] for item in results),
        "results": results,
        "errors": errors,
        "timezone_note": "New exports include DST-aware UTC estimates from the selected broker server-time model. Older exports fall back to the export-time server/GMT offset and can be approximate across daylight-saving transitions.",
    }
