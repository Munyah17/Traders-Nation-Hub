"""Correct timestamps imported by the first fixed-offset direct MT5 importer.

The initial tools/import_mt5_live_bars.py applied the current winter GMT+2
offset to every historical bar. MetaQuotes-Demo XAUUSD evidence indicates an
EU-DST server clock, so summer rows were stored one hour late in UTC. This
script reconstructs server time from the known fixed-offset import and rewrites
those rows with per-bar DST-aware UTC timestamps.

Dry-run by default; use --apply after reviewing the counts. A consistent SQLite
backup is written next to the database before any update.
"""
import argparse
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from mt5_server_time import server_epoch_to_utc_iso

DEFAULT_DB = Path(__file__).resolve().parents[1] / "backend" / "data" / "moneymore.db"
SETTING_KEY = "mt5_direct_import_dst_corrected_v1"


def parse_utc_iso(value: str) -> int:
    return int(datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def backup_database(db_path: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = db_path.with_name(f"{db_path.stem}.pre-dst-correction-{stamp}{db_path.suffix}")
    source = sqlite3.connect(db_path)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--symbols", default="XAUUSD")
    parser.add_argument("--timeframes", default="M15,H1")
    parser.add_argument("--server-tz", choices=["eu-dst", "us-dst"], default="eu-dst")
    parser.add_argument("--assume-fixed-offset-hours", type=int, default=2)
    parser.add_argument("--apply", action="store_true", help="rewrite timestamps; without this flag the script is a dry-run")
    args = parser.parse_args()

    db_path = Path(args.db)
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    timeframes = [item.strip().upper() for item in args.timeframes.split(",") if item.strip()]
    if not db_path.exists():
        raise SystemExit(f"FAIL: database not found: {db_path}")

    conn = sqlite3.connect(db_path, timeout=30)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        already = conn.execute("SELECT value FROM settings WHERE key=?", (SETTING_KEY,)).fetchone()
        if already:
            print(f"already applied: {already[0]}")
            return 0
        marks = ",".join("?" for _ in symbols)
        tf_marks = ",".join("?" for _ in timeframes)
        rows = conn.execute(
            f"SELECT id,timestamp,symbol,timeframe FROM market_bars WHERE source='mt5' AND symbol IN ({marks}) AND timeframe IN ({tf_marks}) ORDER BY id",
            (*symbols, *timeframes),
        ).fetchall()
        changes = []
        by_year = Counter()
        for row_id, timestamp, symbol, timeframe in rows:
            try:
                stored_epoch = parse_utc_iso(timestamp)
            except ValueError:
                continue
            server_epoch = stored_epoch + args.assume_fixed_offset_hours * 3600
            corrected = server_epoch_to_utc_iso(server_epoch, model=args.server_tz)
            if corrected != timestamp:
                changes.append((row_id, timestamp, corrected))
                by_year[corrected[:4]] += 1
        print(f"scanned={len(rows)} requiring_correction={len(changes)} by_year={dict(sorted(by_year.items()))}")
        if not args.apply:
            print("dry-run only; pass --apply to rewrite timestamps")
            return 0
        if not changes:
            conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (SETTING_KEY, json.dumps({"changed": 0, "reason": "no differing rows"})))
            conn.commit()
            print("no differing rows; correction marked complete")
            return 0

        backup = backup_database(db_path)
        print(f"backup={backup}")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executemany("UPDATE market_bars SET timestamp=? WHERE id=?", [(f"__dst_correcting_{row_id}", row_id) for row_id, _, _ in changes])
            conn.executemany("UPDATE market_bars SET timestamp=? WHERE id=?", [(corrected, row_id) for row_id, _, corrected in changes])
            conn.execute(
                "INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                (SETTING_KEY, json.dumps({"changed": len(changes), "server_tz": args.server_tz, "assumed_fixed_offset_hours": args.assume_fixed_offset_hours, "backup": str(backup)})),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        print(f"corrected={len(changes)}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
