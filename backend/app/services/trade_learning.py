"""Durable trade-outcome learning memory.

The live/deal report answers "what happened?". This module preserves those real
round trips after the rolling EA report ages out, joins them to entry/exit
execution telemetry where identifiers allow it, and turns the result into
profitability-first daily reviews and bounded recommendations.

The recommendations are deliberately evidence records, not control actions. They
must never raise risk, disable protections, or rewrite bot control files by
themselves.
"""

import hashlib
import json
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..db import connect, get_setting, rows, set_setting
from .execution_analytics import EXECUTION_FILE_NAME, execution_file_path, parse_execution_lines, read_tail_lines
from .trade_analytics import TRADES_FILE_NAME, trades_file_path, trades_overview

MIN_SEGMENT_TRADES = 8
MIN_DAY_REVIEW_TRADES = 3
LEARNING_STATE_KEY = "trade_learning_file_state"
LEARNING_REFRESHED_KEY = "trade_learning_refreshed_at"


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


def parse_server_time(value: str) -> datetime | None:
    try:
        return datetime.strptime(str(value or ""), "%Y.%m.%d %H:%M:%S")
    except ValueError:
        return None


def parse_utc_time(value: str) -> datetime | None:
    try:
        return datetime.strptime(str(value or ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def nth_sunday_utc(year: int, month: int, occurrence: int) -> datetime:
    first = datetime(year, month, 1, tzinfo=timezone.utc)
    days_to_sunday = (6 - first.weekday()) % 7
    if occurrence > 0:
        return first + timedelta(days=days_to_sunday + 7 * (occurrence - 1))
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return nth_sunday_utc(next_year, next_month, 1) - timedelta(days=7)


def is_us_dst(utc_moment: datetime) -> bool:
    start = nth_sunday_utc(utc_moment.year, 3, 2) + timedelta(hours=7)
    end = nth_sunday_utc(utc_moment.year, 11, 1) + timedelta(hours=6)
    return start <= utc_moment < end


def is_eu_dst(utc_moment: datetime) -> bool:
    start = nth_sunday_utc(utc_moment.year, 3, -1) + timedelta(hours=1)
    end = nth_sunday_utc(utc_moment.year, 10, -1) + timedelta(hours=1)
    return start <= utc_moment < end


def server_offset_seconds(server_epoch: int, model: str = "eu-dst", fixed_hours: int = 2) -> int:
    probe = datetime.fromtimestamp(int(server_epoch) - 2 * 3600, timezone.utc)
    if model == "us-dst":
        return (3 if is_us_dst(probe) else 2) * 3600
    if model == "eu-dst":
        return (3 if is_eu_dst(probe) else 2) * 3600
    if model == "fixed":
        return int(fixed_hours) * 3600
    return 2 * 3600


def server_time_to_utc(server_dt: datetime, model: str = "eu-dst") -> datetime:
    server_epoch = int(server_dt.replace(tzinfo=timezone.utc).timestamp())
    return datetime.fromtimestamp(server_epoch - server_offset_seconds(server_epoch, model), timezone.utc)


def utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


TIMEFRAME_MINUTES = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H2": 120, "H4": 240,
    "H6": 360, "H12": 720, "D1": 1440, "W1": 10080, "MN1": 43200,
}


def normalize_timeframe(value: str) -> str:
    timeframe = str(value or "").upper().replace("PERIOD_", "")
    return timeframe if timeframe in TIMEFRAME_MINUTES else "M15"


def average_directional_atr(bars: list[dict], period: int = 14) -> float | None:
    if len(bars) <= period:
        return None
    true_ranges = []
    for index in range(1, len(bars)):
        high = numeric(bars[index].get("high"), 0.0) or 0.0
        low = numeric(bars[index].get("low"), 0.0) or 0.0
        previous_close = numeric(bars[index - 1].get("close"), 0.0) or 0.0
        true_ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
    if len(true_ranges) < period:
        return None
    atr = sum(true_ranges[:period]) / period
    for true_range in true_ranges[period:]:
        atr = ((atr * (period - 1)) + true_range) / period
    return atr


def market_context_for_entry(symbol: str, timeframe: str, open_dt: datetime | None, *, server_tz_model: str) -> dict:
    if open_dt is None or not symbol:
        return {"available": False, "reason": "missing symbol or entry time"}
    timeframe = normalize_timeframe(timeframe)
    entry_utc = server_time_to_utc(open_dt, server_tz_model)
    bars = rows(
        """
        SELECT timestamp,open,high,low,close,volume,tick_volume
        FROM market_bars
        WHERE source='mt5' AND (symbol=? OR source_symbol=?) AND timeframe=? AND timestamp<?
        ORDER BY timestamp DESC
        LIMIT 90
        """,
        (symbol.upper(), symbol.upper(), timeframe, utc_iso(entry_utc)),
    )
    bars = list(reversed(bars))
    if len(bars) < 25:
        return {
            "available": False,
            "reason": f"only {len(bars)} prior closed mt5 {timeframe} bars available",
            "timeframe": timeframe,
            "entry_time_utc": utc_iso(entry_utc),
        }
    latest = bars[-1]
    closes = [numeric(item.get("close"), 0.0) or 0.0 for item in bars]
    volumes = [numeric(item.get("tick_volume"), numeric(item.get("volume"), 0.0) or 0.0) or 0.0 for item in bars]
    atr14 = average_directional_atr(bars, 14)
    close = closes[-1]
    latest_range = (numeric(latest.get("high"), 0.0) or 0.0) - (numeric(latest.get("low"), 0.0) or 0.0)
    volume_baseline = volumes[-21:-1] if len(volumes) >= 21 else volumes[:-1]
    volume_mean = sum(volume_baseline) / len(volume_baseline) if volume_baseline else None
    bar_start = parse_utc_time(latest.get("timestamp", ""))
    entry_delay_seconds = None
    if bar_start is not None:
        bar_end = bar_start + timedelta(minutes=TIMEFRAME_MINUTES[timeframe])
        entry_delay_seconds = round((entry_utc - bar_end).total_seconds(), 1)
    return {
        "available": True,
        "source": "mt5",
        "timeframe": timeframe,
        "bar_timestamp": latest.get("timestamp", ""),
        "entry_time_utc": utc_iso(entry_utc),
        "server_tz_model": server_tz_model,
        "entry_delay_seconds_after_bar_close": entry_delay_seconds,
        "close": close,
        "atr_14": atr14,
        "atr_percent": (atr14 / close) if atr14 and close else None,
        "range_atr": (latest_range / atr14) if atr14 else None,
        "return_1": (close / closes[-2] - 1.0) if len(closes) >= 2 and closes[-2] else None,
        "return_4": (close / closes[-5] - 1.0) if len(closes) >= 5 and closes[-5] else None,
        "return_16": (close / closes[-17] - 1.0) if len(closes) >= 17 and closes[-17] else None,
        "trend_20": (close / closes[-21] - 1.0) if len(closes) >= 21 and closes[-21] else None,
        "volume_ratio_20": (volumes[-1] / volume_mean) if volume_mean else None,
        "close_location": ((close - (numeric(latest.get("low"), 0.0) or 0.0)) / latest_range) if latest_range else None,
    }


def execution_path_for(root: Path | None = None) -> Path:
    if root is None:
        return execution_file_path()
    root = Path(root)
    if root.name == EXECUTION_FILE_NAME:
        return root
    return root / EXECUTION_FILE_NAME


def trades_path_for(root: Path | None = None) -> Path:
    if root is None:
        return trades_file_path()
    root = Path(root)
    if root.name == TRADES_FILE_NAME:
        return root
    return root / TRADES_FILE_NAME


def load_execution_rows(root: Path | None = None) -> list[dict]:
    path = execution_path_for(root)
    if not path.is_file():
        return []
    try:
        return parse_execution_lines(read_tail_lines(path))
    except OSError:
        return []


def latest_by_position(items: list[dict]) -> dict[int, dict]:
    chosen = {}
    for item in sorted(items, key=lambda row: row.get("time") or ""):
        position_id = integer(item.get("position_id"))
        if position_id:
            chosen[position_id] = item
    return chosen


def build_execution_context(execution_rows: list[dict]) -> dict:
    transactions = [item for item in execution_rows if item.get("row_type") == "transaction"]
    attempts = [item for item in execution_rows if item.get("row_type") == "attempt"]
    exit_intents = [item for item in execution_rows if item.get("row_type") == "exit-intent"]

    order_to_positions = defaultdict(set)
    deal_to_position = {}
    for item in transactions:
        position_id = integer(item.get("position_id"))
        order = integer(item.get("order"))
        deal = integer(item.get("deal"))
        if position_id and order:
            order_to_positions[order].add(position_id)
        if position_id and deal:
            deal_to_position[deal] = position_id

    attempt_by_position = {}
    attempt_by_order = {}
    attempt_link = {}
    for item in sorted(attempts, key=lambda row: row.get("time") or ""):
        positions = set()
        order = integer(item.get("order"))
        deal = integer(item.get("deal"))
        position_id = integer(item.get("position_id"))
        if order:
            attempt_by_order[order] = item
        if position_id:
            positions.add(position_id)
        if order:
            positions.update(order_to_positions.get(order, set()))
        if deal and deal in deal_to_position:
            positions.add(deal_to_position[deal])
        for position in positions:
            attempt_by_position[position] = item
            attempt_link[position] = "order-position" if order else "position"

    return {
        "attempt_by_position": attempt_by_position,
        "attempt_by_order": attempt_by_order,
        "attempt_link": attempt_link,
        "exit_intent_by_position": latest_by_position(exit_intents),
        "rows_loaded": len(execution_rows),
    }


def cost_parts(trip: dict) -> tuple[float, float, float]:
    commission = numeric(trip.get("commission"), 0.0) or 0.0
    swap = numeric(trip.get("swap"), 0.0) or 0.0
    profit = numeric(trip.get("profit"), 0.0) or 0.0
    signed_cost = commission + swap
    cost_amount = -signed_cost
    gross_before_cost = profit - signed_cost
    return cost_amount, gross_before_cost, signed_cost


def enrich_round_trip(trip: dict, context: dict, account: int, *, server_tz_model: str = "eu-dst") -> dict:
    open_dt = parse_server_time(trip.get("open_time", ""))
    close_dt = parse_server_time(trip.get("close_time", ""))
    position_id = integer(trip.get("position_id"), 0) or 0
    entry_order = integer(trip.get("entry_order"), 0) or 0
    attempt = context.get("attempt_by_position", {}).get(position_id) or context.get("attempt_by_order", {}).get(entry_order, {})
    exit_intent = context.get("exit_intent_by_position", {}).get(position_id, {})
    extra = attempt.get("extra_fields", {}) if attempt else {}
    cost_amount, gross_before_cost, _signed_cost = cost_parts(trip)

    duration_minutes = None
    if open_dt and close_dt:
        duration_minutes = max(0.0, (close_dt - open_dt).total_seconds() / 60.0)

    attribution = []
    if attempt:
        attribution.append(context.get("attempt_link", {}).get(position_id) or "execution-telemetry")
    if exit_intent:
        attribution.append("exit-intent")
    if not attribution:
        attribution.append("deal-only")
    timeframe = normalize_timeframe(extra.get("timeframe") or "")
    market_context = market_context_for_entry(trip.get("symbol") or "", timeframe, open_dt, server_tz_model=server_tz_model)

    return {
        "account": int(account or 0),
        "magic": int(numeric(trip.get("magic"), 0) or 0),
        "position_id": position_id,
        "symbol": trip.get("symbol") or "",
        "direction": trip.get("direction") or "",
        "volume": numeric(trip.get("volume"), 0.0) or 0.0,
        "open_time": trip.get("open_time") or "",
        "close_time": trip.get("close_time") or "",
        "open_day": open_dt.date().isoformat() if open_dt else "",
        "close_day": close_dt.date().isoformat() if close_dt else "",
        "open_price": numeric(trip.get("open_price")),
        "close_price": numeric(trip.get("close_price")),
        "profit": numeric(trip.get("profit"), 0.0) or 0.0,
        "commission": numeric(trip.get("commission"), 0.0) or 0.0,
        "swap": numeric(trip.get("swap"), 0.0) or 0.0,
        "cost_amount": cost_amount,
        "gross_before_cost": gross_before_cost,
        "closed": int(bool(trip.get("closed"))),
        "entry_ticket": integer(trip.get("entry_ticket"), 0) or 0,
        "entry_order": integer(trip.get("entry_order"), 0) or 0,
        "exit_ticket": integer(trip.get("exit_ticket"), 0) or 0,
        "exit_order": integer(trip.get("exit_order"), 0) or 0,
        "entry_comment": trip.get("comment") or "",
        "exit_comment": trip.get("exit_comment") or "",
        "setup": attempt.get("event") or "",
        "strategy_mode": extra.get("mode") or "",
        "timeframe": timeframe if attempt else "",
        "spread_points": numeric(attempt.get("spread_points")),
        "slippage_points": numeric(attempt.get("slippage_points")),
        "intended_price": numeric(attempt.get("intended_price")),
        "executed_price": numeric(attempt.get("executed_price")),
        "stop_price": numeric(attempt.get("stop")),
        "target_price": numeric(attempt.get("tp")),
        "control_version": integer(extra.get("control_version")),
        "event_phase": integer(extra.get("event_phase")),
        "minutes_to_session_end": numeric(extra.get("minutes_to_session_end") or extra.get("session_minutes_left")),
        "exit_reason": exit_intent.get("event") or "",
        "duration_minutes": duration_minutes,
        "open_hour": open_dt.hour if open_dt else None,
        "close_hour": close_dt.hour if close_dt else None,
        "open_weekday": open_dt.weekday() if open_dt else None,
        "close_weekday": close_dt.weekday() if close_dt else None,
        "attribution": "+".join(attribution),
        "market_context": json.dumps(market_context, separators=(",", ":")),
        "payload": json.dumps({
            "entry_time": attempt.get("time") or "",
            "exit_intent_time": exit_intent.get("time") or "",
            "order_comment": attempt.get("comment") or "",
            "retcode": attempt.get("retcode"),
            "retcode_description": attempt.get("retcode_description") or "",
        }, separators=(",", ":")),
    }


TRIP_COLUMNS = [
    "account", "magic", "position_id", "symbol", "direction", "volume", "open_time", "close_time",
    "open_day", "close_day", "open_price", "close_price", "profit", "commission", "swap",
    "cost_amount", "gross_before_cost", "closed", "entry_ticket", "entry_order", "exit_ticket",
    "exit_order", "entry_comment", "exit_comment", "setup", "strategy_mode", "timeframe", "spread_points",
    "slippage_points", "intended_price", "executed_price", "stop_price", "target_price", "control_version",
    "event_phase", "minutes_to_session_end", "exit_reason", "duration_minutes", "open_hour", "close_hour",
    "open_weekday", "close_weekday", "attribution", "market_context", "payload",
]


def persist_round_trips(records: list[dict]) -> int:
    if not records:
        return 0
    columns = ",".join(TRIP_COLUMNS)
    placeholders = ",".join("?" for _ in TRIP_COLUMNS)
    updates = ",".join(f"{column}=excluded.{column}" for column in TRIP_COLUMNS if column not in {"account", "magic", "position_id"})
    sql = (
        f"INSERT INTO trade_learning_round_trips({columns},created_at,updated_at) VALUES({placeholders},CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) "
        f"ON CONFLICT(account,magic,position_id) DO UPDATE SET {updates},updated_at=CURRENT_TIMESTAMP"
    )
    values = [tuple(record.get(column) for column in TRIP_COLUMNS) for record in records]
    with closing(connect()) as conn:
        with conn:
            conn.executemany(sql, values)
    return len(records)


def profit_metrics(items: list[dict]) -> dict:
    closed = [item for item in items if item.get("closed")]
    wins = [item for item in closed if numeric(item.get("profit"), 0.0) > 0]
    losses = [item for item in closed if numeric(item.get("profit"), 0.0) < 0]
    gross_profit = sum(numeric(item.get("profit"), 0.0) or 0.0 for item in wins)
    gross_loss = sum(numeric(item.get("profit"), 0.0) or 0.0 for item in losses)
    net_profit = gross_profit + gross_loss
    average_win = gross_profit / len(wins) if wins else None
    average_loss = gross_loss / len(losses) if losses else None
    worst_loss = min((numeric(item.get("profit"), 0.0) or 0.0 for item in losses), default=0.0)
    cost_amount = sum(numeric(item.get("cost_amount"), 0.0) or 0.0 for item in closed)
    gross_before_cost = sum(numeric(item.get("gross_before_cost"), 0.0) or 0.0 for item in wins)
    durations = [numeric(item.get("duration_minutes")) for item in closed if numeric(item.get("duration_minutes")) is not None]
    spreads = [numeric(item.get("spread_points")) for item in closed if numeric(item.get("spread_points")) is not None]
    slippage = [numeric(item.get("slippage_points")) for item in closed if numeric(item.get("slippage_points")) is not None]

    streak = 0
    max_streak = 0
    for item in sorted(closed, key=lambda row: row.get("close_time") or row.get("open_time") or ""):
        if numeric(item.get("profit"), 0.0) < 0:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0

    return {
        "trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(closed), 4) if closed else None,
        "net_profit": round(net_profit, 2),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "expectancy": round(net_profit / len(closed), 2) if closed else None,
        "average_win": round(average_win, 2) if average_win is not None else None,
        "average_loss": round(average_loss, 2) if average_loss is not None else None,
        "payoff_ratio": round(average_win / abs(average_loss), 2) if average_win is not None and average_loss not in (None, 0) else None,
        "profit_factor": round(gross_profit / abs(gross_loss), 2) if gross_loss else None,
        "cost_amount": round(cost_amount, 2),
        "cost_share_of_gross_profit": round(cost_amount / gross_before_cost, 4) if gross_before_cost > 0 and cost_amount > 0 else None,
        "worst_loss": round(worst_loss, 2),
        "worst_loss_share_of_gross_profit": round(abs(worst_loss) / gross_profit, 4) if worst_loss < 0 and gross_profit > 0 else None,
        "max_losing_streak": max_streak,
        "current_losing_streak": streak,
        "avg_duration_minutes": round(sum(durations) / len(durations), 1) if durations else None,
        "avg_spread_points": round(sum(spreads) / len(spreads), 1) if spreads else None,
        "avg_abs_slippage_points": round(sum(abs(value) for value in slippage) / len(slippage), 1) if slippage else None,
    }


def segment_key_label(dimension: str, value) -> str:
    if value in (None, ""):
        return "unattributed"
    if dimension in {"open_hour", "close_hour"}:
        return f"{int(value):02d}:00 server"
    if dimension in {"open_weekday", "close_weekday"}:
        names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        return names[int(value)] if 0 <= int(value) <= 6 else str(value)
    return str(value)


def build_segments(items: list[dict]) -> list[dict]:
    dimensions = [
        "symbol", "setup", "direction", "open_hour", "open_weekday", "exit_reason", "strategy_mode", "timeframe",
        "volatility_regime", "trend_regime", "volume_regime", "entry_delay_bucket",
    ]
    segments = []
    for dimension in dimensions:
        grouped = defaultdict(list)
        for item in items:
            grouped[item.get(dimension)].append(item)
        for value, group in grouped.items():
            metrics = profit_metrics(group)
            segments.append({
                "dimension": dimension,
                "key": segment_key_label(dimension, value),
                "raw_key": "" if value is None else str(value),
                **metrics,
            })
    return sorted(segments, key=lambda item: (item["dimension"], -abs(item["net_profit"]), item["key"]))


def evidence_recommendation(category: str, severity: str, title: str, evidence: str, recommendation: str, sample_trades: int) -> dict:
    return {
        "category": category,
        "severity": severity,
        "title": title,
        "evidence": evidence,
        "recommendation": recommendation,
        "sample_trades": sample_trades,
        "auto_apply": False,
        "requires_validation": True,
    }


def daily_review_recommendations(metrics: dict) -> list[dict]:
    recommendations = []
    trades = metrics.get("trades") or 0
    if trades < MIN_DAY_REVIEW_TRADES:
        return recommendations
    cost_share = metrics.get("cost_share_of_gross_profit")
    if cost_share is not None and cost_share > 0.15:
        recommendations.append(evidence_recommendation(
            "cost-control", "warning" if cost_share <= 0.30 else "critical",
            "Costs consumed a material share of gross profit",
            f"Cost drag was {cost_share:.0%} of winners' gross profit across {trades} trades.",
            "Review spread, slippage, target distance, and whether marginal scalps should be skipped.",
            trades,
        ))
    worst_share = metrics.get("worst_loss_share_of_gross_profit")
    if worst_share is not None and worst_share > 0.50:
        recommendations.append(evidence_recommendation(
            "loss-concentration", "warning" if worst_share <= 1.0 else "critical",
            "One loss consumed too much of the day's winnings",
            f"The worst loss was {worst_share:.0%} of gross winning profit.",
            "Inspect the losing setup before the next session; validate tighter initial risk rather than increasing size.",
            trades,
        ))
    if (metrics.get("expectancy") or 0) < 0:
        recommendations.append(evidence_recommendation(
            "net-expectancy", "warning",
            "The day closed with negative expectancy",
            f"Expectancy was {metrics.get('expectancy'):.2f} account currency per closed trade.",
            "Treat the next session as evidence-gathering: do not amplify the same behavior without new validation.",
            trades,
        ))
    return recommendations


def build_recommendations(items: list[dict], segments: list[dict]) -> list[dict]:
    overall = profit_metrics(items)
    recommendations = []
    total_trades = overall.get("trades") or 0
    if total_trades < 5:
        recommendations.append(evidence_recommendation(
            "evidence", "info", "Insufficient closed-trade evidence",
            f"Only {total_trades} closed round trips are currently attributed.",
            "Keep learning in observation mode; do not adapt live behavior from fewer than five real closed trades.",
            total_trades,
        ))
        return recommendations

    cost_share = overall.get("cost_share_of_gross_profit")
    if cost_share is not None and cost_share > 0.15:
        recommendations.append(evidence_recommendation(
            "cost-control", "warning" if cost_share <= 0.30 else "critical",
            "Cost drag is economically material",
            f"Commission/swap drag is {cost_share:.0%} of winners' gross profit.",
            "Prefer fewer, wider-target setups and stricter spread/session filters; do not let small gross wins hide fee drag.",
            total_trades,
        ))

    worst_share = overall.get("worst_loss_share_of_gross_profit")
    if overall.get("worst_loss", 0) < 0 and (worst_share is None or worst_share > 0.50):
        evidence = (
            f"The worst loss was {worst_share:.0%} of gross winning profit."
            if worst_share is not None else
            "There is a realized loss but not enough gross profit to absorb it."
        )
        recommendations.append(evidence_recommendation(
            "loss-concentration", "warning" if (worst_share or 2.0) <= 1.0 else "critical",
            "Large-loss concentration threatens net profit",
            evidence,
            "Prioritize loss-size control and setup suppression over win-rate optimization.",
            total_trades,
        ))

    if overall.get("max_losing_streak", 0) >= 3:
        recommendations.append(evidence_recommendation(
            "drawdown-defense", "warning",
            "Losing streak detected in real outcomes",
            f"The longest losing streak is {overall['max_losing_streak']} trades.",
            "A bounded temporary risk reduction is a valid candidate, but only after validation and explicit approval.",
            total_trades,
        ))

    correction_candidates = []
    amplification_candidates = []
    for segment in segments:
        if segment.get("trades", 0) < MIN_SEGMENT_TRADES or segment.get("key") == "unattributed":
            continue
        expectancy = segment.get("expectancy")
        profit_factor = segment.get("profit_factor")
        label = f"{segment['dimension']}={segment['key']}"
        if expectancy is not None and expectancy < 0 and segment.get("net_profit", 0) < 0:
            correction_candidates.append((abs(segment.get("net_profit", 0)), evidence_recommendation(
                "correct-negative-behavior", "warning",
                f"Suppress or revalidate {label}",
                f"{segment['trades']} trades, net {segment['net_profit']:.2f}, expectancy {expectancy:.2f}.",
                "Mark this slice as a suppression candidate for shadow validation; do not repeat it simply because it sometimes wins.",
                segment["trades"],
            )))
        elif expectancy is not None and expectancy > 0 and (profit_factor is None or profit_factor >= 1.20):
            amplification_candidates.append((segment.get("net_profit", 0), evidence_recommendation(
                "amplify-positive-behavior", "info",
                f"Continue and shadow-amplify {label}",
                f"{segment['trades']} trades, net {segment['net_profit']:.2f}, expectancy {expectancy:.2f}, PF {profit_factor:.2f}." if profit_factor is not None else f"{segment['trades']} trades, net {segment['net_profit']:.2f}, expectancy {expectancy:.2f}, no losing trade in sample.",
                "This is an amplification candidate only. Validate out-of-sample/demo first; any risk increase remains manual and capped.",
                segment["trades"],
            )))

    for _score, item in sorted(correction_candidates, key=lambda candidate: candidate[0], reverse=True)[:3]:
        recommendations.append(item)
    for _score, item in sorted(amplification_candidates, key=lambda candidate: candidate[0], reverse=True)[:3]:
        recommendations.append(item)

    session_end = [item for item in items if "session-end" in (item.get("exit_reason") or "").lower()]
    if len(session_end) >= 3:
        metrics = profit_metrics(session_end)
        recommendations.append(evidence_recommendation(
            "end-of-day-review", "info",
            "Session-end flatten outcomes are measurable",
            f"{len(session_end)} session-end exits, net {metrics['net_profit']:.2f}, expectancy {metrics.get('expectancy') if metrics.get('expectancy') is not None else 0:.2f}.",
            "Compare this evidence with non-session-end exits before changing flatten timing.",
            len(session_end),
        ))
    return recommendations


def persist_daily_reviews(items: list[dict]) -> int:
    grouped = defaultdict(list)
    for item in items:
        if not item.get("closed") or not item.get("close_day"):
            continue
        grouped[(int(item.get("account") or 0), int(item.get("magic") or 0), item["close_day"])].append(item)
    if not grouped:
        return 0
    sql = """
        INSERT INTO trade_learning_daily_reviews(
            account,magic,day,trades,wins,losses,net_profit,gross_profit,gross_loss,expectancy,profit_factor,
            payoff_ratio,cost_amount,cost_share_of_gross_profit,worst_loss,worst_loss_share_of_gross_profit,
            max_losing_streak,recommendations,payload
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(account,magic,day) DO UPDATE SET
            trades=excluded.trades,wins=excluded.wins,losses=excluded.losses,net_profit=excluded.net_profit,
            gross_profit=excluded.gross_profit,gross_loss=excluded.gross_loss,expectancy=excluded.expectancy,
            profit_factor=excluded.profit_factor,payoff_ratio=excluded.payoff_ratio,cost_amount=excluded.cost_amount,
            cost_share_of_gross_profit=excluded.cost_share_of_gross_profit,worst_loss=excluded.worst_loss,
            worst_loss_share_of_gross_profit=excluded.worst_loss_share_of_gross_profit,
            max_losing_streak=excluded.max_losing_streak,recommendations=excluded.recommendations,
            payload=excluded.payload,updated_at=CURRENT_TIMESTAMP
    """
    values = []
    for (account, magic, day), group in sorted(grouped.items(), key=lambda entry: entry[0][2]):
        metrics = profit_metrics(group)
        values.append((
            account, magic, day, metrics["trades"], metrics["wins"], metrics["losses"], metrics["net_profit"],
            metrics["gross_profit"], metrics["gross_loss"], metrics["expectancy"], metrics["profit_factor"],
            metrics["payoff_ratio"], metrics["cost_amount"], metrics["cost_share_of_gross_profit"],
            metrics["worst_loss"], metrics["worst_loss_share_of_gross_profit"], metrics["max_losing_streak"],
            json.dumps(daily_review_recommendations(metrics), separators=(",", ":")),
            json.dumps({"time_basis": "terminal server time", "source": "real MT5 deal round trips"}, separators=(",", ":")),
        ))
    with closing(connect()) as conn:
        with conn:
            conn.executemany(sql, values)
    return len(values)


def refresh_trade_learning(root: Path | None = None) -> dict:
    report = trades_overview(root)
    if not report.get("available"):
        return {"available": False, "message": report.get("message", "trades report unavailable"), "upserted": 0, "daily_reviews": 0}
    execution_rows = load_execution_rows(root)
    context = build_execution_context(execution_rows)
    account = int(numeric(report.get("account"), 0) or 0)
    server_tz_model = (get_setting("mt5_server_tz_model", "eu-dst") or "eu-dst").strip().lower()
    records = [enrich_round_trip(trip, context, account, server_tz_model=server_tz_model) for trip in report.get("round_trips", [])]
    upserted = persist_round_trips(records)
    stored = rows("SELECT * FROM trade_learning_round_trips")
    daily_count = persist_daily_reviews(stored)
    refreshed_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    set_setting(LEARNING_REFRESHED_KEY, refreshed_at)
    set_setting(LEARNING_STATE_KEY, learning_file_state(root))
    return {
        "available": True,
        "upserted": upserted,
        "daily_reviews": daily_count,
        "execution_rows_loaded": len(execution_rows),
        "refreshed_at": refreshed_at,
    }


def learning_file_state(root: Path | None = None) -> str:
    report = trades_overview(root)
    if not report.get("available"):
        return "trades-missing"
    fingerprint = hashlib.sha256()
    for trip in report.get("round_trips", []):
        fingerprint.update(json.dumps({
            "position_id": trip.get("position_id"),
            "closed": bool(trip.get("closed")),
            "close_time": trip.get("close_time") or "",
            "profit": trip.get("profit"),
            "entry_order": trip.get("entry_order"),
            "exit_order": trip.get("exit_order"),
        }, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    try:
        stat = execution_path_for(root).stat()
        execution_state = f"{stat.st_mtime_ns}:{stat.st_size}"
    except OSError:
        execution_state = "execution-missing"
    return f"{fingerprint.hexdigest()}|{execution_state}"


def refresh_trade_learning_if_needed(root: Path | None = None) -> dict:
    state = learning_file_state(root)
    if state == get_setting(LEARNING_STATE_KEY, ""):
        return {"available": True, "skipped": True, "upserted": 0, "daily_reviews": 0}
    result = refresh_trade_learning(root)
    if result.get("available"):
        set_setting(LEARNING_STATE_KEY, state)
    return result


def decode_recommendations(payload: str) -> list[dict]:
    try:
        value = json.loads(payload or "[]")
        return value if isinstance(value, list) else []
    except ValueError:
        return []


def decode_json_object(payload: str) -> dict:
    try:
        value = json.loads(payload or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def percentile_value(values: list[float], fraction: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    index = int(round((len(ordered) - 1) * fraction))
    return ordered[max(0, min(index, len(ordered) - 1))]


def attach_market_context(items: list[dict]) -> list[dict]:
    enriched = []
    atr_values = []
    for item in items:
        copied = dict(item)
        context = decode_json_object(copied.get("market_context", "{}"))
        copied["entry_market_context"] = context
        atr_percent = numeric(context.get("atr_percent"))
        if context.get("available") and atr_percent is not None:
            atr_values.append(atr_percent)
        enriched.append(copied)
    low_cut = percentile_value(atr_values, 1 / 3)
    high_cut = percentile_value(atr_values, 2 / 3)
    for item in enriched:
        context = item.get("entry_market_context") or {}
        atr_percent = numeric(context.get("atr_percent"))
        trend = numeric(context.get("trend_20"))
        volume_ratio = numeric(context.get("volume_ratio_20"))
        delay = numeric(context.get("entry_delay_seconds_after_bar_close"))
        if atr_percent is None or low_cut is None or high_cut is None:
            item["volatility_regime"] = "unknown"
        elif atr_percent <= low_cut:
            item["volatility_regime"] = "low volatility"
        elif atr_percent >= high_cut:
            item["volatility_regime"] = "high volatility"
        else:
            item["volatility_regime"] = "normal volatility"
        if trend is None:
            item["trend_regime"] = "unknown"
        elif trend > 0.0005:
            item["trend_regime"] = "20-bar uptrend"
        elif trend < -0.0005:
            item["trend_regime"] = "20-bar downtrend"
        else:
            item["trend_regime"] = "20-bar flat"
        if volume_ratio is None:
            item["volume_regime"] = "unknown"
        elif volume_ratio >= 1.5:
            item["volume_regime"] = "high volume"
        elif volume_ratio <= 0.67:
            item["volume_regime"] = "low volume"
        else:
            item["volume_regime"] = "normal volume"
        if delay is None or delay < 0:
            item["entry_delay_bucket"] = "unknown"
        elif delay <= 5:
            item["entry_delay_bucket"] = "entry within 5s of bar close"
        elif delay <= 30:
            item["entry_delay_bucket"] = "entry within 30s of bar close"
        else:
            item["entry_delay_bucket"] = "entry over 30s after bar close"
    return enriched


def trade_learning_report(*, refresh: bool = True, root: Path | None = None) -> dict:
    refresh_result = refresh_trade_learning_if_needed(root) if refresh else {"skipped": True}
    stored = rows("SELECT * FROM trade_learning_round_trips WHERE closed=1 ORDER BY close_time,position_id")
    if not stored:
        return {
            "available": False,
            "message": "No closed real-money round trips have been preserved yet. The learning memory activates after MT5 deals close.",
            "refresh": refresh_result,
            "overall": profit_metrics([]),
            "segments": [],
            "recommendations": [],
            "daily_reviews": [],
            "coverage": {},
        }

    closed = attach_market_context(stored)
    overall = profit_metrics(closed)
    segments = build_segments(closed)
    recommendations = build_recommendations(closed, segments)
    review_rows = rows(
        """
        SELECT * FROM trade_learning_daily_reviews
        ORDER BY day DESC
        LIMIT 60
        """
    )
    for item in review_rows:
        item["recommendations"] = decode_recommendations(item.get("recommendations", "[]"))
    attributed_setup = sum(1 for item in closed if item.get("setup"))
    attributed_exit = sum(1 for item in closed if item.get("exit_reason"))
    market_context_attributed = sum(1 for item in closed if (item.get("entry_market_context") or {}).get("available"))
    days = sorted({item.get("close_day") for item in closed if item.get("close_day")})
    return {
        "available": True,
        "time_basis": "terminal server time",
        "data_window": {"first_close_day": days[0] if days else "", "latest_close_day": days[-1] if days else ""},
        "refresh": refresh_result,
        "last_refreshed_at": get_setting(LEARNING_REFRESHED_KEY, ""),
        "memory": {"round_trips": len(closed), "daily_reviews": len(review_rows)},
        "overall": overall,
        "segments": segments,
        "recommendations": recommendations,
        "daily_reviews": review_rows,
        "coverage": {
            "setup_attributed": attributed_setup,
            "setup_coverage": round(attributed_setup / len(closed), 4) if closed else None,
            "exit_reason_attributed": attributed_exit,
            "exit_reason_coverage": round(attributed_exit / len(closed), 4) if closed else None,
            "market_context_attributed": market_context_attributed,
            "market_context_coverage": round(market_context_attributed / len(closed), 4) if closed else None,
        },
        "safety": {
            "auto_apply": False,
            "note": "Learning output is observational. It cannot raise risk, weaken protections, or rewrite control files without validation and explicit user action.",
        },
    }
