"""Run the read-only MoneyMoreDataAudit script inside the local MT5 terminal.

Usage:
    python tools/compile_mql5_local.py mql5/Scripts/MoneyMore/MoneyMoreDataAudit.mq5
    python tools/run_mt5_data_audit.py [--symbols XAUUSD,EURUSD] [--bar-years 21] [--timeout 3600]

The terminal must be closed first (a running terminal ignores /config). The script
audits every Market Watch symbol of the account the terminal is logged in to, writes
MQL5\\Files\\MoneyMore_data_audit.txt, and this wrapper copies it to
tester_runs/data_audit/. "Max bars in chart" is raised for the run and restored
afterwards, because it caps how much history CopyRates can return.
"""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TERMINAL_ROOT = Path(r"C:\Program Files\MetaTrader 5")
OUTPUT_NAME = "MoneyMore_data_audit.txt"
AUDIT_MAX_BARS = 100_000_000


def terminal_running() -> bool:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq terminal64.exe"], capture_output=True, text=True)
    return "terminal64.exe" in out.stdout.lower()


def set_max_bars(common_ini: Path, value: int) -> int | None:
    raw = common_ini.read_bytes()
    encoding = "utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    text = raw.decode(encoding)
    match = re.search(r"^MaxBars=(\d+)", text, flags=re.M)
    if not match:
        return None
    previous = int(match.group(1))
    text = text[: match.start()] + f"MaxBars={value}" + text[match.end():]
    common_ini.write_bytes(text.encode("utf-16") if encoding == "utf-16" else text.encode("utf-8"))
    return previous


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="XAUUSD", help="chart symbol the script is attached to")
    ap.add_argument("--symbols", default="", help="comma-separated symbols (default: every Market Watch symbol)")
    ap.add_argument("--bar-years", type=int, default=21, help="years of bar history to request")
    ap.add_argument("--bar-days", type=int, default=0, help="days of bar history instead of --bar-years (0 = use years)")
    ap.add_argument("--tick-years", type=int, default=21, help="years back to sample real ticks")
    ap.add_argument("--no-earliest-tick", action="store_true", help="skip the earliest-tick probe, which downloads the full tick history")
    ap.add_argument("--catalog", action="store_true", help="also list every symbol the server offers")
    ap.add_argument("--min-free-gb", type=float, default=5.0, help="stop when the terminal drive has less free space than this")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--out", default="tester_runs/data_audit")
    args = ap.parse_args()

    if terminal_running():
        sys.exit("FAIL: terminal64.exe is running; close MetaTrader 5 first")
    min_free = int(args.min_free_gb * 1024**3)
    if shutil.disk_usage(TERMINAL_ROOT).free < min_free:
        sys.exit(f"FAIL: less than {args.min_free_gb} GB free on the terminal drive; history download could fill the disk")
    if not (TERMINAL_ROOT / "MQL5" / "Scripts" / "MoneyMore" / "MoneyMoreDataAudit.ex5").exists():
        sys.exit("FAIL: compile the audit script first with tools/compile_mql5_local.py")

    output = TERMINAL_ROOT / "MQL5" / "Files" / OUTPUT_NAME
    output.unlink(missing_ok=True)
    common_ini = TERMINAL_ROOT / "Config" / "common.ini"
    previous_max_bars = set_max_bars(common_ini, AUDIT_MAX_BARS)

    preset = TERMINAL_ROOT / "MQL5" / "Presets" / "MoneyMoreDataAudit.set"
    preset.parent.mkdir(parents=True, exist_ok=True)
    preset.write_text(
        f"InpSymbols={args.symbols}\nInpBarYears={args.bar_years}\nInpBarDays={args.bar_days}\nInpMaxTickYears={args.tick_years}\n"
        f"InpEarliestTick={str(not args.no_earliest_tick).lower()}\nInpCatalog={str(args.catalog).lower()}\n",
        encoding="utf-16",
    )
    ini = Path(tempfile.mkdtemp(prefix="mm_audit_")) / "audit.ini"
    ini.write_text(
        "[StartUp]\n"
        "Script=MoneyMore\\MoneyMoreDataAudit\n"
        f"Symbol={args.symbol}\n"
        "Period=H1\n"
        "ScriptParameters=MoneyMoreDataAudit.set\n",
        encoding="utf-16",
    )
    process = subprocess.Popen([str(TERMINAL_ROOT / "terminal64.exe"), f"/config:{ini}"])
    started = time.time()
    finished = False
    try:
        while time.time() - started < args.timeout and process.poll() is None:
            try:
                if output.exists() and "DONE|" in output.read_text(encoding="latin-1", errors="replace"):
                    finished = True
                    break
            except PermissionError:
                pass
            if shutil.disk_usage(TERMINAL_ROOT).free < min_free:
                print(f"STOPPING: less than {args.min_free_gb} GB free on the terminal drive")
                break
            time.sleep(5)
    finally:
        subprocess.run(["taskkill", "/PID", str(process.pid)], capture_output=True)
        try:
            process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/F", "/PID", str(process.pid)], capture_output=True)
            process.wait(timeout=30)
        if previous_max_bars is not None:
            set_max_bars(common_ini, previous_max_bars)

    if not output.exists():
        sys.exit("FAIL: the audit script produced no output; check the terminal's Experts journal")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / OUTPUT_NAME
    shutil.copy2(output, target)
    lines = target.read_text(encoding="latin-1", errors="replace").count("\n")
    print(f"{'OK' if finished else 'PARTIAL (timed out)'}: {lines} rows -> {target} in {time.time() - started:.0f}s")
    return 0 if finished else 1


if __name__ == "__main__":
    raise SystemExit(main())
