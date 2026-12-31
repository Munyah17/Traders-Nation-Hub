"""Immutable Strategy Tester evidence ingestion and v3 simulator validation.

Tester HTML reports are paired into round trips with explicit FIFO pairing caveats.
When per-run execution telemetry is available, entry stop/target, intended price,
spread, and management events are joined by order/position identifiers. The stored
evidence remains separate from realized account round trips so tester results cannot
be mistaken for live/demo trading outcomes.
"""

import hashlib
import html
import json
import re
from collections import defaultdict, deque
from contextlib import closing
from pathlib import Path

from ..db import connect, row, rows
from .execution_analytics import numeric as telemetry_numeric
from .execution_analytics import parse_execution_lines
from .market_data import normalize_symbol_for_storage
from .simulator_validation import compare_trip_to_simulation, summarize_validation
from .trade_learning import numeric, parse_server_time

SUMMARY_KEYS = {
    "Total Net Profit", "Gross Profit", "Gross Loss", "Profit Factor", "Expected Payoff",
    "Recovery Factor", "Sharpe Ratio", "Balance Drawdown Maximal", "Equity Drawdown Maximal",
    "Total Trades", "Profit Trades (% of total)", "Loss Trades (% of total)",
    "Largest loss trade", "Maximum consecutive losses ($)", "History Quality", "Bars", "Ticks",
}
SETTING_KEYS = {"Expert", "Symbol", "Period", "Company", "Currency", "Initial Deposit", "Leverage"}
DEAL_DIRECTIONS = {"in", "out", "in/out", "out by"}
MIN_MANAGEMENT_EVENT_AGREEMENT = 0.80


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8", errors="replace")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def mt5_number(value, default=None):
    if value in (None, ""):
        return default
    try:
        return float(str(value).replace(" ", "").replace(",", ""))
    except (TypeError, ValueError):
        return default


def mt5_int(value, default=0):
    number = mt5_number(value)
    return int(number) if number is not None else default


def strip_tags(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def html_table_rows(text: str) -> list[list[str]]:
    rows_out = []
    for row_match in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S | re.I):
        cells = [strip_tags(item) for item in re.findall(r"<td[^>]*>(.*?)</td>", row_match, re.S | re.I)]
        rows_out.append([item for item in cells if item != ""])
    return rows_out


def parse_input_cell(cell: str) -> tuple[str, str] | None:
    match = re.match(r"^(Inp[A-Za-z0-9_]*)=(.*)$", cell.strip())
    if not match:
        return None
    return match.group(1), match.group(2).strip()


def parse_tester_report(path: str | Path) -> dict:
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"tester report does not exist: {target}")
    text = read_text(target)
    settings: dict[str, str] = {}
    summary: dict[str, str] = {}
    inputs: dict[str, str] = {}
    deals = []
    for cells in html_table_rows(text):
        for cell in cells:
            parsed_input = parse_input_cell(cell)
            if parsed_input:
                inputs[parsed_input[0]] = parsed_input[1]
        for index, cell in enumerate(cells[:-1]):
            key = cell.rstrip(":").strip()
            if key in SETTING_KEYS and key not in settings:
                settings[key] = cells[index + 1]
            if key in SUMMARY_KEYS and key not in summary:
                summary[key] = cells[index + 1]
        if len(cells) >= 11 and re.match(r"\d{4}\.\d\d\.\d\d \d\d:\d\d(?::\d\d)?", cells[0]) and cells[4] in DEAL_DIRECTIONS:
            deals.append({
                "time": cells[0],
                "deal": mt5_int(cells[1]),
                "symbol": cells[2],
                "type": cells[3],
                "direction": cells[4],
                "volume": mt5_number(cells[5], 0.0) or 0.0,
                "price": mt5_number(cells[6], 0.0) or 0.0,
                "order": mt5_int(cells[7]),
                "commission": mt5_number(cells[8], 0.0) or 0.0,
                "swap": mt5_number(cells[9], 0.0) or 0.0,
                "profit": mt5_number(cells[10], 0.0) or 0.0,
                "balance": mt5_number(cells[11], 0.0) if len(cells) > 11 else None,
                "comment": cells[12] if len(cells) > 12 else "",
            })
    period_text = settings.get("Period", "")
    period_match = re.match(r"([A-Z0-9]+)\s*\((\d{4}\.\d\d\.\d\d)\s*-\s*(\d{4}\.\d\d\.\d\d)\)", period_text)
    timeframe = period_match.group(1) if period_match else period_text.split()[0] if period_text else ""
    return {
        "path": str(target),
        "report_name": target.name,
        "settings": settings,
        "inputs": inputs,
        "summary": summary,
        "deals": deals,
        "symbol": settings.get("Symbol", ""),
        "timeframe": timeframe,
        "date_from": period_match.group(2) if period_match else "",
        "date_to": period_match.group(3) if period_match else "",
    }


MANAGEMENT_INPUT_KEYS = {
    "InpAtrStopMult", "InpAtrTargetMult", "InpUseBreakEvenLock", "InpBreakEvenTriggerAtr",
    "InpBreakEvenBufferPoints", "InpTrailTriggerAtr", "InpTrailDistanceAtr",
    "InpScalpFlattenBeforeEndMinutes", "InpNoEntryBeforeEnd", "InpMaxPositionHoldHours",
    "InpStrategyMode", "InpTimeframe", "InpWriteTesterExecutionTelemetry", "InpExecutionFile",
}


def parse_report_time(value: str):
    parsed = parse_server_time(value)
    if parsed is not None:
        return parsed
    try:
        from datetime import datetime

        return datetime.strptime(str(value or ""), "%Y.%m.%d %H:%M")
    except ValueError:
        return None


def load_execution_telemetry(path: str | Path | None) -> tuple[list[dict], dict]:
    if not path:
        return [], {"available": False, "rows": 0}
    target = Path(path)
    if not target.is_file():
        return [], {"available": False, "rows": 0, "error": f"telemetry file does not exist: {target}"}
    parsed = parse_execution_lines(target.read_text(encoding="latin-1", errors="replace").splitlines())
    return parsed, {
        "available": bool(parsed),
        "rows": len(parsed),
        "attempts": sum(1 for item in parsed if item.get("row_type") == "attempt"),
        "transactions": sum(1 for item in parsed if item.get("row_type") == "transaction"),
        "stop_modifications": sum(1 for item in parsed if item.get("row_type") == "stop-modification"),
        "exit_intents": sum(1 for item in parsed if item.get("row_type") == "exit-intent"),
        "file": str(target),
    }


def index_execution_telemetry(telemetry_rows: list[dict]) -> dict:
    attempts_by_order = {}
    position_by_order = {}
    stop_events_by_position = defaultdict(list)
    exit_events_by_position = defaultdict(list)
    transactions_by_position = defaultdict(list)
    for item in telemetry_rows:
        order = str(item.get("order") or "").strip()
        position = str(item.get("position_id") or "").strip()
        row_type = item.get("row_type")
        if row_type == "attempt" and order:
            attempts_by_order[order] = item
        if row_type == "transaction":
            if order and position:
                position_by_order[order] = position
            if position:
                transactions_by_position[position].append(item)
        elif row_type == "stop-modification" and position:
            stop_events_by_position[position].append(item)
        elif row_type == "exit-intent" and position:
            exit_events_by_position[position].append(item)
    return {
        "attempts_by_order": attempts_by_order,
        "position_by_order": position_by_order,
        "stop_events_by_position": stop_events_by_position,
        "exit_events_by_position": exit_events_by_position,
        "transactions_by_position": transactions_by_position,
    }


def management_inputs(inputs: dict) -> dict:
    return {key: value for key, value in inputs.items() if key in MANAGEMENT_INPUT_KEYS}


def pair_report_deals(deals: list[dict], *, timeframe: str, inputs: dict, telemetry_index: dict | None = None) -> tuple[list[dict], dict]:
    """Pair report deals conservatively, using telemetry position IDs when present.

    MT5 HTML reports do not expose DEAL_POSITION_ID. A same-symbol FIFO pair is used
    only when exactly one position is open; overlapping same-symbol entries without
    telemetry confirmation remain stored as ambiguous diagnostics and are excluded
    from simulator validation.
    """
    telemetry_index = telemetry_index or index_execution_telemetry([])
    queues: dict[str, list[dict]] = defaultdict(list)
    trips = []
    unmatched_out = 0
    unsupported_inout = 0
    volume_mismatches = 0
    ambiguous_pairings = 0
    telemetry_position_mismatches = 0
    open_left_unclosed = 0
    sequence = 0
    filtered_inputs = management_inputs(inputs)

    def append_pair(entry: dict, exit_deal: dict, method: str, ambiguous: bool, ambiguity_reason: str = "") -> None:
        nonlocal sequence
        open_dt = parse_report_time(entry.get("time", ""))
        close_dt = parse_report_time(exit_deal.get("time", ""))
        duration_minutes = (close_dt - open_dt).total_seconds() / 60.0 if open_dt and close_dt else None
        entry_order = str(entry.get("order") or "")
        attempt = telemetry_index["attempts_by_order"].get(entry_order) or {}
        position_id = telemetry_index["position_by_order"].get(entry_order, "")
        exit_position_id = telemetry_index["position_by_order"].get(str(exit_deal.get("order") or ""), "")
        stop_events = telemetry_index["stop_events_by_position"].get(position_id, []) if position_id else []
        exit_events = telemetry_index["exit_events_by_position"].get(position_id, []) if position_id else []
        sequence += 1
        payload = {
            "evidence_type": "strategy-tester",
            "pairing_method": method,
            "pairing_ambiguous": bool(ambiguous),
            "pairing_ambiguity_reason": ambiguity_reason,
            "evaluable": not ambiguous,
            "tester_inputs": filtered_inputs,
            "entry_deal": entry.get("deal"),
            "exit_deal": exit_deal.get("deal"),
            "entry_order": entry.get("order"),
            "exit_order": exit_deal.get("order"),
            "position_id_from_telemetry": position_id,
            "exit_position_id_from_telemetry": exit_position_id,
            "telemetry_entry_attempt": bool(attempt),
            "telemetry_spread_points": telemetry_numeric(attempt.get("spread_points")),
            "telemetry_slippage_points": telemetry_numeric(attempt.get("slippage_points")),
            "stop_modification_events": len(stop_events),
            "exit_intent_events": len(exit_events),
            "stop_modification_details": [
                {
                    "time": item.get("time") or "",
                    "event": item.get("event") or "",
                    "spread_points": item.get("spread_points"),
                    "stop": item.get("stop"),
                    "tp": item.get("tp"),
                    "extra_fields": item.get("extra_fields") or {},
                }
                for item in stop_events[:50]
            ],
            "exit_intent_details": [
                {
                    "time": item.get("time") or "",
                    "event": item.get("event") or "",
                    "spread_points": item.get("spread_points"),
                    "extra_fields": item.get("extra_fields") or {},
                }
                for item in exit_events[:50]
            ],
            "entry_comment": entry.get("comment") or "",
            "exit_comment": exit_deal.get("comment") or "",
        }
        trips.append({
            "sequence": sequence,
            "symbol": normalize_symbol_for_storage(entry.get("symbol") or ""),
            "direction": entry.get("type") or "",
            "volume": entry.get("volume") or 0.0,
            "open_time": entry.get("time") or "",
            "close_time": exit_deal.get("time") or "",
            "open_price": entry.get("price"),
            "close_price": exit_deal.get("price"),
            "profit": exit_deal.get("profit") or 0.0,
            "commission": (entry.get("commission") or 0.0) + (exit_deal.get("commission") or 0.0),
            "swap": (entry.get("swap") or 0.0) + (exit_deal.get("swap") or 0.0),
            "entry_deal": entry.get("deal") or 0,
            "exit_deal": exit_deal.get("deal") or 0,
            "entry_order": entry.get("order") or 0,
            "exit_order": exit_deal.get("order") or 0,
            "entry_comment": entry.get("comment") or "",
            "exit_comment": exit_deal.get("comment") or "",
            "duration_minutes": duration_minutes,
            "timeframe": timeframe,
            "intended_price": telemetry_numeric(attempt.get("intended_price")),
            "executed_price": telemetry_numeric(attempt.get("executed_price")) or entry.get("price"),
            "stop_price": telemetry_numeric(attempt.get("stop")),
            "target_price": telemetry_numeric(attempt.get("tp")),
            "payload": payload,
        })

    for deal in deals:
        symbol = deal.get("symbol") or ""
        direction = deal.get("direction") or ""
        if direction == "in":
            queues[symbol].append(deal)
            continue
        if direction == "in/out":
            unsupported_inout += 1
            continue
        if direction not in {"out", "out by"}:
            continue
        queue = queues[symbol]
        if not queue:
            unmatched_out += 1
            continue

        exit_position = telemetry_index["position_by_order"].get(str(deal.get("order") or ""), "")
        entry_index = None
        pairing_method = "report-single-open-no-position-id"
        ambiguous = direction == "out by"
        ambiguity_reason = "out-by close cannot be interpreted as a simple round trip" if ambiguous else ""

        if exit_position:
            matches = [
                index for index, candidate in enumerate(queue)
                if telemetry_index["position_by_order"].get(str(candidate.get("order") or ""), "") == exit_position
            ]
            if len(matches) == 1:
                entry_index = matches[0]
                pairing_method = "telemetry-position"
                ambiguous = ambiguous
            elif len(matches) > 1:
                ambiguous_pairings += 1
                continue
            else:
                telemetry_position_mismatches += 1
                continue
        elif len(queue) == 1:
            entry_index = 0
        else:
            entry_index = 0
            pairing_method = "report-fifo-ambiguous-overlap"
            ambiguous = True
            ambiguity_reason = "multiple same-symbol positions were open and the report has no position id"

        if entry_index is None:
            unmatched_out += 1
            continue
        entry = queue.pop(entry_index)
        if abs((entry.get("volume") or 0.0) - (deal.get("volume") or 0.0)) > 1e-9:
            volume_mismatches += 1
            ambiguous = True
            ambiguity_reason = "entry/exit volume mismatch suggests a partial close or reversal"
        if ambiguous:
            ambiguous_pairings += 1
        append_pair(entry, deal, pairing_method, ambiguous, ambiguity_reason)

    open_left_unclosed = sum(len(queue) for queue in queues.values())
    warnings = {
        "pairing_method": "telemetry-position-or-single-open-fifo",
        "unmatched_out_deals": unmatched_out,
        "unsupported_inout_deals": unsupported_inout,
        "volume_mismatches": volume_mismatches,
        "ambiguous_pairings": ambiguous_pairings,
        "telemetry_position_mismatches": telemetry_position_mismatches,
        "open_entries_without_close": open_left_unclosed,
        "paired_trips": len(trips),
    }
    return trips, warnings


def import_tester_report(
    report_path: str | Path,
    *,
    telemetry_path: str | Path | None = None,
    server_tz_model: str = "eu-dst",
    run_metadata: dict | None = None,
) -> dict:
    """Import one tester report and optional per-run telemetry as immutable evidence."""
    target = Path(report_path)
    parsed = parse_tester_report(target)
    telemetry_file = Path(telemetry_path) if telemetry_path else None
    telemetry_rows, telemetry_summary = load_execution_telemetry(telemetry_file)
    telemetry_index = index_execution_telemetry(telemetry_rows)
    trips, pairing_warnings = pair_report_deals(
        parsed["deals"],
        timeframe=parsed["timeframe"],
        inputs=parsed["inputs"],
        telemetry_index=telemetry_index,
    )
    report_hash = sha256_file(target)
    telemetry_hash = sha256_file(telemetry_file) if telemetry_file and telemetry_file.is_file() else ""
    fingerprint = hashlib.sha256(f"{report_hash}:{telemetry_hash}".encode("ascii")).hexdigest()
    existing = row("SELECT id,imported_at FROM tester_runs WHERE fingerprint=?", (fingerprint,))
    if existing:
        return {
            "imported": False,
            "duplicate": True,
            "run_id": existing["id"],
            "imported_at": existing["imported_at"],
            "message": "This tester evidence was already imported.",
        }

    metadata = {
        "settings": parsed["settings"],
        "inputs": parsed["inputs"],
        "pairing_warnings": pairing_warnings,
        "telemetry": telemetry_summary,
        "server_tz_model": server_tz_model,
        **(run_metadata or {}),
    }
    input_hash = hashlib.sha256(json.dumps(parsed["inputs"], sort_keys=True).encode("utf-8")).hexdigest()
    deposit = mt5_number(parsed["settings"].get("Initial Deposit"))
    with closing(connect()) as conn:
        with conn:
            cursor = conn.execute(
                """
                INSERT INTO tester_runs(
                    fingerprint,report_path,report_name,symbol,timeframe,date_from,date_to,model,
                    deposit,currency,leverage,input_hash,telemetry_path,summary,metadata
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    fingerprint,
                    str(target),
                    parsed["report_name"],
                    normalize_symbol_for_storage(parsed.get("symbol") or ""),
                    parsed.get("timeframe") or "",
                    parsed.get("date_from") or "",
                    parsed.get("date_to") or "",
                    (run_metadata or {}).get("model"),
                    deposit,
                    parsed["settings"].get("Currency", ""),
                    parsed["settings"].get("Leverage", ""),
                    input_hash,
                    str(telemetry_file) if telemetry_file else "",
                    json.dumps(parsed["summary"], separators=(",", ":")),
                    json.dumps(metadata, separators=(",", ":")),
                ),
            )
            run_id = int(cursor.lastrowid)
            conn.executemany(
                """
                INSERT INTO tester_round_trips(
                    run_id,sequence,symbol,timeframe,direction,volume,open_time,close_time,open_price,close_price,
                    profit,commission,swap,intended_price,executed_price,stop_price,target_price,
                    entry_deal,exit_deal,entry_order,exit_order,entry_comment,exit_comment,
                    duration_minutes,pairing_method,payload
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                [
                    (
                        run_id,
                        item["sequence"],
                        item["symbol"],
                        item.get("timeframe") or "",
                        item["direction"],
                        item["volume"],
                        item["open_time"],
                        item["close_time"],
                        item["open_price"],
                        item["close_price"],
                        item["profit"],
                        item["commission"],
                        item["swap"],
                        item.get("intended_price"),
                        item.get("executed_price"),
                        item.get("stop_price"),
                        item.get("target_price"),
                        item["entry_deal"],
                        item["exit_deal"],
                        item["entry_order"],
                        item["exit_order"],
                        item["entry_comment"],
                        item["exit_comment"],
                        item.get("duration_minutes"),
                        item["payload"].get("pairing_method") or "unknown",
                        json.dumps(item["payload"], separators=(",", ":")),
                    )
                    for item in trips
                ],
            )
    return {
        "imported": True,
        "duplicate": False,
        "run_id": run_id,
        "report_path": str(target),
        "telemetry_path": str(telemetry_file) if telemetry_file else "",
        "deals": len(parsed["deals"]),
        "paired_trips": len(trips),
        "pairing_warnings": pairing_warnings,
        "telemetry": telemetry_summary,
        "timeframe": parsed.get("timeframe") or "",
        "symbol": parsed.get("symbol") or "",
        "message": f"Imported {len(trips)} tester round trips from {len(parsed['deals'])} deals.",
    }


def tester_runs(limit: int = 20) -> list[dict]:
    items = rows(
        "SELECT * FROM tester_runs ORDER BY imported_at DESC, id DESC LIMIT ?",
        (max(1, min(100, int(limit))),),
    )
    for item in items:
        for field in ("summary", "metadata"):
            try:
                item[field] = json.loads(item.get(field) or "{}")
            except ValueError:
                item[field] = {}
    return items


def load_tester_trips(run_id: int) -> list[dict]:
    return rows(
        "SELECT * FROM tester_round_trips WHERE run_id=? ORDER BY sequence",
        (int(run_id),),
    )


def validate_tester_run(run_id: int, *, server_tz_model: str = "eu-dst", min_matched: int = 10) -> dict:
    run = row("SELECT * FROM tester_runs WHERE id=?", (int(run_id),))
    if not run:
        raise FileNotFoundError(f"tester run {run_id} not found")
    trips = load_tester_trips(run_id)
    comparisons = []
    skipped = []
    for trip in trips:
        try:
            payload = json.loads(trip.get("payload") or "{}")
        except ValueError:
            payload = {}
        if payload.get("pairing_ambiguous"):
            reason = payload.get("pairing_ambiguity_reason") or "report pairing is ambiguous"
            result = {
                "matched": False,
                "skip_reason": f"ambiguous report pairing: {reason}",
                "pairing_method": payload.get("pairing_method") or trip.get("pairing_method") or "",
            }
        else:
            result = compare_trip_to_simulation(trip, server_tz_model=server_tz_model)
        stop_details = payload.get("stop_modification_details") if isinstance(payload.get("stop_modification_details"), list) else []
        break_even_events = sum(1 for item in stop_details if "break-even" in str(item.get("event") or "").lower())
        trailing_events = sum(1 for item in stop_details if "trailing" in str(item.get("event") or "").lower())
        telemetry_joined = bool(payload.get("telemetry_entry_attempt") or payload.get("position_id_from_telemetry"))
        result["tester_sequence"] = trip.get("sequence")
        result["pairing_method"] = payload.get("pairing_method") or trip.get("pairing_method") or ""
        result["telemetry_joined"] = telemetry_joined
        result["telemetry_break_even_events"] = break_even_events
        result["telemetry_trailing_events"] = trailing_events
        result["telemetry_exit_intent_events"] = int(payload.get("exit_intent_events") or 0)
        if result.get("matched") and telemetry_joined:
            break_even_agree = (break_even_events > 0) == bool(result.get("break_even_triggered"))
            trailing_agree = (trailing_events > 0) == bool(result.get("trailing_activated"))
            result["management_event_comparable"] = True
            result["management_event_agreement"] = bool(break_even_agree and trailing_agree)
            result["break_even_event_agreement"] = bool(break_even_agree)
            result["trailing_event_agreement"] = bool(trailing_agree)
        else:
            result["management_event_comparable"] = False
        if result.get("matched"):
            comparisons.append(result)
        else:
            skipped.append(result)
    report = summarize_validation(comparisons, skipped, min_matched=min_matched)
    management_items = [item for item in comparisons if item.get("management_event_comparable")]
    telemetry_joined_trips = sum(1 for item in comparisons if item.get("telemetry_joined"))
    agreeing_management = sum(1 for item in management_items if item.get("management_event_agreement"))
    management_rate = agreeing_management / len(management_items) if management_items else None
    management_quality_ok = management_rate is None or management_rate >= MIN_MANAGEMENT_EVENT_AGREEMENT
    report["management_event_agreement"] = {
        "comparable_trips": len(management_items),
        "agreeing_trips": agreeing_management,
        "disagreeing_trips": sum(1 for item in management_items if not item.get("management_event_agreement")),
        "telemetry_joined_trips": telemetry_joined_trips,
        "agreement_rate": management_rate,
        "minimum_rate": MIN_MANAGEMENT_EVENT_AGREEMENT,
    }
    if management_items and not management_quality_ok:
        report["failures"].append(
            f"management-event agreement {management_rate:.1%} below {MIN_MANAGEMENT_EVENT_AGREEMENT:.0%} minimum"
        )
        if report.get("validation_state") != "insufficient-evidence":
            report["validation_state"] = "failed-tolerance-check"
            report["permitted_use"] = "diagnostic-only"
    try:
        metadata = json.loads(run.get("metadata") or "{}")
    except ValueError:
        metadata = {}
    try:
        summary = json.loads(run.get("summary") or "{}")
    except ValueError:
        summary = {}
    telemetry_rows = int((metadata.get("telemetry") or {}).get("rows") or 0)
    telemetry_coverage = telemetry_joined_trips / len(comparisons) if comparisons else 0.0
    high_fidelity_telemetry = telemetry_rows > 0 and bool(comparisons) and telemetry_coverage >= 0.8
    if not high_fidelity_telemetry or not management_quality_ok:
        report["training_target_allowed"] = False
    limited_reasons = []
    if not high_fidelity_telemetry:
        limited_reasons.append("run-scoped execution telemetry is missing or covers fewer than 80% of matched trips")
    if not management_quality_ok:
        limited_reasons.append("simulated break-even/trailing event agreement is below the 80% diagnostic minimum")
    report["evidence_quality"] = {
        "telemetry_rows": telemetry_rows,
        "telemetry_joined_matched_trips": telemetry_joined_trips,
        "telemetry_coverage_matched_trips": telemetry_coverage,
        "matched_trip_coverage": len(comparisons) / len(trips) if trips else 0.0,
        "ambiguous_intrabar_skips": int(report.get("skip_reasons", {}).get("decision-bar outcome is intrabar-ambiguous in OHLC simulation") or 0),
        "high_fidelity_telemetry": high_fidelity_telemetry,
        "limited_reason": "; ".join(limited_reasons),
    }
    report.update({
        "evidence_type": "strategy-tester",
        "run_id": int(run_id),
        "report_name": run.get("report_name") or "",
        "symbol": run.get("symbol") or "",
        "timeframe": run.get("timeframe") or "",
        "date_from": run.get("date_from") or "",
        "date_to": run.get("date_to") or "",
        "tester_summary": summary,
        "telemetry": metadata.get("telemetry") or {},
        "pairing_warnings": metadata.get("pairing_warnings") or {},
        "trips_considered": len(trips),
        "sample_comparisons": comparisons[:20],
        "sample_skips": skipped[:20],
        "boundary": "Strategy Tester evidence validates simulator fidelity only; it is not live performance evidence and does not activate trading.",
    })
    return report


def latest_tester_run_id(symbol: str | None = None, timeframe: str | None = None) -> int | None:
    clauses = []
    params = []
    if symbol:
        clauses.append("symbol=?")
        params.append(normalize_symbol_for_storage(symbol))
    if timeframe:
        clauses.append("timeframe=?")
        params.append(str(timeframe).upper())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    found = row(f"SELECT id FROM tester_runs{where} ORDER BY imported_at DESC, id DESC LIMIT 1", tuple(params))
    return int(found["id"]) if found else None
