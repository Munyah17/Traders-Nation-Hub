"""Validation of the v3 EA-management simulator against realized EA round trips.

This harness is evidence-first: it reports join coverage, timing error, price error,
and outcome-R error with explicit tolerances. A passing result permits diagnostic use
under the OHLC approximation; it is not proof of profitability and does not promote a
model or change execution behavior.
"""

import json
import math
from collections import Counter
from datetime import datetime, timezone

import pandas as pd

from ..db import rows
from .ea_management_labels import EAManagementSpec, SCALP_LABEL_V3, ea_management_outcomes_v3
from .market_data import normalize_symbol_for_storage
from .scalp_training import ScalpCostModel
from .symbol_sessions import latest_symbol_session_rows, session_end_timestamps
from .trade_learning import (
    TIMEFRAME_MINUTES,
    direction_sign,
    normalize_timeframe,
    numeric,
    parse_any_utc,
    parse_server_time,
    server_time_to_utc,
    utc_iso,
)


DEFAULT_MIN_MATCHED_TRIPS = 10


def decode_json_object(value) -> dict:
    if isinstance(value, dict):
        return dict(value)
    try:
        parsed = json.loads(str(value or "{}"))
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def percentile(values: list[float], fraction: float):
    ordered = sorted(values)
    if not ordered:
        return None
    index = int(round((len(ordered) - 1) * fraction))
    return ordered[max(0, min(index, len(ordered) - 1))]


def mean(values: list[float]):
    return sum(values) / len(values) if values else None


def utc_epoch(value: datetime | None) -> float | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).timestamp()


def trip_utc_window(trip: dict, *, server_tz_model: str = "eu-dst") -> tuple[datetime | None, datetime | None, str]:
    payload = decode_json_object(trip.get("payload"))
    context = decode_json_object(trip.get("market_context"))
    excursions = decode_json_object(payload.get("excursions"))
    entry = parse_any_utc(excursions.get("entry_time_utc", "")) or parse_any_utc(context.get("entry_time_utc", ""))
    exit_time = parse_any_utc(excursions.get("exit_time_utc", ""))
    basis = "stored-utc-attribution"
    if entry is None:
        parsed_open = parse_server_time(trip.get("open_time", ""))
        entry = server_time_to_utc(parsed_open, server_tz_model) if parsed_open else None
        basis = "server-time-conversion"
    if exit_time is None:
        parsed_close = parse_server_time(trip.get("close_time", ""))
        exit_time = server_time_to_utc(parsed_close, server_tz_model) if parsed_close else None
        basis = "server-time-conversion"
    return entry, exit_time, basis


def load_validation_frame(symbol: str, timeframe: str, start_utc: datetime, end_utc: datetime) -> pd.DataFrame:
    minutes = TIMEFRAME_MINUTES.get(timeframe, 15)
    query_start = utc_iso(start_utc - pd.Timedelta(minutes=minutes * 120).to_pytimedelta())
    query_end = utc_iso(end_utc + pd.Timedelta(minutes=minutes * 20).to_pytimedelta())
    data = rows(
        """
        SELECT timestamp,open,high,low,close,volume,tick_volume,spread_price,spread_points,point_size,spread_provenance
        FROM market_bars
        WHERE source='mt5' AND (symbol=? OR source_symbol=?) AND timeframe=? AND timestamp>=? AND timestamp<=?
        ORDER BY timestamp
        """,
        (symbol, symbol, timeframe, query_start, query_end),
    )
    if not data:
        return pd.DataFrame()
    frame = pd.DataFrame(data)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    for column in ("open", "high", "low", "close", "spread_price", "point_size"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame.dropna(subset=["timestamp", "open", "high", "low", "close"]).reset_index(drop=True)


def find_decision_index(frame: pd.DataFrame, entry_utc: datetime, timeframe_minutes: int, *, tolerance_seconds: int = 180) -> tuple[int | None, str]:
    if frame.empty:
        return None, "no stored bars"
    timestamps = list(frame["timestamp"])
    candidates = []
    for index, timestamp in enumerate(timestamps):
        if pd.isna(timestamp):
            continue
        close_time = timestamp.to_pydatetime() + pd.Timedelta(minutes=timeframe_minutes).to_pytimedelta()
        delay = (entry_utc - close_time).total_seconds()
        if -30 <= delay <= tolerance_seconds:
            candidates.append((abs(delay), index, delay))
    if candidates:
        candidates.sort()
        return candidates[0][1], "entry-follows-closed-bar"
    return None, "entry does not follow a stored closed bar within the validation tolerance"


def validation_spec_for_trip(trip: dict, atr_value: float | None, entry_price: float | None, timeframe_minutes: int, duration_minutes: float | None) -> EAManagementSpec:
    payload = decode_json_object(trip.get("payload"))
    tester_inputs = payload.get("tester_inputs") if isinstance(payload.get("tester_inputs"), dict) else {}

    def input_float(name: str, default: float) -> float:
        value = numeric(tester_inputs.get(name))
        return float(value) if value is not None else default

    def input_bool(name: str, default: bool) -> bool:
        value = tester_inputs.get(name)
        if value in (None, ""):
            return default
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    stop_mult = input_float("InpAtrStopMult", 2.2)
    target_mult = input_float("InpAtrTargetMult", 3.2)
    if atr_value and atr_value > 0 and entry_price and entry_price > 0:
        stop_price = numeric(trip.get("stop_price"))
        target_price = numeric(trip.get("target_price"))
        if stop_price and stop_price > 0:
            stop_mult = abs(entry_price - stop_price) / atr_value
        if target_price and target_price > 0:
            target_mult = abs(target_price - entry_price) / atr_value
    if duration_minutes and duration_minutes > 0:
        hold_bars = int(math.ceil(duration_minutes / timeframe_minutes))
    else:
        hold_bars = 20
    break_even_trigger = input_float("InpBreakEvenTriggerAtr", 1.2)
    trail_trigger = input_float("InpTrailTriggerAtr", 1.2)
    trail_distance = input_float("InpTrailDistanceAtr", 1.6)
    strategy_mode = str(tester_inputs.get("InpStrategyMode") or "").strip().lower()
    flatten_minutes = input_float("InpScalpFlattenBeforeEndMinutes", 5.0)
    if strategy_mode == "swing" or (strategy_mode == "adaptive" and timeframe_minutes > 30):
        flatten_minutes = 0.0
    if strategy_mode == "micro-scalp":
        max_holding_minutes = input_float("InpMicroScalpMaxHoldMinutes", 45.0)
    else:
        max_holding_minutes = input_float("InpMaxPositionHoldHours", 4320.0) * 60.0
    return EAManagementSpec(
        stop_atr_mult=max(0.05, stop_mult),
        target_atr_mult=max(0.05, target_mult),
        max_bars=max(2, min(500, hold_bars)),
        expected_bar_minutes=float(timeframe_minutes),
        break_even_trigger_atr=break_even_trigger,
        break_even_buffer_points=input_float("InpBreakEvenBufferPoints", 20.0),
        trail_trigger_atr=trail_trigger,
        trail_distance_atr=trail_distance,
        use_break_even=input_bool("InpUseBreakEvenLock", True) and break_even_trigger > 0,
        use_trailing=trail_trigger > 0 and trail_distance > 0,
        flatten_before_session_end_minutes=flatten_minutes,
        no_entry_before_session_end_minutes=0.0,
        max_holding_minutes=max_holding_minutes,
    )


def compare_trip_to_simulation(trip: dict, *, server_tz_model: str = "eu-dst") -> dict:
    symbol = normalize_symbol_for_storage(trip.get("symbol") or "")
    timeframe = normalize_timeframe(trip.get("timeframe") or "")
    side = direction_sign(trip.get("direction") or "")
    if not symbol or not timeframe or side == 0:
        return {"matched": False, "skip_reason": "missing symbol/timeframe/direction"}
    entry_utc, exit_utc, time_basis = trip_utc_window(trip, server_tz_model=server_tz_model)
    if entry_utc is None or exit_utc is None or exit_utc <= entry_utc:
        return {"matched": False, "skip_reason": "missing or invalid UTC trade window"}
    timeframe_minutes = TIMEFRAME_MINUTES[timeframe]
    frame = load_validation_frame(symbol, timeframe, entry_utc, exit_utc)
    if frame.empty:
        return {"matched": False, "skip_reason": "no stored mt5 bars"}
    decision_index, decision_basis = find_decision_index(frame, entry_utc, timeframe_minutes)
    if decision_index is None:
        return {"matched": False, "skip_reason": decision_basis}

    from .scalp_training import ensure_atr_column

    atr_frame = ensure_atr_column(frame, "atr_14")
    atr_value = numeric(atr_frame.iloc[decision_index].get("atr_14"))
    actual_entry = numeric(trip.get("executed_price")) or numeric(trip.get("open_price"))
    actual_exit = numeric(trip.get("close_price"))
    if not actual_entry or not actual_exit or not atr_value or atr_value <= 0:
        return {"matched": False, "skip_reason": "missing realized price or decision ATR"}
    duration_minutes = (exit_utc - entry_utc).total_seconds() / 60.0
    spec = validation_spec_for_trip(trip, atr_value, actual_entry, timeframe_minutes, duration_minutes)
    session_rows = latest_symbol_session_rows(symbol)
    session_end_values = None
    session_end_provenance = "inferred-bar-gap"
    session_end_meta = {"provenance": "inferred-bar-gap", "trade_rows": 0}
    if session_rows:
        session_end_values, session_end_meta = session_end_timestamps(frame["timestamp"], session_rows)
        if session_end_meta.get("provenance") == "broker-session-table":
            session_end_provenance = "broker-session-table"
    outcomes = ea_management_outcomes_v3(
        frame,
        side,
        spec,
        ScalpCostModel(0.0, 0.0, 0.0, 100.0),
        session_end_timestamps=session_end_values,
        session_end_provenance=session_end_provenance,
    )
    if outcomes.empty:
        return {
            "matched": False,
            "skip_reason": "simulator produced no outcomes",
            "simulator_skips": {
                "entry_gap": outcomes.attrs.get("skipped_entry_gap", 0),
                "horizon_gap": outcomes.attrs.get("skipped_horizon_gap", 0),
                "invalid_atr": outcomes.attrs.get("skipped_invalid_atr", 0),
                "session_entry": outcomes.attrs.get("skipped_session_entry", 0),
            },
        }
    candidates = outcomes[outcomes["bar_index"] == decision_index]
    if candidates.empty:
        return {"matched": False, "skip_reason": "decision-bar candidate skipped by simulator", "simulator_skips": dict(outcomes.attrs)}
    simulated = candidates.iloc[0].to_dict()
    if simulated.get("outcome_state") == "ambiguous" or not simulated.get("evaluable", True):
        return {
            "matched": False,
            "skip_reason": "decision-bar outcome is intrabar-ambiguous in OHLC simulation",
            "ambiguous_reason": simulated.get("ambiguous_reason") or "",
            "session_end_provenance": simulated.get("session_end_provenance") or session_end_provenance,
            "simulator_skips": dict(outcomes.attrs),
        }
    simulated_entry_time = parse_any_utc(simulated.get("entry_timestamp"))
    simulated_exit_index = int(simulated.get("exit_bar_index") or 0)
    simulated_exit_time = parse_any_utc(frame.iloc[simulated_exit_index]["timestamp"].isoformat()) if 0 <= simulated_exit_index < len(frame) else None
    entry_time_error_seconds = abs((simulated_entry_time - entry_utc).total_seconds()) if simulated_entry_time else None
    exit_time_error_minutes = abs((simulated_exit_time - exit_utc).total_seconds()) / 60.0 if simulated_exit_time else None

    initial_stop_distance = abs(actual_entry - numeric(trip.get("stop_price"), actual_entry - side * atr_value * spec.stop_atr_mult) or actual_entry)
    if initial_stop_distance <= 0:
        initial_stop_distance = atr_value * spec.stop_atr_mult
    realized_net_price = side * (actual_exit - actual_entry)
    realized_r = realized_net_price / initial_stop_distance if initial_stop_distance else None
    simulated_r = numeric(simulated.get("net_r"))
    entry_price_error_r = abs(numeric(simulated.get("entry_price"), actual_entry) - actual_entry) / initial_stop_distance if initial_stop_distance else None
    exit_price_error_r = abs(numeric(simulated.get("exit_price"), actual_exit) - actual_exit) / initial_stop_distance if initial_stop_distance else None
    r_error = abs(simulated_r - realized_r) if simulated_r is not None and realized_r is not None else None
    return {
        "matched": True,
        "position_id": int(trip.get("position_id") or 0),
        "symbol": symbol,
        "timeframe": timeframe,
        "side": side,
        "time_basis": time_basis,
        "decision_basis": decision_basis,
        "entry_time_error_seconds": entry_time_error_seconds,
        "exit_time_error_minutes": exit_time_error_minutes,
        "entry_price_error_r": entry_price_error_r,
        "exit_price_error_r": exit_price_error_r,
        "r_error": r_error,
        "duration_error_minutes": abs((numeric(simulated.get("bars_held"), 0.0) or 0.0) * timeframe_minutes - duration_minutes),
        "realized_r": realized_r,
        "simulated_r": simulated_r,
        "simulated_exit_reason": simulated.get("exit_reason") or simulated.get("hit") or "",
        "realized_exit_reason": trip.get("exit_reason") or "",
        "break_even_triggered": bool(simulated.get("break_even_triggered")),
        "trailing_activated": bool(simulated.get("trailing_activated")),
        "session_end_provenance": simulated.get("session_end_provenance") or session_end_provenance,
        "session_end_rows": int(session_end_meta.get("trade_rows") or 0),
        "management_provenance": "ohlc-bar-approximation-no-tick-replay",
    }


def summarize_validation(comparisons: list[dict], skipped: list[dict], *, min_matched: int = DEFAULT_MIN_MATCHED_TRIPS) -> dict:
    def values(name):
        return [float(item[name]) for item in comparisons if item.get(name) is not None and math.isfinite(float(item[name]))]

    def aggregate(name):
        items = values(name)
        return {
            "count": len(items),
            "mean": mean(items),
            "median": percentile(items, 0.5),
            "p90": percentile(items, 0.9),
            "max": max(items) if items else None,
        }

    metrics = {
        "entry_time_error_seconds": aggregate("entry_time_error_seconds"),
        "exit_time_error_minutes": aggregate("exit_time_error_minutes"),
        "entry_price_error_r": aggregate("entry_price_error_r"),
        "exit_price_error_r": aggregate("exit_price_error_r"),
        "r_error": aggregate("r_error"),
        "duration_error_minutes": aggregate("duration_error_minutes"),
    }
    tolerances = {
        "min_matched_trips": min_matched,
        "entry_time_error_seconds": {"median_max": 60.0, "p90_max": 180.0},
        "entry_price_error_r": {"median_max": 0.15, "p90_max": 0.35},
        "r_error": {"median_max": 0.25, "p90_max": 0.50},
    }
    failures = []
    if len(comparisons) < min_matched:
        failures.append(f"insufficient matched realized/tester round trips: {len(comparisons)} < {min_matched}")
    for metric, limits in tolerances.items():
        if metric == "min_matched_trips":
            continue
        median = metrics[metric]["median"]
        p90 = metrics[metric]["p90"]
        if median is not None and median > limits["median_max"]:
            failures.append(f"{metric} median {median:.3f} exceeds {limits['median_max']:.3f}")
        if p90 is not None and p90 > limits["p90_max"]:
            failures.append(f"{metric} p90 {p90:.3f} exceeds {limits['p90_max']:.3f}")
    if len(comparisons) < min_matched:
        state = "insufficient-evidence"
    elif failures:
        state = "failed-tolerance-check"
    else:
        state = "passed-ohlc-diagnostic-tolerances"
    return {
        "label_version": SCALP_LABEL_V3,
        "validation_state": state,
        "training_target_allowed": state == "passed-ohlc-diagnostic-tolerances",
        "permitted_use": "diagnostic-only" if state != "passed-ohlc-diagnostic-tolerances" else "diagnostic; training use still requires explicit governance approval",
        "matched_trips": len(comparisons),
        "skipped_trips": len(skipped),
        "skip_reasons": dict(Counter(item.get("skip_reason") or "unknown" for item in skipped)),
        "session_end_provenance": dict(Counter(
            item.get("session_end_provenance") or "unknown"
            for item in [*comparisons, *skipped]
        )),
        "metrics": metrics,
        "tolerances": tolerances,
        "failures": failures,
        "limitations": [
            "v3 uses decision-timeframe OHLC bars only; exact intrabar break-even/trailing sequencing is unknowable in this milestone, so ambiguous management sequences are excluded rather than forced.",
            "Broker session tables are used when imported; otherwise session flattening falls back to data-derived bar-gap inference.",
            "Realized entries may occur after the next bar open rather than exactly at the open price.",
            "Broker bar spread is aggregated and not exact entry/exit tick spread.",
            "Validation tolerances measure simulator fidelity, not profitability.",
        ],
    }


def validate_ea_management_simulator(
    *,
    symbol: str | None = None,
    timeframe: str | None = None,
    limit: int = 200,
    server_tz_model: str = "eu-dst",
) -> dict:
    clauses = ["closed=1"]
    params = []
    if symbol:
        clauses.append("symbol=?")
        params.append(normalize_symbol_for_storage(symbol))
    if timeframe:
        clauses.append("timeframe=?")
        params.append(normalize_timeframe(timeframe))
    params.append(max(1, min(1000, int(limit))))
    trips = rows(
        f"""
        SELECT *
        FROM trade_learning_round_trips
        WHERE {' AND '.join(clauses)}
        ORDER BY close_time DESC
        LIMIT ?
        """,
        params,
    )
    comparisons = []
    skipped = []
    for trip in trips:
        result = compare_trip_to_simulation(trip, server_tz_model=server_tz_model)
        if result.get("matched"):
            comparisons.append(result)
        else:
            skipped.append(result)
    report = summarize_validation(comparisons, skipped)
    report["sample_comparisons"] = comparisons[:20]
    report["sample_skips"] = skipped[:20]
    report["trips_considered"] = len(trips)
    return report
