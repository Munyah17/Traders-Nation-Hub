"""Safely repopulate broker bars and report resulting spread coverage.

Workflow:
1. Run the read-only MoneyMoreExportBars terminal script through the existing wrapper.
2. Import the exported CSVs through the additive `mt5` importer.
3. Print spread provenance coverage and conservative fallback candidates.

The import preserves existing OHLCV rows and only fills missing spread/broker-context
metadata through the guarded upsert in `upsert_market_bars_detailed`. It does not
delete bars, rewrite history, place orders, or change EA/dashboard control state.
The terminal must be closed before the export step.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXPORT_RUNNER = PROJECT_ROOT / "tools" / "run_mt5_bar_export.py"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="XAUUSD", help="chart symbol used to start the export script")
    parser.add_argument("--symbols", default="XAUUSD", help="exact broker symbols to export")
    parser.add_argument("--timeframes", default="M5,M15", help="comma-separated native MT5 timeframes")
    parser.add_argument("--max-bars", type=int, default=250000)
    parser.add_argument("--server-tz", choices=["us-dst", "eu-dst", "fixed"], default="eu-dst")
    parser.add_argument("--fixed-gmt-offset", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--out", default="tester_runs/bar_export")
    parser.add_argument("--export-only", action="store_true", help="export CSVs but do not import them into the local database")
    args = parser.parse_args()

    command = [
        sys.executable,
        str(EXPORT_RUNNER),
        "--symbol", args.symbol,
        "--symbols", args.symbols,
        "--timeframes", args.timeframes,
        "--max-bars", str(args.max_bars),
        "--server-tz", args.server_tz,
        "--fixed-gmt-offset", str(args.fixed_gmt_offset),
        "--timeout", str(args.timeout),
        "--out", args.out,
    ]
    print("Running read-only broker bar export...")
    completed = subprocess.run(command, cwd=PROJECT_ROOT, text=True)
    if completed.returncode != 0:
        print("FAIL: broker bar export did not complete cleanly; no import was attempted")
        return completed.returncode
    if args.export_only:
        print("OK: export completed; import skipped by --export-only")
        return 0

    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from backend.app.services.mt5_bars import import_mt5_bars
    from backend.app.services.spread_quality import build_spread_quality_report
    from backend.app.services.symbol_sessions import import_symbol_sessions

    print("Importing exported broker bars with additive spread/context preservation...")
    imported = import_mt5_bars(PROJECT_ROOT / args.out)
    try:
        sessions_imported = import_symbol_sessions(PROJECT_ROOT / args.out)
    except FileNotFoundError as exc:
        sessions_imported = {"imported_files": 0, "warning": str(exc)}
    quality = build_spread_quality_report()
    payload = {
        "import": imported,
        "symbol_sessions": sessions_imported,
        "spread_totals": quality.get("totals") or {},
        "series": quality.get("series") or [],
        "recommended_actions": quality.get("recommended_actions") or [],
        "boundary": "additive broker-bar repopulation only; no orders, no control changes, no destructive migration",
    }
    print(json.dumps(payload, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
