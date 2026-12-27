"""Import and summarize read-only MT5 broker data audits.

The MQL5 audit script emits pipe-delimited rows. This module stores the raw,
structured rows once per file fingerprint and derives the broker/cost facts that
matter before trusting tight-stop or scalp research: history depth, spread
quality, sessions, contract constraints, server-time behavior, and observed
commission.
"""

import hashlib
import json
from contextlib import closing
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from ..config import PROJECT_ROOT
from ..db import connect, row, rows
from .trade_analytics import trades_file_path

AUDIT_FILE_NAME = "MoneyMore_data_audit.txt"
MAX_AUTO_IMPORT_BYTES = 100 * 1024 * 1024


def parse_kv(payload: str) -> dict:
    fields = {}
    for part in payload.split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        fields[key.strip()] = value.strip()
    return fields


def numeric(value, default=None):
    try:
        if value in (None, ""):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def integer(value, default=0):
    number = numeric(value)
    return int(number) if number is not None else default


def parse_audit_text(text: str) -> list[dict]:
    parsed = []
    for line in text.splitlines():
        line = line.strip("\x00\r\n ")
        if not line:
            continue
        parts = line.split("|", 4)
        if len(parts) != 5:
            continue
        section, symbol, field_a, field_b, payload = parts
        parsed.append({
            "section": section.strip(),
            "symbol": symbol.strip(),
            "field_a": field_a.strip(),
            "field_b": field_b.strip(),
            "fields": parse_kv(payload),
        })
    return parsed


def audit_file_candidates() -> list[Path]:
    candidates = [
        trades_file_path().parent / AUDIT_FILE_NAME,
        PROJECT_ROOT / "tester_runs" / "data_audit" / AUDIT_FILE_NAME,
    ]
    unique = []
    seen = set()
    for candidate in candidates:
        key = str(candidate).lower()
        if key not in seen:
            unique.append(candidate)
            seen.add(key)
    return unique


def newest_audit_file() -> Path | None:
    existing = [path for path in audit_file_candidates() if path.is_file()]
    if not existing:
        return None
    return max(existing, key=lambda path: path.stat().st_mtime)


def fingerprint_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audit_completion(parsed: list[dict]) -> tuple[int, str, dict]:
    terminal = next((item for item in reversed(parsed) if item["section"] in {"DONE", "STOPPED"}), None)
    if not terminal:
        return 0, "partial", {}
    if terminal["section"] == "DONE":
        return 1, "completed", terminal["fields"]
    return 0, "stopped", terminal["fields"]


def insert_audit_run(path: Path, parsed: list[dict], fingerprint: str) -> tuple[int, int, str]:
    account = next((item["fields"] for item in parsed if item["section"] == "ACCOUNT"), {})
    completed, completion_state, terminal_fields = audit_completion(parsed)
    with closing(connect()) as conn:
        with conn:
            cursor = conn.execute(
                """
                INSERT INTO broker_audit_runs(
                    fingerprint,source_path,finished_at,account_server,company,account_currency,
                    leverage,connected,max_bars,row_count,completed,completion_state,account_payload
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    fingerprint,
                    str(path),
                    terminal_fields.get("finished", ""),
                    account.get("server", ""),
                    account.get("company", ""),
                    account.get("currency", ""),
                    integer(account.get("leverage")),
                    integer(account.get("connected")),
                    integer(account.get("max_bars")),
                    len(parsed),
                    completed,
                    completion_state,
                    json.dumps(account),
                ),
            )
            run_id = int(cursor.lastrowid)
            conn.executemany(
                """
                INSERT INTO broker_audit_rows(run_id,section,symbol,field_a,field_b,fields)
                VALUES(?,?,?,?,?,?)
                """,
                [
                    (
                        run_id,
                        item["section"],
                        item["symbol"],
                        item["field_a"],
                        item["field_b"],
                        json.dumps(item["fields"]),
                    )
                    for item in parsed
                ],
            )
    return run_id, completed, completion_state


def import_broker_audit(path: str | Path | None = None, allow_partial: bool = False) -> dict:
    target = Path(path) if path else newest_audit_file()
    if target is None:
        raise FileNotFoundError(
            f"No {AUDIT_FILE_NAME} found. Compile the audit script, close the terminal, then run "
            "python tools/run_mt5_data_audit.py."
        )
    if not target.is_file():
        raise FileNotFoundError(f"audit file does not exist: {target}")
    if target.stat().st_size > MAX_AUTO_IMPORT_BYTES:
        raise ValueError(f"audit file is larger than {MAX_AUTO_IMPORT_BYTES // (1024 * 1024)} MB; archive or split it before import")
    fingerprint = fingerprint_file(target)
    existing = row("SELECT id,imported_at,completed,completion_state FROM broker_audit_runs WHERE fingerprint=?", (fingerprint,))
    if existing:
        return {
            "imported": False,
            "duplicate": True,
            "run_id": existing["id"],
            "imported_at": existing["imported_at"],
            "source_path": str(target),
            "completed": bool(existing.get("completed")),
            "completion_state": existing.get("completion_state") or "unknown",
            "message": "This audit file was already imported.",
        }
    text = target.read_text(encoding="latin-1", errors="replace")
    parsed = parse_audit_text(text)
    if not parsed:
        raise ValueError(f"audit file has no recognizable rows: {target}")
    probe_completed, probe_state, _terminal_fields = audit_completion(parsed)
    if not probe_completed and not allow_partial:
        raise ValueError(
            f"audit file is {probe_state} with {len(parsed)} rows and no DONE marker; wait for the audit runner to finish, "
            "or explicitly import it as a partial snapshot"
        )
    run_id, completed, completion_state = insert_audit_run(target, parsed, fingerprint)
    message = f"Imported {len(parsed)} broker audit rows."
    if not completed:
        message += f" WARNING: this is a {completion_state} snapshot without a DONE marker."
    return {
        "imported": True,
        "duplicate": False,
        "run_id": run_id,
        "source_path": str(target),
        "row_count": len(parsed),
        "completed": bool(completed),
        "completion_state": completion_state,
        "message": message,
    }


def decode_rows(raw_rows: Iterable[dict]) -> list[dict]:
    decoded = []
    for item in raw_rows:
        try:
            fields = json.loads(item.get("fields") or "{}")
        except ValueError:
            fields = {}
        decoded.append({**item, "fields": fields})
    return decoded


def build_audit_summary(run: dict, audit_rows: list[dict]) -> dict:
    sections = Counter(item["section"] for item in audit_rows)
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for item in audit_rows:
        if item["symbol"]:
            by_symbol[item["symbol"]].append(item)

    symbols = []
    for symbol, items in sorted(by_symbol.items()):
        spec = next((item["fields"] for item in items if item["section"] == "SPEC"), {})
        commission = next((item["fields"] for item in items if item["section"] == "COMMISSION"), {})
        tick_recent = next((item["fields"] for item in items if item["section"] == "TICK_RECENT"), {})
        tick_first = next((item["fields"] for item in items if item["section"] == "TICK_FIRST"), {})
        bars = {item["field_a"]: item["fields"] for item in items if item["section"] == "BARS"}
        sessions = [item for item in items if item["section"] == "SESSION"]
        tick_samples = [item["fields"] for item in items if item["section"] == "TICK_SAMPLE"]
        positive_tick_samples = sum(1 for fields in tick_samples if integer(fields.get("ticks"), 0) > 0)
        m1 = bars.get("M1", {})
        m5 = bars.get("M5", {})
        m15 = bars.get("M15", {})
        h1 = bars.get("H1", {})
        d1 = bars.get("D1", {})
        copied_recent_ticks = integer(tick_recent.get("ticks", tick_recent.get("copied")), -1)
        zero_spread = integer(tick_recent.get("zero_or_negative_spread"), 0)
        flags = []
        if integer(m1.get("copied"), 0) <= 0:
            flags.append("no M1 broker bars")
        if copied_recent_ticks <= 0:
            flags.append("no recent tick sample")
        if copied_recent_ticks > 0 and zero_spread / max(copied_recent_ticks, 1) > 0.20:
            flags.append("many zero/negative spread ticks")
        if not spec.get("volume_min"):
            flags.append("contract spec missing")
        symbols.append({
            "symbol": symbol,
            "description": spec.get("description", ""),
            "digits": integer(spec.get("digits"), -1),
            "contract_size": numeric(spec.get("contract_size")),
            "tick_size": numeric(spec.get("tick_size")),
            "tick_value": numeric(spec.get("tick_value")),
            "volume_min": numeric(spec.get("volume_min")),
            "volume_step": numeric(spec.get("volume_step")),
            "stops_level": integer(spec.get("stops_level"), -1),
            "spread_now": integer(spec.get("spread_now"), -1),
            "sessions_count": len(sessions),
            "bars": {
                timeframe: {
                    "copied": integer(fields.get("copied"), 0),
                    "first_bar": fields.get("first_bar", ""),
                    "last_bar": fields.get("last_bar", ""),
                    "error": integer(fields.get("error"), 0),
                }
                for timeframe, fields in bars.items()
            },
            "history_depth": {
                "m1_copied": integer(m1.get("copied"), 0),
                "m1_first": m1.get("first_bar", ""),
                "m5_copied": integer(m5.get("copied"), 0),
                "m15_copied": integer(m15.get("copied"), 0),
                "h1_copied": integer(h1.get("copied"), 0),
                "d1_copied": integer(d1.get("copied"), 0),
            },
            "tick_quality": {
                "first_tick": tick_first.get("earliest_tick", ""),
                "recent_copied": copied_recent_ticks,
                "spread_mean_pts": numeric(tick_recent.get("spread_mean_pts")),
                "spread_median_pts": numeric(tick_recent.get("spread_median_pts")),
                "spread_p95_pts": numeric(tick_recent.get("spread_p95_pts")),
                "spread_p99_pts": numeric(tick_recent.get("spread_p99_pts")),
                "spread_max_pts": numeric(tick_recent.get("spread_max_pts")),
                "zero_or_negative_spread": zero_spread,
            },
            "commission": {
                "deals": integer(commission.get("deals"), 0),
                "volume_lots": numeric(commission.get("volume_lots")),
                "commission_total": numeric(commission.get("commission_total")),
                "commission_per_lot_per_side": numeric(commission.get("commission_per_lot_per_side")),
                "cost_per_lot_per_side": abs(numeric(commission.get("commission_per_lot_per_side"), 0.0) or 0.0) if commission else None,
            },
            "tick_samples": {
                "windows": len(tick_samples),
                "positive_windows": positive_tick_samples,
            },
            "flags": flags,
        })

    priority = [item for symbol in ("XAUUSD", "EURUSD") for item in symbols if item["symbol"].upper() == symbol]
    quality_alerts = []
    for item in priority or symbols[:4]:
        if item["flags"]:
            quality_alerts.append({"symbol": item["symbol"], "flags": item["flags"]})

    return {
        "available": True,
        "run": run,
        "sections": dict(sorted(sections.items())),
        "symbol_count": len(symbols),
        "symbols": symbols,
        "priority_symbols": priority,
        "quality_alerts": quality_alerts,
    }


def latest_broker_audit() -> dict:
    run = row("SELECT * FROM broker_audit_runs ORDER BY imported_at DESC, id DESC LIMIT 1")
    if not run:
        candidates = [str(path) for path in audit_file_candidates()]
        return {
            "available": False,
            "message": "No broker data audit imported yet.",
            "expected_files": candidates,
            "how_to_generate": [
                "python tools/compile_mql5_local.py mql5/Scripts/MoneyMore/MoneyMoreDataAudit.mq5",
                "Close MetaTrader 5, then run: python tools/run_mt5_data_audit.py",
                "Return here and use Import Audit.",
            ],
        }
    raw_rows = rows("SELECT * FROM broker_audit_rows WHERE run_id=? ORDER BY id", (run["id"],))
    return build_audit_summary(run, decode_rows(raw_rows))


def audit_runs() -> list[dict]:
    return rows("SELECT id,source_path,imported_at,finished_at,account_server,company,account_currency,leverage,connected,max_bars,row_count,completed,completion_state FROM broker_audit_runs ORDER BY imported_at DESC, id DESC LIMIT 20")
