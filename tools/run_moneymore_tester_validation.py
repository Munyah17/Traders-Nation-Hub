"""Run one controlled MoneyMore Strategy Tester validation with unique telemetry.

The run uses the vendored MT5 tester runner, enables tester execution telemetry for
this run only, copies the telemetry CSV out of the tester-agent Files directory,
imports the evidence immutably, and writes simulator_validation.json. It places no
live/demo orders. terminal64.exe must be closed before running.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNNER = PROJECT_ROOT / "tools" / "mq5skills" / "tools" / "run_mt5_tester.py"
EA_SOURCE = PROJECT_ROOT / "mql5" / "Experts" / "MoneyMore" / "MoneyMoreAutonomousEA.mq5"
TERMINAL_ROOT = Path(r"C:\Program Files\MetaTrader 5")
TESTER_ROOT = TERMINAL_ROOT / "Tester"
REPORT_NAME = "SkillKitTester_MoneyMoreAutonomousEA.htm"

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.app.db import init_db  # noqa: E402
from backend.app.services.tester_evidence import import_tester_report, validate_tester_run  # noqa: E402


def safe_token(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "run"


def newest_telemetry_copy(telemetry_name: str, out_dir: Path) -> Path | None:
    candidates = sorted(
        TESTER_ROOT.glob(f"Agent-*/MQL5/Files/{telemetry_name}"),
        key=lambda path: path.stat().st_mtime if path.is_file() else 0,
    )
    candidates = [path for path in candidates if path.is_file()]
    if not candidates:
        return None
    target = out_dir / telemetry_name
    shutil.copy2(candidates[-1], target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--period", default="M15")
    parser.add_argument("--from", dest="date_from", required=True, help="YYYY.MM.DD")
    parser.add_argument("--to", dest="date_to", required=True, help="YYYY.MM.DD")
    parser.add_argument("--model", type=int, default=4, choices=[0, 1, 2, 4])
    parser.add_argument("--deposit", type=float, default=10000)
    parser.add_argument("--currency", default="USD")
    parser.add_argument("--leverage", default="1:100")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--out", default="", help="output directory; default tester_runs/v3_validate_<timestamp>")
    parser.add_argument("--set", dest="overrides", action="append", default=[], help="additional EA input override NAME=VALUE")
    parser.add_argument("--server-tz", choices=["eu-dst", "us-dst", "fixed"], default="eu-dst")
    parser.add_argument("--min-matched", type=int, default=10)
    args = parser.parse_args()

    if args.model != 4:
        print("FAIL: controlled validation requires --model 4 (every tick based on real ticks)")
        return 2
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = Path(args.out) if args.out else PROJECT_ROOT / "tester_runs" / f"v3_validate_{safe_token(args.symbol)}_{args.period}_{stamp}"
    if not out_dir.is_absolute():
        out_dir = PROJECT_ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    telemetry_name = f"MoneyMore_execution_{safe_token(out_dir.name)}.csv"

    command = [
        sys.executable,
        str(RUNNER),
        str(EA_SOURCE),
        "--symbol", args.symbol,
        "--period", args.period.upper(),
        "--from", args.date_from,
        "--to", args.date_to,
        "--model", str(args.model),
        "--deposit", f"{args.deposit:g}",
        "--currency", args.currency,
        "--leverage", args.leverage,
        "--timeout", str(args.timeout),
        "--out", str(out_dir),
    ]
    default_inputs = {
        "InpUseControlFile": "false",
        "InpEnableTrading": "true",
        "InpWriteExecutionTelemetry": "true",
        "InpWriteTesterExecutionTelemetry": "true",
        "InpExecutionFile": telemetry_name,
    }
    # Keep deterministic ordering while allowing user overrides to win in the vendored runner.
    for override in args.overrides:
        if "=" not in override:
            print(f"FAIL: input override must use NAME=VALUE: {override}")
            return 2
        key, value = override.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            print(f"FAIL: empty input name in override: {override}")
            return 2
        default_inputs[key] = value
        if key == "InpExecutionFile" and value:
            telemetry_name = value
    merged_inputs = [f"{key}={value}" for key, value in default_inputs.items()]
    for item in merged_inputs:
        command.extend(["--set", item])

    print(f"Running controlled tester validation; report directory: {out_dir}")
    started = time.time()
    completed = subprocess.run(command, cwd=PROJECT_ROOT)
    if completed.returncode != 0:
        print(f"FAIL: tester runner exited with {completed.returncode}; evidence was not imported")
        return completed.returncode

    report = out_dir / REPORT_NAME
    if not report.is_file():
        print(f"FAIL: expected tester report was not produced: {report}")
        return 1
    telemetry_copy = newest_telemetry_copy(telemetry_name, out_dir)
    if telemetry_copy is None:
        print("WARNING: no run-scoped execution telemetry file was produced; importing report without telemetry")

    init_db()
    imported = import_tester_report(
        report,
        telemetry_path=telemetry_copy,
        server_tz_model=args.server_tz,
        run_metadata={
            "model": args.model,
            "controlled_validation": True,
            "runner_elapsed_seconds": round(time.time() - started, 3),
            "run_scoped_telemetry_file": telemetry_name,
        },
    )
    validation = validate_tester_run(
        imported["run_id"],
        server_tz_model=args.server_tz,
        min_matched=max(1, args.min_matched),
    )
    payload = {
        "out_dir": str(out_dir),
        "report": str(report),
        "telemetry": str(telemetry_copy) if telemetry_copy else "",
        "import": imported,
        "validation": validation,
    }
    validation_path = out_dir / "simulator_validation.json"
    validation_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps({
        "out_dir": str(out_dir),
        "run_id": imported["run_id"],
        "duplicate": imported.get("duplicate"),
        "paired_trips": imported.get("paired_trips"),
        "matched_trips": validation.get("matched_trips"),
        "validation_state": validation.get("validation_state"),
        "validation_report": str(validation_path),
        "telemetry_available": bool((validation.get("telemetry") or {}).get("available")),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
