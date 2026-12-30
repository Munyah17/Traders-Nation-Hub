"""Import recent closed bars directly from the local MT5 terminal.

Requires Python 3.13 with the MetaTrader5 package installed. This is read-only:
it places no orders and does not change terminal configuration.

Example:
    py -3.13 tools/import_mt5_live_bars.py --symbols XAUUSD --timeframes M15,H1 --bars 5000
"""
import argparse
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import MetaTrader5 as mt5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.services.synthetic_instruments import classify_symbol  # noqa: E402
from mt5_server_time import server_epoch_to_utc_iso  # noqa: E402

TERMINAL = r"C:\Program Files\MetaTrader 5\terminal64.exe"
DEFAULT_DB = Path(__file__).resolve().parents[1] / "backend" / "data" / "moneymore.db"

TIMEFRAMES = {
    "M1": (mt5.TIMEFRAME_M1, 1),
    "M2": (mt5.TIMEFRAME_M2, 2),
    "M3": (mt5.TIMEFRAME_M3, 3),
    "M4": (mt5.TIMEFRAME_M4, 4),
    "M5": (mt5.TIMEFRAME_M5, 5),
    "M6": (mt5.TIMEFRAME_M6, 6),
    "M10": (mt5.TIMEFRAME_M10, 10),
    "M12": (mt5.TIMEFRAME_M12, 12),
    "M15": (mt5.TIMEFRAME_M15, 15),
    "M20": (mt5.TIMEFRAME_M20, 20),
    "M30": (mt5.TIMEFRAME_M30, 30),
    "H1": (mt5.TIMEFRAME_H1, 60),
    "H2": (mt5.TIMEFRAME_H2, 120),
    "H3": (mt5.TIMEFRAME_H3, 180),
    "H4": (mt5.TIMEFRAME_H4, 240),
    "H6": (mt5.TIMEFRAME_H6, 360),
    "H8": (mt5.TIMEFRAME_H8, 480),
    "H12": (mt5.TIMEFRAME_H12, 720),
    "D1": (mt5.TIMEFRAME_D1, 1440),
}


def normalize_symbol_for_storage(value: str) -> str:
    raw = str(value or "").strip()
    return raw.upper() if raw.isalnum() else raw


def infer_server_offset(symbol: str) -> int:
    tick = mt5.symbol_info_tick(symbol)
    if tick is None or int(tick.time) <= 0:
        raise RuntimeError(f"cannot infer server time offset: no live tick for {symbol}")
    offset_hours = round((int(tick.time) - time.time()) / 3600.0)
    if offset_hours < -12 or offset_hours > 14:
        raise RuntimeError(f"implausible inferred server GMT offset: {offset_hours:+d}h")
    return int(offset_hours * 3600)


def parse_utc_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)


def ensure_market_bar_spread_columns(conn: sqlite3.Connection) -> None:
    """Small additive migration for running this importer before the backend starts."""
    columns = {item[1] for item in conn.execute("PRAGMA table_info(market_bars)")}
    migrations = [
        ("spread_points", "ALTER TABLE market_bars ADD COLUMN spread_points REAL"),
        ("spread_price", "ALTER TABLE market_bars ADD COLUMN spread_price REAL"),
        ("point_size", "ALTER TABLE market_bars ADD COLUMN point_size REAL"),
        ("spread_provenance", "ALTER TABLE market_bars ADD COLUMN spread_provenance TEXT NOT NULL DEFAULT 'unavailable'"),
        ("broker_server", "ALTER TABLE market_bars ADD COLUMN broker_server TEXT NOT NULL DEFAULT ''"),
        ("broker_company", "ALTER TABLE market_bars ADD COLUMN broker_company TEXT NOT NULL DEFAULT ''"),
        ("account_login", "ALTER TABLE market_bars ADD COLUMN account_login INTEGER NOT NULL DEFAULT 0"),
        ("server_timezone_model", "ALTER TABLE market_bars ADD COLUMN server_timezone_model TEXT NOT NULL DEFAULT ''"),
        ("import_batch", "ALTER TABLE market_bars ADD COLUMN import_batch TEXT NOT NULL DEFAULT ''"),
    ]
    for column, statement in migrations:
        if column not in columns:
            conn.execute(statement)


def copy_rates_range_chunked(symbol: str, mt5_timeframe: int, start: datetime, end: datetime, chunk_days: int) -> list:
    """Copy a long range in overlapping chunks because the terminal rejects very large ranges."""
    rows_by_time = {}
    cursor = start
    overlap = timedelta(days=1)
    chunk = timedelta(days=chunk_days)
    while cursor < end:
        chunk_end = min(cursor + chunk, end)
        rates = mt5.copy_rates_range(symbol, mt5_timeframe, cursor, chunk_end)
        if rates is None:
            error = mt5.last_error()
            if error and error[0] == -2 and chunk_end - cursor > timedelta(days=2):
                # Let the caller see a precise failure instead of silently dropping data.
                raise RuntimeError(f"copy_rates_range invalid params for {symbol} chunk {cursor.date()} -> {chunk_end.date()}")
            raise RuntimeError(f"copy_rates_range failed for {symbol} chunk {cursor.date()} -> {chunk_end.date()}: {error}")
        for rate in rates:
            rows_by_time[int(rate["time"])] = rate
        if chunk_end >= end:
            break
        cursor = chunk_end - overlap
    return [rows_by_time[key] for key in sorted(rows_by_time)]


def import_series(
    conn: sqlite3.Connection,
    symbol: str,
    timeframe: str,
    bars: int,
    offset: int,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    chunk_days: int = 60,
    server_tz: str = "eu-dst",
    fixed_gmt_offset: int = 2,
    broker_server: str = "",
    broker_company: str = "",
    account_login: int = 0,
) -> dict:
    mt5_timeframe, minutes = TIMEFRAMES[timeframe]
    if not mt5.symbol_select(symbol, True):
        raise RuntimeError(f"symbol_select failed for {symbol}")
    symbol_info = mt5.symbol_info(symbol)
    point_size = float(symbol_info.point) if symbol_info is not None and float(symbol_info.point) > 0 else None
    if start_date is not None:
        rates = copy_rates_range_chunked(symbol, mt5_timeframe, start_date, end_date or datetime.now(timezone.utc), chunk_days)
    else:
        rates = mt5.copy_rates_from_pos(symbol, mt5_timeframe, 0, bars + 2)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"copy_rates returned no {symbol} {timeframe} bars: {mt5.last_error()}")

    server_now = int(time.time() + offset)
    current_bar_start = server_now - (server_now % (minutes * 60))
    records = []
    for rate in rates:
        server_ts = int(rate["time"])
        if server_ts >= current_bar_start:
            continue
        spread_points = float(rate["spread"]) if "spread" in (rate.dtype.names or ()) else None
        spread_price = spread_points * point_size if spread_points is not None and point_size else None
        records.append(
            (
                "mt5",
                normalize_symbol_for_storage(symbol),
                symbol,
                timeframe,
                server_epoch_to_utc_iso(server_ts, model=server_tz, fixed_hours=fixed_gmt_offset),
                float(rate["open"]),
                float(rate["high"]),
                float(rate["low"]),
                float(rate["close"]),
                float(rate["real_volume"]),
                float(rate["tick_volume"]),
                spread_points,
                spread_price,
                point_size,
                "observed" if spread_price is not None else "observed-points-unpriced" if spread_points is not None else "unavailable",
                broker_server,
                broker_company,
                int(account_login or 0),
                server_tz,
                "direct-terminal",
            )
        )
    if len(records) < 100:
        raise RuntimeError(f"only {len(records)} closed {symbol} {timeframe} bars returned")

    existing_contexts = {
        tuple(item)
        for item in conn.execute(
            """
            SELECT DISTINCT broker_server,broker_company,account_login,server_timezone_model
            FROM market_bars
            WHERE source='mt5' AND symbol=? AND timeframe=?
              AND (broker_server!='' OR broker_company!='' OR account_login!=0 OR server_timezone_model!='')
            """,
            (symbol, timeframe),
        ).fetchall()
    }
    incoming_context = (broker_server or "", broker_company or "", int(account_login or 0), server_tz or "")
    if existing_contexts and incoming_context not in existing_contexts:
        raise RuntimeError(
            f"context conflict for {symbol} {timeframe}: active account {incoming_context} does not match stored broker/server context {sorted(existing_contexts)[:2]}; "
            "use a separate database/source or audit and re-import the legacy series"
        )

    before = conn.total_changes
    conn.executemany(
        """
        INSERT INTO market_bars(
            source,symbol,source_symbol,timeframe,timestamp,open,high,low,close,volume,tick_volume,
            spread_points,spread_price,point_size,spread_provenance,
            broker_server,broker_company,account_login,server_timezone_model,import_batch
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(source,symbol,timeframe,timestamp) DO UPDATE SET
            spread_points=COALESCE(excluded.spread_points,market_bars.spread_points),
            spread_price=COALESCE(excluded.spread_price,market_bars.spread_price),
            point_size=COALESCE(excluded.point_size,market_bars.point_size),
            spread_provenance=CASE
                WHEN excluded.spread_points IS NOT NULL OR excluded.spread_price IS NOT NULL THEN excluded.spread_provenance
                ELSE market_bars.spread_provenance
            END,
            broker_server=COALESCE(NULLIF(excluded.broker_server,''),market_bars.broker_server),
            broker_company=COALESCE(NULLIF(excluded.broker_company,''),market_bars.broker_company),
            account_login=COALESCE(NULLIF(excluded.account_login,0),market_bars.account_login),
            server_timezone_model=COALESCE(NULLIF(excluded.server_timezone_model,''),market_bars.server_timezone_model),
            import_batch=COALESCE(NULLIF(excluded.import_batch,''),market_bars.import_batch)
        """,
        records,
    )
    inserted = conn.total_changes - before
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "received": len(rates),
        "closed_rows": len(records),
        "inserted": inserted,
        "first_timestamp": records[0][4],
        "last_timestamp": records[-1][4],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", default="XAUUSD")
    parser.add_argument("--timeframes", default="M15,H1")
    parser.add_argument("--bars", type=int, default=5000)
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--terminal", default=TERMINAL)
    parser.add_argument("--server-gmt-offset-hours", type=int, default=None, help="override auto-detected current offset; implies --server-tz fixed")
    parser.add_argument("--server-tz", choices=["eu-dst", "us-dst", "fixed"], default="eu-dst", help="broker server DST model for historical UTC conversion; XAUUSD on MetaQuotes-Demo empirically follows EU server DST")
    parser.add_argument("--fixed-gmt-offset", type=int, default=2, help="fixed server GMT offset when --server-tz=fixed")
    parser.add_argument("--start-date", default="", help="YYYY-MM-DD; use chunked range import instead of only recent bars")
    parser.add_argument("--end-date", default="", help="YYYY-MM-DD; default is now")
    parser.add_argument("--chunk-days", type=int, default=60, help="days per copy_rates_range request in range mode")
    args = parser.parse_args()

    if args.bars < 200 or args.bars > 100000:
        sys.exit("FAIL: --bars must be between 200 and 100000")
    symbols = []
    for item in args.symbols.split(","):
        item = item.strip()
        if not item:
            continue
        # Ticker-style names are normalized; names with spaces/punctuation
        # (e.g. "Volatility 75 Index") must keep their exact broker case.
        symbols.append(item.upper() if item.isalnum() else item)
    timeframes = [item.strip().upper() for item in args.timeframes.split(",") if item.strip()]
    unknown = [item for item in timeframes if item not in TIMEFRAMES]
    if not symbols or not timeframes or unknown:
        sys.exit(f"FAIL: invalid symbols/timeframes; unsupported timeframes: {unknown}")

    if not mt5.initialize(path=args.terminal):
        sys.exit(f"FAIL: MetaTrader5 initialize failed: {mt5.last_error()}")
    try:
        account = mt5.account_info()
        if account is None:
            sys.exit(f"FAIL: no MT5 account is logged in: {mt5.last_error()}")
        fixed_gmt_offset = args.fixed_gmt_offset
        server_tz = args.server_tz
        if args.server_gmt_offset_hours is not None:
            fixed_gmt_offset = args.server_gmt_offset_hours
            server_tz = "fixed"
        offset = fixed_gmt_offset * 3600 if server_tz == "fixed" else infer_server_offset(symbols[0])
        if server_tz == "eu-dst" and all(classify_symbol(symbol) is not None for symbol in symbols):
            # 24/7 synthetic feeds have no session clock to model; hold the
            # inferred current offset fixed instead of applying a DST calendar.
            server_tz = "fixed"
            fixed_gmt_offset = offset // 3600
            print("note: synthetic symbols detected; using fixed inferred GMT offset for historical UTC conversion")
        start_date = parse_utc_date(args.start_date) if args.start_date else None
        end_date = parse_utc_date(args.end_date) if args.end_date else None
        if args.chunk_days < 1 or args.chunk_days > 366:
            sys.exit("FAIL: --chunk-days must be between 1 and 366")
        conn = sqlite3.connect(args.db)
        try:
            ensure_market_bar_spread_columns(conn)
            results = []
            for symbol in symbols:
                for timeframe in timeframes:
                    results.append(import_series(
                        conn, symbol, timeframe, args.bars, offset, start_date, end_date, args.chunk_days,
                        server_tz, fixed_gmt_offset,
                        broker_server=str(getattr(account, "server", "") or ""),
                        broker_company=str(getattr(account, "company", "") or ""),
                        account_login=int(getattr(account, "login", 0) or 0),
                    ))
            conn.commit()
        finally:
            conn.close()
    finally:
        mt5.shutdown()

    print(f"account={account.login} server={account.server} current_gmt_offset={offset // 3600:+d}h historical_tz_model={server_tz}")
    for item in results:
        print(
            f"{item['symbol']} {item['timeframe']}: inserted {item['inserted']} of {item['closed_rows']} closed rows "
            f"({item['first_timestamp']} -> {item['last_timestamp']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
