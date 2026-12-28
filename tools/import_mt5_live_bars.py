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
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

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


def iso_utc(server_epoch: int, server_offset_seconds: int) -> str:
    utc_epoch = int(server_epoch) - int(server_offset_seconds)
    return datetime.fromtimestamp(utc_epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def infer_server_offset(symbol: str) -> int:
    tick = mt5.symbol_info_tick(symbol)
    if tick is None or int(tick.time) <= 0:
        raise RuntimeError(f"cannot infer server time offset: no live tick for {symbol}")
    offset_hours = round((int(tick.time) - time.time()) / 3600.0)
    if offset_hours < -12 or offset_hours > 14:
        raise RuntimeError(f"implausible inferred server GMT offset: {offset_hours:+d}h")
    return int(offset_hours * 3600)


def import_series(conn: sqlite3.Connection, symbol: str, timeframe: str, bars: int, offset: int) -> dict:
    mt5_timeframe, minutes = TIMEFRAMES[timeframe]
    if not mt5.symbol_select(symbol, True):
        raise RuntimeError(f"symbol_select failed for {symbol}")
    rates = mt5.copy_rates_from_pos(symbol, mt5_timeframe, 0, bars + 2)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"copy_rates_from_pos returned no {symbol} {timeframe} bars: {mt5.last_error()}")

    server_now = int(time.time() + offset)
    current_bar_start = server_now - (server_now % (minutes * 60))
    records = []
    for rate in rates:
        server_ts = int(rate["time"])
        if server_ts >= current_bar_start:
            continue
        records.append(
            (
                "mt5",
                symbol.upper(),
                symbol,
                timeframe,
                iso_utc(server_ts, offset),
                float(rate["open"]),
                float(rate["high"]),
                float(rate["low"]),
                float(rate["close"]),
                float(rate["real_volume"]),
                float(rate["tick_volume"]),
            )
        )
    if len(records) < 100:
        raise RuntimeError(f"only {len(records)} closed {symbol} {timeframe} bars returned")

    before = conn.total_changes
    conn.executemany(
        """
        INSERT OR IGNORE INTO market_bars(
            source,symbol,source_symbol,timeframe,timestamp,open,high,low,close,volume,tick_volume
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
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
    parser.add_argument("--server-gmt-offset-hours", type=int, default=None, help="override auto-detected offset")
    args = parser.parse_args()

    if args.bars < 200 or args.bars > 100000:
        sys.exit("FAIL: --bars must be between 200 and 100000")
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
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
        offset = args.server_gmt_offset_hours * 3600 if args.server_gmt_offset_hours is not None else infer_server_offset(symbols[0])
        conn = sqlite3.connect(args.db)
        try:
            results = []
            for symbol in symbols:
                for timeframe in timeframes:
                    results.append(import_series(conn, symbol, timeframe, args.bars, offset))
            conn.commit()
        finally:
            conn.close()
    finally:
        mt5.shutdown()

    print(f"account={account.login} server={account.server} server_gmt_offset={offset // 3600:+d}h")
    for item in results:
        print(
            f"{item['symbol']} {item['timeframe']}: inserted {item['inserted']} of {item['closed_rows']} closed rows "
            f"({item['first_timestamp']} -> {item['last_timestamp']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
