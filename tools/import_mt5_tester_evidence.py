"""Import a Strategy Tester report plus optional execution telemetry as evidence.

This is read-only with respect to MetaTrader: it does not run the tester, place
orders, or change control state. Use run_moneymore_tester_validation.py when a new
controlled real-tick run is required.
"""

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.db import init_db  # noqa: E402
from backend.app.services.tester_evidence import import_tester_report, validate_tester_run  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report", help="Strategy Tester HTML report")
    parser.add_argument("--telemetry", default="", help="per-run MoneyMore execution telemetry CSV")
    parser.add_argument("--server-tz", choices=["eu-dst", "us-dst", "fixed"], default="eu-dst")
    parser.add_argument("--min-matched", type=int, default=10)
    parser.add_argument("--no-validate", action="store_true", help="import without running simulator validation")
    args = parser.parse_args()

    init_db()
    imported = import_tester_report(
        args.report,
        telemetry_path=args.telemetry or None,
        server_tz_model=args.server_tz,
    )
    payload = {"import": imported}
    if not args.no_validate:
        payload["validation"] = validate_tester_run(
            imported["run_id"],
            server_tz_model=args.server_tz,
            min_matched=max(1, args.min_matched),
        )
    print(json.dumps(payload, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
