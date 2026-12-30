"""Parse EA execution telemetry.

The EA appends a compact CSV stream to MQL5/Files. Attempt rows preserve the
price the strategy intended, the spread at submission, local/broker retcodes,
and order/deal identifiers. Transaction rows preserve server-side deal/order
transactions so the dashboard can inspect execution quality rather than only
final profit and loss.
"""

import csv
import os
import time
from collections import Counter, defaultdict
from pathlib import Path

from .trade_analytics import trades_file_path

EXECUTION_FILE_NAME = "MoneyMore_execution.csv"
EXECUTION_COLUMNS = [
    "time", "row_type", "event", "symbol", "magic", "order", "deal", "position_id",
    "order_type", "volume", "intended_price", "executed_price", "slippage_points",
    "spread_points", "stop", "tp", "retcode", "retcode_description", "comment", "extra",
]
MAX_TELEMETRY_BYTES = 2 * 1024 * 1024
MAX_ROWS_RETURNED = 40


def numeric(value, default=None):
    try:
        if value in (None, ""):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def integer(value, default=None):
    number = numeric(value)
    return int(number) if number is not None else default


def percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    index = int(round((len(ordered) - 1) * fraction))
    return ordered[max(0, min(index, len(ordered) - 1))]


def execution_file_path() -> Path:
    override = os.environ.get("MT5_FILES_ROOT")
    if override:
        return Path(override) / EXECUTION_FILE_NAME
    return trades_file_path().parent / EXECUTION_FILE_NAME


def read_tail_lines(path: Path, max_bytes: int = MAX_TELEMETRY_BYTES) -> list[str]:
    size = path.stat().st_size
    with path.open("rb") as handle:
        start = max(0, size - max_bytes)
        handle.seek(start)
        payload = handle.read()
    lines = payload.decode("latin-1", errors="replace").splitlines()
    if start and lines:
        lines = lines[1:]
    return lines


def parse_extra(payload: str) -> dict:
    fields = {}
    for part in str(payload or "").split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        fields[key.strip()] = value.strip()
    return fields


def parse_execution_lines(lines: list[str]) -> list[dict]:
    if not lines:
        return []
    header = None
    rows = []
    for line in lines:
        if not line.strip():
            continue
        values = next(csv.reader([line]))
        if values[:3] == ["time", "row_type", "event"]:
            header = values
            continue
        columns = header or EXECUTION_COLUMNS
        if len(values) < len(columns):
            values += [""] * (len(columns) - len(values))
        item = dict(zip(columns, values))
        item["volume"] = numeric(item.get("volume"))
        item["intended_price"] = numeric(item.get("intended_price"))
        item["executed_price"] = numeric(item.get("executed_price"))
        item["slippage_points"] = numeric(item.get("slippage_points"))
        item["spread_points"] = numeric(item.get("spread_points"))
        item["stop"] = numeric(item.get("stop"))
        item["tp"] = numeric(item.get("tp"))
        item["retcode"] = integer(item.get("retcode"))
        item["extra_fields"] = parse_extra(item.get("extra"))
        rows.append(item)
    return rows


def summarize_symbol_attempts(attempts: list[dict]) -> list[dict]:
    grouped = defaultdict(list)
    for item in attempts:
        grouped[item.get("symbol") or "unknown"].append(item)
    summary = []
    for symbol, items in sorted(grouped.items()):
        slippage = [item["slippage_points"] for item in items if item.get("slippage_points") is not None]
        spreads = [item["spread_points"] for item in items if item.get("spread_points") is not None]
        successful = sum(1 for item in items if item.get("extra_fields", {}).get("opened") == "true")
        summary.append({
            "symbol": symbol,
            "attempts": len(items),
            "successful": successful,
            "failed": len(items) - successful,
            "success_rate": successful / len(items) if items else None,
            "avg_abs_slippage_points": sum(abs(value) for value in slippage) / len(slippage) if slippage else None,
            "worst_adverse_slippage_points": max(slippage) if slippage else None,
            "avg_spread_points": sum(spreads) / len(spreads) if spreads else None,
            "p95_spread_points": percentile(spreads, 0.95),
        })
    return summary


def execution_telemetry() -> dict:
    path = execution_file_path()
    if not path.is_file():
        return {
            "available": False,
            "path": str(path),
            "message": "No execution telemetry file yet. Attach the updated EA to a chart; telemetry appears after the first entry attempt or trade transaction.",
        }
    stat = path.stat()
    parsed = parse_execution_lines(read_tail_lines(path))
    attempts = [item for item in parsed if item.get("row_type") == "attempt"]
    transactions = [item for item in parsed if item.get("row_type") == "transaction"]
    stop_modifications = [item for item in parsed if item.get("row_type") == "stop-modification"]
    exit_intents = [item for item in parsed if item.get("row_type") == "exit-intent"]
    successful = [item for item in attempts if item.get("extra_fields", {}).get("opened") == "true"]
    failed = [item for item in attempts if item.get("extra_fields", {}).get("opened") != "true"]
    slippage = [item["slippage_points"] for item in attempts if item.get("slippage_points") is not None]
    spreads = [item["spread_points"] for item in attempts if item.get("spread_points") is not None]
    rejection_counter = Counter(
        f"{item.get('retcode') or 'local'} {item.get('retcode_description') or 'validation rejected'}"
        for item in failed
    )
    stop_event_counter = Counter(item.get("event") or "unknown" for item in stop_modifications)
    exit_event_counter = Counter(item.get("event") or "unknown" for item in exit_intents)
    by_order = defaultdict(list)
    for item in transactions:
        if item.get("order"):
            by_order[item["order"]].append(item)
    linked_attempts = 0
    for item in attempts:
        order = item.get("order")
        item["transactions"] = by_order.get(order, [])[-3:] if order else []
        if item["transactions"]:
            linked_attempts += 1
    return {
        "available": True,
        "path": str(path),
        "file_size_bytes": stat.st_size,
        "file_age_seconds": max(0, int(time.time() - stat.st_mtime)),
        "rows_loaded": len(parsed),
        "truncated_to_tail": stat.st_size > MAX_TELEMETRY_BYTES,
        "summary": {
            "attempts": len(attempts),
            "successful_attempts": len(successful),
            "failed_attempts": len(failed),
            "success_rate": len(successful) / len(attempts) if attempts else None,
            "transactions": len(transactions),
            "stop_modifications": len(stop_modifications),
            "break_even_locks": int(stop_event_counter.get("break-even lock", 0)),
            "trailing_stop_updates": int(stop_event_counter.get("trailing stop", 0)),
            "exit_intents": len(exit_intents),
            "exit_events": [
                {"reason": reason, "count": count}
                for reason, count in exit_event_counter.most_common(8)
            ],
            "linked_attempts": linked_attempts,
            "avg_signed_slippage_points": sum(slippage) / len(slippage) if slippage else None,
            "avg_abs_slippage_points": sum(abs(value) for value in slippage) / len(slippage) if slippage else None,
            "worst_adverse_slippage_points": max(slippage) if slippage else None,
            "avg_spread_points": sum(spreads) / len(spreads) if spreads else None,
            "p95_spread_points": percentile(spreads, 0.95),
            "rejections": [
                {"reason": reason, "count": count}
                for reason, count in rejection_counter.most_common(8)
            ],
        },
        "by_symbol": summarize_symbol_attempts(attempts),
        "latest_attempts": list(reversed(attempts[-MAX_ROWS_RETURNED:])),
        "latest_transactions": list(reversed(transactions[-MAX_ROWS_RETURNED:])),
        "latest_stop_modifications": list(reversed(stop_modifications[-MAX_ROWS_RETURNED:])),
        "latest_exit_intents": list(reversed(exit_intents[-MAX_ROWS_RETURNED:])),
    }
