"""Run the read-only MoneyMoreExportBars script in the local MT5 terminal.

Usage:
    python tools/compile_mql5_local.py mql5/Scripts/MoneyMore/MoneyMoreExportBars.mq5
    python tools/run_mt5_bar_export.py --symbols XAUUSD,EURUSD --timeframes M5,M15,H1 --max-bars 250000

The terminal must be closed first. The script exports closed broker bars into
MQL5\\Files; this wrapper copies the manifest and CSV files into tester_runs/bar_export/.
It places no orders.
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TERMINAL_ROOT = Path(r"C:\Program Files\MetaTrader 5")
FILES_ROOT = TERMINAL_ROOT / "MQL5" / "Files"
PREFIX = "MoneyMore_bars"
SESSIONS_FILE_NAME = "MoneyMore_symbol_sessions.csv"
SCRIPT_EX5 = TERMINAL_ROOT / "MQL5" / "Scripts" / "MoneyMore" / "MoneyMoreExportBars.ex5"


def terminal_running() -> bool:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq terminal64.exe"], capture_output=True, text=True)
    return "terminal64.exe" in out.stdout.lower()


def manifest_complete(path: Path) -> bool:
    try:
        text = path.read_text(encoding="latin-1", errors="replace")
    except (OSError, PermissionError):
        return False
    return "DONE|" in text or "STOPPED|" in text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="XAUUSD", help="chart symbol used to start the script")
    parser.add_argument("--symbols", default="XAUUSD,EURUSD", help="exact broker symbols to export")
    parser.add_argument("--timeframes", default="M5,M15,H1", help="comma-separated native MT5 timeframes")
    parser.add_argument("--max-bars", type=int, default=250000, help="maximum recent closed bars per series")
    parser.add_argument("--server-tz", choices=["us-dst", "eu-dst", "fixed"], default="us-dst", help="broker server DST model used for exported UTC estimates")
    parser.add_argument("--fixed-gmt-offset", type=int, default=2, help="fixed server GMT offset when --server-tz=fixed")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--out", default="tester_runs/bar_export")
    args = parser.parse_args()

    if args.max_bars < 100 or args.max_bars > 1_000_000:
        sys.exit("FAIL: --max-bars must be between 100 and 1,000,000")
    if terminal_running():
        sys.exit("FAIL: terminal64.exe is running; close MetaTrader 5 first")
    if not SCRIPT_EX5.exists():
        sys.exit("FAIL: compile MoneyMoreExportBars.mq5 first with tools/compile_mql5_local.py")

    manifest = FILES_ROOT / f"{PREFIX}_manifest.txt"
    manifest.unlink(missing_ok=True)
    preset = TERMINAL_ROOT / "MQL5" / "Presets" / "MoneyMoreExportBars.set"
    preset.parent.mkdir(parents=True, exist_ok=True)
    server_tz_value = {"us-dst": 0, "eu-dst": 1, "fixed": 2}[args.server_tz]
    preset.write_text(
        f"InpSymbols={args.symbols}\n"
        f"InpTimeframes={args.timeframes}\n"
        f"InpMaxBars={args.max_bars}\n"
        f"InpServerTz={server_tz_value}\n"
        f"InpFixedGmtOffset={args.fixed_gmt_offset}\n",
        encoding="utf-16",
    )
    ini = Path(tempfile.mkdtemp(prefix="mm_bars_")) / "bar_export.ini"
    ini.write_text(
        "[StartUp]\n"
        "Script=MoneyMore\\MoneyMoreExportBars\n"
        f"Symbol={args.symbol}\n"
        "Period=H1\n"
        "ScriptParameters=MoneyMoreExportBars.set\n",
        encoding="utf-16",
    )
    process = subprocess.Popen([str(TERMINAL_ROOT / "terminal64.exe"), f"/config:{ini}"])
    started = time.time()
    finished = False
    try:
        while time.time() - started < args.timeout and process.poll() is None:
            if manifest_complete(manifest):
                finished = True
                break
            time.sleep(3)
    finally:
        subprocess.run(["taskkill", "/PID", str(process.pid)], capture_output=True)
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/PID", str(process.pid)], capture_output=True)
            process.wait(timeout=30)

    if not manifest.exists():
        sys.exit("FAIL: the export script produced no manifest; check the terminal Experts journal")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    for path in FILES_ROOT.glob(f"{PREFIX}_*.csv"):
        target = out_dir / path.name
        shutil.copy2(path, target)
        copied.append(target.name)
    sessions = FILES_ROOT / SESSIONS_FILE_NAME
    if sessions.is_file():
        target = out_dir / sessions.name
        shutil.copy2(sessions, target)
        copied.append(target.name)
    manifest_target = out_dir / manifest.name
    shutil.copy2(manifest, manifest_target)
    print(f"{'OK' if finished else 'PARTIAL (timed out)'}: {len(copied)} csv files + manifest -> {out_dir} in {time.time() - started:.0f}s")
    return 0 if finished else 1


if __name__ == "__main__":
    raise SystemExit(main())
