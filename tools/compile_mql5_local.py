#!/usr/bin/env python3
"""Compile project MQL5 sources and install clean .ex5 outputs into the active MT5 terminal.

Sources live in ./mql5. Compilation uses a temporary include tree made from the
terminal's standard library plus ./mql5/Include. A compiled file is copied into
the active terminal only when MetaEditor reports exactly 0 errors and 0 warnings.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PROJECT_ROOT / "mql5"
DEFAULT_MQL5_ROOT = Path(r"C:\Program Files\MetaTrader 5\MQL5")
DEFAULT_METAEDITOR = Path(r"C:\Program Files\MetaTrader 5\MetaEditor64.exe")
RESULT_RE = re.compile(r"Result:\s*(\d+)\s+errors?,\s*(\d+)\s+warnings?", re.I)
ISSUE_RE = re.compile(r":\s*(?:error|warning)\s+\d+:", re.I)
VALID_CATEGORIES = {"Experts", "Indicators", "Scripts", "Services"}


def read_log(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8", errors="replace")


def copy_include_tree(active_root: Path, work: Path) -> Path:
    merged_mql5 = work / "MQL5"
    standard_include = active_root / "Include"
    if not (standard_include / "Trade" / "Trade.mqh").is_file():
        raise RuntimeError(f"standard MQL5 include tree not found: {standard_include}")
    shutil.copytree(standard_include, merged_mql5 / "Include")
    project_include = SOURCE_ROOT / "Include"
    if project_include.is_dir():
        shutil.copytree(project_include, merged_mql5 / "Include", dirs_exist_ok=True)
    return merged_mql5


def compile_one(metaeditor: Path, source: Path, include_root: Path, log_path: Path) -> tuple[int, int, list[str], str]:
    command = f'"{metaeditor}" /compile:"{source}" /log:"{log_path}" /inc:"{include_root}"'
    subprocess.run(command, capture_output=True, timeout=300)
    if not log_path.is_file():
        return 1, 0, ["MetaEditor produced no compilation log"], ""
    text = read_log(log_path)
    match = RESULT_RE.search(text)
    issues = [line.strip() for line in text.splitlines() if ISSUE_RE.search(line)]
    if not match:
        return 1, 0, issues or ["no 'Result:' line in compilation log"], text
    return int(match.group(1)), int(match.group(2)), issues, text


def resolve_sources(values: list[str]) -> list[Path]:
    if not values:
        return sorted(SOURCE_ROOT.rglob("*.mq5"))
    sources: list[Path] = []
    for value in values:
        path = Path(value)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        sources.append(path.resolve())
    return sources


def validate_source(source: Path) -> Path:
    if not source.is_file():
        raise RuntimeError(f"source file not found: {source}")
    if source.suffix.lower() != ".mq5":
        raise RuntimeError(f"not a .mq5 source file: {source}")
    if not source.is_relative_to(SOURCE_ROOT):
        raise RuntimeError(f"source must be inside {SOURCE_ROOT}: {source}")
    relative = source.relative_to(SOURCE_ROOT)
    if len(relative.parts) < 2 or relative.parts[0] not in VALID_CATEGORIES:
        raise RuntimeError(
            f"source must be under one of {sorted(VALID_CATEGORIES)} in {SOURCE_ROOT}: {source}"
        )
    return relative


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", help=".mq5 files under ./mql5 (default: all project .mq5 files)")
    parser.add_argument("--metaeditor", default=os.environ.get("METAEDITOR", str(DEFAULT_METAEDITOR)))
    parser.add_argument("--mql5-root", default=os.environ.get("MT5_MQL5_ROOT", str(DEFAULT_MQL5_ROOT)))
    parser.add_argument("--no-install", action="store_true", help="compile only; do not copy .ex5 into the terminal")
    args = parser.parse_args()

    if os.name != "nt":
        print("FAIL: MetaEditor compilation requires Windows")
        return 1

    metaeditor = Path(args.metaeditor)
    active_root = Path(args.mql5_root)
    if not metaeditor.is_file():
        print(f"FAIL: MetaEditor not found: {metaeditor}")
        return 1
    if not active_root.is_dir():
        print(f"FAIL: active MT5 MQL5 root not found: {active_root}")
        return 1

    try:
        sources = resolve_sources(args.files)
        if not sources:
            print(f"FAIL: no .mq5 files found under {SOURCE_ROOT}")
            return 1
        relatives = [validate_source(source) for source in sources]
    except RuntimeError as exc:
        print(f"FAIL: {exc}")
        return 1

    work = Path(tempfile.mkdtemp(prefix="moneymore-mql5-"))
    try:
        try:
            include_root = copy_include_tree(active_root, work)
        except RuntimeError as exc:
            print(f"FAIL: {exc}")
            return 1

        print(f"MetaEditor: {metaeditor}")
        print(f"Terminal MQL5: {active_root}")
        failures = 0
        installed: list[Path] = []

        for source, relative in zip(sources, relatives):
            log_path = source.with_suffix(".log")
            log_path.unlink(missing_ok=True)
            errors, warnings, issues, _text = compile_one(metaeditor, source, include_root, log_path)
            status = "OK  " if errors == 0 and warnings == 0 else "FAIL"
            print(f"{status} {relative}: {errors} errors, {warnings} warnings")
            for issue in issues:
                print(f"     {issue}")
            if errors or warnings:
                failures += 1
                continue

            compiled = source.with_suffix(".ex5")
            if not compiled.is_file():
                print(f"FAIL {relative}: expected compiled file was not produced: {compiled}")
                failures += 1
                continue
            if not args.no_install:
                destination = active_root / relative.with_suffix(".ex5")
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(compiled, destination)
                installed.append(destination)
                print(f"     installed: {destination}")

        if failures:
            print(f"\nFAIL: {failures} file(s) had errors, warnings, or missing output")
            return 1
        action = "compiled" if args.no_install else "compiled and installed"
        print(f"\nOK: {len(sources)} file(s) {action} with 0 errors, 0 warnings")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
